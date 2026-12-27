import argparse
import logging
import os
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.commands.project.project import LoadProjectCommand
from pandaplot.gui.components.tabs.tab_factory import TabFactory
from pandaplot.gui.controllers import UIController
from pandaplot.gui.main_window import PandaMainWindow
from pandaplot.gui.resources.app_icon import create_app_icon
from pandaplot.models.events import EventBus
from pandaplot.models.events.event_types import AppEvents, ConfigEvents
from pandaplot.models.project.items import Chart, Dataset, Folder, Image, ImageGallery, Note, Sketch
from pandaplot.models.state import AppContext, AppState, UnsavedChangesRegistry
from pandaplot.services.autosave import AutoSaveManager
from pandaplot.services.autosave.recovery import claim_pending_recovery_copy, delete_session_recovery_copy
from pandaplot.services.config import ConfigManager
from pandaplot.services.data_managers.project_manager import ProjectManager
from pandaplot.services.qtasks import TaskScheduler
from pandaplot.services.session import SessionPersistenceManager
from pandaplot.services.theme import ThemeManager
from pandaplot.services.transform.formula_recompute_manager import FormulaRecomputeManager
from pandaplot.storage.chart_data_manager import ChartDataManager
from pandaplot.storage.dataset_data_manager import DatasetDataManager
from pandaplot.storage.folder_data_manager import FolderDataManager
from pandaplot.storage.image_data_manager import ImageDataManager
from pandaplot.storage.image_gallery_data_manager import ImageGalleryDataManager
from pandaplot.storage.item_data_manager_factory import ItemDataManagerFactory
from pandaplot.storage.note_data_manager import NoteDataManager
from pandaplot.storage.project_data_manager import ProjectDataManager
from pandaplot.storage.sketch_data_manager import SketchDataManager
from pandaplot.utils.examples import is_in_examples_dir
from pandaplot.utils.log import setup_logging
from pandaplot.version import __app_name__, __description__, __version__


def create_project_data_manager() -> ProjectDataManager:
    """Register item data managers and build the project data manager."""
    factory = ItemDataManagerFactory()
    factory.register("note", Note, NoteDataManager(), "note")
    factory.register("folder", Folder, FolderDataManager(), "folder")
    factory.register("chart", Chart, ChartDataManager(), "chart")
    factory.register("dataset", Dataset, DatasetDataManager(), "dataset")
    factory.register("image", Image, ImageDataManager(), "image")
    factory.register("imagegallery", ImageGallery, ImageGalleryDataManager(), "imagegallery")
    factory.register("sketch", Sketch, SketchDataManager(), "sketch")
    return ProjectDataManager(factory)


def create_tab_factory() -> TabFactory:
    """Register tab loaders and build the TabFactory. Each loader lazily
    imports its tab module so heavy deps (matplotlib via ChartTab, markdown
    via NoteTab) aren't pulled in until that tab type is actually opened."""
    factory = TabFactory()

    def _load_note_tab(app_context, item, parent):
        from pandaplot.gui.components.tabs.note.note_tab import NoteTab
        return NoteTab(app_context=app_context, note=item, parent=parent)

    def _load_chart_tab(app_context, item, parent):
        from pandaplot.gui.components.tabs.chart.chart_tab import ChartTab
        return ChartTab(app_context=app_context, chart=item, parent=parent)

    def _load_dataset_tab(app_context, item, parent):
        from pandaplot.gui.components.tabs.dataset.dataset_tab import DatasetTab
        return DatasetTab(app_context=app_context, dataset=item, parent=parent)

    def _load_image_gallery_tab(app_context, item, parent):
        from pandaplot.gui.components.tabs.image.image_gallery_tab import ImageGalleryTab
        return ImageGalleryTab(app_context=app_context, gallery=item, parent=parent)

    def _load_sketch_tab(app_context, item, parent):
        from pandaplot.gui.components.tabs.sketch.sketch_tab import SketchTab
        return SketchTab(app_context=app_context, sketch=item, parent=parent)

    factory.register(Note, _load_note_tab)
    factory.register(Chart, _load_chart_tab)
    factory.register(Dataset, _load_dataset_tab)
    factory.register(ImageGallery, _load_image_gallery_tab)
    factory.register(Sketch, _load_sketch_tab)
    return factory


