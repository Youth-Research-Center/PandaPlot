"""Undo and redo of chart commands while their chart is not in the project."""

from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from pandaplot.commands.base_command import Command
from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.commands.project.chart.add_series_command import AddSeriesCommand
from pandaplot.commands.project.chart.apply_fit_command import ApplyFitCommand
from pandaplot.commands.project.chart.convert_series_to_fit_command import ConvertSeriesToFitCommand
from pandaplot.commands.project.chart.edit_chart_command import EditChartCommand
from pandaplot.commands.project.chart.remove_series_command import RemoveSeriesCommand
from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.project import Project
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.items.chart import DataSeries, snapshot_chart_state
from pandaplot.models.state import AppContext, AppState


def _edit(context: AppContext, chart: Chart, _dataset: Dataset) -> Command:
    before = snapshot_chart_state(chart)
    chart.config.title = "Changed"
    return EditChartCommand(context, chart.id, before=before, after=snapshot_chart_state(chart))


def _add_series(context: AppContext, chart: Chart, dataset: Dataset) -> Command:
    return AddSeriesCommand(context, chart.id, DataSeries(dataset_id=dataset.id, x_column="x", y_column="y", label="Added"))


def _remove_series(context: AppContext, chart: Chart, _dataset: Dataset) -> Command:
    return RemoveSeriesCommand(context, chart.id, 0)


def _apply_fit(context: AppContext, chart: Chart, dataset: Dataset) -> Command:
    results = SimpleNamespace(
        fit_type="Linear", x_fit=np.array([0.0, 1.0]), y_fit=np.array([0.0, 1.0]),
        x_data=np.array([0.0, 1.0]), y_data=np.array([0.0, 1.0]), params={"a": 1.0, "b": 0.0}, parameters=np.array([1.0, 0.0]),
        errors=np.array([0.0, 0.0]), param_names=["a", "b"], equation="y = x", r_squared=1.0, confidence_lower=None, confidence_upper=None,
    )
    return ApplyFitCommand(context, chart.id, results, dataset.id, dataset.column_id("x"), dataset.column_id("y"))


def _convert_to_fit(context: AppContext, chart: Chart, _dataset: Dataset) -> Command:
    return ConvertSeriesToFitCommand(context, chart.id, 0)


@pytest.mark.parametrize("make_command", [_edit, _add_series, _remove_series, _apply_fit, _convert_to_fit])
def test_undo_and_redo_wait_for_the_chart(make_command: Callable[[AppContext, Chart, Dataset], Command]):
    project = Project("P")
    dataset = Dataset(name="D", data=pd.DataFrame({"x": [0.0, 1.0, 2.0], "y": [0.0, 1.0, 2.0]}))
    project.add_item(dataset)
    chart = Chart(name="C")
    project.add_item(chart)
    chart.add_data_series(
        dataset.id, x_column="x", y_column="y", x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"), label="First",
    )

    context = Mock(spec=AppContext)
    context.event_bus = EventBus()
    context.app_state = Mock(spec=AppState, current_project=project, event_bus=context.event_bus)
    context.get_app_state.return_value = context.app_state
    messages = context.get_ui_controller.return_value.show_error_message
    executor = CommandExecutor()
    before = snapshot_chart_state(chart)
    command = make_command(context, chart, dataset)

    assert executor.execute_command(command)
    after = snapshot_chart_state(chart)
    assert after != before
    messages.assert_not_called()

    for replay, stack, result in ((executor.undo, executor.undo_stack, before), (executor.redo, executor.redo_stack, after)):
        project.take_out_item(chart)
        replay()
        assert list(stack) == [command], "the refused step must stay where it was"
        messages.assert_called_once()
        messages.reset_mock()

        project.add_item(chart)
        assert replay()
        assert snapshot_chart_state(chart) == result
        messages.assert_not_called()
