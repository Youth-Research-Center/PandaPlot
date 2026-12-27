"""Render the screenshots of the documentation site into docs/images/ (development only; not part of the package).

    uv run python scripts/docs/render_docs_images.py [--output DIR]

It opens bundled example projects in the real main window, offscreen and at 1.5 times the display scale, and saves one PNG per entry of
``_SCENES`` plus one of the examples browser. The home directory is a temporary one, so the developer's own settings neither change nor
show in the pictures.
"""

import argparse
import os
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "1.5")

from PySide6.QtCore import QCoreApplication, QEvent, QSize
from PySide6.QtWidgets import QApplication, QSplitter, QWidget

from pandaplot.app import build_app_context, create_qt_application
from pandaplot.gui.components.sidebar.fit.fit_panel import FitPanel
from pandaplot.gui.dialogs.examples_dialog import ExamplesDialog
from pandaplot.gui.main_window import PandaMainWindow
from pandaplot.models.project import Project
from pandaplot.models.project.items import Chart
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.autosave import AutoSaveManager
from pandaplot.services.config.config_manager import ConfigManager
from pandaplot.services.data_managers.project_manager import ProjectManager
from pandaplot.utils.examples import get_examples_dir

_DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "docs" / "images"
_WINDOW_SIZE = QSize(1660, 900)
_SIDEBAR_WIDTH = 480
_TIMEOUT_SECONDS = 60.0
# Long enough for the debounced redraws and the background tasks that opening a tab starts.
_SETTLE_SECONDS = 1.0


@dataclass(frozen=True)
class _Scene:
    """One picture of the main window: a chart tab next to a sidebar panel."""

    image: str
    project: str
    chart: str
    panel: str
    theme: str = "light"


_SCENES = (
    _Scene("main-window-light.png", "damped_pendulum/pendulum_simulation.pplot", "Phase Portrait (θ vs ω)", "explorer"),
    _Scene("main-window-dark.png", "damped_pendulum/pendulum_simulation.pplot", "Phase Portrait (θ vs ω)", "explorer", theme="dark"),
    _Scene("curve-fitting.png", "curve_fitting/curve_fitting_examples.pplot", "Noisy linear data with uncertainties Fit", "fit"),
    _Scene("chart-properties.png", "basic_statistics/basic_statistics.pplot", "Height by group", "chart_properties"),
)


def _wait(app: QApplication, condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + _TIMEOUT_SECONDS
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError(f"timed out waiting for {what}")
        app.processEvents()
        time.sleep(0.01)


def _settle(app: QApplication) -> None:
    deadline = time.monotonic() + _SETTLE_SECONDS
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def _save(app: QApplication, widget: QWidget, path: Path) -> None:
    _settle(app)
    # A focus ring or text caret does not belong in a picture. A new window gets its focus only once events have run.
    focused = widget.focusWidget()
    if focused is not None:
        focused.clearFocus()
    _settle(app)
    if not widget.grab().save(str(path), "PNG"):
        raise OSError(f"could not write {path}")


def _load_project(context: AppContext, path: Path) -> Project:
    # LoadProjectCommand would show a modal message for each project.
    project = context.get_manager(ProjectManager).load_project(str(path))
    if project is None:
        raise RuntimeError(f"could not load {path}")
    context.app_state.load_project(project)
    return project


def _chart_id(project: Project, name: str) -> str:
    # A dataset may have the same name as its chart.
    for item in project.get_all_items():
        if isinstance(item, Chart) and item.name == name:
            return item.id
    raise LookupError(f"{project.name} has no chart named {name!r}")


def _show_panel(window: PandaMainWindow, name: str) -> None:
    sidebar = window.sidebar
    # Asking for the active panel again toggles the sidebar.
    if sidebar.active_panel != name or sidebar.is_collapsed:
        sidebar.show_panel(name)
    splitter = sidebar.parentWidget()
    if not isinstance(splitter, QSplitter):
        raise TypeError("the sidebar is expected to be in a splitter")
    splitter.setSizes([_SIDEBAR_WIDTH, splitter.width() - _SIDEBAR_WIDTH])


def _perform_fit(app: QApplication, window: PandaMainWindow) -> None:
    """Run the panel's default linear fit, so that the picture shows results."""
    panel = window.findChild(FitPanel)
    if panel is None:
        raise LookupError("the main window has no fit panel")
    _settle(app)
    panel.fit_button.click()
    _wait(app, lambda: panel.apply_button.isEnabled(), "the fit to finish")


def _render_scene(app: QApplication, context: AppContext, window: PandaMainWindow, scene: _Scene, output: Path) -> None:
    context.get_manager(ConfigManager).update({"appearance": {"theme": scene.theme}})
    chart_id = _chart_id(_load_project(context, get_examples_dir() / scene.project), scene.chart)
    window.tab_container.open_tab(chart_id)
    _wait(app, lambda: window.tab_container.get_tab_widget(chart_id) is not None, f"the tab of {scene.chart}")
    _settle(app)
    _show_panel(window, scene.panel)
    if scene.panel == "fit":
        _perform_fit(app, window)
    _save(app, window, output / scene.image)


def _render_examples_browser(app: QApplication, context: AppContext, window: PandaMainWindow, output: Path) -> None:
    context.get_manager(ConfigManager).update({"appearance": {"theme": "light"}})
    dialog = ExamplesDialog(context, window)
    try:
        dialog.show()
        _save(app, dialog, output / "examples.png")
    finally:
        dialog.reject()
        dialog.deleteLater()


def render(output: Path) -> None:
    """Render every image into a folder.

    Args:
        output: The folder to write into; it is created when missing.
    """
    output.mkdir(parents=True, exist_ok=True)
    context = build_app_context()
    app, window = create_qt_application(context, argv=["pandaplot"])
    try:
        # The window starts maximized, and the offscreen screen is small.
        window.showNormal()
        window.resize(_WINDOW_SIZE)
        for scene in _SCENES:
            _render_scene(app, context, window, scene, output)
        _render_examples_browser(app, context, window, output)
    finally:
        context.get_manager(AutoSaveManager).stop()
        context.task_scheduler.cancel_all()
        context.task_scheduler.threadpool.waitForDone(5000)
        # Closing must not ask whether to save the untitled example.
        context.app_state.mark_saved()
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def main(argv: Sequence[str] | None = None) -> int:
    """Render the images of the documentation site."""
    parser = argparse.ArgumentParser(description="Render the screenshots of the documentation site.")
    parser.add_argument("--output", type=Path, default=_DEFAULT_OUTPUT, help="the folder to write into (default: docs/images)")
    options = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        # Path.home() reads HOME on POSIX and USERPROFILE on Windows.
        os.environ["HOME"] = os.environ["USERPROFILE"] = home
        render(options.output.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
