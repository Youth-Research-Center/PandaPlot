import weakref
from collections.abc import Callable
from typing import TYPE_CHECKING, override

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QWidget
from shiboken6 import isValid

from pandaplot.commands.app.exit_command import ExitCommand
from pandaplot.commands.project.chart import CreateChartFromWizardCommand
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.dataset import ImportDataCommand
from pandaplot.commands.project.dataset.add_rows_columns_command import (
    AddRowsColumnsCommand,
)
from pandaplot.commands.project.dataset.create_empty_dataset_command import (
    CreateEmptyDatasetCommand,
)
from pandaplot.commands.project.note import CreateNoteCommand
from pandaplot.commands.project.project import (
    CloseProjectCommand,
    LoadProjectCommand,
    NewProjectCommand,
    OpenProjectCommand,
    SaveProjectAsCommand,
    SaveProjectCommand,
)
from pandaplot.commands.project.sketch import CreateSketchCommand
from pandaplot.gui.core.widget_extension import PMenuBar
from pandaplot.models.project.items import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.session.recent_projects import get_recent_projects
from pandaplot.services.theme.theme_manager import ThemeManager

if TYPE_CHECKING:
    from pandaplot.gui.dialogs.help.help_window import HelpWindow


class _HelpOwnerWatcher(QObject):
    """Event filter on a modal dialog that owns the Help window.

    Calls `on_gone(dialog)` when the dialog is hidden (closed) or is about to be
    deleted, so the Help window can move to another owner before Qt destroys it
    together with the dialog it is a child of.
    """

    def __init__(self, dialog: QDialog, on_gone: Callable[[QDialog], None]) -> None:
        super().__init__(dialog)
        self._on_gone = on_gone
        dialog.installEventFilter(self)

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # A spontaneous Hide is the window system minimising or unmapping the dialog, not it closing.
        is_gone = event.type() == QEvent.Type.DeferredDelete or (event.type() == QEvent.Type.Hide and not event.spontaneous())
        if is_gone and isinstance(watched, QDialog):
            self._on_gone(watched)
        return False


