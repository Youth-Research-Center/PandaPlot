"""
Command to add multiple rows to a dataset at once.

Rows are inserted relative to existing reference positions (side='above'/'below')
rather than at absolute indices. Consecutive reference positions are grouped so
they are inserted together as a single contiguous block instead of one row at a
time, which keeps multi-row insertion efficient.
"""

from enum import Enum
from typing import Any, Literal, override

import pandas as pd

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.dataset.live_dataset import rebind_live_dataset
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_data import DatasetRowsAddedData, DatasetRowsRemovedData
from pandaplot.models.events.event_types import DatasetOperationEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.state import AppContext, AppState


class InsertionSide(Enum):
    """Enum for specifying where to insert rows relative to reference positions."""
    ABOVE = "above"
    BELOW = "below"


class AddRowsCommand(Command):
    """
    Command to add multiple rows to an existing dataset.
    
    Supports adding rows above or below specified reference positions.
    When multiple rows are added at consecutive reference positions, they are inserted as groups.
    """

    def __init__(self, app_context: AppContext, dataset_id: str,
                 reference_positions: list[int],
                 side: Literal["above", "below"] = "below"):
        """
        Initialize the AddRowsCommand.
        
        Args:
            app_context: Application context
            dataset_id: ID of the target dataset
            reference_positions: Positions of existing rows to insert relative to
            side: Whether to insert 'above' or 'below' reference positions
        """
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.dataset_id = dataset_id
        self.reference_positions = reference_positions
        self.side = InsertionSide(side)

        # Store state for undo
        self.original_data = None
        self.project = None
        self.dataset = None
        self.final_insertion_positions = []  # Store actual positions where rows were inserted

    @override
    def execute(self) -> CommandResult:
        """Execute the add multiple rows command."""
        try:
            self.logger.info(f"Executing AddRowsCommand: adding {len(self.reference_positions)} rows {self.side.value}")

            # Validate input
            if not self.reference_positions:
                self.logger.warning(
                    "AddRowsCommand.execute: no reference positions provided"
                )
                self.ui_controller.show_warning_message(
                    "Add Rows",
                    "No reference positions provided."
                )
                return CommandResult.FAILURE

            # Check if we have a project loaded
            if not self.app_state.has_project:
                self.logger.warning(
                    "AddRowsCommand.execute: no project open; cannot add rows"
                )
                self.ui_controller.show_warning_message(
                    "Add Rows",
                    "Please open or create a project first."
                )
                return CommandResult.FAILURE

            self.project = get_current_project(self.app_context)
            if not self.project:
                self.logger.warning(
                    "AddRowsCommand.execute: has_project is True but current_project is None"
                )
                return CommandResult.FAILURE

            # Find the dataset
            found_item = self.project.find_item(self.dataset_id)
            if not found_item:
                self.logger.warning(
                    "AddRowsCommand.execute: dataset '%s' not found", self.dataset_id
                )
                self.ui_controller.show_error_message(
                    "Add Rows",
                    f"Dataset with ID '{self.dataset_id}' not found."
                )
                return CommandResult.FAILURE

            if not isinstance(found_item, Dataset):
                self.logger.warning(
                    "AddRowsCommand.execute: item '%s' is not a Dataset (got %s)",
                    self.dataset_id, type(found_item).__name__,
                )
                self.ui_controller.show_error_message(
                    "Add Rows",
                    "Selected item is not a dataset."
                )
                return CommandResult.FAILURE

            self.dataset = found_item

            # Get current data
            if self.dataset.data is None:
                self.logger.warning(
                    "AddRowsCommand.execute: dataset '%s' has no structure to add rows to",
                    self.dataset_id,
                )
                self.ui_controller.show_warning_message(
                    "Add Rows",
                    "Cannot add rows to dataset without structure."
                )
                return CommandResult.FAILURE

            # Store original data for undo
            self.original_data = self.dataset.data.copy()

            # Validate reference positions
            num_rows = len(self.dataset.data)
            for pos in self.reference_positions:
                if pos < 0 or pos >= num_rows:
                    self.logger.warning(
                        "AddRowsCommand.execute: reference position %s out of bounds (0-%d) for dataset '%s'",
                        pos, num_rows - 1, self.dataset_id,
                    )
                    self.ui_controller.show_error_message(
                        "Add Rows",
                        f"Reference position {pos} is out of bounds (0-{num_rows-1})."
                    )
                    return CommandResult.FAILURE

            # Insert rows using the new logic
            new_data = self._insert_rows_with_new_logic(self.dataset.data)

            # Update dataset
            self.dataset.set_data(new_data)
            self.emit_added()

            self.logger.info(f"Added {len(self.reference_positions)} rows to dataset '{self.dataset.name}' (ID: {self.dataset_id})")
            return CommandResult.SUCCESS

        except Exception as e:
            self.logger.exception("AddRowsCommand Error")
            self.ui_controller.show_error_message("Add Rows Error", "Couldn't add the rows.", error=e)
            return CommandResult.FAILURE

    def _insert_rows_with_new_logic(self, data: pd.DataFrame) -> pd.DataFrame:
        """
        Insert rows using the new intuitive logic.
        
        Groups consecutive reference positions and inserts rows after each group.
        
        Returns:
            New DataFrame with rows inserted
        """
        # Start with a copy of the current data
        result_data = data.copy()
        self.final_insertion_positions = []

        # Group consecutive positions
        consecutive_groups = self._group_consecutive_positions(self.reference_positions)

        # Process each group from bottom to top to avoid position shifts
        for group in reversed(consecutive_groups):
            # Determine insertion position for this group
            if self.side == InsertionSide.ABOVE:
                # Insert above the first row in the group
                insertion_pos = min(group)
            else:  # BELOW
                # Insert below the last row in the group
                insertion_pos = max(group) + 1

            # Insert one row per position in the group
            rows_to_insert = len(group)
            result_data = self._insert_row_block(result_data, insertion_pos, rows_to_insert)

            # Track the final positions
            for i in range(rows_to_insert):
                self.final_insertion_positions.append(insertion_pos + i)

        # Reverse the final positions since we processed groups in reverse order
        self.final_insertion_positions.reverse()

        return result_data

    def _group_consecutive_positions(self, positions: list[int]) -> list[list[int]]:
        """
        Group consecutive positions together.
        
        Args:
            positions: List of reference positions
            
        Returns:
            List of groups, where each group contains consecutive positions
        """
        if not positions:
            return []

        # Sort positions to handle them in order
        sorted_positions = sorted(set(positions))  # Remove duplicates and sort

        groups = []
        current_group = [sorted_positions[0]]

        for i in range(1, len(sorted_positions)):
            pos = sorted_positions[i]
            prev_pos = sorted_positions[i-1]

            # Check if this position is consecutive to the previous one
            if pos == prev_pos + 1:
                current_group.append(pos)
            else:
                groups.append(current_group)
                current_group = [pos]

        groups.append(current_group)
        return groups

    def _insert_row_block(self, data: pd.DataFrame, position: int, num_rows: int) -> pd.DataFrame:
        """
        Insert multiple rows as a block at the specified position.
        
        Args:
            data: DataFrame to insert into
            position: Position to insert at (0-based)
            num_rows: Number of rows to insert
            
        Returns:
            New DataFrame with the rows inserted
        """
        # Clamp position to valid range
        position = max(0, min(position, len(data)))

        # Create new rows with default values
        new_rows_data = []
        for _ in range(num_rows):
            new_row = {}
            for column in data.columns:
                new_row[column] = self._get_default_value_for_column(data, column)
            new_rows_data.append(new_row)

        # Create DataFrame for new rows
        new_rows_df = pd.DataFrame(new_rows_data, columns=data.columns)

        if position >= len(data):
            # Append at end
            result = pd.concat([data, new_rows_df], ignore_index=True)
        else:
            # Insert at specific position
            before = data.iloc[:position]
            after = data.iloc[position:]
            result = pd.concat([before, new_rows_df, after], ignore_index=True)

        return result

    def _get_default_value_for_column(self, data: pd.DataFrame, column: str) -> Any:
        """Generate appropriate default value based on column type."""
        col_dtype = data[column].dtype

        # bool is also a numeric dtype, so it must be checked first.
        if pd.api.types.is_bool_dtype(col_dtype):
            return False
        elif pd.api.types.is_numeric_dtype(col_dtype):
            if pd.api.types.is_integer_dtype(col_dtype):
                return 0
            else:
                return 0.0
        else:
            return ""

    def undo(self) -> CommandResult:
        """Undo the add rows command."""
        if not rebind_live_dataset(self, "AddRowsCommand.undo"):
            return CommandResult.ABORTED
        try:
            if self.dataset and self.original_data is not None:
                # Restore original data
                self.dataset.set_data(self.original_data.copy())

                self.emit_removed()

                self.logger.info(f"Undid adding {len(self.reference_positions)} rows to dataset '{self.dataset.name}'")
                return CommandResult.SUCCESS
            self.logger.warning(
                "AddRowsCommand.undo: cannot undo for dataset '%s' (dataset found=%s, original_data set=%s)",
                self.dataset_id, self.dataset is not None, self.original_data is not None,
            )
            return CommandResult.FAILURE
        except Exception:
            self.logger.exception("AddRowsCommand Undo Error")
            return CommandResult.FAILURE

    def redo(self) -> CommandResult:
        """Insert the same rows again.

        Replays the original insertion instead of re-running ``execute()``, which would validate and prompt again and
        re-take the undo snapshot (#667).
        """
        if not rebind_live_dataset(self, "AddRowsCommand.redo"):
            return CommandResult.ABORTED
        if self.dataset is None or self.dataset.data is None or self.original_data is None:
            self.logger.warning("AddRowsCommand.redo: dataset '%s' was never changed by execute()", self.dataset_id)
            return CommandResult.ABORTED
        if len(self.dataset.data) != len(self.original_data):
            self.logger.warning(
                "AddRowsCommand.redo: dataset '%s' has %d rows, not the %d the rows were inserted into",
                self.dataset_id, len(self.dataset.data), len(self.original_data),
            )
            return CommandResult.ABORTED
        try:
            self.dataset.set_data(self._insert_rows_with_new_logic(self.dataset.data))
            self.emit_added()
            return CommandResult.SUCCESS
        except Exception:
            self.logger.exception("AddRowsCommand Redo Error")
            return CommandResult.FAILURE

    def emit_added(self) -> None:
        """Tell subscribers where the new rows were inserted."""
        self.app_state.event_bus.emit(DatasetOperationEvents.DATASET_ROW_ADDED, DatasetRowsAddedData(
            dataset_id=self.dataset_id,
            row_positions=self.final_insertion_positions
        ).to_dict())

    def emit_removed(self) -> None:
        """Tell subscribers which of the added rows were taken out again."""
        self.app_state.event_bus.emit(DatasetOperationEvents.DATASET_ROW_REMOVED, DatasetRowsRemovedData(
            dataset_id=self.dataset_id,
            row_positions=self.final_insertion_positions
        ).to_dict())

    @override
    def cleanup(self) -> None:
        """Release the original-data snapshot held for undo once this
        command is dropped from the stacks for good (see Command.cleanup)."""
        self.original_data = None
