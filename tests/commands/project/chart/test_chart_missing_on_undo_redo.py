"""Undo and redo of chart commands while their chart is not in the project."""

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from pandaplot.commands.base_command import Command
from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.commands.project.chart.add_series_command import AddSeriesCommand
from pandaplot.commands.project.chart.apply_chart_properties_command import ApplyChartPropertiesCommand
from pandaplot.commands.project.chart.apply_fit_command import ApplyFitCommand
from pandaplot.commands.project.chart.convert_series_to_fit_command import ConvertSeriesToFitCommand
from pandaplot.commands.project.chart.create_chart_command import CreateChartCommand
from pandaplot.commands.project.chart.remove_series_command import RemoveSeriesCommand
from pandaplot.commands.project.chart.reorder_series_command import ReorderSeriesCommand
from pandaplot.commands.project.chart.swap_chart_axes_command import SwapChartAxesCommand
from pandaplot.commands.project.chart.transform_chart_series_command import TransformChartSeriesCommand
from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.project import Project
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.items.chart import DataSeries, snapshot_chart_state
from pandaplot.models.state import AppContext, AppState


def _apply_properties(context: AppContext, chart: Chart, _dataset: Dataset) -> Command:
    return ApplyChartPropertiesCommand(context, chart.id, lambda target: setattr(target.config, "title", "Changed"))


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


def _reorder(context: AppContext, chart: Chart, _dataset: Dataset) -> Command:
    chart.data_series.append(DataSeries(dataset_id="other", label="Second"))
    return ReorderSeriesCommand(context, chart.id, 0, 1)


def _swap_axes(context: AppContext, chart: Chart, _dataset: Dataset) -> Command:
    return SwapChartAxesCommand(context, chart.id)


def _transform(context: AppContext, chart: Chart, _dataset: Dataset) -> Command:
    return TransformChartSeriesCommand(context, chart.id, 0, "y", "y * 2")


def _convert_to_fit(context: AppContext, chart: Chart, _dataset: Dataset) -> Command:
    return ConvertSeriesToFitCommand(context, chart.id, 0)


def _context(project: Project) -> Any:
    context = Mock(spec=AppContext)
    context.event_bus = EventBus()
    context.app_state = Mock(spec=AppState, current_project=project, event_bus=context.event_bus)
    context.get_app_state.return_value = context.app_state
    return context


@pytest.mark.parametrize("make_command", [_apply_properties, _add_series, _remove_series, _apply_fit, _convert_to_fit, _transform, _reorder, _swap_axes])
def test_undo_and_redo_wait_for_the_chart(make_command: Callable[[AppContext, Chart, Dataset], Command]):
    project = Project("P")
    dataset = Dataset(name="D", data=pd.DataFrame({"x": [0.0, 1.0, 2.0], "y": [0.0, 1.0, 2.0]}))
    project.add_item(dataset)
    chart = Chart(name="C")
    project.add_item(chart)
    chart.add_data_series(
        dataset.id, x_column="x", y_column="y", x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"), label="First",
    )

    context = _context(project)
    messages = context.get_ui_controller.return_value.show_error_message
    executor = CommandExecutor()
    command = make_command(context, chart, dataset)

    before = snapshot_chart_state(chart)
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


@pytest.mark.parametrize("make_command", [
    lambda context, _chart: CreateChartCommand(context, Chart(name="New")),
    lambda context, chart: _transform(context, chart, None),
], ids=["create", "transform"])
def test_undo_and_redo_wait_for_a_project(make_command: Callable[[AppContext, Chart], Command]):
    project = Project("P")
    dataset = Dataset(name="D", data=pd.DataFrame({"x": [0.0, 1.0], "y": [0.0, 1.0]}))
    project.add_item(dataset)
    chart = Chart(name="C")
    project.add_item(chart)
    chart.add_data_series(dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"))
    context = _context(project)
    messages = context.get_ui_controller.return_value.show_error_message
    executor = CommandExecutor()
    command = make_command(context, chart)
    ids_before = set(project.items_index)
    assert executor.execute_command(command)
    ids_after = set(project.items_index)
    assert ids_after != ids_before

    for replay, stack, result in ((executor.undo, executor.undo_stack, ids_before), (executor.redo, executor.redo_stack, ids_after)):
        context.app_state.current_project = None
        assert not replay()
        assert list(stack) == [command], "the refused step must stay where it was"
        messages.assert_called_once()
        messages.reset_mock()

        context.app_state.current_project = project
        assert replay()
        assert set(project.items_index) == result
        messages.assert_not_called()


def test_undoing_a_chart_creation_waits_for_the_chart():
    project = Project("P")
    context = _context(project)
    messages = context.get_ui_controller.return_value.show_error_message
    executor = CommandExecutor()
    chart = Chart(name="New")
    command = CreateChartCommand(context, chart)
    assert executor.execute_command(command)

    project.take_out_item(chart)
    assert not executor.undo()
    assert executor.undo_stack == [command]
    messages.assert_called_once()

    project.add_item(chart)
    assert executor.undo()
    assert project.find_item(chart.id) is None


def test_failed_redo_of_a_chart_creation_can_be_tried_again(monkeypatch: pytest.MonkeyPatch):
    project = Project("P")
    context = _context(project)
    executor = CommandExecutor()
    chart = Chart(name="New")
    command = CreateChartCommand(context, chart)
    assert executor.execute_command(command)
    assert executor.undo()

    with monkeypatch.context() as patch:
        patch.setattr(project, "add_item", Mock(side_effect=ValueError("refused")))
        assert not executor.redo()
    assert executor.redo_stack == [command]
    context.get_ui_controller.return_value.show_error_message.assert_called_once()

    assert executor.redo()
    assert project.find_item(chart.id) is chart
