from typing import override

import pandas as pd

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.dataset.formula_guard import refuse_live_formula_edit
from pandaplot.commands.project.dataset.live_dataset import rebind_live_dataset
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_data import DatasetDataChangedData
from pandaplot.models.events.event_types import DatasetEvents
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.state.app_context import AppContext


class EditCommand(Command):
    def __init__(self, app_context: AppContext, dataset_id: str, index: tuple[int, int], old_value, new_value):
        super().__init__()
        self.app_context = app_context
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.dataset_id = dataset_id
        self.index = index
        self.new_value = new_value
        self.old_value = old_value

        # The whole column as it was, kept only when the edit changed its dtype (clearing an int64 cell makes it float64).
        self._column_before_dtype_change: pd.Series | None = None

        self.project = None
        self.dataset = None

    @override
    def execute(self) -> CommandResult:
        try:
            self.logger.info("Executing EditCommand")
            if not self.app_context.app_state.has_project:
                self.logger.warning("EditCommand.execute: no project is currently loaded")
                self.ui_controller.show_warning_message(
                    "Edit Cell",
                    "Please open or create a project first."
                )
                return CommandResult.FAILURE

            self.project = get_current_project(self.app_context)
            if not self.project:
                self.logger.warning("EditCommand.execute: has_project is True but current_project is None")
                return CommandResult.FAILURE

            # Find the dataset
            found_item = self.project.find_item(self.dataset_id)
            if not found_item:
                self.logger.warning(
                    "EditCommand.execute: dataset '%s' not found", self.dataset_id,
                )
                self.ui_controller.show_error_message(
                    "Edit Cell",
                    f"Dataset with ID '{self.dataset_id}' not found."
                )
                return CommandResult.FAILURE

            if not isinstance(found_item, Dataset):
                self.logger.warning(
                    "EditCommand.execute: item '%s' is not a Dataset (got %s)",
                    self.dataset_id, type(found_item).__name__,
                )
                self.ui_controller.show_error_message(
                    "Edit Cell",
                    "Selected item is not a dataset."
                )
                return CommandResult.FAILURE

            self.dataset = found_item

            # Get current data
            if self.dataset.data is None:
                self.logger.warning(
                    "EditCommand.execute: dataset '%s' has no structure (data is None)", self.dataset_id,
                )
                self.ui_controller.show_warning_message(
                    "Edit Cell",
                    "Cannot edit cell in dataset without structure."
                )
                self.dataset = None
                self.project = None
                return CommandResult.FAILURE

            if refuse_live_formula_edit(
                self.dataset, self.ui_controller, title="Edit Cell", column_positions=[self.index[1]],
            ):
                self.dataset = None
                self.project = None
                return CommandResult.FAILURE

            column_before = self.dataset.data.iloc[:, self.index[1]].copy()
            self.dataset.data.iloc[self.index[0], self.index[1]] = self.new_value
            if self.dataset.data.dtypes.iloc[self.index[1]] != column_before.dtype:
                self._column_before_dtype_change = column_before
            self.dataset.set_data(self.dataset.data)
            self.app_context.event_bus.emit(DatasetEvents.DATASET_DATA_CHANGED, DatasetDataChangedData(
                    dataset_id=self.dataset_id,
                    start_index=(self.index[0], self.index[1]),
                    end_index=(self.index[0], self.index[1])
                ).to_dict())
            return CommandResult.SUCCESS
        except Exception as e:
            self.logger.exception("Failed to edit cell at index: %s", self.index)
            self.ui_controller.show_error_message("Edit Error", "Couldn't change the cell.", error=e)
            self.dataset = None
            self.project = None
            return CommandResult.FAILURE

    def undo(self) -> CommandResult:
        if not rebind_live_dataset(self, "EditCommand.undo"):
            return CommandResult.ABORTED
        if self.dataset is None or self.dataset.data is None:
            self.logger.warning(
                "EditCommand.undo: cannot undo for dataset '%s' (dataset found=%s)",
                self.dataset_id, self.dataset is not None,
            )
            return CommandResult.FAILURE

        if self._column_before_dtype_change is not None:
            self.dataset.data.isetitem(self.index[1], self._column_before_dtype_change.copy())
        else:
            self.dataset.data.iloc[self.index[0], self.index[1]] = self.old_value
        self.dataset.set_data(self.dataset.data)
        self.app_context.event_bus.emit(DatasetEvents.DATASET_DATA_CHANGED, DatasetDataChangedData(
                    dataset_id=self.dataset_id,
                    start_index=(self.index[0], self.index[1]),
                    end_index=(self.index[0], self.index[1])
                ).to_dict())
        return CommandResult.SUCCESS

    def redo(self) -> CommandResult:
        if not rebind_live_dataset(self, "EditCommand.redo"):
            return CommandResult.ABORTED
        if self.dataset is None or self.dataset.data is None:
            self.logger.warning(
                "EditCommand.redo: cannot redo for dataset '%s' (dataset found=%s)",
                self.dataset_id, self.dataset is not None,
            )
            return CommandResult.FAILURE

        self.dataset.data.iloc[self.index[0], self.index[1]] = self.new_value
        self.dataset.set_data(self.dataset.data)
        self.app_context.event_bus.emit(DatasetEvents.DATASET_DATA_CHANGED, DatasetDataChangedData(
                    dataset_id=self.dataset_id,
                    start_index=(self.index[0], self.index[1]),
                    end_index=(self.index[0], self.index[1])
                ).to_dict())
        return CommandResult.SUCCESS

    @override
    def cleanup(self) -> None:
        """Release the live Dataset/project references and the column held
        for undo once this command is dropped from the stacks for good (see
        Command.cleanup)."""
        self._column_before_dtype_change = None
        self.dataset = None
        self.project = None
