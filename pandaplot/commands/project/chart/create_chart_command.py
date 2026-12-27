"""Command that adds an already-built Chart item to the project.

Split out of CreateChartFromWizardCommand (#185): the wizard command only
opens a non-blocking dialog and is exempt from the undo/redo stacks (see
Command.occupies_undo_slot()), since its real effect happens later,
asynchronously, once the wizard finishes. This command is what actually
lands on the undo stack -- it owns the add/remove of a fully-configured
Chart, independent of how that Chart was built.
"""

from typing import override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events import ChartEvents, ProjectEvents
from pandaplot.models.events.event_data import ChartCreatedData, ProjectItemRemovedData
from pandaplot.models.project.items import Chart
from pandaplot.models.state import AppContext, AppState


class CreateChartCommand(Command):
    """Adds `chart` to the project under `parent_id`; undoable/redoable."""

    def __init__(self, app_context: AppContext, chart: Chart, parent_id: str | None = None):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()
        self.chart = chart
        self.chart_id = chart.id
        self.parent_id = parent_id

    @override
    def execute(self) -> CommandResult:
        project = get_current_project(self.app_context)
        if project is None:
            self.logger.warning("CreateChartCommand.execute: no project is currently loaded")
            return CommandResult.FAILURE
        try:
            project.add_item(self.chart, parent_id=self.parent_id)
            self.app_context.event_bus.emit(ChartEvents.CHART_CREATED, ChartCreatedData.for_item(project, self.chart).to_dict())
            self.logger.info("CreateChartCommand: created chart '%s'", self.chart_id)
            return CommandResult.SUCCESS
        except Exception as e:  # noqa: BLE001 -- Command-pattern boundary -- any failure (pandas/numpy/scipy/business-logic error) must become CommandResult.FAILURE instead of crashing the app
            self.logger.error("CreateChartCommand Execute Error: %s", str(e))
            return CommandResult.FAILURE

    @override
    def undo(self) -> CommandResult:
        project = get_current_project(self.app_context)
        if project is None:
            self.logger.warning("CreateChartCommand.undo: no project is currently loaded")
            self.ui_controller.show_error_message("Undo Error", "Couldn't undo creating the chart: no project is open.")
            return CommandResult.ABORTED
        try:
            chart = project.find_item(self.chart_id)
            if not isinstance(chart, Chart):
                self.logger.warning("CreateChartCommand.undo: chart '%s' not found", self.chart_id)
                self.ui_controller.show_error_message("Undo Error", "Couldn't undo creating the chart: it is no longer in the project.")
                return CommandResult.ABORTED
            # Keep the chart the project held for redo(): undoing a delete replaces ours with a copy.
            self.chart = chart
            removed = ProjectItemRemovedData.for_item(project, chart)
            project.remove_item(chart)
            self.app_context.event_bus.emit(ProjectEvents.PROJECT_ITEM_REMOVED, removed.to_dict())
            self.logger.info("CreateChartCommand: undid creation of chart '%s'", self.chart_id)
            return CommandResult.SUCCESS
        except Exception as e:
            self.logger.exception("CreateChartCommand Undo Error")
            self.ui_controller.show_error_message("Undo Error", "Couldn't undo creating the chart.", error=e)
            return CommandResult.FAILURE

    @override
    def redo(self) -> CommandResult:
        result = self.execute()
        if result is CommandResult.FAILURE:
            # A failed execute() changes nothing, and leaves telling the user to its caller.
            self.ui_controller.show_error_message("Redo Error", "Couldn't redo creating the chart.")
            return CommandResult.ABORTED
        return result

    @override
    def cleanup(self) -> None:
        """No undo-only state to release -- self.chart is needed by redo()
        (execute() re-adds it), so it must stay alive for as long as this
        command could still be on a stack. Nothing else is held."""
        return
