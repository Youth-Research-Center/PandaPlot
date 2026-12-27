"""Command for applying chart property changes (Apply button)."""

from collections.abc import Callable
from typing import Any, override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.chart.chart_finder import ChartFinder
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events import ChartEvents
from pandaplot.models.events.event_data import ChartUpdatedData
from pandaplot.models.project.items.chart import (
    Chart,
    restore_chart_state,
    snapshot_chart_state,
)
from pandaplot.models.state import AppContext


class ApplyChartPropertiesCommand(Command):
    """Command that captures chart state before/after applying property changes."""

    def __init__(self, app_context: AppContext, chart_id: str,
                 apply_fn: Callable[[Chart], None],
                 old_snapshot: dict[str, Any] | None = None):
        super().__init__()
        self.app_context = app_context
        self.ui_controller: UIController = app_context.get_ui_controller()
        self.chart_id = chart_id
        self._apply_fn = apply_fn
        # Baseline for undo. The panel edits the chart live, so the state at
        # execute() time already contains the user's changes; callers pass the
        # snapshot taken when the chart was loaded into the panel.
        self.old_snapshot: dict[str, Any] | None = old_snapshot
        self.new_snapshot: dict[str, Any] | None = None
        self._chart_finder = ChartFinder(app_context)

    def _emit_update(self, chart: Chart) -> None:
        self.app_context.event_bus.emit(ChartEvents.CHART_UPDATED, ChartUpdatedData(
            chart_id=self.chart_id,
            chart=chart,
        ).to_dict())

    @override
    def execute(self) -> CommandResult:
        chart = self._chart_finder.find(self.chart_id)
        if not chart:
            self.logger.warning(
                "ApplyChartPropertiesCommand.execute: chart '%s' not found",
                self.chart_id,
            )
            self.ui_controller.show_error_message(
                "Apply Chart Properties Error", f"Chart '{self.chart_id}' not found."
            )
            return CommandResult.FAILURE

        if self.old_snapshot is None:
            self.old_snapshot = snapshot_chart_state(chart)

        # Apply changes via the provided callback
        self._apply_fn(chart)

        # Snapshot after applying
        self.new_snapshot = snapshot_chart_state(chart)

        self._emit_update(chart)
        return CommandResult.SUCCESS

    @override
    def undo(self) -> CommandResult:
        chart = self._chart_finder.find(self.chart_id)
        if not chart or self.old_snapshot is None:
            self.logger.warning(
                "ApplyChartPropertiesCommand.undo: cannot undo for chart '%s' (chart found=%s, old_snapshot set=%s)",
                self.chart_id, chart is not None, self.old_snapshot is not None,
            )
            self.ui_controller.show_error_message("Undo Error", "Couldn't undo the chart changes: the chart is no longer in the project.")
            return CommandResult.ABORTED
        restore_chart_state(chart, self.old_snapshot)
        self._emit_update(chart)
        return CommandResult.SUCCESS

    @override
    def redo(self) -> CommandResult:
        chart = self._chart_finder.find(self.chart_id)
        if not chart or self.new_snapshot is None:
            self.logger.warning(
                "ApplyChartPropertiesCommand.redo: cannot redo for chart '%s' (chart found=%s, new_snapshot set=%s)",
                self.chart_id, chart is not None, self.new_snapshot is not None,
            )
            self.ui_controller.show_error_message("Redo Error", "Couldn't redo the chart changes: the chart is no longer in the project.")
            return CommandResult.ABORTED
        restore_chart_state(chart, self.new_snapshot)
        self._emit_update(chart)
        return CommandResult.SUCCESS

    @override
    def cleanup(self) -> None:
        """Release the before/after chart-state snapshots held for undo/redo
        once this command is dropped from the stacks for good (see
        Command.cleanup)."""
        self.old_snapshot = None
        self.new_snapshot = None
