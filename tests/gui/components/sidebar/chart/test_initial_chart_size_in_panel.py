"""The size a new chart gets when it is first shown must reach the Chart Properties panel (#837)."""

import pandas as pd
import pytest
from PySide6.QtWidgets import QWidget

from pandaplot.app import build_app_context
from pandaplot.commands.project.chart.add_series_command import AddSeriesCommand
from pandaplot.gui.components.sidebar.chart.chart_properties_panel import ChartPropertiesPanel
from pandaplot.gui.components.tabs.chart.chart_editor import ChartEditorWidget
from pandaplot.gui.components.tabs.chart.chart_tab import ChartTab
from pandaplot.models.events import ChartEvents, UIEvents
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.items.chart import DataSeries
from pandaplot.models.project.project import Project


class Shown:
    """A chart without a saved size, open in a chart tab and in the Chart Properties panel."""

    def __init__(self, qtbot):
        self.qtbot = qtbot
        self.context = build_app_context()
        self.executor = self.context.get_command_executor()
        self.project = Project(name="p")
        dataset = Dataset(name="d", data=pd.DataFrame({"x": [1.0, 2.0], "y": [3.0, 4.0]}))
        self.project.add_item(dataset)
        self.chart = Chart(name="C", chart_type="line")
        self.project.add_item(self.chart)
        self.series = DataSeries(
            dataset_id=dataset.id, x_column_id=dataset.column_id("x") or "", y_column_id=dataset.column_id("y") or "", label="s",
        )
        self.context.app_state.load_project(self.project)
        self.panel = ChartPropertiesPanel(app_context=self.context)
        qtbot.addWidget(self.panel)
        self.panel.show()
        self.updates: list[dict] = []
        self.context.event_bus.subscribe(ChartEvents.CHART_UPDATED, self.updates.append)

    def open_tab(self) -> None:
        self.host = QWidget()
        self.qtbot.addWidget(self.host)
        self.tab = ChartTab(app_context=self.context, chart=self.chart, parent=self.host)
        self.tab.resize(900, 700)
        self.host.resize(900, 700)
        self.host.show()
        self.context.event_bus.emit(UIEvents.TAB_CHANGED, {"tab_type": "chart", "tab_id": self.chart.id})

    def wait_for_size(self) -> tuple[float, float]:
        self.qtbot.waitUntil(lambda: self.chart.config.width_cm is not None, timeout=5000)
        return self.size()

    def size(self) -> tuple:
        return self.chart.config.width_cm, self.chart.config.height_cm


@pytest.fixture
def shown(qtbot):
    """The chart has a series, so it is sized shortly after its tab opens."""
    env = Shown(qtbot)
    env.chart.data_series.append(env.series)
    env.open_tab()
    return env


def _assert_same_size(actual, expected) -> None:
    # The Size card shows two decimals.
    assert None not in actual
    assert actual == pytest.approx(expected, abs=0.006)


def test_panel_shows_the_initial_size(shown):
    size = shown.wait_for_size()

    assert shown.panel.style_tab.chart_size_combo.currentData() == "custom"
    assert not shown.panel.style_tab.custom_size_row.isHidden()
    _assert_same_size(shown.panel.style_tab._size_from_controls(), size)


def test_undoing_an_edit_keeps_the_initial_size(shown):
    size = shown.wait_for_size()
    shown.panel.chart_tab.title_edit.setText("Edited")

    _assert_same_size(shown.size(), size)
    for _ in range(2):
        assert shown.executor.undo()
        assert shown.size() == size
        assert shown.executor.redo()
        _assert_same_size(shown.size(), size)
    assert shown.executor.undo()

    assert shown.size() == size
    _assert_same_size(shown.panel.style_tab._size_from_controls(), size)


def test_live_style_edit_keeps_the_initial_size(shown):
    size = shown.wait_for_size()

    shown.panel.style_tab.title_font_size_spin.setValue(23)

    _assert_same_size(shown.size(), size)


def test_sizing_is_announced_once_without_an_undo_step_or_a_modified_project(qtbot, monkeypatch):
    shown = Shown(qtbot)
    shown.chart.data_series.append(shown.series)
    sized_draws = []
    update_chart = ChartEditorWidget.update_chart

    def record_draw(editor):
        if shown.chart.config.width_cm is not None:
            sized_draws.append(editor)
        return update_chart(editor)

    # Recorded from before the tab opens: on a slow machine the chart is sized while the tab is still opening.
    monkeypatch.setattr(ChartEditorWidget, "update_chart", record_draw)
    shown.open_tab()

    shown.wait_for_size()
    shown.qtbot.wait(300)

    assert [(update["chart_id"], update["update_type"], "chart" in update) for update in shown.updates] == [
        (shown.chart.id, "initial_size_set", False),
    ]
    assert sized_draws == [shown.tab.chart_editor]
    assert not shown.context.app_state.is_modified
    assert not shown.executor.can_undo()
    shown.panel._on_any_tab_config_changed()
    assert not shown.executor.can_undo()


def test_an_edit_made_before_the_initial_size_survives_it_and_can_be_undone(qtbot, monkeypatch):
    shown = Shown(qtbot)
    shown.chart.data_series.append(shown.series)
    # Sized only when the test asks for it: on a slow machine the timer fires while the tab is still opening.
    with monkeypatch.context() as opening:
        opening.setattr(ChartEditorWidget, "_apply_initial_fit_size", lambda _editor: None)
        shown.open_tab()
    title = shown.chart.config.title
    edit = shown.panel.chart_tab.title_edit
    edit.setText("Early")
    assert shown.size() == (None, None)
    edit.setCursorPosition(3)

    shown.tab.chart_editor._apply_initial_fit_size()
    size = shown.size()
    assert None not in size

    assert (shown.chart.config.title, edit.text(), edit.cursorPosition()) == ("Early", "Early", 3)
    edit.insert("!")
    assert shown.chart.config.title == "Ear!ly"
    assert len(shown.executor.undo_stack) == 1, "getting a size must not end the edit"
    for _ in range(2):
        assert shown.executor.undo()
        assert (shown.chart.config.title, shown.size()) == (title, size)
        assert shown.executor.redo()
        assert (shown.chart.config.title, shown.size()) == ("Ear!ly", size)


def test_size_set_when_an_empty_chart_gets_its_first_series(qtbot):
    env = Shown(qtbot)
    env.open_tab()
    qtbot.wait(150)
    assert env.size() == (None, None)

    assert env.executor.execute_command(AddSeriesCommand(env.context, env.chart.id, env.series))
    size = env.wait_for_size()

    _assert_same_size(env.panel.style_tab._size_from_controls(), size)
    env.panel.style_tab.title_font_size_spin.setValue(23)
    _assert_same_size(env.size(), size)


def test_sizing_another_chart_leaves_the_panel_alone(shown):
    other = Chart(name="Other", chart_type="line")
    shown.project.add_item(other)
    shown.panel.load_chart_object(other)

    shown.wait_for_size()

    assert shown.panel.style_tab.chart_size_combo.currentData() is None
    assert (other.config.width_cm, other.config.height_cm) == (None, None)
