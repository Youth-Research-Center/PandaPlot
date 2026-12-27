"""Tests for ResetChartSettingsCommand (#583), run against real services and the real executor."""

import copy

import pandas as pd
import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.project.chart import ResetChartSettingsCommand
from pandaplot.commands.project.item.delete_item_command import DeleteItemCommand
from pandaplot.models.chart.chart_config import ChartConfig
from pandaplot.models.chart.chart_style import ChartStyle
from pandaplot.models.events import ChartEvents
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.items.chart import YAxis
from pandaplot.models.project.project import Project


@pytest.fixture
def app_context(qapp, monkeypatch):
    context = build_app_context()
    monkeypatch.setattr(context.ui_controller, "show_error_message", lambda *args, **kwargs: None)
    return context


@pytest.fixture
def chart(app_context) -> Chart:
    """A chart with settings changed on every level: top-level, per axis, style and an unrecognized key."""
    project = Project(name="Test Project")
    dataset = Dataset(name="ds1", data=pd.DataFrame({"t": [1.0, 2.0, 3.0], "v": [10.0, 20.0, 30.0]}))
    project.add_item(dataset)
    chart = Chart(name="Decay", chart_type="line")
    chart.add_data_series(dataset.id, x_column="t", y_column="v", label="First")
    chart.add_data_series(dataset.id, x_column="t", y_column="v", label="Second").y_axis = YAxis.SECONDARY
    chart.config.title = "Custom title"
    chart.config.subtitle = "Custom subtitle"
    chart.config.legend_position = "custom"
    chart.config.width_cm = 12.5
    chart.config.dpi = 300
    chart.config.colorbar_label = "Counts"
    chart.config.x.scale = "log"
    chart.config.x.auto_limits = False
    chart.config.x.max = 42.0
    chart.config.y2.label = "Voltage"
    chart.config["from_a_newer_version"] = {"nested": [1, 2]}
    chart.style.figure_size = (4, 3)
    chart.style.font_family = "Courier"
    chart.style.axes_background_color = None
    project.add_item(chart)
    app_context.app_state.load_project(project)
    app_context.app_state.mark_saved()
    return chart


@pytest.fixture
def updates(app_context) -> list[dict]:
    received: list[dict] = []
    app_context.event_bus.subscribe(ChartEvents.CHART_UPDATED, received.append)
    return received


def _settings(chart: Chart) -> tuple[dict, dict]:
    """Every config and style value, including the unrecognized keys that dataclass equality leaves out."""
    return copy.deepcopy(chart.config.to_dict()), copy.deepcopy(chart.style.to_dict())


def _defaults(title: str) -> tuple[dict, dict]:
    return ChartConfig(title=title).to_dict(), ChartStyle().to_dict()


def _live(app_context, chart_id: str) -> Chart:
    item = app_context.app_state.current_project.find_item(chart_id)
    assert isinstance(item, Chart)
    return item


def test_execute_undo_redo_restore_the_exact_settings(app_context, chart, updates):
    before = _settings(chart)
    executor = app_context.command_executor

    assert executor.execute_command(ResetChartSettingsCommand(app_context, chart_id=chart.id))
    assert _settings(chart) == _defaults("Decay")

    assert executor.undo()
    assert _settings(chart) == before

    assert executor.redo()
    assert _settings(chart) == _defaults("Decay")

    assert executor.undo()
    assert _settings(chart) == before
    assert len(updates) == 4
    for payload in updates:
        assert set(payload) - {"event_type", "original_event"} == {"chart_id", "chart"}  # the bus adds those two
        assert payload["chart_id"] == chart.id
        assert payload["chart"] is chart


def test_series_and_chart_type_are_left_alone(app_context, chart):
    series = list(chart.data_series)
    series_before = [copy.deepcopy(entry) for entry in series]
    command = ResetChartSettingsCommand(app_context, chart_id=chart.id)

    for step in (command.execute, command.undo, command.redo):
        assert step() is CommandResult.SUCCESS
        assert all(now is original for now, original in zip(chart.data_series, series, strict=True))
        assert chart.data_series == series_before
        assert chart.chart_type == "line"
        assert chart.name == "Decay"


