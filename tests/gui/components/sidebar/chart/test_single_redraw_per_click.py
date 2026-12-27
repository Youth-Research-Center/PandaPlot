"""One click in Chart Properties that sets several controls redraws the chart once and is one undo step, or does nothing (#332)."""

import copy
from collections.abc import Callable
from typing import Any

import pandas as pd
import pytest
from PySide6.QtWidgets import QWidget

from pandaplot.app import build_app_context
from pandaplot.gui.components.sidebar.chart.chart_properties_panel import ChartPropertiesPanel
from pandaplot.gui.components.tabs.chart import chart_editor
from pandaplot.gui.components.tabs.chart.chart_tab import ChartTab
from pandaplot.models.events import ChartEvents
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.project import Project

_COPIED_SETTINGS: dict[str, Any] = {
    "scale": "log", "log_base": 3.0, "auto_limits": False, "min": 3.0, "max": 9.0, "tick_mode": "step", "tick_count": 7, "tick_step": 2.5,
    "tick_format": "custom", "tick_format_custom": "%.3f", "show_grid": False, "tick_direction": "in", "minor_ticks": True,
    "minor_tick_direction": "in", "show_minor_grid": True,
}
_COPIED_STYLE: dict[str, Any] = {
    "font_size": 20, "title_bold": True, "title_italic": True, "label_rotation": 10.0, "label_color": "#ff0000", "match_x_label_color": False,
    "tick_label_font_size": 17, "tick_label_bold": True, "tick_label_italic": True, "tick_label_rotation": 33.0, "tick_label_color": "#00ff00",
    "match_x_colors": False, "spine_color": "#0000ff", "major_tick_color": "#ff00ff", "minor_tick_color": "#00ffff",
}


@pytest.fixture(autouse=True)
def every_edit_redraws_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whether the redraws of a chart are combined must not depend on how fast the machine draws it."""
    monkeypatch.setattr(chart_editor, "IMMEDIATE_REDRAW_SECONDS", float("inf"))


class Env:
    """A chart with a series on each Y axis, open in a chart tab and in Chart Properties."""

    def __init__(self, qtbot, prepare: Callable[[Chart], None]):
        self.context = build_app_context()
        project = Project(name="p")
        dataset = Dataset(name="d", data=pd.DataFrame({"x": [1.0, 2.0, 3.0], "y": [2.0, 4.0, 8.0]}))
        project.add_item(dataset)
        self.chart = Chart(name="C", chart_type="line")
        project.add_item(self.chart)
        for axis in ("primary", "secondary"):
            self.chart.add_data_series(dataset.id, dataset.column_id("x") or "", dataset.column_id("y") or "", label=axis, y_axis=axis)
        self.chart.config.width_cm, self.chart.config.height_cm, self.chart.config.dpi = 20.0, 15.0, 100
        prepare(self.chart)
        self.context.app_state.load_project(project)
        self.host = QWidget()
        qtbot.addWidget(self.host)
        self.tab = ChartTab(app_context=self.context, chart=self.chart, parent=self.host)
        self.panel = ChartPropertiesPanel(app_context=self.context)
        qtbot.addWidget(self.panel)
        self.panel.set_project(project)
        self.panel.load_chart_object(self.chart)

        self.updates: list[dict] = []
        self.redraws = 0
        self.context.event_bus.subscribe(ChartEvents.CHART_UPDATED, self.updates.append)
        editor: Any = self.tab.chart_editor
        update_chart = editor.update_chart

        def counted_update() -> None:
            self.redraws += 1
            update_chart()

        editor.update_chart = counted_update

        self.steps = 0

    def settle(self) -> None:
        """Let an edit write the controls' own rounding and automatic ranges, and start counting afresh."""
        self.panel.axes_tab._on_field_changed()
        self.panel.style_tab._on_chart_style_field_changed()
        self._restart()

    def _restart(self) -> None:
        self.updates.clear()
        self.redraws = 0
        self.steps = len(self.context.get_command_executor().undo_stack)

    def assert_published(self, times: int) -> None:
        assert [(update["chart_id"], update["update_type"]) for update in self.updates] == [(self.chart.id, "config_updated")] * times
        assert self.redraws == times
        assert len(self.context.get_command_executor().undo_stack) == self.steps + times
        self._restart()


