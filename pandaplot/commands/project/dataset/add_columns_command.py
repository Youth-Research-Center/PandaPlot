"""
Command to add multiple columns to a dataset at once.
"""

from enum import Enum
from typing import Any, Literal, override

import pandas as pd

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.dataset.column_identity import keep_created_column_ids
from pandaplot.commands.project.dataset.live_dataset import rebind_live_dataset
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_data import DatasetColumnsAddedData, DatasetColumnsRemovedData
from pandaplot.models.events.event_types import DatasetOperationEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.state import AppContext, AppState


class InsertionSide(Enum):
    """Enum for specifying where to insert columns relative to reference positions."""
    LEFT = "left"
    RIGHT = "right"


class AddColumnsCommand(Command):
    """
    Command to add multiple columns to an existing dataset.
    
    Supports adding columns to the left or right of specified reference positions.
    When multiple columns are added at the same reference position, they are inserted consecutively.
    """

    def __init__(self, app_context: AppContext, dataset_id: str, column_names: list[str],
                 reference_positions: list[int],
                 side: Literal["left", "right"] = "right",
                 default_values: list[Any] | None = None):
        """
        Initialize the AddColumnsCommand.
        
        Args:
            app_context: Application context
            dataset_id: ID of the target dataset
            column_names: Names of columns to add
            reference_positions: Positions of existing columns to insert relative to
            side: Whether to insert 'left' or 'right' of reference positions
            default_values: Optional default values for new columns
        """
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.dataset_id = dataset_id
        self.column_names = column_names
        self.reference_positions = reference_positions
        self.side = InsertionSide(side)
        self.default_values = default_values or [None] * len(column_names)

        # Store state for undo
        self.original_data = None
        self.project = None
        self.dataset = None
        self.final_insertion_positions = []  # Store actual positions where columns were inserted
        # Ids the added columns got on the first execute(), given back on redo() (#667).
        self._added_column_ids: dict[str, str] = {}

    @override
    def execute(self) -> CommandResult:
        """Execute the add multiple columns command."""
        try:
            self.logger.info(f"Executing AddColumnsCommand: adding {len(self.column_names)} columns {self.side.value}")

            # Validate input
            if not self.column_names:
                self.logger.warning("AddColumnsCommand.execute: no column names provided")
                self.ui_controller.show_warning_message(
                    "Add Columns",
                    "No column names provided."
                )
                return CommandResult.FAILURE

            if len(self.column_names) != len(self.reference_positions):
                self.logger.warning(
                    "AddColumnsCommand.execute: %d column names but %d reference positions",
                    len(self.column_names), len(self.reference_positions),
                )
                self.ui_controller.show_warning_message(
                    "Add Columns",
                    "Number of column names must match number of reference positions."
                )
                return CommandResult.FAILURE

            # Check if we have a project loaded
            if not self.app_state.has_project:
                self.logger.warning("AddColumnsCommand.execute: no project is currently loaded")
                self.ui_controller.show_warning_message(
                    "Add Columns",
                    "Please open or create a project first."
                )
                return CommandResult.FAILURE

            self.project = get_current_project(self.app_context)
            if not self.project:
                self.logger.warning("AddColumnsCommand.execute: has_project is True but current_project is None")
                return CommandResult.FAILURE

            # Find the dataset
            found_item = self.project.find_item(self.dataset_id)
            if not found_item:
                self.logger.warning(
                    "AddColumnsCommand.execute: dataset '%s' not found", self.dataset_id,
                )
                self.ui_controller.show_error_message(
                    "Add Columns",
                    f"Dataset with ID '{self.dataset_id}' not found."
                )
                return CommandResult.FAILURE

            if not isinstance(found_item, Dataset):
                self.logger.warning(
                    "AddColumnsCommand.execute: item '%s' is not a Dataset (got %s)",
                    self.dataset_id, type(found_item).__name__,
                )
                self.ui_controller.show_error_message(
                    "Add Columns",
                    "Selected item is not a dataset."
                )
                return CommandResult.FAILURE

            self.dataset = found_item

            # Get current data
            if self.dataset.data is None or self.dataset.data.empty:
                self.logger.warning(
                    "AddColumnsCommand.execute: dataset '%s' has no data (empty dataset)", self.dataset_id,
                )
                self.ui_controller.show_warning_message(
                    "Add Columns",
                    "Cannot add columns to empty dataset."
                )
                return CommandResult.FAILURE

            # Store original data for undo
            self.original_data = self.dataset.data.copy()

            # Validate reference positions
            num_cols = len(self.dataset.data.columns)
            for i, pos in enumerate(self.reference_positions):
                if pos < 0 or pos >= num_cols:
                    self.logger.warning(
                        "AddColumnsCommand.execute: reference position %s for column '%s' out of bounds (0-%d)",
                        pos, self.column_names[i], num_cols - 1,
                    )
                    self.ui_controller.show_error_message(
                        "Add Columns",
                        f"Reference position {pos} for column '{self.column_names[i]}' is out of bounds (0-{num_cols-1})."
                    )
                    return CommandResult.FAILURE

            # Check for duplicate column names
            existing_columns = set(self.dataset.data.columns)
            duplicate_columns = [name for name in self.column_names if name in existing_columns]
            if duplicate_columns:
                self.logger.warning(
                    "AddColumnsCommand.execute: columns already exist in dataset '%s': %s",
                    self.dataset_id, duplicate_columns,
                )
                self.ui_controller.show_warning_message(
                    "Add Columns",
                    f"The following columns already exist: {', '.join(duplicate_columns)}"
                )
                return CommandResult.FAILURE

            # Check for duplicate names within the new columns
            if len(set(self.column_names)) != len(self.column_names):
                self.logger.warning(
                    "AddColumnsCommand.execute: duplicate column names in input: %s", self.column_names,
                )
                self.ui_controller.show_warning_message(
                    "Add Columns",
                    "Duplicate column names found in the list of new columns."
                )
                return CommandResult.FAILURE

            # Insert columns using the new logic
            new_data = self._insert_columns_with_new_logic(self.dataset.data)

            # Update dataset
            self.dataset.set_data(new_data)
            self._added_column_ids = keep_created_column_ids(self.dataset, self.column_names, {})
            self._emit_columns_added()

            self.logger.info(f"Added {len(self.column_names)} columns to dataset '{self.dataset.name}' (ID: {self.dataset_id})")
            return CommandResult.SUCCESS

        except Exception as e:
            self.logger.exception("AddColumnsCommand Error")
            self.ui_controller.show_error_message("Add Columns Error", "Couldn't add the columns.", error=e)
            return CommandResult.FAILURE

    def _insert_columns_with_new_logic(self, data: pd.DataFrame) -> pd.DataFrame:
        """
        Insert columns using the new intuitive logic.
        
        Groups consecutive reference positions and inserts corresponding columns
        after each group. Non-consecutive positions get individual insertions.
        
        Returns:
            New DataFrame with columns inserted
        """
        # Start with a copy of the current data
        result_data = data.copy()
        self.final_insertion_positions = []

        # Group consecutive positions
        consecutive_groups = self._group_consecutive_positions()

        # Process groups from right to left to avoid position shifts
        columns_before = sum(len(group) for group in consecutive_groups)
        for group in reversed(consecutive_groups):
            group_positions = [item[0] for item in group]
            group_columns = [item[1] for item in group]
            group_defaults = [item[2] for item in group]
            group_indices = [item[3] for item in group]

            # Calculate insertion position for this group
            if self.side == InsertionSide.LEFT:
                # Insert before the first position in the group
                insertion_pos = min(group_positions)
            else:  # RIGHT
                # Insert after the last position in the group
                insertion_pos = max(group_positions) + 1

            # Insert all columns for this group as a block
            result_data = self._insert_column_block(result_data, insertion_pos, group_columns, group_defaults)

            # Track final positions for this group, shifted by the columns still to be inserted before it
            columns_before -= len(group)
            for i, original_idx in enumerate(group_indices):
                self.final_insertion_positions.append((insertion_pos + columns_before + i, original_idx))

        # Sort final positions by original index to match the order of input column names
        self.final_insertion_positions.sort(key=lambda x: x[1])
        self.final_insertion_positions = [pos for pos, _ in self.final_insertion_positions]

        return result_data

    def _group_consecutive_positions(self):
        """
        Group consecutive reference positions with their corresponding column data.
        
        Returns:
            List of groups, where each group contains consecutive positions
        """
        # Create list of (reference_position, column_name, default_value, original_index)
        items = list(zip(self.reference_positions, self.column_names, self.default_values, range(len(self.column_names)), strict=False))

        # Sort by reference position
        items.sort(key=lambda x: x[0])

        if not items:
            return []

        groups = []
        current_group = [items[0]]

        for i in range(1, len(items)):
            current_pos = items[i][0]
            prev_pos = items[i-1][0]

            # If positions are consecutive, add to current group
            if current_pos == prev_pos + 1:
                current_group.append(items[i])
            else:
                # Start a new group
                groups.append(current_group)
                current_group = [items[i]]

        # Don't forget the last group
        groups.append(current_group)

        return groups

    def _insert_column_block(self, data: pd.DataFrame, position: int, column_names: list[str], default_values: list[Any]) -> pd.DataFrame:
        """
        Insert multiple columns as a block at the specified position.

        Args:
            data: DataFrame to insert into
            position: Position to insert at (0-based)
            column_names: Names of the new columns
            default_values: Default values for the new columns

        Returns:
            New DataFrame with the columns inserted
        """
        # Clamp position to valid range
        position = max(0, min(position, len(data.columns)))

        # Prepare new columns data
        new_columns_data = {}
        num_rows = len(data)

        for col_name, default_val in zip(column_names, default_values, strict=False):
            if default_val is None:
                # No explicit value given: new columns default to float64/0.0.
                new_columns_data[col_name] = pd.Series(
                    [0.0] * num_rows, name=col_name, index=data.index, dtype="float64"
                )
            elif isinstance(default_val, (int, float)):
                new_columns_data[col_name] = pd.Series([default_val] * num_rows, name=col_name, index=data.index)
            else:
                new_columns_data[col_name] = pd.Series([str(default_val)] * num_rows, name=col_name, index=data.index)

        if position >= len(data.columns):
            # Append at end
            new_df = pd.DataFrame(new_columns_data, index=data.index)
            result = pd.concat([data, new_df], axis=1)
        else:
            # Insert at specific position using pd.concat to avoid fragmentation
            columns = list(data.columns)

            # Split into before and after
            before_cols = columns[:position]
            after_cols = columns[position:]

            # Create DataFrames
            before_df = data[before_cols] if before_cols else pd.DataFrame(index=data.index)
            after_df = data[after_cols] if after_cols else pd.DataFrame(index=data.index)
            new_df = pd.DataFrame(new_columns_data, index=data.index)

            # Concatenate all parts at once to avoid fragmentation
            result = pd.concat([before_df, new_df, after_df], axis=1)

        return result

    def undo(self) -> CommandResult:
        """Undo the add columns command."""
        if not rebind_live_dataset(self, "AddColumnsCommand.undo"):
            return CommandResult.ABORTED
        try:
            if self.dataset and self.original_data is not None:
                # Restore original data
                self.dataset.set_data(self.original_data.copy())

                # Emit event
                self.app_state.event_bus.emit(DatasetOperationEvents.DATASET_COLUMN_REMOVED, DatasetColumnsRemovedData(
                    dataset_id=self.dataset_id,
                    column_positions=self.final_insertion_positions
                ).to_dict())

                self.logger.info(f"Undid adding {len(self.column_names)} columns to dataset '{self.dataset.name}'")
                return CommandResult.SUCCESS

            self.logger.warning(
                "AddColumnsCommand.undo: cannot undo for dataset '%s' (dataset found=%s, original_data set=%s)",
                self.dataset_id, self.dataset is not None, self.original_data is not None,
            )
            return CommandResult.FAILURE
        except Exception:
            self.logger.exception("AddColumnsCommand Undo Error")
            return CommandResult.FAILURE

    def redo(self) -> CommandResult:
        """Insert the same columns again, with the ids they got the first time.

        Replays the original insertion instead of re-running ``execute()``, which would validate and prompt again,
        re-take the undo snapshot and give the columns new ids that later commands do not reference (#667).
        """
        if not rebind_live_dataset(self, "AddColumnsCommand.redo"):
            return CommandResult.ABORTED
        if self.dataset is None or self.dataset.data is None or self.original_data is None:
            self.logger.warning("AddColumnsCommand.redo: dataset '%s' was never changed by execute()", self.dataset_id)
            return CommandResult.ABORTED
        clashing = [name for name in self.column_names if name in self.dataset.data.columns]
        if clashing:
            self.logger.warning(
                "AddColumnsCommand.redo: dataset '%s' already has columns %s; not adding them again",
                self.dataset_id, clashing,
            )
            return CommandResult.ABORTED
        taken_ids = [cid for cid in self._added_column_ids.values() if cid in self.dataset.column_ids]
        if taken_ids:
            self.logger.warning("AddColumnsCommand.redo: column ids %s are already in use", taken_ids)
            return CommandResult.ABORTED
        try:
            self.dataset.set_data(self._insert_columns_with_new_logic(self.dataset.data))
            keep_created_column_ids(self.dataset, self.column_names, self._added_column_ids)
            self._emit_columns_added()
            return CommandResult.SUCCESS
        except Exception:
            self.logger.exception("AddColumnsCommand Redo Error")
            return CommandResult.FAILURE

    def _emit_columns_added(self) -> None:
        """Tell subscribers where the new columns were inserted."""
        self.app_state.event_bus.emit(DatasetOperationEvents.DATASET_COLUMN_ADDED, DatasetColumnsAddedData(
            dataset_id=self.dataset_id,
            column_positions=self.final_insertion_positions
        ).to_dict())

    @override
    def cleanup(self) -> None:
        """Release the original-data snapshot held for undo once this
        command is dropped from the stacks for good (see Command.cleanup)."""
        self.original_data = None
