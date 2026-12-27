"""
Command for computing descriptive statistics for a dataset's columns and
adding the results to the project (a stats table dataset and, optionally, a
written report note), with undo/redo support.
"""

import uuid
from typing import override

from pandaplot.analysis import DescriptiveStatsEngine, DescriptiveStatsResult
from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.item_replay import add_items, latest
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_data import DatasetCreatedData, DatasetDeletedData, ProjectItemAddedData, ProjectItemRemovedData
from pandaplot.models.events.event_types import DatasetEvents, ProjectEvents
from pandaplot.models.project.items import Dataset, Note
from pandaplot.models.project.project import Project
from pandaplot.models.state import AppContext, AppState
from pandaplot.utils.errors import UserFacingError


class DescriptiveStatsCommand(Command):
    """
    Computes descriptive statistics for the columns of a source dataset and
    stores the results as a new dataset (the stats table) and, optionally, a
    note (a human-readable report) in the project.
    """

    def __init__(
        self,
        app_context: AppContext,
        source_dataset_id: str,
        column_names: list[str],
        digits: int = 6,
        *,
        include_report: bool = True,
        result_name: str | None = None,
        folder_id: str | None = None,
    ):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.source_dataset_id = source_dataset_id
        self.column_names = column_names
        self.digits = digits
        self.include_report = include_report
        self.result_name = result_name
        self.folder_id = folder_id

        # State for undo/redo.
        self.result_dataset_id: str | None = None
        self._dataset: Dataset | None = None
        self._note: Note | None = None
        self.report_note_id: str | None = None
        self.result: DescriptiveStatsResult | None = None

    def compute(self) -> DescriptiveStatsResult:
        """Compute the statistics and return the result without touching the project.

        Useful for previewing results in the UI before committing them.
        """
        source = self._get_source_dataset()
        if source is None or source.data is None:
            raise UserFacingError("Source dataset is not available.")

        missing = [c for c in self.column_names if c not in source.data.columns]
        if missing:
            raise UserFacingError(f"Columns not found in dataset: {', '.join(missing)}")

        columns = [source.data[c] for c in self.column_names]
        return DescriptiveStatsEngine.describe(columns, digits=self.digits)

    @override
    def execute(self) -> CommandResult:
        try:
            self.logger.info("Executing DescriptiveStatsCommand on %s", self.column_names)
            project = get_current_project(self.app_context)
            if project is None:
                message = "No project loaded; cannot compute descriptive statistics."
                self.logger.warning(message)
                self.ui_controller.show_error_message("Descriptive Statistics Error", message)
                return CommandResult.FAILURE

            self.result = self.compute()

            # Place the results alongside the source dataset unless a folder was
            # explicitly requested.
            if self.folder_id is None:
                source = self._get_source_dataset()
                self.folder_id = source.parent_id if source else None

            # Stats table dataset.
            name = self.result_name or self.result.result_name()
            self.result_dataset_id = str(uuid.uuid4())
            dataset = Dataset(
                id=self.result_dataset_id,
                name=name,
                data=self.result.to_dataframe(),
                source_file=None,
            )

            # Optional written report note.
            note = None
            if self.include_report:
                report_name = self.result.report_name()
                self.report_note_id = str(uuid.uuid4())
                note = Note(
                    id=self.report_note_id,
                    name=report_name,
                    content=self.result.report(),
                )

            add_items(project, [dataset] if note is None else [dataset, note], self.folder_id)
            self._dataset, self._note = dataset, note
            self._announce_created(project)

            self.logger.info("Created descriptive stats results '%s' (%s)", name, self.result_dataset_id)
            return CommandResult.SUCCESS

        except Exception as e:
            self.logger.exception("Descriptive statistics failed")
            self.ui_controller.show_error_message("Descriptive Statistics Error", "Couldn't calculate the descriptive statistics.", error=e)
            return CommandResult.FAILURE

    @override
    def undo(self) -> CommandResult:
        try:
            project = get_current_project(self.app_context)
            if project is None:
                self.logger.warning(
                    "DescriptiveStatsCommand.undo: no project loaded; cannot undo results '%s'",
                    self.result_dataset_id,
                )
                return CommandResult.FAILURE

            if self._note is not None:
                self._note = latest(project, self._note)
            if self._dataset is not None:
                self._dataset = latest(project, self._dataset)

            if self.report_note_id:
                note = project.find_item(self.report_note_id)
                if note:
                    removed_note = ProjectItemRemovedData.for_item(project, note)
                    project.remove_item(note)
                    self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_REMOVED, removed_note.to_dict())

            if self.result_dataset_id:
                dataset = project.find_item(self.result_dataset_id)
                if dataset:
                    removed_dataset = DatasetDeletedData.for_item(project, dataset)
                    project.remove_item(dataset)
                    self.app_state.event_bus.emit(DatasetEvents.DATASET_DELETED, removed_dataset.to_dict())

            self.logger.info("Undone descriptive stats results '%s'", self.result_dataset_id)
            return CommandResult.SUCCESS
        except Exception:
            self.logger.exception("Failed to undo descriptive statistics")
            return CommandResult.FAILURE

    @override
    def redo(self) -> CommandResult:
        """Put the items execute() created back, without computing them again."""
        if self._dataset is None:
            self.logger.warning("DescriptiveStatsCommand.redo: cannot redo, execute() never created results")
            return CommandResult.FAILURE
        try:
            project = get_current_project(self.app_context)
            if project is None:
                self.logger.warning("DescriptiveStatsCommand.redo: no project loaded")
                return CommandResult.ABORTED
            items = [self._dataset] if self._note is None else [self._dataset, self._note]
            add_items(project, items, self.folder_id)
            self._announce_created(project)
            return CommandResult.SUCCESS
        except Exception as e:
            self.logger.exception("Failed to redo descriptive statistics")
            self.ui_controller.show_error_message("Redo Error", "Couldn't redo the descriptive statistics.", error=e)
            return CommandResult.ABORTED

    def _announce_created(self, project: Project) -> None:
        assert self._dataset is not None
        self.app_state.event_bus.emit(DatasetEvents.DATASET_CREATED, DatasetCreatedData.for_item(project, self._dataset).to_dict())
        if self._note is not None:
            self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_ADDED, ProjectItemAddedData.for_item(project, self._note).to_dict())

    @override
    def cleanup(self) -> None:
        """Release the created-dataset/note ids and stats-result snapshot
        held for undo once this command is dropped from the stacks for good
        (see Command.cleanup)."""
        self.result_dataset_id = None
        self.report_note_id = None
        self.result = None
        self._dataset = None
        self._note = None

    def _get_source_dataset(self) -> Dataset | None:
        project = get_current_project(self.app_context)
        if not project:
            return None
        item = project.find_item(self.source_dataset_id)
        if isinstance(item, Dataset):
            return item
        return None