def build_app_context() -> AppContext:
    """Create and return a fully initialized AppContext (no Qt widgets yet)."""
    event_bus = EventBus()
    project_data_manager = create_project_data_manager()
    project_manager = ProjectManager(project_data_manager)
    tab_factory = create_tab_factory()
    app_state = AppState(event_bus)
    config_manager = ConfigManager(event_bus)
    config_manager.load()
    theme_manager = ThemeManager(event_bus, config_manager)
    auto_save_manager = AutoSaveManager(event_bus, config_manager, app_state)
    session_manager = SessionPersistenceManager(config_manager)
    # Subscribes itself to the dataset events every data-mutating command
    # already emits, so live formula columns (#154) recompute uniformly --
    # including on undo/redo, which re-emits the same events.
    formula_recompute_manager = FormulaRecomputeManager(event_bus, app_state)
    ui_controller = UIController()
    # Every command passes through CommandExecutor, so it's the single choke
    # point to flag the project as having unsaved changes -- see
    # Command.marks_project_modified().
    def _warn_undo_redo_error(command_description: str, operation: str) -> None:
        if operation == "execute":
            ui_controller.show_warning_message(
                "Action Failed",
                f"Could not complete or fully reverse '{command_description}', so the project may be partly changed. "
                "The undo/redo history has been reset.",
            )
            return
        ui_controller.show_warning_message(
            "Undo" if operation == "undo" else "Redo",
            f"Could not {operation} '{command_description}': an unexpected error occurred. "
            "The undo/redo history has been reset.",
        )

    command_executor = CommandExecutor(
        on_history_changed=lambda: event_bus.emit(AppEvents.HISTORY_CHANGED),
        on_project_modified=app_state.mark_modified,
        on_undo_redo_error=_warn_undo_redo_error,
        max_undo_levels=config_manager.config.max_undo_levels,
    )

    def _update_undo_limit(event_data: dict) -> None:
        config = event_data.get("config")
        if config is not None:
            command_executor.set_max_undo_levels(config.max_undo_levels)

    event_bus.subscribe(ConfigEvents.CONFIG_UPDATED, _update_undo_limit)
    task_scheduler = TaskScheduler()

    # Create list of managers to pass to AppContext. ProjectDataManager is
    # intentionally not registered here -- it's an implementation detail
    # owned by ProjectManager, not something commands should fetch directly.
    unsaved_changes_registry = UnsavedChangesRegistry()
    managers = [command_executor, ui_controller, config_manager, theme_manager, session_manager, auto_save_manager, task_scheduler, project_manager, tab_factory, unsaved_changes_registry, formula_recompute_manager]

    app_context = AppContext(app_state=app_state, event_bus=event_bus, managers=managers)
    # AutoSaveManager needs the AppContext itself (to construct SaveProjectCommand),
    # which doesn't exist yet while the manager list above is being built.
    auto_save_manager.set_app_context(app_context)

    return app_context


def create_qt_application(app_context: AppContext, argv: list[str] | None = None) -> tuple[QApplication, PandaMainWindow]:
    """Instantiate QApplication and the main window.

    Returns (app, main_window)
    """
    if argv is None:
        argv = sys.argv
    app = QApplication(argv)
    app.setWindowIcon(create_app_icon())

    # Kick off the background import warm-up right after QApplication exists
    # (QObject-based signals -- which the worker uses to report completion --
    # are not safe to use before an application instance exists) and before
    # building the window, so it overlaps with theme application and widget
    # construction instead of waiting for all of that to finish first.
    _schedule_import_warmup(app_context)

    # Apply the theme (QApplication-wide palette/stylesheet/font) before any
    # widgets exist. Setting these on a QApplication forces Qt to re-polish
    # every already-constructed widget -- doing it first means new widgets
    # simply inherit the theme instead of paying that repolish cost after
    # the whole window (menu/sidebar/panels/tabs) has already been built.
    theme_mgr = app_context.get_manager(ThemeManager)
    theme_mgr.set_qt_app(app)
    try:
        theme_mgr.apply_current()
    except Exception:
        logging.getLogger(__name__).exception("Failed applying initial theme")

    main_window = PandaMainWindow(app_context)
    app_context.ui_controller.set_parent_widget(main_window)

    # QTimer needs a running Qt event loop, so start auto-save here rather
    # than in build_app_context().
    app_context.get_manager(AutoSaveManager).start()

    return app, main_window


