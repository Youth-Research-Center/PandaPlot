"""Command for an edit of a chart's settings in the Chart Properties panel."""

from typing import Any, override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.chart.chart_finder import ChartFinder
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events import ChartEvents
from pandaplot.models.events.event_data import ChartUpdatedData
from pandaplot.models.project.items.chart import Chart, chart_states_equal, restore_chart_state, set_unset_size
from pandaplot.models.state import AppContext


class EditChartCommand(Command):
    """Records an edit that is already on the chart, as the chart state before and after it.

    The panel writes each change to the live chart and then executes this
    command, so execute() only announces the change. The commands of one edit
    session (typing in a field, dragging a slider) carry the same `session` and
    merge into one undo step.

    execute() publishes CHART_UPDATED without the chart, because no control has
    to be reloaded for an edit made in the controls; undo() and redo() include
    it, so that every panel showing the chart reloads.
    """

    def __init__(
        self, app_context: AppContext, chart_id: str, *,
        before: dict[str, Any], after: dict[str, Any], session: object | None = None,
    ):
        """Create the command.

        Args:
            app_context: Application context.
            chart_id: The edited chart.
            before: `snapshot_chart_state()` of the chart before the edit.
            after: The same after the edit, which is the chart's current state.
            session: Identifies the edit session; None for an edit that is an undo step of its own.
        """
        super().__init__()
        self.app_context = app_context
        self.ui_controller: UIController = app_context.get_ui_controller()
        self.chart_id = chart_id
        self.before: dict[str, Any] | None = before
        self.after: dict[str, Any] | None = after
        self.session = session
        self._chart_finder = ChartFinder(app_context)

    @override
    def execute(self) -> CommandResult:
        chart = self._chart_finder.find(self.chart_id)
        if chart is None:
            self.logger.warning("EditChartCommand.execute: chart '%s' not found", self.chart_id)
            self.ui_controller.show_error_message("Edit Chart Error", "Couldn't change the chart: it is no longer in the project.")
            return CommandResult.FAILURE
        chart.update_modified_time()
        self.app_context.event_bus.emit(ChartEvents.CHART_UPDATED, ChartUpdatedData(
            chart_id=self.chart_id,
            update_type="config_updated",
        ).to_dict())
        return CommandResult.SUCCESS

    @override
    def merge_with(self, next_command: Command) -> bool:
        """Take over the next edit of the same session if it starts where this one ended."""
        if (
            self.session is None
            or not isinstance(next_command, EditChartCommand)
            or next_command.session is not self.session
            or next_command.chart_id != self.chart_id
            or next_command.before is not self.after
        ):
            return False
        self.after = next_command.after
        return True

    @override
    def has_no_effect(self) -> bool:
        return self.before is not None and self.after is not None and chart_states_equal(self.before, self.after)

    def set_unset_size(self, *, width_cm: float | None, height_cm: float | None) -> None:
        """Take over the size a chart gets when it is first displayed, which is not part of any edit."""
        for snapshot in (self.before, self.after):
            if snapshot is not None:
                set_unset_size(snapshot, width_cm=width_cm, height_cm=height_cm)

    @override
    def undo(self) -> CommandResult:
        return self._restore(self.before, "Undo")

    @override
    def redo(self) -> CommandResult:
        return self._restore(self.after, "Redo")

    def _restore(self, snapshot: dict[str, Any] | None, operation: str) -> CommandResult:
        """Put the chart back to `snapshot` and announce it; `operation` ("Undo" or "Redo") is for the messages."""
        chart: Chart | None = self._chart_finder.find(self.chart_id)
        if chart is None or snapshot is None:
            self.logger.warning(
                "EditChartCommand: cannot %s for chart '%s' (chart found=%s, snapshot set=%s)",
                operation.lower(), self.chart_id, chart is not None, snapshot is not None,
            )
            self.ui_controller.show_error_message(
                f"{operation} Error", f"Couldn't {operation.lower()} the chart changes: the chart is no longer in the project."
            )
            return CommandResult.ABORTED
        restore_chart_state(chart, snapshot)
        self.app_context.event_bus.emit(ChartEvents.CHART_UPDATED, ChartUpdatedData(chart_id=self.chart_id, chart=chart).to_dict())
        return CommandResult.SUCCESS

    @override
    def cleanup(self) -> None:
        """Release the chart snapshots (see Command.cleanup)."""
        self.before = None
        self.after = None