class MainMenu(PMenuBar):
    def __init__(self, parent: QWidget, app_context: AppContext):
        super().__init__(app_context=app_context, parent=parent)
        # Dataset of the currently active tab, if any -- used to preselect the
        # dataset in dialogs opened from the menu.
        self.active_dataset_id: str | None = None
        self._help_window: HelpWindow | None = None
        # Modal dialogs already watched to re-home the Help window when they close.
        self._hooked_modals: weakref.WeakSet[QDialog] = weakref.WeakSet()
        self._initialize()

    @override
    def _apply_theme(self):
        """Apply theme-specific styling to the main menu based on current theme."""
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        tokens = theme_manager.get_design_tokens()

        # Get theme-appropriate colors
        card_bg = palette.get("card_bg", "#F0F0F0")
        base_fg = palette.get("base_fg", "#000000")
        card_border = palette.get("card_border", "#D0D0D0")
        accent = palette.get("accent", "#4A90E2")
        card_pressed = palette.get("card_pressed", "#dee2e6")
        # Standard Qt disabled-item graying is too subtle against this menu's
        # explicit colors (issue #255) -- use the dedicated disabled-text
        # token (see #257) rather than the merely-similar-looking text_hint,
        # which is semantically "hint text", not "disabled".
        text_disabled = tokens.get("text_disabled", "#9AA0AB")
        
        # Apply dynamic theme-based styling
        self.setStyleSheet(f"""
            QMenuBar {{
                background-color: {card_bg};
                color: {base_fg};
                border-bottom: 1px solid {card_border};
            }}
            QMenuBar::item {{
                background-color: transparent;
                padding: 4px 8px;
                margin: 2px;
                border-radius: 3px;
            }}
            QMenuBar::item:selected {{
                background-color: {accent};
                color: white;
            }}
            QMenuBar::item:pressed {{
                background-color: {card_pressed};
                color: {base_fg};
            }}
            QMenu {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                color: {base_fg};
                margin: 2px;
            }}
            QMenu::item {{
                background-color: transparent;
                padding: 6px 20px;
                margin: 1px;
            }}
            QMenu::item:selected {{
                background-color: {accent};
                color: white;
            }}
            QMenu::item:pressed {{
                background-color: {card_pressed};
                color: {base_fg};
            }}
            QMenu::item:disabled {{
                color: {text_disabled};
                background-color: transparent;
            }}
            QMenu::item:disabled:selected {{
                color: {text_disabled};
                background-color: transparent;
            }}
            QMenu::separator {{
                height: 1px;
                background-color: {card_border};
                margin: 2px 10px;
            }}
        """)
        
        self.logger.debug("Applied theme.")
    
    @override
    def _init_ui(self):
        self.logger.debug("Creating main menu")
        
        # File menu
        file_menu = self._create_file_menu()
        self.addMenu(file_menu)

        # Edit menu
        edit_menu = self._create_edit_menu()
        self.addMenu(edit_menu)

        # Data menu
        data_menu = self._create_data_menu()
        self.addMenu(data_menu)

        # Chart menu
        chart_menu = self._create_chart_menu()
        self.addMenu(chart_menu)

        # Settings menu
        settings_menu = QMenu("Settings", self)
        self.addMenu(settings_menu)

        preferences_action = QAction("Preferences...", self)
        # TODO(#216): consider showing settings dialog by triggering event which invokes a command
        preferences_action.triggered.connect(self.show_settings_dialog)
        settings_menu.addAction(preferences_action)

        # Help menu
        help_menu = QMenu("Help", self)
        self.addMenu(help_menu)

        help_topics_action = QAction("Help Topics...", help_menu)
        help_topics_action.setShortcut(QKeySequence(QKeySequence.StandardKey.HelpContents))
        # A bare connect would pass the signal's `checked` bool as the topic id.
        help_topics_action.triggered.connect(lambda: self.show_help(None))
        help_menu.addAction(help_topics_action)

        help_menu.addSeparator()

        welcome_action = QAction("Welcome", self)
        welcome_action.triggered.connect(self.show_welcome_tab)
        help_menu.addAction(welcome_action)

        open_example_project_action = QAction("Open Example Project...", self)
        open_example_project_action.triggered.connect(self.show_examples_dialog)
        help_menu.addAction(open_example_project_action)

        help_menu.addSeparator()

        about_action = QAction("About", self)
        about_action.triggered.connect(self.show_about_dialog)
        help_menu.addAction(about_action)

    def _create_file_menu(self) -> QMenu:
        file_menu = QMenu("File", self)
        new_action = QAction("New", self)
        new_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(NewProjectCommand(self.app_context)))
        file_menu.addAction(new_action)

        open_action = QAction("Open", self)
        open_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(OpenProjectCommand(self.app_context)))
        file_menu.addAction(open_action)

        self.recent_menu = QMenu("Recent", self)
        self.recent_menu.setToolTipsVisible(True)
        self._update_recent_menu()
        file_menu.addMenu(self.recent_menu)

        close_action = QAction("Close", self)
        close_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(CloseProjectCommand(self.app_context)))
        file_menu.addAction(close_action)

        file_menu.addSeparator()

        save_action = QAction("Save", self)
        save_action.setShortcut(QKeySequence.StandardKey.Save)
        save_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(SaveProjectCommand(self.app_context)))
        file_menu.addAction(save_action)

        save_as_action = QAction("Save As...", self)
        save_as_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(SaveProjectAsCommand(self.app_context)))
        file_menu.addAction(save_as_action)

        self.project_details_action = QAction("Project Details...", self)
        self.project_details_action.triggered.connect(self.show_project_details_dialog)
        file_menu.addAction(self.project_details_action)
        self._update_project_dependent_actions()

        file_menu.addSeparator()

        exit_action = QAction("Exit", self)
        exit_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(ExitCommand(self.app_context)))
        file_menu.addAction(exit_action)

        return file_menu

    def _update_recent_menu(self, _event_data: dict | None = None):
        """Rebuild the File > Recent submenu from the shared recent-projects
        lookup -- mirrors WelcomeTab's own CONFIG_UPDATED-triggered refresh."""
        self.recent_menu.clear()

        recent_projects = get_recent_projects(self.app_context)
        if not recent_projects:
            placeholder = QAction("No Recent Projects", self.recent_menu)
            placeholder.setEnabled(False)
            self.recent_menu.addAction(placeholder)
            return

        for project_info in recent_projects:
            path = project_info.get("path", "")
            action = QAction(project_info.get("name", "Untitled Project"), self.recent_menu)
            action.setToolTip(path)
            action.triggered.connect(
                lambda _checked=False, p=path: self._load_recent_project(p)
            )
            self.recent_menu.addAction(action)

    def _load_recent_project(self, project_path: str):
        """Load a project chosen from File > Recent.

        LoadProjectCommand itself asks before replacing a modified project
        (offering Save As... for an untitled one), so nothing is asked here.
        """
        self.app_context.get_command_executor().execute_command(
            LoadProjectCommand(self.app_context, project_path)
        )

    def _create_edit_menu(self) -> QMenu:
        edit_menu = QMenu("Edit", self)

        # Enabled state kept in sync with CommandExecutor's stacks via
        # AppEvents.HISTORY_CHANGED (see setup_event_subscriptions /
        # _update_undo_redo_actions) rather than re-checked lazily on
        # menu-open, so the keyboard shortcuts stay correctly enabled too.
        self.undo_action = QAction("Undo", self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(
            lambda: self.app_context.get_command_executor().undo())
        edit_menu.addAction(self.undo_action)

        self.redo_action = QAction("Redo", self)
        self.redo_action.setShortcut(QKeySequence.StandardKey.Redo)
        self.redo_action.triggered.connect(
            lambda: self.app_context.get_command_executor().redo())
        edit_menu.addAction(self.redo_action)

        self._update_undo_redo_actions()
        return edit_menu

    @staticmethod
    def _history_action_label(verb: str, description: str | None, *, available: bool) -> str:
        """Build an Undo/Redo label; '&' is doubled so Qt doesn't read it as a mnemonic.

        A command that is there but not available is held back until a running
        analysis has added its result (CommandExecutor.begin_async_operation).
        """
        if not description:
            return verb
        if not available:
            return f"{verb} (waiting for analysis)"
        return f"{verb} {description.replace('&', '&&')}"

    def _update_undo_redo_actions(self, _event_data: dict | None = None):
        """Sync the Undo/Redo actions' enabled state with CommandExecutor's
        stacks. Disabling a QAction also disables its keyboard shortcut, so
        e.g. Cmd+Z stops doing anything once the undo stack is empty, or
        while a running analysis holds it, rather than silently no-op'ing via
        CommandExecutor.undo()'s own guard."""
        command_executor = self.app_context.get_command_executor()
        undo_description = command_executor.get_undo_description()
        redo_description = command_executor.get_redo_description()
        can_undo = command_executor.can_undo()
        can_redo = command_executor.can_redo()
        self.undo_action.setText(self._history_action_label("Undo", undo_description, available=can_undo))
        self.redo_action.setText(self._history_action_label("Redo", redo_description, available=can_redo))
        self.undo_action.setEnabled(can_undo)
        self.redo_action.setEnabled(can_redo)

    def _create_data_menu(self) -> QMenu:
        data_menu = QMenu("Data", self)

        import_data_action = QAction("Import Data...", self)
        import_data_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(ImportDataCommand(self.app_context)))
        data_menu.addAction(import_data_action)

        create_empty_dataset_action = QAction("Add Dataset", self)
        create_empty_dataset_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(CreateEmptyDatasetCommand(self.app_context)))
        data_menu.addAction(create_empty_dataset_action)

        import_images_action = QAction("Import Images...", self)
        import_images_action.triggered.connect(self._on_import_images_from_menu)
        data_menu.addAction(import_images_action)

        self.add_rows_columns_action = QAction("Add Rows / Columns...", self)
        self.add_rows_columns_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(AddRowsColumnsCommand(self.app_context, dataset_id=self.active_dataset_id)))
        data_menu.addAction(self.add_rows_columns_action)

        data_menu.addSeparator()

        new_note_action = QAction("New Note", self)
        new_note_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(CreateNoteCommand(self.app_context)))
        data_menu.addAction(new_note_action)

        new_sketch_action = QAction("New Sketch", self)
        new_sketch_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(CreateSketchCommand(self.app_context)))
        data_menu.addAction(new_sketch_action)
        return data_menu

    def _on_import_images_from_menu(self):
        """Import Images from the Data menu always targets a brand-new top-level
        gallery -- unlike the sidebar's version, this menu has no tree
        selection context to reuse an existing gallery from."""
        from PySide6.QtWidgets import QDialog

        from pandaplot.commands.project.image import CreateImageGalleryCommand, ImportImagesCommand
        from pandaplot.commands.project.require_project import ensure_project_or_offer_create
        from pandaplot.gui.dialogs.image.image_import_dialog import ImageImportDialog

        # Checked up front, like Create Chart/Import Data, so the user isn't
        # asked to pick files first only to hit a "no project" dead end.
        if not ensure_project_or_offer_create(
            self.app_context, "Import Images",
            "Importing images requires a project. Create a new project to continue?",
        ):
            return

        dialog = ImageImportDialog(self.app_context, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        create_command = CreateImageGalleryCommand(self.app_context, parent_id=None)
        self.app_context.get_command_executor().execute_command(create_command)
        gallery_id = create_command.created_gallery_id
        if gallery_id is None:
            return

        import_command = ImportImagesCommand(
            self.app_context, gallery_id=gallery_id,
            sources=dialog.get_sources(), copy_into_project=dialog.get_copy_into_project(),
        )
        self.app_context.get_command_executor().execute_command(import_command)

    def _create_chart_menu(self) -> QMenu:
        chart_menu = QMenu("Chart", self)

        self.create_chart_action = QAction("Create New", self)
        self.create_chart_action.triggered.connect(lambda: self.app_context.get_command_executor(
        ).execute_command(CreateChartFromWizardCommand(self.app_context)))
        chart_menu.addAction(self.create_chart_action)

        self._update_dataset_dependent_actions()
        return chart_menu

    def _update_project_dependent_actions(self) -> None:
        """Enable File > Project Details... only while a project is open."""
        self.project_details_action.setEnabled(get_current_project(self.app_context) is not None)

    def _on_project_opened_or_closed(self) -> None:
        """Refresh every action whose availability depends on the open project."""
        self._update_dataset_dependent_actions()
        self._update_project_dependent_actions()

    def _update_dataset_dependent_actions(self):
        """Enable the action that needs an existing dataset (row/column
        insertion) to act on. Chart creation is always enabled -- it now
        offers to create a project on the spot if none is open (see
        CreateChartFromWizardCommand / ensure_project_or_offer_create)."""
        app_state = self.app_context.get_app_state()
        has_project = bool(app_state.has_project and app_state.current_project)
        has_datasets = False
        if has_project:
            has_datasets = any(
                isinstance(item, Dataset) for item in app_state.current_project.get_all_items()
            )
        self.add_rows_columns_action.setEnabled(has_datasets)

    def _on_tab_changed(self, event_data: dict):
        """Track the active tab's dataset so menu dialogs can preselect it."""
        if event_data.get("tab_type") == "dataset":
            self.active_dataset_id = event_data.get("tab_id")
        else:
            self.active_dataset_id = None

    @override
    def setup_event_subscriptions(self):
        from pandaplot.models.events import ProjectEvents, UIEvents
        from pandaplot.models.events.event_types import AppEvents, ConfigEvents
        self.subscribe_to_event(ProjectEvents.PROJECT_ITEM_ADDED, lambda _data: self._update_dataset_dependent_actions())
        self.subscribe_to_event(ProjectEvents.PROJECT_ITEM_REMOVED, lambda _data: self._update_dataset_dependent_actions())
        for project_event in (ProjectEvents.PROJECT_LOADED, ProjectEvents.PROJECT_CLOSED):
            self.subscribe_to_event(project_event, lambda _data: self._on_project_opened_or_closed())
        self.subscribe_to_event(UIEvents.TAB_CHANGED, self._on_tab_changed)
        self.subscribe_to_event(AppEvents.HISTORY_CHANGED, self._update_undo_redo_actions)
        self.subscribe_to_event(ConfigEvents.CONFIG_UPDATED, self._update_recent_menu)
        self.subscribe_to_event(UIEvents.HELP_REQUESTED, lambda data: self.show_help(data.get("topic_id")))

    def show_settings_dialog(self):
        """Show the settings dialog."""
        from pandaplot.gui.dialogs.settings_dialog import SettingsDialog
        dialog = SettingsDialog(self.app_context, self.parent())
        dialog.exec()

    def show_project_details_dialog(self) -> None:
        """Open the Project Details dialog for the current project."""
        from pandaplot.gui.dialogs.project.project_details_dialog import edit_project_details
        edit_project_details(self.app_context, self.window())

    def show_examples_dialog(self):
        """Open the examples dialog and load the chosen example project, if any."""
        from pandaplot.gui.dialogs.examples_dialog import ExamplesDialog

        dialog = ExamplesDialog(self.app_context, self.parent())
        try:
            accepted = bool(dialog.exec())
            selected_path = dialog.selected_path
        finally:
            # The dialog has a parent, so without this every opening would stay alive (with its loaded projects and
            # pictures) until the parent is destroyed.
            dialog.deleteLater()
        if not accepted or not selected_path:
            return

        # Shares the Welcome tab's handler: LoadProjectCommand confirms before replacing a modified project, so
        # that check is not duplicated here, and the example opens as an untitled copy on its start item.
        from pandaplot.gui.components.tabs.tab_container import TabContainer
        self.app_context.get_manager(TabContainer).command_manager.handle_example_project(selected_path)

    def show_about_dialog(self):
        """Show the about dialog."""
        from pandaplot.gui.dialogs.about_dialog import AboutDialog
        dialog = AboutDialog(self.app_context, self.parent())
        dialog.exec()

    def show_help(self, topic_id: str | None = None) -> None:
        """Show the Help window, creating it on first use, on the given topic.

        If a modal dialog is open (for example the chart wizard), the window is
        moved under it so Qt does not block its input.

        Args:
            topic_id: Id of the topic to open, or None for the first topic.
        """
        if self._help_window is None or not isValid(self._help_window):
            from pandaplot.gui.dialogs.help.help_window import HelpWindow

            if self._help_window is not None:
                # The old window's C++ object was destroyed (e.g. with its owner dialog);
                # drop its event-bus subscriptions so they are not called on a dead object.
                self._help_window.unsubscribe_all()
            # Create it directly under its owner: re-parenting a never-shown window would copy a
            # meaningless geometry and stop Qt from centring it.
            self._help_window = HelpWindow(self.app_context, self._help_owner())
        help_window = self._help_window
        help_window.show_topic(topic_id)
        self._attach_help_window_to_active_modal()
        if help_window.isMinimized():
            help_window.setWindowState(help_window.windowState() & ~Qt.WindowState.WindowMinimized)
        help_window.show()
        help_window.raise_()
        help_window.activateWindow()

    def _help_owner(self, exclude: QDialog | None = None) -> QWidget:
        """Return the widget the Help window should be parented to right now.

        Args:
            exclude: A dialog that is closing and must not be chosen, even if it is still the active modal.

        Returns:
            The active modal dialog; if that is the excluded dialog, its nearest visible
            modal dialog ancestor (a dialog deleted while visible is still the active modal
            when it goes, while the dialog that opened it stays modal); otherwise the main window.
        """
        modal = QApplication.activeModalWidget()
        if modal is exclude and exclude is not None:
            modal = self._modal_dialog_ancestor(exclude)
        if isinstance(modal, QDialog) and modal is not self._help_window and modal is not exclude:
            return modal
        return self.window()

    @staticmethod
    def _modal_dialog_ancestor(widget: QWidget) -> QDialog | None:
        """Return the nearest ancestor of a widget that is a visible modal dialog, if any."""
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, QDialog) and parent.isVisible() and parent.isModal():
                return parent
            parent = parent.parentWidget()
        return None

    def _attach_help_window_to_active_modal(self, exclude: QDialog | None = None) -> None:
        """Parent the Help window to the active modal dialog, or to the main window if none.

        Qt blocks input to every window outside the active modal dialog's
        hierarchy, so a Help window owned by the main window cannot be used while
        a modal dialog is open. The window is therefore re-parented under that
        dialog, and moved back when the dialog closes. Re-parenting never activates the window.

        Args:
            exclude: A closing dialog that must not become the owner.
        """
        help_window = self._help_window
        if help_window is None or not isValid(help_window):
            return
        owner = self._help_owner(exclude)
        if help_window.parentWidget() is not owner:
            was_visible = help_window.isVisible()
            if was_visible:
                geometry = help_window.geometry()
                help_window.setParent(owner, help_window.windowFlags())
                help_window.setGeometry(geometry)
                # setParent() hides the window; show it again without stealing activation
                # (for example from the main window when a modal dialog closes).
                previous = help_window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
                help_window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)  # noqa: FBT003 -- Qt API
                help_window.show()
                help_window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, previous)
            else:
                help_window.setParent(owner, help_window.windowFlags())
        dialog = owner if isinstance(owner, QDialog) else None
        if dialog is not None and dialog not in self._hooked_modals:
            self._hooked_modals.add(dialog)
            _HelpOwnerWatcher(dialog, self._on_help_owner_gone)

    def _on_help_owner_gone(self, dialog: QDialog) -> None:
        """Move the Help window to the next owner once a dialog it sat under closes or is deleted.

        Args:
            dialog: The dialog that was hidden or is about to be deleted.
        """
        if not isValid(self):
            return
        self._hooked_modals.discard(dialog)
        watcher = dialog.findChild(_HelpOwnerWatcher)
        if watcher is not None:
            dialog.removeEventFilter(watcher)
            watcher.deleteLater()
        self._attach_help_window_to_active_modal(exclude=dialog)

    def show_welcome_tab(self):
        """Show the Welcome tab from Help > Welcome, focusing one if already
        open rather than opening a second one."""
        from pandaplot.gui.components.tabs.tab_container import TabContainer
        tab_container = self.app_context.get_manager(TabContainer)
        tab_container.show_welcome_tab()