def _warm_up_heavy_imports(progress_callback=None) -> None:
    """Pre-import dependencies that are otherwise lazily loaded on first use
    (running a fit, opening a chart tab, opening a note tab, running signal
    analysis or LOWESS smoothing). Each of those
    imports costs 1+ seconds; without warm-up, that cost is paid synchronously
    on the UI thread the first time the user triggers the feature, which
    looks like a freeze. Runs on a background thread, so import errors here
    must never propagate to the caller -- the feature will just import (and
    freeze, or fail) normally on first real use instead.
    """
    try:
        # Before its submodules: importing matplotlib.backends.* first holds the lock of matplotlib.backends while
        # waiting for matplotlib, which deadlocks when the main thread is importing matplotlib at the same time.
        import matplotlib  # noqa: F401
        from markdown import markdown  # noqa: F401
        from matplotlib.backends.backend_qt import NavigationToolbar2QT  # noqa: F401
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg  # noqa: F401
        from matplotlib.figure import Figure  # noqa: F401
        from scipy import signal  # noqa: F401
        from scipy.optimize import curve_fit  # noqa: F401
        from statsmodels.nonparametric.smoothers_lowess import lowess  # noqa: F401
    except Exception:
        logging.getLogger(__name__).exception("Background import warm-up failed (non-fatal)")


def _schedule_import_warmup(app_context: AppContext) -> None:
    """Kick off _warm_up_heavy_imports on a background thread."""
    task_scheduler = app_context.get_manager(TaskScheduler)
    task_scheduler.run_task(_warm_up_heavy_imports)


def _flush_save_on_quit(app_context: AppContext) -> None:
    """Synchronously save the current project (if it already has a file path)
    right before the app exits.

    Auto-save only fires on a timer, so an edit made seconds before the user
    quits (via the window's close button, File > Exit, Cmd+Q, ...) can be
    lost if it hasn't ticked yet. This runs the save directly on the main
    thread instead of through SaveProjectCommand's background-task path, so
    it's guaranteed to finish before the process actually exits rather than
    racing shutdown. It also deletes this session's untitled-project recovery
    copy when there is nothing left to recover (no project, or an unmodified
    untitled one); copies written by other sessions are never touched.
    """
    app_state = app_context.get_app_state()
    project = app_state.current_project if app_state.has_project else None
    if project is None:
        # Nothing is open, so this session's untitled recovery copy is stale.
        delete_session_recovery_copy()
        return
    file_path = app_state.project_file_path
    if not file_path:
        # Never-saved project: nothing to silently write to. Its recovery copy is stale once
        # it has no unsaved changes; while it is still modified (the unsaved-changes guard was
        # bypassed, e.g. by an OS session end) the copy is all that is left, so keep it.
        if not app_state.is_modified:
            delete_session_recovery_copy()
        return
    if is_in_examples_dir(file_path):
        # A bundled example is never written back to (#607).
        return
    try:
        project_manager = app_context.get_manager(ProjectManager)
        project_manager.save_project(project, file_path)
        logging.getLogger(__name__).info("Flushed project save on quit: %s", file_path)
    except Exception:
        logging.getLogger(__name__).exception("Failed to flush project save on quit")


def offer_recovered_untitled_project(app_context: AppContext) -> None:
    """Offer to restore an untitled project left by a session that crashed or quit without saving it.

    Only a recovery copy whose session is no longer running is offered (see
    ``claim_pending_recovery_copy``), so a copy another running instance is
    writing is never offered or deleted. Restore opens the copy as an untitled
    project, marks it modified (so closing it prompts for Save As) and adopts
    the copy as this session's own. Only an explicit Discard click deletes it;
    Not Now, Esc or the title-bar close loads nothing and keeps it, so it is
    offered again on the next launch. Does nothing when no such copy exists.
    """
    pending = claim_pending_recovery_copy()
    if pending is None:
        return
    restore = app_context.get_ui_controller().show_choice(
        "Restore Project",
        "PandaPlot closed without saving an untitled project. Restore it?\n\n"
        "Not Now keeps it, and you will be asked again the next time PandaPlot starts.",
        "Restore",
        "Discard",
    )
    if restore is None:
        pending.release()
        return
    if not restore:
        pending.discard()
        return

    def _on_restored(_project) -> None:
        app_context.get_app_state().mark_modified()
        # Only now that the project is open does the copy become this session's (until then a
        # failed load leaves it pending for the next launch).
        pending.adopt()

    command = LoadProjectCommand(app_context, str(pending.path), as_untitled_copy=True, on_loaded=_on_restored)
    app_context.get_command_executor().execute_command(command)