def _set_axis(prefix: str, values: dict[str, Any]) -> Callable[[Chart], None]:
    def prepare(chart: Chart) -> None:
        for name, value in values.items():
            setattr(getattr(chart.config, prefix), name, value)

    return prepare


@pytest.mark.parametrize("prefix, other", [("y", "y2"), ("y2", "y")])
@pytest.mark.parametrize("tab_name, forms_name, values", [
    ("axes_tab", "axes_forms", _COPIED_SETTINGS), ("style_tab", "axes_style_forms", _COPIED_STYLE),
])
def test_copying_an_axis_publishes_once_and_then_nothing(qtbot, prefix, other, tab_name, forms_name, values):
    if tab_name == "axes_tab":
        values = values | {"side": "left" if prefix == "y" else "right"}  # each axis's default side, so the copy changes it
    env = Env(qtbot, _set_axis(prefix, values))
    env.settle()
    expected = copy.deepcopy(env.chart.config)
    for name, value in values.items():
        assert getattr(getattr(expected, other), name) != value, name
        setattr(getattr(expected, other), name, value)
    copy_button = getattr(getattr(env.panel, tab_name), forms_name)[prefix]["copy_button"]

    copy_button.click()

    assert env.chart.config == expected
    env.assert_published(1)

    env.settle()
    copy_button.click()
    assert env.chart.config == expected
    env.assert_published(0)

    # The controls show what was copied: loading the chart again changes none of them.
    env.panel.load_chart_object(env.chart)
    env.settle()
    assert env.chart.config == expected


@pytest.mark.parametrize("size, publishes, custom", [
    ((None, None), 1, (20.0, 15.0)), ((15.0, 8.0), 0, (15.0, 8.0)), ((20.0, 15.0), 0, (20.0, 15.0)),
])
def test_choosing_a_custom_size(qtbot, size, publishes, custom):
    def prepare(chart: Chart) -> None:
        chart.config.width_cm, chart.config.height_cm = size

    env = Env(qtbot, prepare)
    style_tab = env.panel.style_tab

    style_tab.chart_size_combo.setCurrentIndex(style_tab.chart_size_combo.findData("custom"))

    assert (env.chart.config.width_cm, env.chart.config.height_cm) == custom
    assert (style_tab.chart_width_spin.value(), style_tab.chart_height_spin.value()) == custom
    assert not style_tab.custom_size_row.isHidden()
    env.assert_published(publishes)

    style_tab.chart_width_spin.setValue(12.0)
    assert env.chart.config.width_cm == 12.0
    env.assert_published(1)


@pytest.mark.parametrize("dpi, publishes, custom", [(None, 1, 100), (100, 0, 100), (300, 0, 300)])
def test_choosing_a_custom_dpi(qtbot, dpi, publishes, custom):
    env = Env(qtbot, lambda chart: setattr(chart.config, "dpi", dpi))
    style_tab = env.panel.style_tab

    style_tab.chart_dpi_combo.setCurrentIndex(style_tab.chart_dpi_combo.findData("custom"))

    assert (env.chart.config.dpi, style_tab.chart_dpi_spin.value()) == (custom, custom)
    assert not style_tab.custom_dpi_row.isHidden()
    env.assert_published(publishes)

    style_tab.chart_dpi_spin.setValue(222)
    assert env.chart.config.dpi == 222
    env.assert_published(1)


def test_choosing_a_preset_size_or_dpi_still_publishes_once(qtbot):
    env = Env(qtbot, lambda chart: None)
    style_tab = env.panel.style_tab

    style_tab.chart_size_combo.setCurrentIndex(0)
    assert (env.chart.config.width_cm, env.chart.config.height_cm) == (15.0, 8.0)
    env.assert_published(1)

    style_tab.chart_dpi_combo.setCurrentIndex(style_tab.chart_dpi_combo.findData(300))
    assert env.chart.config.dpi == 300
    env.assert_published(1)
