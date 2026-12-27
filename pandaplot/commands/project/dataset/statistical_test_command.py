"""
Command for running a statistical test and adding the results to the project
as a new dataset, with undo/redo support.
"""

import uuid
from typing import override

from pandaplot.analysis import StatsEngine, StatTestResult, StatTestType
from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.item_replay import add_items, latest
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_data import DatasetCreatedData, DatasetDeletedData
from pandaplot.models.events.event_types import DatasetEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.state import AppContext, AppState
from pandaplot.utils.errors import UserFacingError


class StatisticalTestCommand(Command):
    """
    Runs a statistical test on the columns of a source dataset and stores the
    result as a new results dataset in the project.
    """

    def __init__(
        self,
        app_context: AppContext,
        source_dataset_id: str,
        test_type: StatTestType,
        column_names: list[str],
        alpha: float = 0.05,
        alternative: str = "two-sided",
        popmean: float = 0.0,
        *,
        equal_var: bool = True,
        result_name: str | None = None,
        folder_id: str | None = None,
    ):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.source_dataset_id = source_dataset_id
        self.test_type = test_type
        self.column_names = column_names
        self.alpha = alpha
        self.alternative = alternative
        self.popmean = popmean
        self.equal_var = equal_var
        self.result_name = result_name
        self.folder_id = folder_id

        # State for undo/redo.
        self.result_dataset_id: str | None = None
        self._dataset: Dataset | None = None
        self.result: StatTestResult | None = None

    def run_test(self) -> StatTestResult:
        """Run the test and return the result without touching the project.

        Useful for previewing results in the UI before committing them.
        """
        source = self._get_source_dataset()
        if source is None or source.data is None:
            raise UserFacingError("Source dataset is not available.")

        missing = [c for c in self.column_names if c not in source.data.columns]
        if missing:
            raise UserFacingError(f"Columns not found in dataset: {', '.join(missing)}")

        columns = [source.data[c] for c in self.column_names]
        return StatsEngine.run_test(
            self.test_type,
            columns,
            alpha=self.alpha,
            alternative=self.alternative,
            popmean=self.popmean,
            equal_var=self.equal_var,
        )

    @override
    def execute(self) -> CommandResult:
        try:
            self.logger.info("Executing StatisticalTestCommand (%s)", self.test_type.value)
            project = get_current_project(self.app_context)
            if project is None:
                message = "No project loaded; cannot run statistical test."
                self.logger.warning(message)
                self.ui_controller.show_error_message("Statistical Test Error", message)
                return CommandResult.FAILURE

            self.result = self.run_test()

            results_df = self.result.to_dataframe()
            name = self.result_name or self.result.result_name()

            self.result_dataset_id = str(uuid.uuid4())
            dataset = Dataset(
                id=self.result_dataset_id,
                name=name,
                data=results_df,
                source_file=None,
            )
            project.add_item(dataset, parent_id=self.folder_id)
            self._dataset = dataset

            self.app_state.event_bus.emit(DatasetEvents.DATASET_CREATED, DatasetCreatedData.for_item(project, dataset).to_dict())

            self.logger.info("Created results dataset '%s' (%s)", name, self.result_dataset_id)
            return CommandResult.SUCCESS

        except Exception as e:
            self.logger.exception("Statistical test failed")
            self.ui_controller.show_error_message("Statistical Test Error", "Couldn't run the statistical test.", error=e)
            return CommandResult.FAILURE

    @override
    def undo(self) -> CommandResult:
        try:
            project = get_current_project(self.app_context)
            if not self.result_dataset_id or project is None:
                self.logger.warning(
                    "StatisticalTestCommand.undo: cannot undo (result_dataset_id set=%s, current_project set=%s)",
                    bool(self.result_dataset_id), project is not None,
                )
                return CommandResult.FAILURE
            dataset = project.find_item(self.result_dataset_id)
            if dataset:
                if self._dataset is not None:
                    self._dataset = latest(project, self._dataset)
                removed = DatasetDeletedData.for_item(project, dataset)
                project.remove_item(dataset)
                self.app_state.event_bus.emit(DatasetEvents.DATASET_DELETED, removed.to_dict())
            self.logger.info("Undone statistical test results dataset '%s'", self.result_dataset_id)
            return CommandResult.SUCCESS
        except Exception:
            self.logger.exception("Failed to undo statistical test")
            return CommandResult.FAILURE

    @override
    def redo(self) -> CommandResult:
        """Put the results dataset execute() created back, without running the test again."""
        if self._dataset is None:
            self.logger.warning("StatisticalTestCommand.redo: cannot redo, execute() never created a dataset")
            return CommandResult.FAILURE
        try:
            project = get_current_project(self.app_context)
            if project is None:
                self.logger.warning("StatisticalTestCommand.redo: no project loaded")
                return CommandResult.ABORTED
            add_items(project, [self._dataset], self.folder_id)
            self.app_state.event_bus.emit(DatasetEvents.DATASET_CREATED, DatasetCreatedData.for_item(project, self._dataset).to_dict())
            return CommandResult.SUCCESS
        except Exception as e:
            self.logger.exception("Failed to redo statistical test")
            self.ui_controller.show_error_message("Redo Error", "Couldn't redo the statistical test.", error=e)
            return CommandResult.ABORTED

    @override
    def cleanup(self) -> None:
        """Release the created-dataset id and test-result snapshot held for
        undo once this command is dropped from the stacks for good (see
        Command.cleanup)."""
        self.result_dataset_id = None
        self.result = None
        self._dataset = None

    def _get_source_dataset(self) -> Dataset | None:
        project = get_current_project(self.app_context)
        if not project:
            return None
        item = project.find_item(self.source_dataset_id)
        if isinstance(item, Dataset):
            return item
        return None
