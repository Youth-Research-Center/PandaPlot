from collections import OrderedDict
from typing import Any, NamedTuple, override

import pandas as pd

from pandaplot.commands.base_command import Command, CommandResult, CommandStateCorruptedError
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.dataset.add_columns_command import AddColumnsCommand
from pandaplot.commands.project.dataset.add_rows_command import AddRowsCommand
from pandaplot.commands.project.dataset.formula_guard import refuse_live_formula_edit
from pandaplot.commands.project.dataset.live_dataset import rebind_live_dataset
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_data import DatasetDataChangedData
from pandaplot.models.events.event_types import DatasetEvents
from pandaplot.models.project.items.column_role import ColumnRole
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.items.formula_column import FormulaColumnSpec
from pandaplot.models.state.app_context import AppContext


class _DatasetState(NamedTuple):
    """What undo() and redo() can change in a dataset, copied so that a failure can put it back."""
    data: pd.DataFrame
    column_ids: OrderedDict[str, str]
    formula_columns: dict[str, FormulaColumnSpec]
    column_roles: OrderedDict[str, ColumnRole]
    column_measurement_groups: OrderedDict[str, str]
    modified_at: str


class EditBatchCommand(Command):
    def __init__(self, app_context: AppContext, dataset_id: str, start_row: int, start_column: int, new_data: list[list[Any]]):
        super().__init__()
        self.app_context = app_context
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.dataset_id = dataset_id
        self.start_row = start_row
        self.start_column = start_column
        self.new_data = new_data
        self.end_row = start_row + len(new_data) - 1
        self.end_column = start_column + len(new_data[0]) - 1 if new_data else start_column
        self.old_data = None  # Will store the original data for undo
        # Commands executed for expansion (for undo)
        self.executed_commands: list[AddRowsCommand | AddColumnsCommand] = []
        self.project = None
        self.dataset = None

    @override
    def execute(self) -> CommandResult:
        try:
            self.logger.info("Executing EditBatchCommand")
            if not self.app_context.app_state.has_project:
                self.logger.warning("EditBatchCommand.execute: no project is currently loaded")
                self.ui_controller.show_warning_message(
                    "Batch Edit",
                    "Please open or create a project first."
                )
                return CommandResult.FAILURE

            self.project = get_current_project(self.app_context)
            if not self.project:
                self.logger.warning("EditBatchCommand.execute: has_project is True but current_project is None")
                return CommandResult.FAILURE

            # Find the dataset
            found_item = self.project.find_item(self.dataset_id)
            if not found_item:
                self.logger.warning(
                    "EditBatchCommand.execute: dataset '%s' not found", self.dataset_id,
                )
                self.ui_controller.show_error_message(
                    "Batch Edit",
                    f"Dataset with ID '{self.dataset_id}' not found."
                )
                return CommandResult.FAILURE

            if not isinstance(found_item, Dataset):
                self.logger.warning(
                    "EditBatchCommand.execute: item '%s' is not a Dataset (got %s)",
                    self.dataset_id, type(found_item).__name__,
                )
                self.ui_controller.show_error_message(
                    "Batch Edit",
                    "Selected item is not a dataset."
                )
                return CommandResult.FAILURE

            self.dataset = found_item

            # Get current data
            if self.dataset.data is None:
                self.logger.warning(
                    "EditBatchCommand.execute: dataset '%s' has no structure (data is None)", self.dataset_id,
                )
                self.ui_controller.show_warning_message(
                    "Batch Edit",
                    "Cannot edit cells in dataset without structure."
                )
                self.dataset = None
                self.project = None
                return CommandResult.FAILURE

            # Validate input data
            if not self.new_data:
                self.logger.warning("EditBatchCommand.execute: no data provided for batch edit")
                self.ui_controller.show_warning_message(
                    "Batch Edit",
                    "No data provided for batch edit."
                )
                self.dataset = None
                self.project = None
                return CommandResult.FAILURE

            # Check if all rows have the same length
            expected_cols = len(self.new_data[0])
            for i, row in enumerate(self.new_data):
                if len(row) != expected_cols:
                    self.logger.warning(
                        "EditBatchCommand.execute: row %d has %d columns, expected %d",
                        i, len(row), expected_cols,
                    )
                    self.ui_controller.show_error_message(
                        "Batch Edit",
                        f"Row {i} has {len(row)} columns, expected {expected_cols}. All rows must have the same length."
                    )
                    self.dataset = None
                    self.project = None
                    return CommandResult.FAILURE

            # Refuse before anything is expanded or written, so a paste that
            # reaches into a derived column changes nothing at all.
            if refuse_live_formula_edit(
                self.dataset, self.ui_controller, title="Batch Edit",
                column_positions=range(self.start_column, self.end_column + 1),
            ):
                self.dataset = None
                self.project = None
                return CommandResult.FAILURE

            # Check if data fits in current dataframe dimensions
            current_rows, current_cols = self.dataset.data.shape

            # Check if we need to add rows
            if self.end_row >= current_rows:
                rows_to_add = self.end_row - current_rows + 1
                self.logger.info(f"Need to add {rows_to_add} rows")

                # Use AddRowsCommand to add the required rows
                if current_rows == 0:
                    # Special case: empty dataset, we need to handle this differently
                    # This shouldn't happen in practice since we validate data exists above
                    self.logger.warning(
                        "EditBatchCommand.execute: cannot add rows to completely empty dataset '%s'", self.dataset_id,
                    )
                    self.ui_controller.show_error_message(
                        "Batch Edit",
                        "Cannot add rows to completely empty dataset."
                    )
                    self.dataset = None
                    self.project = None
                    return CommandResult.FAILURE

                add_rows_command = AddRowsCommand(
                    app_context=self.app_context,
                    dataset_id=self.dataset_id,
                    reference_positions=[current_rows - 1] * rows_to_add,  # Reference last row
                    side="below"  # Insert below the last row
                )

                if add_rows_command.execute() is not CommandResult.SUCCESS:
                    self.logger.warning(
                        "EditBatchCommand.execute: failed to add %d rows to dataset '%s'",
                        rows_to_add, self.dataset_id,
                    )
                    self.ui_controller.show_error_message(
                        "Batch Edit",
                        f"Failed to add {rows_to_add} rows to accommodate new data."
                    )
                    self.dataset = None
                    self.project = None
                    return CommandResult.FAILURE

                # Track the command for undo
                self.executed_commands.append(add_rows_command)

                self.logger.info(f"Successfully added {rows_to_add} rows")
                # Refresh the dataset reference after adding rows
                current_rows = len(self.dataset.data)

            # Check if we need to add columns
            if self.end_column >= current_cols:
                cols_to_add = self.end_column - current_cols + 1
                self.logger.info(f"Need to add {cols_to_add} columns")

                # Generate column names for new columns
                new_column_names = []
                for i in range(cols_to_add):
                    new_col_index = current_cols + i
                    new_column_names.append(f"Column_{new_col_index}")

                # Use AddColumnsCommand to add the required columns
                if current_cols == 0:
                    # Special case: no columns, this shouldn't happen since we validate data exists above
                    self.logger.warning(
                        "EditBatchCommand.execute: cannot add columns to dataset '%s' without any columns", self.dataset_id,
                    )
                    self.ui_controller.show_error_message(
                        "Batch Edit",
                        "Cannot add columns to dataset without any columns."
                    )
                    self.dataset = None
                    self.project = None
                    return CommandResult.FAILURE

                add_columns_command = AddColumnsCommand(
                    app_context=self.app_context,
                    dataset_id=self.dataset_id,
                    column_names=new_column_names,
                    reference_positions=[current_cols - 1] * cols_to_add,  # Reference last column
                    side="right",  # Insert to the right of the last column
                    default_values=[0] * cols_to_add  # Default to 0 for new columns
                )

                if add_columns_command.execute() is not CommandResult.SUCCESS:
                    self.logger.warning(
                        "EditBatchCommand.execute: failed to add %d columns to dataset '%s'",
                        cols_to_add, self.dataset_id,
                    )
                    self._roll_back_execute()
                    self.ui_controller.show_error_message(
                        "Batch Edit",
                        f"Failed to add {cols_to_add} columns to accommodate new data."
                    )
                    self.dataset = None
                    self.project = None
                    return CommandResult.FAILURE

                # Track the command for undo
                self.executed_commands.append(add_columns_command)

                self.logger.info(f"Successfully added {cols_to_add} columns")
                # Refresh the dataset reference after adding columns
                current_cols = len(self.dataset.data.columns)

            # Store original data for undo
            self.old_data = self.dataset.data.iloc[
                self.start_row:self.end_row + 1,
                self.start_column:self.end_column + 1
            ].copy()

            # Apply the batch edit
            self._write_new_cells(self.dataset)

            # Emit event for batch data change
            self.app_context.event_bus.emit(
                DatasetEvents.DATASET_DATA_CHANGED,
                DatasetDataChangedData(
                    dataset_id=self.dataset_id,
                    start_index=(self.start_row, self.start_column),
                    end_index=(self.end_row, self.end_column)).to_dict()
            )

            return CommandResult.SUCCESS

        except CommandStateCorruptedError:
            raise
        except Exception as e:
            self.logger.exception("Failed to perform batch edit at starting position (%s, %s)", self.start_row, self.start_column)
            self._roll_back_execute()
            self.ui_controller.show_error_message("Batch Edit Error", "Couldn't apply the pasted or edited cells.", error=e)
            self.dataset = None
            self.project = None
            return CommandResult.FAILURE

    def _roll_back_execute(self) -> None:
        """Put back the cells, rows and columns a failed execute() had already changed.

        execute() reports FAILURE in that case, so the command never reaches the undo stack and nothing else could
        take them back. Every step is tried even if one fails: undoing the first expansion restores the whole table
        from before the paste, so it makes up for any step before it.

        Raises:
            CommandStateCorruptedError: If the dataset is not back to what it was.
        """
        error: Exception | None = None
        if self.old_data is not None and self.dataset is not None:
            try:
                self._write_old_cells(self.dataset)
            except Exception as e:
                self.logger.exception("Failed to restore cells after a failed batch edit")
                error = e
            self.old_data = None

        not_undone = []
        for command in reversed(self.executed_commands):
            try:
                self._require_success(command, command.undo())
                error = None
            except CommandStateCorruptedError:
                raise
            except Exception as e:
                self.logger.exception("Failed to roll back %s after a failed batch edit", command.__class__.__name__)
                error = e
                not_undone.append(command)
        if error is not None:
            raise CommandStateCorruptedError(f"A failed batch edit of dataset '{self.dataset_id}' could not be reversed") from error
        # Undoing the first expansion took these out too, but only announced its own part.
        for command in not_undone:
            command.emit_removed()
        self.executed_commands = []

    @staticmethod
    def _require_success(command: Command, result: CommandResult) -> None:
        """Raise if an expansion command did not do its part, so that it is handled like one that raised."""
        if result is not CommandResult.SUCCESS:
            raise RuntimeError(f"{command.__class__.__name__} reported {result!r}")

    def _write_old_cells(self, dataset: Dataset) -> None:
        """Write back the cells the batch edit overwrote."""
        dataset.data.iloc[
            self.start_row:self.end_row + 1,
            self.start_column:self.end_column + 1
        ] = self.old_data

    def _write_new_cells(self, dataset: Dataset) -> None:
        """Write the pasted or edited cells and update the dataset."""
        for i, row_data in enumerate(self.new_data):
            for j, value in enumerate(row_data):
                dataset.data.iloc[self.start_row + i, self.start_column + j] = value
        dataset.set_data(dataset.data)

    @staticmethod
    def _capture_state(dataset: Dataset) -> _DatasetState:
        return _DatasetState(
            data=dataset.data.copy(),
            column_ids=OrderedDict(dataset.column_ids),
            formula_columns=dict(dataset.formula_columns),
            column_roles=OrderedDict(dataset.column_roles),
            column_measurement_groups=OrderedDict(dataset.column_measurement_groups),
            modified_at=dataset.modified_at,
        )

    @staticmethod
    def _restore_state(dataset: Dataset, state: _DatasetState) -> None:
        """Put back a captured state after a failed undo() or redo().

        Assigns the attributes directly, because set_data() would drop metadata and mark the dataset as edited.

        Raises:
            CommandStateCorruptedError: If that fails too.
        """
        try:
            for name, value in state._asdict().items():
                setattr(dataset, name, value)
        except Exception as e:
            raise CommandStateCorruptedError(f"Dataset '{dataset.id}' could not be restored after a failed undo or redo") from e

    @override
    def undo(self) -> CommandResult:
        """Restore the original data and undo any expansion commands.

        Returns ABORTED, with the dataset as it was before the call, if any step fails, so that it can be retried.
        """
        if not rebind_live_dataset(self, "EditBatchCommand.undo"):
            return CommandResult.ABORTED
        if self.old_data is None or self.dataset is None or self.dataset.data is None:
            self.logger.warning(
                "EditBatchCommand.undo: cannot undo for dataset '%s' (old_data set=%s, dataset found=%s)",
                self.dataset_id, self.old_data is not None, self.dataset is not None,
            )
            return CommandResult.FAILURE

        before = self._capture_state(self.dataset)
        undone = []
        try:
            self._write_old_cells(self.dataset)
            for command in reversed(self.executed_commands):
                self._require_success(command, command.undo())
                undone.append(command)
            self.dataset.set_data(self.dataset.data)
        except CommandStateCorruptedError:
            raise
        except Exception as e:
            self.logger.exception("EditBatchCommand.undo: failed for dataset '%s'; rolling back", self.dataset_id)
            self._restore_state(self.dataset, before)
            # These already announced that their rows and columns were gone.
            for command in reversed(undone):
                command.emit_added()
            self.ui_controller.show_error_message("Undo Error", "Couldn't undo the pasted or edited cells.", error=e)
            return CommandResult.ABORTED

        self.app_context.event_bus.emit(DatasetEvents.DATASET_DATA_CHANGED, {
            "dataset_id": self.dataset_id,
            "start_index": (self.start_row, self.start_column),
            "end_index": (self.end_row, self.end_column),
            "new_data": self.old_data.values.tolist(),
            "old_data": self.new_data
        })
        return CommandResult.SUCCESS

    @override
    def redo(self) -> CommandResult:
        """Reapply the batch edit.

        Returns ABORTED, with the dataset as it was before the call, if any step fails, so that it can be retried.
        """
        if not rebind_live_dataset(self, "EditBatchCommand.redo"):
            return CommandResult.ABORTED
        # Confirm this command actually executed successfully before
        # replaying anything -- otherwise a stray redo() on a command whose
        # execute() failed would run without a paste to replay.
        if self.dataset is None or self.dataset.data is None:
            self.logger.warning(
                "EditBatchCommand.redo: cannot redo for dataset '%s' (dataset found=%s)",
                self.dataset_id, self.dataset is not None,
            )
            return CommandResult.FAILURE

        # Undoing a replayed expansion would restore the frame captured by the original execute() and drop anything
        # added since, so a failed replay restores the state captured here instead.
        before = self._capture_state(self.dataset)
        replayed = []
        try:
            # The expansion commands keep the ids of the columns they added (#667).
            for command in self.executed_commands:
                self._require_success(command, command.redo())
                replayed.append(command)
            self._write_new_cells(self.dataset)
        except CommandStateCorruptedError:
            raise
        except Exception as e:
            self.logger.exception("EditBatchCommand.redo: failed for dataset '%s'; rolling back", self.dataset_id)
            self._restore_state(self.dataset, before)
            # These already announced their rows and columns.
            for command in reversed(replayed):
                command.emit_removed()
            self.ui_controller.show_error_message("Redo Error", "Couldn't redo the pasted or edited cells.", error=e)
            return CommandResult.ABORTED

        self.app_context.event_bus.emit(DatasetEvents.DATASET_DATA_CHANGED, {
            "dataset_id": self.dataset_id,
            "start_index": (self.start_row, self.start_column),
            "end_index": (self.end_row, self.end_column),
            "new_data": self.new_data,
            "old_data": self.old_data.values.tolist() if self.old_data is not None else None
        })
        return CommandResult.SUCCESS

    @override
    def cleanup(self) -> None:
        """Release the old-data snapshot and this command's sub-commands' undo
        state once this command is dropped from the stacks for good (see
        Command.cleanup)."""
        self.old_data = None
        for command in self.executed_commands:
            try:
                command.cleanup()
            except Exception:
                self.logger.exception("Error cleaning up sub-command '%s'", command.__class__.__name__)
        self.executed_commands = []
