"""
Pandas Table Model for efficient dataset display and editing.

This module provides a QAbstractTableModel implementation that directly
interfaces with pandas DataFrames for high-performance data display and editing.
"""

import logging
from collections.abc import Iterable
from typing import Any, override

import pandas as pd
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from pandaplot.commands.project.dataset.edit_command import EditCommand
from pandaplot.gui.components.tabs.dataset.pheader_view import formula_tooltip
from pandaplot.models.events.event_data import (
    DatasetColumnRenamedData,
    DatasetColumnsAddedData,
    DatasetColumnsRemovedData,
    DatasetRowsAddedData,
    DatasetRowsRemovedData,
)
from pandaplot.models.events.event_types import DatasetEvents, DatasetOperationEvents
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.utils.datetime import parse_timestamp_or_nat
from pandaplot.utils.pandas import convert_value


def _contiguous_runs(positions: Iterable[int]) -> list[tuple[int, int]]:
    """Group positions into ascending (first, last) runs of neighbours."""
    runs: list[tuple[int, int]] = []
    for position in sorted(set(positions)):
        if runs and position == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], position)
        else:
            runs.append((position, position))
    return runs


LIVE_FORMULA_CELL_TOOLTIP = "Computed by a live formula. Edit its source column to change this value."


class PandasTableModel(QAbstractTableModel):
    def __init__(self, app_context: AppContext, dataset: Dataset, parent=None):
        super().__init__(parent)
        self.logger = logging.getLogger(self.__class__.__name__)

        self.app_context = app_context
        self._dataset = dataset
        # (event_type, handler) pairs this model has subscribed, so
        # unsubscribe_all() can remove exactly these -- mirrors
        # WidgetExtension's own tracking, since this model isn't one (it's a
        # QAbstractTableModel, not a widget) but needs the same "unsubscribe
        # before this gets torn down" support unsubscribe_widget_tree() gives
        # actual WidgetExtension descendants.
        self._subscriptions: list[tuple[str, Any]] = []
        self.setup_event_subscriptions()
    
    @override
    def rowCount(self, parent: QModelIndex | None = None) -> int:
        """Return the number of rows in the DataFrame."""
        return len(self._dataset.data)

    @override
    def columnCount(self, parent: QModelIndex | None = None) -> int:
        """Return the number of columns in the DataFrame."""
        return len(self._dataset.data.columns)
    
    def _is_live_formula_column(self, column: int) -> bool:
        """Whether the column at ``column`` is derived data that can't be edited by hand (#154)."""
        columns = self._dataset.data.columns
        return 0 <= column < len(columns) and self._dataset.is_live_formula_column(str(columns[column]))

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        """
        Return data for the given index and role.
        
        Args:
            index: The model index
            role: The data role
            
        Returns:
            The data for the given index and role
        """
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            return LIVE_FORMULA_CELL_TOOLTIP if self._is_live_formula_column(index.column()) else None
        if index.row() >= self.rowCount() or index.column() >= self.columnCount():
            return None  # Asked between two runs of a removal; see on_remove_column_event.
        value = self._dataset.data.iloc[index.row(), index.column()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return "" if pd.isna(value) else str(value)
        return None
    
    def _is_for_other_dataset(self, event: dict) -> bool:
        """Whether ``event`` is about a dataset other than the one this model shows.

        Every open dataset tab's model subscribes to the same EventBus, so
        without this check a row or column change on one dataset would make
        every other tab announce inserts/removals for rows it doesn't have.
        """
        return event.get("dataset_id") != self._dataset.id

    def on_dataset_changed(self, event):
        if self._is_for_other_dataset(event):
            return
        self.logger.info("On dataset changed: start")
        start_index = self.index(event["start_index"][0], event["start_index"][1])
        end_index = self.index(event["end_index"][0], event["end_index"][1])
        self.dataChanged.emit(start_index, end_index, [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole])
        # The header's "fx" marker is painted from the formula registry, which
        # changes together with a column's values (a transform re-run as or off
        # a formula), and dataChanged only repaints cells.
        first_column, last_column = sorted((event["start_index"][1], event["end_index"][1]))
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, first_column, last_column)
        self.logger.info("On dataset changed: end")

    def on_add_column_event(self, event):
        if self._is_for_other_dataset(event):
            return
        self.logger.info("On add column event")
        event_data = DatasetColumnsAddedData.from_dict(event)
        # Positions are in the new layout, so inserting from the left puts each run in place.
        for first, last in _contiguous_runs(event_data.column_positions):
            self.beginInsertColumns(QModelIndex(), first, last)
            self.endInsertColumns()

    def on_remove_column_event(self, event):
        if self._is_for_other_dataset(event):
            return
        self.logger.info("On remove column event")
        event_data = DatasetColumnsRemovedData.from_dict(event)
        # Positions are in the old layout, so removing from the right keeps the others valid.
        # The data has already changed, so until the last run is announced the view has
        # sections past the end of the data; data() and headerData() return None for those.
        for first, last in reversed(_contiguous_runs(event_data.column_positions)):
            self.beginRemoveColumns(QModelIndex(), first, last)
            self.endRemoveColumns()

    def on_rename_column_event(self, event):
        if self._is_for_other_dataset(event):
            return
        self.logger.info("On rename column event")
        event_data = DatasetColumnRenamedData.from_dict(event)
        self.headerDataChanged.emit(
            Qt.Orientation.Horizontal, event_data.column_index, event_data.column_index)

    def on_add_row_event(self, event):
        if self._is_for_other_dataset(event):
            return
        self.logger.info("On add row event")
        event_data = DatasetRowsAddedData.from_dict(event)
        # Positions are in the new layout, so inserting from the top puts each run in place.
        for first, last in _contiguous_runs(event_data.row_positions):
            self.beginInsertRows(QModelIndex(), first, last)
            self.endInsertRows()
    
    def on_remove_row_event(self, event):
        if self._is_for_other_dataset(event):
            return
        self.logger.info("On remove row event")
        event_data = DatasetRowsRemovedData.from_dict(event)
        # Positions are in the old layout, so removing from the bottom keeps the others valid.
        for first, last in reversed(_contiguous_runs(event_data.row_positions)):
            self.beginRemoveRows(QModelIndex(), first, last)
            self.endRemoveRows()

    def setup_event_subscriptions(self):
        subscriptions = (
            (DatasetEvents.DATASET_DATA_CHANGED, self.on_dataset_changed),
            (DatasetOperationEvents.DATASET_COLUMN_ADDED, self.on_add_column_event),
            (DatasetOperationEvents.DATASET_COLUMN_REMOVED, self.on_remove_column_event),
            (DatasetOperationEvents.DATASET_COLUMN_RENAMED, self.on_rename_column_event),
            (DatasetOperationEvents.DATASET_ROW_ADDED, self.on_add_row_event),
            (DatasetOperationEvents.DATASET_ROW_REMOVED, self.on_remove_row_event),
        )
        for event_type, handler in subscriptions:
            self.app_context.event_bus.subscribe(event_type, handler)
            self._subscriptions.append((event_type, handler))

    def unsubscribe_all(self) -> None:
        """Unsubscribe from every event this model subscribed to in
        setup_event_subscriptions(). Called by unsubscribe_widget_tree() when
        the owning tab (e.g. DatasetTab) is torn down -- without this, a
        dataset event firing after the tab closes would still invoke this
        model's handlers (dataChanged.emit() etc.) against a model whose
        owning view/tab may already be gone."""
        for event_type, handler in self._subscriptions:
            self.app_context.event_bus.unsubscribe(event_type, handler)
        self._subscriptions.clear()

    def column_dtype(self, column: int) -> Any:
        """Return the current dtype, including changes after import/undo."""
        return self._dataset.data.dtypes.iloc[column]

    def _datetime_value(self, value: Any, dtype: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()) or pd.isna(value):
            return pd.NaT
        timestamp = parse_timestamp_or_nat(value)
        if pd.isna(timestamp):
            raise ValueError(f"Invalid date/time value: {value!r}")
        timezone = getattr(dtype, "tz", None)
        if timezone is not None:
            if timestamp.tzinfo is None:
                return timestamp.tz_localize(timezone, ambiguous="raise", nonexistent="raise")
            return timestamp.tz_convert(timezone)
        if timestamp.tzinfo is not None:
            raise ValueError("A timezone-aware value cannot be entered in a naive datetime column")
        return timestamp

    def setData(self, index: QModelIndex, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        """
        Set data for the given index.
        
        Args:
            index: The model index
            value: The new value
            role: The data role
            
        Returns:
            True if the data was set successfully
        """
        if not index.isValid():
            self.logger.debug("setData failed - invalid index")
            return False
            
        if role != Qt.ItemDataRole.EditRole:
            self.logger.debug("setData failed - wrong role: %s", role)
            return False
        
        row = index.row()
        col = index.column()
        if self._is_live_formula_column(col):
            self.logger.debug("setData refused - column %s is a live formula column", col)
            return False
        dtype = self.column_dtype(col)
        if pd.api.types.is_datetime64_any_dtype(dtype):
            try:
                converted_value = self._datetime_value(value, dtype)
                # Validate the column's actual unit/range before dispatching
                # an undoable mutation (e.g. datetime64[ns] has finite bounds).
                pd.array([converted_value], dtype=dtype)
            except (ValueError, TypeError, OverflowError):
                return False
            old_value = self._dataset.data.iloc[row, col]
            if (pd.isna(old_value) and pd.isna(converted_value)) or old_value == converted_value:
                return True
        else:
            converted_value = convert_value(value, dtype)
        #self._dataset.data.iloc[row, col] = converted_value
        editCommand = EditCommand(self.app_context, self._dataset.id, (row, col,), self._dataset.data.iloc[row, col], converted_value)
        return self.app_context.command_executor.execute_command(editCommand)
    
    def headerData(self, section: int, orientation: Qt.Orientation, 
                   role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        """
        Return header data for the given section and orientation.
        
        Args:
            section: The section number
            orientation: Horizontal or vertical orientation
            role: The data role
            
        Returns:
            The header data
        """
        if orientation == Qt.Orientation.Horizontal and section >= self.columnCount():
            return None  # Asked between two runs of a removal; see on_remove_column_event.

        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.ToolTipRole:
            # Explains the "fx" / "fx live" marker PHeaderView paints (#154).
            return formula_tooltip(self._dataset, str(self._dataset.data.columns[section]))

        if role != Qt.ItemDataRole.DisplayRole:
            return None

        if orientation == Qt.Orientation.Horizontal:
            return str(self._dataset.data.columns[section])
        else:
            return str(section + 1)  # 1-based row numbers like Excel
    
    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        """
        Return the flags for the given index.
        
        Args:
            index: The model index
            
        Returns:
            The item flags
        """
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        
        # Cells are selectable, enabled, and editable (Excel-like) -- except in
        # a live formula column, whose values follow from its source columns.
        flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        if not self._is_live_formula_column(index.column()):
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags