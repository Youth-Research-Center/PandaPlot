"""The Chart Properties panel postpones its control reload while it is hidden (#338), in the real window."""

import copy
from collections.abc import Callable

import numpy as np
import pandas as pd
import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLabel, QLineEdit, QWidget
from pytestqt.qtbot import QtBot

from pandaplot.commands.project.chart.apply_chart_properties_command import ApplyChartPropertiesCommand
from pandaplot.commands.project.item.delete_item_command import DeleteItemCommand
from pandaplot.commands.project.item.rename_item_command import RenameItemCommand
from pandaplot.gui.components.sidebar.chart.chart_properties_panel import ChartPropertiesPanel
from pandaplot.gui.main_window import PandaMainWindow
from pandaplot.models.events import ChartEvents
from pandaplot.models.events.event_data import SeriesSelectedData
from pandaplot.models.project.items import Chart, Dataset, Item
from pandaplot.models.project.items.chart import snapshot_chart_state
from pandaplot.models.project.project import Project

PANEL = "chart_properties"


class Workspace:
    """A window with two open charts and an open dataset, driven through tabs, commands and the sidebar."""

    def __init__(self, window: PandaMainWindow):
        self.window = window
        self.context = window.app_context
        self.executor = self.context.get_command_executor()
        panel = window.sidebar.panel_area.panels[PANEL]
        assert isinstance(panel, ChartPropertiesPanel)
        self.panel = panel
        # Room for the chart toolbar and the sidebar: on the small offscreen screen the sidebar is squeezed shut.
        window.showNormal()
        window.resize(2400, 1000)
        self.project = _project("first")
        self.load(self.project)
        self.open_all()
        self.set_sidebar_width(400)
        self.reloads: list[str | None] = []
        self.card_builds: list[None] = []

    @property
    def current_project(self) -> Project:
        project = self.context.app_state.current_project
        assert project is not None
        return project

    def item(self, name: str) -> Item:
        return next(item for item in self.current_project.get_all_items() if item.name == name)

    def chart(self, name: str) -> Chart:
        chart = self.item(name)
        assert isinstance(chart, Chart)
        return chart

    def load(self, project: Project) -> None:
        self.context.app_state.load_project(project)
        QApplication.processEvents()

    def open(self, name: str) -> None:
        self.window.tab_container.open_tab(self.item(name).id)
        QApplication.processEvents()

    def open_all(self) -> None:
        for name in ("ds", "B", "A"):
            self.open(name)

    def set_sidebar_width(self, width: int) -> None:
        """Drag the splitter handle; a narrow sidebar closes and a wide one opens."""
        self.window.main_splitter.setSizes([width, 2400 - width])
        QApplication.processEvents()
        self.window.sidebar.check_auto_collapse()

    def show(self) -> None:
        if self.window.sidebar.width() < 100 and self.window.sidebar.active_panel == PANEL:
            self.set_sidebar_width(400)
        if self.window.sidebar.active_panel != PANEL or self.window.sidebar.is_collapsed:
            self.window.sidebar.show_panel(PANEL)
        QApplication.processEvents()
        assert self.panel.isVisible()

    def hide(self, how: str = "other panel") -> None:
        if how == "collapsed":
            self.window.sidebar.toggle()
        elif how == "dragged shut":
            self.set_sidebar_width(0)
        else:
            self.window.sidebar.show_panel("explorer")
        QApplication.processEvents()
        assert not self.panel.isVisible()

    def run(self, command) -> None:
        assert self.executor.execute_command(command)
        QApplication.processEvents()

    def undo(self) -> None:
        assert self.executor.undo()
        QApplication.processEvents()

    def type_title(self, text: str) -> None:
        """Edit the title the way typing does: the chart changes at once and the panel becomes dirty."""
        edit = self.panel.chart_tab.title_edit
        edit.selectAll()
        edit.insert(text)
        assert self.panel._has_unsaved_changes

    def apply_title(self, text: str) -> None:
        self.type_title(text)
        self.panel._on_apply()
        assert isinstance(self.executor.undo_stack[-1], ApplyChartPropertiesCommand)

    def count_rebuilds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.reloads.clear()
        self.card_builds.clear()
        load, rebuild = self.panel.load_chart_object, self.panel.data_tab._rebuild_series_cards

        def counted_load(chart: Chart | None) -> None:
            self.reloads.append(chart.name if chart else None)
            load(chart)

        def counted_rebuild() -> None:
            self.card_builds.append(None)
            rebuild()

        monkeypatch.setattr(self.panel, "load_chart_object", counted_load)
        monkeypatch.setattr(self.panel.data_tab, "_rebuild_series_cards", counted_rebuild)

    @staticmethod
    def controls(panel: ChartPropertiesPanel) -> list[tuple]:
        """What the panel's five tabs show. Controls the chart type hides keep whatever they last held, so they are left out."""
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        shown = []
        tabs = (panel.chart_tab, panel.data_tab, panel.style_tab, panel.axes_tab, panel.legend_tab)
        for widget in (widget for tab in tabs for widget in tab.findChildren(QWidget) if widget.isVisibleTo(tab)):
            if isinstance(widget, QComboBox):
                shown.append(("combo", str([widget.itemText(i) for i in range(widget.count())]), widget.currentText()))
            elif isinstance(widget, QLineEdit | QLabel):
                shown.append((type(widget).__name__, widget.text(), str(widget.isEnabled())))
            elif isinstance(widget, QAbstractButton):
                shown.append(("button", widget.text(), str(widget.isChecked())))
        assert len(shown) > 100
        return sorted(shown)

    def assert_matches_fresh_load(self, *, after_clearing: bool = False) -> None:
        """Compare every control with a new panel that loads the active chart.

        Args:
            after_clearing: The panel let go of a chart before; that leaves the Style tab on its chart-level settings.
        """
        fresh = ChartPropertiesPanel(self.context, parent=self.window)
        try:
            fresh.set_project(self.current_project)
            if after_clearing:
                fresh.load_chart_object(self.panel.current_chart)
                fresh.load_chart_object(None)
            fresh.load_chart_object(self.panel.current_chart)
            assert self.controls(self.panel) == self.controls(fresh)
        finally:
            fresh.unsubscribe_all()
            fresh.deleteLater()


def _project(name: str) -> Project:
    project = Project(name=name)
    x = np.arange(5.0)
    dataset = Dataset(name="ds", data=pd.DataFrame({"x": x, "y1": x, "y2": 2 * x, "y3": 3 * x}))
    project.add_item(dataset)
    for chart_name in ("A", "B"):
        chart = Chart(name=chart_name)
        # A chart without a size gets one from its tab shortly after opening, without an event.
        chart.config.width_cm, chart.config.height_cm = 15.0, 8.0
        for column in ("y1", "y2", "y3"):
            chart.add_data_series(dataset.id, x_column="x", y_column=column, label=f"{chart_name} {column}")
        project.add_item(chart)
    return project


@pytest.fixture
def workspace(app_window: PandaMainWindow) -> Workspace:
    return Workspace(app_window)


@pytest.mark.parametrize("how", ["other panel", "collapsed", "dragged shut"])
def test_hidden_panel_rebuilds_nothing_and_reloads_once_when_shown(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    workspace.show()
    workspace.apply_title("Applied title")
    workspace.hide(how)
    workspace.count_rebuilds(monkeypatch)

    workspace.open("B")
    workspace.open("ds")
    workspace.open("A")
    workspace.run(RenameItemCommand(workspace.context, workspace.item("ds").id, "ds renamed"))
    workspace.undo()
    workspace.undo()
    assert workspace.chart("A").config.title == "A"
    assert (workspace.reloads, workspace.card_builds) == ([], [])

    workspace.show()

    assert workspace.reloads == ["A"]
    assert workspace.panel.current_chart is workspace.chart("A")
    assert workspace.panel.chart_tab.title_edit.text() == "A"
    workspace.assert_matches_fresh_load()


def test_showing_after_only_an_undo_reloads_once(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace.show()
    workspace.apply_title("Applied title")
    workspace.hide()
    workspace.count_rebuilds(monkeypatch)

    workspace.undo()
    assert (workspace.reloads, workspace.card_builds) == ([], [])

    workspace.show()
    assert workspace.reloads == ["A"]
    assert workspace.panel.chart_tab.title_edit.text() == "A"
    workspace.assert_matches_fresh_load()


def test_show_and_hide_without_changes_does_not_reload(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace.show()
    workspace.count_rebuilds(monkeypatch)

    for how in ("other panel", "collapsed", "dragged shut"):
        workspace.hide(how)
        workspace.show()

    assert (workspace.reloads, workspace.card_builds) == ([], [])


def test_an_update_of_another_chart_does_not_mark_the_hidden_panel(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace.show()
    workspace.open("B")
    workspace.apply_title("B title")
    workspace.open("A")
    workspace.hide()
    workspace.count_rebuilds(monkeypatch)

    workspace.undo()
    workspace.show()

    assert workspace.chart("B").config.title == "B"
    assert (workspace.reloads, workspace.card_builds) == ([], [])


@pytest.mark.parametrize("switch_first", [True, False])
def test_a_series_selected_while_hidden_stays_selected(workspace: Workspace, monkeypatch: pytest.MonkeyPatch, *, switch_first: bool) -> None:
    workspace.show()
    workspace.hide()
    if switch_first:
        workspace.open("B")
    name = "B" if switch_first else "A"
    workspace.count_rebuilds(monkeypatch)

    workspace.context.event_bus.emit(
        ChartEvents.SERIES_SELECTED,
        SeriesSelectedData(chart_id=workspace.chart(name).id, series_index=2, kind="series").to_dict(),
    )
    workspace.show()

    assert workspace.reloads == ([name] if switch_first else [])
    assert workspace.panel.current_chart is workspace.chart(name)
    assert workspace.panel.data_tab.selected_index == 2
    assert workspace.panel.style_tab._current_target[1] is workspace.chart(name).data_series[2]


def test_dataset_rename_while_hidden_shows_the_new_name_and_keeps_unapplied_edits(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace.show()
    workspace.type_title("Draft")
    workspace.hide()
    workspace.count_rebuilds(monkeypatch)

    workspace.run(RenameItemCommand(workspace.context, workspace.item("ds").id, "ds renamed"))
    assert workspace.card_builds == []
    workspace.show()

    assert workspace.reloads == []
    assert workspace.panel.data_tab.dataset_combo.currentText() == "ds renamed"
    assert workspace.panel._has_unsaved_changes
    workspace.panel._on_reset()
    assert workspace.chart("A").config.title == "A"


def _reload_same_project(workspace: Workspace) -> None:
    workspace.load(workspace.project)


def _replace_project(workspace: Workspace) -> None:
    workspace.load(_project("second"))


def _reopen_with_the_same_ids(workspace: Workspace) -> None:
    workspace.load(copy.deepcopy(workspace.project))


def _close_and_load(workspace: Workspace) -> None:
    workspace.context.app_state.close_project()
    workspace.load(_project("second"))


@pytest.mark.parametrize("change", [_reload_same_project, _replace_project, _reopen_with_the_same_ids, _close_and_load])
def test_panel_shows_the_current_project_after_a_project_change_while_hidden(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, change: Callable[[Workspace], None]
) -> None:
    workspace.show()
    workspace.hide()
    workspace.open("B")
    old_charts = [workspace.chart("A"), workspace.chart("B")]

    change(workspace)
    replaced = workspace.current_project is not workspace.project
    if replaced:
        assert workspace.panel.current_chart is None
        assert workspace.panel._loaded_snapshot is None
        assert workspace.panel.data_tab.current_chart is None
    workspace.open("A")
    workspace.count_rebuilds(monkeypatch)
    workspace.show()

    assert workspace.reloads == ["A"]
    assert workspace.panel.current_chart is workspace.chart("A")
    assert (workspace.panel.current_chart in old_charts) is not replaced
    assert workspace.panel.data_tab.current_project is workspace.current_project
    workspace.assert_matches_fresh_load(after_clearing=replaced)


def test_panel_is_empty_when_the_project_was_closed_while_hidden(workspace: Workspace) -> None:
    workspace.show()
    workspace.hide()
    workspace.open("B")
    workspace.context.app_state.close_project()
    QApplication.processEvents()

    workspace.show()

    assert workspace.panel.current_chart is None
    assert workspace.panel.data_tab.current_chart is None
    assert workspace.panel.chart_tab.title_edit.text() == ""


def test_chart_deleted_and_restored_while_hidden_edits_the_live_chart(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace.show()
    workspace.hide()
    deleted = workspace.chart("A")
    workspace.run(DeleteItemCommand(workspace.context, deleted.id, confirm=False))
    workspace.undo()
    workspace.open("A")
    restored = workspace.chart("A")
    assert restored is not deleted
    workspace.count_rebuilds(monkeypatch)

    workspace.show()

    assert workspace.reloads == ["A"]
    assert workspace.panel.current_chart is restored
    workspace.type_title("Edited")
    assert (restored.config.title, deleted.config.title) == ("Edited", "A")


def test_showing_after_the_chart_was_deleted_leaves_it_behind(workspace: Workspace) -> None:
    workspace.show()
    workspace.hide()
    deleted = workspace.chart("A")
    workspace.run(DeleteItemCommand(workspace.context, deleted.id, confirm=False))

    workspace.show()

    assert workspace.panel.current_chart is not deleted
    assert workspace.panel.data_tab.current_chart is not deleted
    current = workspace.window.tab_container.get_tab_data(workspace.window.tab_container.panes[0].currentWidget())
    assert (workspace.panel.current_chart.id if workspace.panel.current_chart else None) == (current["id"] if current["type"] == "chart" else None)


def test_unapplied_edits_survive_hiding_without_a_tab_switch(workspace: Workspace) -> None:
    workspace.show()
    workspace.type_title("Draft")
    workspace.hide()
    workspace.show()

    assert workspace.panel._has_unsaved_changes
    assert workspace.panel.chart_tab.title_edit.text() == "Draft"
    workspace.panel._on_reset()
    assert workspace.chart("A").config.title == "A"


@pytest.mark.parametrize("hide", [True, False])
@pytest.mark.parametrize("away", ["B", "ds"])
def test_switching_tabs_makes_unapplied_edits_the_new_revert_baseline(workspace: Workspace, away: str, *, hide: bool) -> None:
    """A tab switch has always ended the editing session: the draft stays on the chart, clean, and Revert goes back to it."""
    chart = workspace.chart("A")
    workspace.show()
    workspace.type_title("Draft")
    if hide:
        workspace.hide()
    workspace.open(away)
    workspace.open("A")
    workspace.show()
    draft = snapshot_chart_state(chart)

    assert not workspace.panel._has_unsaved_changes
    assert workspace.panel._loaded_snapshot == draft
    assert workspace.panel.chart_tab.title_edit.text() == "Draft"

    workspace.type_title("Second")
    workspace.panel._on_reset()
    assert chart.config.title == "Draft"

    workspace.apply_title("Second")
    workspace.undo()
    assert chart.config.title == "Draft"


def test_a_minimized_window_keeps_the_panel_current(workspace: Workspace, qtbot: QtBot) -> None:
    """Minimizing (or another virtual desktop) does not hide widgets for Qt, so nothing is postponed or lost."""
    workspace.show()
    workspace.apply_title("Applied title")
    workspace.window.showMinimized()
    qtbot.waitUntil(workspace.window.isMinimized)
    assert workspace.panel.isVisible()

    workspace.undo()
    assert workspace.panel.chart_tab.title_edit.text() == "A"
    workspace.open("B")
    assert workspace.panel.current_chart is workspace.chart("B")

    workspace.window.showNormal()
    QApplication.processEvents()
    assert workspace.panel.current_chart is workspace.chart("B")
    workspace.assert_matches_fresh_load()
