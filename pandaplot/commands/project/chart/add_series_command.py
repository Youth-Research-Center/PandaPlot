"""Command for adding a data series to a chart."""

from typing import override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.chart.chart_finder import ChartFinder
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events import ChartEvents
from pandaplot.models.events.event_data import ChartUpdatedData
from pandaplot.models.project.items.chart import DataSeries
from pandaplot.models.state import AppContext


class AddSeriesCommand(Command):
    """Command to add a new, fully-constructed data series to an existing chart."""

    def __init__(self, app_context: AppContext, chart_id: str, series: DataSeries):
        super().__init__()
        self.app_context = app_context
        self.ui_controller: UIController = app_context.get_ui_controller()
        self.chart_id = chart_id
        self.series = series
        self.added_index: int | None = None
        # Fill targets by position before undo(), which clears those pointing at the series.
        self._fill_targets: list[int | None] | None = None
        self._chart_finder = ChartFinder(app_context)

    @override
    def execute(self) -> CommandResult:
        chart = self._chart_finder.find(self.chart_id)
        if not chart:
            self.logger.warning(
                "AddSeriesCommand.execute: chart '%s' not found or not a Chart (got %s)",
                self.chart_id, type(chart).__name__ if chart else None,
            )
            self.ui_controller.show_error_message(
                "Add Series Error", f"Chart '{self.chart_id}' not found."
            )
            return CommandResult.FAILURE

        chart.data_series.append(self.series)
        if self._fill_targets is not None:
            chart.restore_fill_targets(self._fill_targets)
        chart.update_modified_time()
        self.added_index = len(chart.data_series) - 1

        self.app_context.event_bus.emit(ChartEvents.CHART_UPDATED, ChartUpdatedData(
            chart_id=self.chart_id,
            update_type="series_added",
            chart=chart,
        ).to_dict())
        return CommandResult.SUCCESS

    @override
    def undo(self) -> CommandResult:
        chart = self._chart_finder.find(self.chart_id)
        if not chart or self.added_index is None or self.added_index >= len(chart.data_series):
            self.logger.warning("AddSeriesCommand.undo: chart '%s' or its added series not found", self.chart_id)
            self.ui_controller.show_error_message(
                "Undo Error", "Couldn't undo adding the series: the chart or the series is no longer in the project.")
            return CommandResult.ABORTED

        self._fill_targets = chart.fill_targets()
        # Keep the series the chart held: later undos may have changed a copy of ours.
        self.series = chart.data_series[self.added_index]
        chart.remove_data_series(self.added_index)
        self.app_context.event_bus.emit(ChartEvents.CHART_UPDATED, ChartUpdatedData(
            chart_id=self.chart_id,
            update_type="series_removed",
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
        """Release the bookkeeping held for undo once this
        command is dropped from the stacks for good (see Command.cleanup)."""
        self.added_index = None
        self._fill_targets = None
