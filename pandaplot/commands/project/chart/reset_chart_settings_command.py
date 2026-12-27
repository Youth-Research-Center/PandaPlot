"""Command for putting a chart's settings back to their defaults (#583)."""

from typing import Any, override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.chart.chart_finder import ChartFinder
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events import ChartEvents
from pandaplot.models.events.event_data import ChartUpdatedData
from pandaplot.models.project.items.chart import Chart, restore_chart_settings, snapshot_chart_settings
from pandaplot.models.state import AppContext


class ResetChartSettingsCommand(Command):
    """Command that resets a chart's config and style; its series, chart type and name are never touched.

    Undo returns to the settings the chart had when the command ran, including edits made in the Chart Properties
    panel that were not applied yet, because those are already on the chart.
    """

    def __init__(self, app_context: AppContext, chart_id: str):
        super().__init__()
        self.app_context = app_context
        self.ui_controller: UIController = app_context.get_ui_controller()
        self.chart_id = chart_id
        self._old_settings: dict[str, Any] | None = None
        self._new_settings: dict[str, Any] | None = None
        self._chart_finder = ChartFinder(app_context)

    def _emit_update(self, chart: Chart) -> None:
        self.app_context.event_bus.emit(ChartEvents.CHART_UPDATED, ChartUpdatedData(
            chart_id=self.chart_id,
            chart=chart,
        ).to_dict())

    @override
    def execute(self) -> CommandResult:
        chart = self._chart_finder.find(self.chart_id)
        if chart is None:
            self.logger.warning("ResetChartSettingsCommand.execute: chart '%s' not found", self.chart_id)
            self.ui_controller.show_error_message("Reset Chart Error", f"Chart '{self.chart_id}' not found.")
            return CommandResult.FAILURE
        if chart.has_default_settings():
            return CommandResult.NOOP

        old_settings = snapshot_chart_settings(chart)
        chart.reset_settings()
        self._old_settings = old_settings
        self._new_settings = snapshot_chart_settings(chart)
        self._emit_update(chart)
        return CommandResult.SUCCESS

    def _restore(self, settings: dict[str, Any] | None) -> CommandResult:
        chart = self._chart_finder.find(self.chart_id)
        if chart is None or settings is None:
            self.logger.warning(
                "ResetChartSettingsCommand: cannot restore the settings of chart '%s' (chart found=%s, settings kept=%s)",
                self.chart_id, chart is not None, settings is not None,
            )
            return CommandResult.ABORTED
        restore_chart_settings(chart, settings)
        self._emit_update(chart)
        return CommandResult.SUCCESS

    @override
    def undo(self) -> CommandResult:
        return self._restore(self._old_settings)

    @override
    def redo(self) -> CommandResult:
        return self._restore(self._new_settings)

    @override
    def cleanup(self) -> None:
        """Release the settings kept for undo and redo."""
        self._old_settings = None
        self._new_settings = None
