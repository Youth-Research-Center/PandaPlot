"""Command for removing a data series from a chart."""

import copy
from typing import override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.chart.chart_finder import ChartFinder
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events import ChartEvents
from pandaplot.models.events.event_data import ChartUpdatedData
from pandaplot.models.project.items.chart import DataSeries
from pandaplot.models.state import AppContext


class RemoveSeriesCommand(Command):
    """Command to remove a data series from an existing chart."""

    def __init__(self, app_context: AppContext, chart_id: str, series_index: int):
        super().__init__()
        self.app_context = app_context
        self.ui_controller: UIController = app_context.get_ui_controller()
        self.chart_id = chart_id
        self.series_index = series_index
        self.removed_series_data: DataSeries | None = None
        self._fill_targets: list[int | None] | None = None
        self._chart_finder = ChartFinder(app_context)

    @override
    def execute(self) -> CommandResult:
        chart = self._chart_finder.find(self.chart_id)
        if not chart:
            self.logger.warning(
                "RemoveSeriesCommand.execute: chart '%s' not found",
                self.chart_id,
            )
            self.ui_controller.show_error_message(
                "Remove Series Error", f"Chart '{self.chart_id}' not found."
            )
            return CommandResult.FAILURE

        if self.series_index < 0 or self.series_index >= len(chart.data_series):
            self.logger.warning(
                "RemoveSeriesCommand.execute: series_index %s out of range for chart '%s' (%d series)",
                self.series_index, self.chart_id, len(chart.data_series),
            )
            self.ui_controller.show_error_message(
                "Remove Series Error", f"Series index {self.series_index} is out of range."
            )
            return CommandResult.FAILURE

        # Snapshot the series before removing
        series = chart.data_series[self.series_index]
        self.removed_series_data = copy.deepcopy(series)

        # remove_data_series retargets other series' fills (and drops fills
        # that pointed at this one); snapshot them so undo is exact.
        self._fill_targets = chart.fill_targets()

        chart.remove_data_series(self.series_index)

        self.app_context.event_bus.emit(ChartEvents.CHART_UPDATED, ChartUpdatedData(
            chart_id=self.chart_id,
            update_type="series_removed",
            chart=chart,
        ).to_dict())
        return CommandResult.SUCCESS

    @override
    def undo(self) -> CommandResult:
        chart = self._chart_finder.find(self.chart_id)
        if not chart or self.removed_series_data is None:
            self.logger.warning(
                "RemoveSeriesCommand.undo: cannot undo for chart '%s' (chart found=%s, removed_series_data set=%s)",
                self.chart_id, chart is not None, self.removed_series_data is not None,
            )
            self.ui_controller.show_error_message("Undo Error", "Couldn't undo removing the series: the chart is no longer in the project.")
            return CommandResult.ABORTED

        # Re-create and insert at original position
        series = copy.deepcopy(self.removed_series_data)
        chart.data_series.insert(self.series_index, series)
        if self._fill_targets is not None:
            chart.restore_fill_targets(self._fill_targets)
        chart.update_modified_time()

        self.app_context.event_bus.emit(ChartEvents.CHART_UPDATED, ChartUpdatedData(
            chart_id=self.chart_id,
            update_type="series_added",
            chart=chart,
        ).to_dict())
        return CommandResult.SUCCESS

    @override
    def redo(self) -> CommandResult:
        result = self.execute()
        # execute() only fails before it changes anything, so the command can be redone later.
        return CommandResult.ABORTED if result is CommandResult.FAILURE else result

    @override
    def cleanup(self) -> None:
        """Release the removed series-data and fill-target snapshots held
        for undo once this command is dropped from the stacks for good
        (see Command.cleanup)."""
        self.removed_series_data = None
        self._fill_targets = None
