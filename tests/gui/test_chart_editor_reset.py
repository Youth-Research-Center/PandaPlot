"""The chart tab's Reset button and the Chart Properties panel beside it (#583), through the real executor and EventBus."""

import copy
from collections.abc import Iterator

import pandas as pd
import pytest
from PySide6.QtWidgets import QToolButton, QWidget

from pandaplot.app import build_app_context
from pandaplot.gui.components.sidebar.chart.chart_properties_panel import ChartPropertiesPanel
from pandaplot.gui.components.tabs.chart.chart_tab import ChartTab
from pandaplot.models.chart.chart_config import ChartConfig
from pandaplot.models.chart.chart_style import ChartStyle
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.project import Project


@pytest.fixture
def app_context(qapp):
    return build_app_context()


@pytest.fixture
def chart(app_context) -> Chart:
    project = Project(name="Test Project")
    dataset = Dataset(name="ds1", data=pd.DataFrame({"t": [1.0, 2.0, 3.0], "v": [10.0, 20.0, 30.0]}))
    project.add_item(dataset)
    chart = Chart(name="Decay", chart_type="line")
    chart.add_data_series(dataset.id, x_column="t", y_column="v", label="Series")
    chart.config.title = "Custom title"
    chart.config.x.label = "Time"
    chart.config.legend_font_size = 17
    chart.style.axes_background_color = "#ddeeff"
    project.add_item(chart)
    app_context.app_state.load_project(project)
    return chart


@pytest.fixture
def tab(qtbot, app_context, chart) -> Iterator[ChartTab]:
    host = QWidget()
    qtbot.addWidget(host)
    yield ChartTab(app_context, chart, host)


@pytest.fixture
def panel(qtbot, app_context, chart) -> ChartPropertiesPanel:
    widget = ChartPropertiesPanel(app_context=app_context)
    qtbot.addWidget(widget)
    widget.show()
    widget.set_project(app_context.app_state.current_project)
    widget.load_chart_object(chart)
    return widget


def _reset_button(tab: ChartTab) -> QToolButton:
    toolbar = tab.chart_editor.preview_toolbar
    action = next(action for action in toolbar.actions() if action.text() == "Reset")
    button = toolbar.widgetForAction(action)
    assert isinstance(button, QToolButton)
    return button


def _settings(chart: Chart) -> tuple[dict, dict]:
    return copy.deepcopy(chart.config.to_dict()), copy.deepcopy(chart.style.to_dict())


DEFAULTS = (ChartConfig(title="Decay").to_dict(), ChartStyle().to_dict())


def test_reset_undo_and_redo_each_redraw_the_chart_once(app_context, chart, tab, panel, monkeypatch):
    editor = tab.chart_editor
    before = _settings(chart)
    redraws = []
    update_chart = editor.update_chart
    monkeypatch.setattr(editor, "update_chart", lambda: (redraws.append(chart.config.title), update_chart()))
    axes = editor.chart_canvas.axes

    _reset_button(tab).click()
    assert redraws == ["Decay"]
    assert _settings(chart) == DEFAULTS
    assert editor.chart_canvas.axes.get_xlabel() == ""
    assert editor.status_label.text() == "Reset to defaults"
    assert not editor.status_icon.isHidden()

    assert app_context.command_executor.undo()
    assert redraws == ["Decay", "Custom title"]
    assert _settings(chart) == before
    assert axes.get_xlabel() == "Time"

    assert app_context.command_executor.redo()
    assert redraws == ["Decay", "Custom title", "Decay"]
    assert _settings(chart) == DEFAULTS


def test_reset_on_a_default_chart_says_so_and_adds_no_undo_step(app_context, chart, tab):
    executor = app_context.command_executor
    _reset_button(tab).click()
    steps = len(executor.undo_stack)
    assert steps == 1

    _reset_button(tab).click()

    assert len(executor.undo_stack) == steps
    assert tab.chart_editor.status_label.text() == "Already at the default settings"
    assert tab.chart_editor.status_icon.isHidden()


def test_a_failed_reset_does_not_report_success(app_context, chart, tab, monkeypatch):
    monkeypatch.setattr(app_context.ui_controller, "show_error_message", lambda *args, **kwargs: None)
    app_context.app_state.current_project.remove_item(chart)

    _reset_button(tab).click()

    assert tab.chart_editor.status_label.text() == "Couldn't reset the chart settings"
    assert tab.chart_editor.status_icon.isHidden()
    assert chart.config.title == "Custom title"


def test_reset_button_says_what_it_resets(tab):
    button = _reset_button(tab)

    for text in (button.toolTip(), button.accessibleDescription()):
        assert "chart settings" in text
        assert "series" in text
        assert "undo" in text
    assert button.accessibleName() == "Reset chart settings"


def test_panel_shows_the_defaults_after_reset_and_revert_keeps_them(app_context, chart, tab, panel):
    assert panel.chart_tab.title_edit.text() == "Custom title"

    _reset_button(tab).click()
    assert panel.chart_tab.title_edit.text() == "Decay"

    panel._on_reset()
    assert _settings(chart) == DEFAULTS

    app_context.command_executor.undo()
    assert panel.chart_tab.title_edit.text() == "Custom title"


def test_undo_brings_back_the_chart_as_it_was_shown_including_unapplied_panel_edits(app_context, chart, tab, panel):
    """Unapplied edits are already on the chart, so Undo returns to them and not to the panel's older Revert baseline."""
    panel.chart_tab.title_edit.setFocus()
    panel.chart_tab.title_edit.selectAll()
    panel.chart_tab.title_edit.insert("Draft title")
    assert chart.config.title == "Draft title"
    assert panel._has_unsaved_changes
    shown = _settings(chart)

    _reset_button(tab).click()
    assert _settings(chart) == DEFAULTS
    assert not panel._has_unsaved_changes

    app_context.command_executor.undo()
    assert _settings(chart) == shown
    assert panel.chart_tab.title_edit.text() == "Draft title"

    panel._on_reset()
    assert _settings(chart) == shown
