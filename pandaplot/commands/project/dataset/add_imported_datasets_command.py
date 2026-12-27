"""Command that adds already-read Dataset object(s) to the project.

Split out of ImportDataCommand (#301): ImportDataCommand only dispatches the
background file read via TaskScheduler and is exempt from the undo/redo
stacks (see Command.occupies_undo_slot()), since its real effect -- the
dataset(s) actually landing in the project -- happens later, asynchronously,
in its on_result callback once the read finishes. This command is what
actually lands on the undo stack -- it owns the add/remove of a set of
already-built Dataset objects, independent of how they were produced.
"""

from typing import override

from pandaplot.commands.base_command import Command, CommandResult, CommandStateCorruptedError
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.item_replay import add_items, remove_items
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_types import DatasetEvents
from pandaplot.models.project import Project
from pandaplot.models.project.items import Dataset
from pandaplot.models.state import AppContext, AppState


class AddImportedDatasetsCommand(Command):
    """Adds `datasets` to the project under `folder_id`; undoable/redoable."""

    def __init__(
        self,
        app_context: AppContext,
        datasets: list[Dataset],
        folder_id: str | None = None,
        file_path: str | None = None,
    ):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()
        self.datasets = datasets
        self.dataset_ids = [dataset.id for dataset in datasets]
        self.folder_id = folder_id
        self.file_path = file_path

    def _add_all(self, project: Project) -> None:
        add_items(project, self.datasets, self.folder_id)
        for dataset in self.datasets:
            # TODO(#219): migrate to item created and create data class
            self.app_state.event_bus.emit(
                DatasetEvents.DATASET_CREATED,
                {
                    "project": project,
                    "dataset_id": dataset.id,
                    "dataset_name": dataset.name,
                    "folder_id": self.folder_id,
                    "dataset_data": dataset.data,
                    "file_path": self.file_path,
                    "dataframe": dataset.data,
                },
            )

    @override
    def execute(self) -> CommandResult:
        project = get_current_project(self.app_context)
        if project is None:
            self.logger.warning("AddImportedDatasetsCommand.execute: no project is currently loaded")
            return CommandResult.FAILURE
        try:
            self._add_all(project)
            self.logger.info("AddImportedDatasetsCommand: added %d dataset(s)", len(self.datasets))
            return CommandResult.SUCCESS
        except CommandStateCorruptedError:
            raise
        except Exception:
            self.logger.exception("AddImportedDatasetsCommand Execute Error")
            return CommandResult.FAILURE

    @override
    def undo(self) -> CommandResult:
        project = get_current_project(self.app_context)
        if project is None:
            self.logger.warning("AddImportedDatasetsCommand.undo: no project is currently loaded")
            return CommandResult.FAILURE
        try:
            datasets = [item for item in map(project.find_item, self.dataset_ids) if isinstance(item, Dataset)]
            if len(datasets) != len(self.dataset_ids):
                self.logger.warning("AddImportedDatasetsCommand.undo: not all of the datasets %s were found", self.dataset_ids)
                self.ui_controller.show_error_message(
                    "Undo Error", "Couldn't undo importing the data: an imported dataset is no longer in the project.")
                return CommandResult.ABORTED
            remove_items(project, datasets)
            # Keep the datasets the project held for redo(): undoing a delete replaces ours with copies.
            self.datasets = datasets
            for dataset_id in self.dataset_ids:
                self.app_state.event_bus.emit(
                    DatasetEvents.DATASET_DELETED,
                    {"project": project, "dataset_id": dataset_id, "dataset_data": None},
                )
            self.logger.info("AddImportedDatasetsCommand: undid addition of %d dataset(s)", len(self.dataset_ids))
            return CommandResult.SUCCESS
        except CommandStateCorruptedError:
            raise
        except Exception as e:
            self.logger.exception("AddImportedDatasetsCommand Undo Error")
            self.ui_controller.show_error_message("Undo Error", "Couldn't undo importing the data.", error=e)
            return CommandResult.ABORTED

    @override
    def redo(self) -> CommandResult:
        project = get_current_project(self.app_context)
        if project is None:
            self.logger.warning("AddImportedDatasetsCommand.redo: no project is currently loaded")
            return CommandResult.FAILURE
        try:
            self._add_all(project)
            return CommandResult.SUCCESS
        except CommandStateCorruptedError:
            raise
        except Exception as e:
            self.logger.exception("AddImportedDatasetsCommand Redo Error")
            self.ui_controller.show_error_message("Redo Error", "Couldn't redo importing the data.", error=e)
            return CommandResult.ABORTED

    @override
    def cleanup(self) -> None:
        """No undo-only state to release beyond the Dataset objects
        themselves -- redo() needs them to re-add, same as CreateChartCommand
        keeps `self.chart` alive for its own redo()."""
        return