def test_later_edits_do_not_leak_into_the_stored_settings(app_context, chart):
    before = _settings(chart)
    command = ResetChartSettingsCommand(app_context, chart_id=chart.id)
    command.execute()

    chart.config.x.label = "edited after the reset"
    command.undo()
    assert _settings(chart) == before

    chart.config.y2.label = "edited after the undo"
    chart.config["from_a_newer_version"]["nested"].append(3)
    command.redo()
    assert _settings(chart) == _defaults("Decay")
    command.undo()
    assert _settings(chart) == before


def test_project_is_marked_modified_by_execute_undo_and_redo(app_context, chart):
    state = app_context.app_state
    executor = app_context.command_executor
    assert not state.is_modified

    executor.execute_command(ResetChartSettingsCommand(app_context, chart_id=chart.id))
    assert state.is_modified

    for step in (executor.undo, executor.redo):
        state.mark_saved()
        assert step()
        assert state.is_modified


def test_noop_when_the_settings_are_already_the_defaults(app_context, chart, updates):
    executor = app_context.command_executor
    executor.execute_command(ResetChartSettingsCommand(app_context, chart_id=chart.id))
    updates.clear()
    app_context.app_state.mark_saved()
    modified_at = chart.modified_at

    command = ResetChartSettingsCommand(app_context, chart_id=chart.id)
    assert command.execute() is CommandResult.NOOP

    assert not executor.execute_command(ResetChartSettingsCommand(app_context, chart_id=chart.id))
    assert len(executor.undo_stack) == 1
    assert not app_context.app_state.is_modified
    assert chart.modified_at == modified_at
    assert updates == []


def test_execute_fails_with_a_message_when_the_chart_is_missing(app_context, chart, updates, monkeypatch):
    messages = []
    monkeypatch.setattr(app_context.ui_controller, "show_error_message", lambda title, message, **kwargs: messages.append(title))

    assert ResetChartSettingsCommand(app_context, chart_id="missing").execute() is CommandResult.FAILURE

    assert messages == ["Reset Chart Error"]
    assert updates == []


def test_undo_and_redo_abort_when_the_chart_is_gone(app_context, chart, updates):
    project = app_context.app_state.current_project
    executor = app_context.command_executor
    before = _settings(chart)
    executor.execute_command(ResetChartSettingsCommand(app_context, chart_id=chart.id))
    updates.clear()

    project.remove_item(chart)
    assert not executor.undo()
    assert (len(executor.undo_stack), len(executor.redo_stack)) == (1, 0)

    project.add_item(chart)
    assert executor.undo()
    assert _settings(chart) == before
    updates.clear()

    project.remove_item(chart)
    assert not executor.redo()
    assert (len(executor.undo_stack), len(executor.redo_stack)) == (0, 1)
    assert updates == []


def test_undo_and_redo_act_on_the_chart_rebuilt_by_an_undone_delete(app_context, chart, updates):
    before = _settings(chart)
    executor = app_context.command_executor
    executor.execute_command(ResetChartSettingsCommand(app_context, chart_id=chart.id))
    executor.execute_command(DeleteItemCommand(app_context, chart.id, confirm=False))

    assert executor.undo()
    rebuilt = _live(app_context, chart.id)
    assert rebuilt is not chart
    assert _settings(rebuilt) == _defaults("Decay")

    updates.clear()
    assert executor.undo()
    assert _settings(_live(app_context, chart.id)) == before
    assert updates[-1]["chart"] is rebuilt

    assert executor.redo()
    assert _settings(_live(app_context, chart.id)) == _defaults("Decay")


def test_undo_and_redo_abort_after_cleanup(app_context, chart):
    command = ResetChartSettingsCommand(app_context, chart_id=chart.id)
    command.execute()

    command.cleanup()

    assert command.undo() is CommandResult.ABORTED
    assert command.redo() is CommandResult.ABORTED
    assert _settings(chart) == _defaults("Decay")