def restore_last_session(app_context: AppContext, main_window: PandaMainWindow) -> None:
    """Reopen the project (and tabs) that were open at the end of the previous session.

    A remembered titled project is restored as before and the untitled-project
    recovery offer (if a recovery copy exists) follows once its load has ended,
    so the question never competes with the load. The offer follows a failed
    load too (an unreadable file); tabs are only restored after a successful
    one. Without a remembered project (an untitled project is remembered as
    "no project") or when its file is gone, the offer is shown straight away.
    """
    session_manager = app_context.get_manager(SessionPersistenceManager)
    last_path = session_manager.last_project_path
    if not last_path or not os.path.isfile(last_path):
        offer_recovered_untitled_project(app_context)
        return

    panes_data = session_manager.last_tab_panes
    active_tab_id = session_manager.last_active_tab_id
    splitter_sizes = session_manager.last_splitter_sizes

    offered = False

    def _offer_once() -> None:
        nonlocal offered
        if offered:
            return
        offered = True
        # Deferred: this runs inside the load command's completion handler.
        QTimer.singleShot(0, lambda: offer_recovered_untitled_project(app_context))

    def _on_loaded(project) -> None:
        main_window.tab_container.restore_tab_session(panes_data, active_tab_id, splitter_sizes)

    command = LoadProjectCommand(app_context, last_path, on_loaded=_on_loaded, on_finished=_offer_once)
    app_context.get_command_executor().execute_command(command)
    if not command.is_loading:
        # The load never started (refused before dispatch), so on_finished will not run.
        _offer_once()


def launch(app_context: AppContext) -> int:
    """Launch the GUI event loop.

    Returns the Qt application's exit code.
    """
    if app_context is None:
        raise RuntimeError("AppContext must be provided to launch the application")

    app, main_window = create_qt_application(app_context)
    main_window.show()
    restore_last_session(app_context, main_window)

    # If the app quits while the background import warm-up task is still
    # running, interpreter teardown can race the worker thread's signal
    # emission ("RuntimeError: Signal source has been deleted", printed by
    # Qt but non-fatal). Give it a bounded window to finish before the app
    # actually exits -- a no-op once warm-up has already completed, which is
    # true for the vast majority of real sessions. This is a mitigation, not
    # a guarantee: on a slow/cold-cache import, waitForDone(2000) can still
    # time out and shutdown proceeds regardless, leaving the same race (and
    # its harmless stderr noise) possible -- just less likely.
    task_scheduler = app_context.get_manager(TaskScheduler)
    app.aboutToQuit.connect(lambda: task_scheduler.threadpool.waitForDone(2000))

    # Flush any unsaved edits before the process actually exits, regardless
    # of how the user is quitting (window close, File > Exit, Cmd+Q, ...) --
    # auto-save alone can miss edits made just before quitting.
    app.aboutToQuit.connect(lambda: _flush_save_on_quit(app_context))

    return app.exec()


def _parse_args(argv: list[str] | None = None) -> None:
    """Handle ``--help`` and ``--version``, which print and exit before the application is created.

    Unknown arguments are left alone, because Qt reads its own options (such as ``-platform``) from ``sys.argv``.

    Args:
        argv: The arguments without the program name; defaults to ``sys.argv[1:]``.
    """
    parser = argparse.ArgumentParser(prog="pandaplot", description=__description__, allow_abbrev=False)
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    parser.parse_known_args(argv)


def main() -> None:
    """Entry point of the ``pandaplot`` command and of ``python -m pandaplot.app``."""
    _parse_args()
    debug = os.environ.get("PANDAPLOT_DEBUG", "").lower() in ("1", "true", "yes")
    log_file = Path.home() / ".pandaplot" / "application.log"
    logger = setup_logging(log_file=log_file, level=logging.DEBUG if debug else logging.INFO)
    logger.info("--------------Starting PandaPlot application--------------")
    app_context = build_app_context()
    sys.exit(launch(app_context))


if __name__ == "__main__":
    main()
    # TODO(#206): fix add/remove series on energy graph
    # TODO(#208): fix transformed columns not saving correctly
    # TODO(#209): misc project open/save/close UX issues (dialogs, saved-state tracking, tab cleanup)
    # TODO(#210): clean state on new project / support multiple projects
    # TODO(#211): multi-threaded processing; improve initial app load time
    # TODO(#212): use mm instead of cm, or make units configurable
    # TODO(#213): copy/paste support
    # TODO(#215): chart creation/properties panel fixes; scrollable chart area
    # TODO(#216): improve project info display in sidebar
    # TODO(#217): dataset tab: lazy disk loading, sorting/filtering, export
    # TODO(#218): encapsulate project data manager inside project manager
