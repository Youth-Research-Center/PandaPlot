import json
import logging
from collections.abc import Hashable
from io import StringIO
from typing import Any, override
from zipfile import ZipFile

import numpy as np
import pandas as pd

from pandaplot.models.project.items.dataset import Dataset
from pandaplot.storage.item_data_manager import ItemDataManager


def _json_safe_scalar(value: Any) -> Any:
    """Convert a single category/interval-bound value into a JSON-serializable form."""
    if pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return value


def _serialize_categorical_dtype(dtype: pd.CategoricalDtype) -> dict[str, Any]:
    """Capture enough of a CategoricalDtype to reconstruct it exactly on load.

    `str(dtype)` collapses to the literal string "category", discarding both
    the `ordered` flag and the categories themselves. For a `cut`/`qcut`
    column (whitelisted transform functions, see #208) the categories are
    ordered `pd.Interval`s -- re-deriving them from the CSV text alone would
    mean re-parsing interval strings and would still lose `ordered=True`.
    """
    categories = dtype.categories
    if isinstance(categories, pd.IntervalIndex):
        return {
            "kind": "interval",
            "ordered": bool(dtype.ordered),
            "closed": categories.closed,
            "subtype": str(categories.dtype.subtype),
            "left": [_json_safe_scalar(v) for v in categories.left],
            "right": [_json_safe_scalar(v) for v in categories.right],
        }
    return {
        "kind": "value",
        "ordered": bool(dtype.ordered),
        "subtype": str(categories.dtype),
        "categories": [_json_safe_scalar(v) for v in categories],
    }


def _json_cell(value: Any) -> str | int | float | bool | None:
    """Return a cell as a JSON scalar; missing values become None.

    Raises:
        TypeError: If the value has no exact JSON form.
    """
    if pd.api.types.is_scalar(value):
        if pd.isna(value):
            return None
        # .item() turns a nanosecond numpy datetime or timedelta into a plain int.
        if not isinstance(value, np.datetime64 | np.timedelta64):
            scalar = value.item() if isinstance(value, np.generic) else value
            if type(scalar) in (str, int, float, bool):
                return scalar
    raise TypeError(f"A {type(value).__name__} value cannot be stored exactly")


def _csv_loses_text(value: object) -> bool:
    """Return whether CSV reads this text back changed: "" reads as missing and a NUL truncates the cell."""
    return isinstance(value, str) and (value == "" or "\x00" in value)


def _column_cells(column: pd.Series) -> list[str | int | float | bool | None] | None:
    """Return the cells of a column its CSV text cannot represent, or None when the CSV is enough.

    Raises:
        TypeError: If the column needs its cells but holds a value with no exact JSON form.
    """
    dtype = column.dtype
    if isinstance(dtype, pd.CategoricalDtype):
        ambiguous = any(_csv_loses_text(category) for category in dtype.categories)
    elif isinstance(dtype, pd.StringDtype):
        ambiguous = bool(column.eq("").any() or column.str.contains("\x00", regex=False).any())
    else:
        ambiguous = dtype == object
    return [_json_cell(value) for value in column] if ambiguous else None


_TEXT_DTYPES = frozenset({"str", "string", "Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64"})
"""Saved dtypes whose columns are read as text, so that nothing is inferred before the cast."""


def _read_header(csv_text: str) -> pd.Index:
    """Return the column labels pandas reads from ``csv_text`` (duplicates and blanks renamed)."""
    return pd.read_csv(StringIO(csv_text), nrows=0, skip_blank_lines=False).columns


def _read_columns(csv_text: str, column_count: int, dtypes: dict[Hashable, type],
                  positions: list[int] | None = None) -> pd.DataFrame:
    """Read the data rows of ``csv_text`` into columns named by position.

    Only an empty field is missing: "NA", "nan" and "None" are text. A blank line is a row, because a one-column
    dataset writes a whitespace-only cell as one.
    """
    return pd.read_csv(
        StringIO(csv_text), header=0, names=range(column_count), usecols=positions, dtype=dtypes,
        keep_default_na=False, na_values=[""], float_precision="round_trip", skip_blank_lines=False,
    )


def _same_text(inferred: pd.Series, text: pd.Series) -> bool:
    """Return whether writing ``inferred`` would give back exactly the CSV text it was read from."""
    present = text.notna().to_numpy()
    if not np.array_equal(inferred.notna().to_numpy(), present):
        return False
    return bool((inferred[present].astype(str).to_numpy() == text[present].to_numpy()).all())


def _check_cast_keeps_values(column: pd.Series, dtype: Any) -> None:
    """Reject the casts that change values without raising: anything to bool, and fractions to integers.

    Raises:
        ValueError: If casting ``column`` to ``dtype`` would change a value.
    """
    if pd.api.types.is_bool_dtype(dtype):
        nullable = isinstance(dtype, pd.BooleanDtype)
        if not all(isinstance(value, bool | np.bool_) or (nullable and pd.isna(value)) for value in column):
            raise ValueError("not every value is True or False")
    elif pd.api.types.is_integer_dtype(dtype) and pd.api.types.is_float_dtype(column.dtype):
        if (column.dropna() % 1 != 0).any():
            raise ValueError("not every value is a whole number")


def _restore_scalar_index(values: list[Any], subtype: str) -> pd.Index:
    if subtype.startswith("datetime64"):
        dtype = pd.api.types.pandas_dtype(subtype)
        parsed = pd.to_datetime(pd.Index(values), utc=True, format="ISO8601")
        parsed = parsed.tz_convert(dtype.tz) if isinstance(dtype, pd.DatetimeTZDtype) else parsed.tz_localize(None)
        return parsed.astype(dtype)
    try:
        return pd.Index(values, dtype=subtype)
    except (TypeError, ValueError):
        return pd.Index(values)


class DatasetDataManager(ItemDataManager[Dataset]):
    def __init__(self):
        self.logger = logging.getLogger(self.__class__.__name__)

    @override
    def save(self, item: Dataset, zip_file: ZipFile, path_in_zip: str) -> None:
        """
        Save dataset metadata as JSON and data as CSV.
        path_in_zip should be without extension, e.g. 'items/<id>'
        """
        self.logger.debug("Saving dataset '%s' (ID: %s) to path: %s", item.name, item.id, path_in_zip)

        try:
            # Save DataFrame as CSV if data exists
            column_dtypes: dict[str, str] = {}
            column_categoricals: dict[str, dict[str, Any]] = {}
            column_cells: dict[str, list[str | int | float | bool | None]] = {}
            if item.data is not None:
                csv_path = f"{path_in_zip}.csv"
                self.logger.debug("Saving dataset data to CSV: %s (shape: %s)", csv_path, item.data.shape)
                csv_data = item.data.to_csv(index=False)
                zip_file.writestr(csv_path, csv_data)
                # CSV has no type system, so plain re-import (pd.read_csv)
                # loses any dtype pandas can't round-trip through text --
                # notably datetime64 and category, both routinely produced
                # by transform expressions (to_datetime/cut/qcut are
                # whitelisted transform functions). Persist the dtype each
                # column had so load() can restore it. See #208.
                labels = list(item.data.columns)
                if labels:
                    # Key by the labels load() will read, which differ for duplicate and blank ones.
                    header = _read_header(csv_data)
                    if len(header) == len(labels):
                        labels = list(header)
                for position, label in enumerate(labels):
                    column = item.data.iloc[:, position]
                    column_dtypes[str(label)] = str(column.dtype)
                    if isinstance(column.dtype, pd.CategoricalDtype):
                        column_categoricals[str(label)] = _serialize_categorical_dtype(column.dtype)
                    # Where the CSV text is ambiguous (mixed types, empty
                    # strings), the cells themselves are stored too. See #643.
                    try:
                        cells = _column_cells(column)
                    except TypeError as error:
                        self.logger.warning("Column '%s' of dataset '%s' is saved as text only: %s", label, item.name, error)
                        continue
                    if cells is not None:
                        column_cells[str(position)] = cells
            else:
                self.logger.debug("Dataset '%s' has no data to save", item.name)

            # Prepare metadata (excluding the actual DataFrame)
            metadata = {
                "id": item.id,
                "name": item.name,
                "parent_id": item.parent_id,
                "created_at": item.created_at,
                "modified_at": item.modified_at,
                "metadata": item.metadata,
                "source_file": item.source_file,
                "has_data": item.data is not None,
                "column_ids": dict(item.column_ids),
                "column_roles": {column_id: role.value for column_id, role in item.column_roles.items()},
                "column_measurement_groups": dict(item.column_measurement_groups),
                "column_dtypes": column_dtypes,
                "column_categoricals": column_categoricals,
                "column_cells": column_cells,
                # The expression behind each formula column (#154) -- without
                # this, a reopened project only has the values one transform
                # run produced and could never recompute them.
                "formula_columns": item.formula_columns_dict(),
            }

            self.logger.debug("Saving dataset metadata for '%s'", item.name)
        except Exception:
            self.logger.exception("Failed to save dataset '%s' (ID: %s)", item.name, item.id)
            raise

        # Save metadata as JSON
        json_path = f"{path_in_zip}.json"
        self.logger.debug("Saving dataset metadata to: %s", json_path)
        zip_file.writestr(json_path, json.dumps(metadata, indent=2))
        self.logger.info("Successfully saved dataset '%s' (ID: %s)", item.name, item.id)

    @override
    def load(self, item_class: type[Dataset], zip_file: ZipFile, path_in_zip: str, schema_version: int) -> Dataset:
        """
        Load dataset from CSV data + metadata JSON.
        path_in_zip is without extension.
        """
        self.logger.debug("Loading dataset from path: %s", path_in_zip)

        try:
            # Read metadata
            json_path = f"{path_in_zip}.json"
            self.logger.debug("Reading dataset metadata from: %s", json_path)
            metadata = json.loads(zip_file.read(json_path).decode("utf-8"))

            dataset_name = metadata.get("name", "Unknown")
            dataset_id = metadata.get("id", "Unknown")

            # Read CSV data if it exists
            data = None
            if metadata.get("has_data", False):
                csv_content = None
                try:
                    csv_path = f"{path_in_zip}.csv"
                    self.logger.debug("Reading dataset data from: %s", csv_path)
                    csv_content = zip_file.read(csv_path).decode("utf-8")
                except KeyError:
                    # CSV file doesn't exist, data will be None
                    self.logger.warning("CSV file not found for dataset '%s', data will be None", dataset_name)
                if csv_content is not None:
                    data = self._read_frame(
                        csv_content,
                        metadata.get("column_dtypes"),
                        metadata.get("column_categoricals"),
                        metadata.get("column_cells"),
                    )
                    self.logger.debug("Loaded dataset data with shape: %s", data.shape)
            else:
                self.logger.debug("Dataset '%s' has no data to load", dataset_name)

            # Reconstruct dataset
            self.logger.debug("Reconstructing dataset object for '%s'", dataset_name)
            dataset = item_class(
                id=dataset_id,
                name=dataset_name,
                data=data,
                source_file=metadata.get("source_file")
            )
            dataset.created_at = metadata.get("created_at") or dataset.created_at
            dataset.modified_at = metadata.get("modified_at") or dataset.created_at
            dataset.metadata = metadata.get("metadata", {})

            # Restore the saved column-id registry so column ids stay stable
            # across save/load (chart series reference columns by these ids).
            # Only ids whose names still match the loaded data are kept; any
            # drift is reconciled by name, matching _sync_column_ids.
            saved_column_ids = metadata.get("column_ids")
            if saved_column_ids:
                from collections import OrderedDict
                current_names = [str(c) for c in dataset.data.columns] if dataset.data is not None else []
                name_to_saved_id = {name: cid for cid, name in saved_column_ids.items()}
                restored: OrderedDict[str, str] = OrderedDict()
                for name in current_names:
                    cid = name_to_saved_id.get(name)
                    if cid is not None:
                        restored[cid] = name
                    else:
                        # New/unmatched column keeps the fresh id __init__ assigned.
                        existing_id = dataset.column_id(name)
                        if existing_id is not None:
                            restored[existing_id] = name
                dataset.column_ids = restored
            dataset._restore_column_roles(metadata.get("column_roles"))
            dataset._restore_column_measurement_groups(metadata.get("column_measurement_groups"))

            # After the id registry is reconciled, so specs for columns that
            # didn't survive the round trip are dropped rather than dangling.
            dataset.load_formula_columns(metadata.get("formula_columns"))

            self.logger.info("Successfully loaded dataset '%s' (ID: %s)", dataset_name, dataset_id)
            return dataset

        except Exception:
            self.logger.exception("Failed to load dataset from %s", path_in_zip)
            raise

    def _read_frame(self, csv_text: str, column_dtypes: object, column_categoricals: object,
                    column_cells: object) -> pd.DataFrame:
        """Rebuild a dataset's DataFrame from its CSV text and the types saved beside it.

        Columns are handled by position. Wherever the saved information is missing, damaged or does not fit the
        CSV, the column keeps the CSV text and a warning is logged, so that no value is lost.

        Args:
            csv_text: The CSV entry, header included.
            column_dtypes: The saved ``column_dtypes`` (label -> dtype name), if any.
            column_categoricals: The saved ``column_categoricals`` (label -> categories), if any.
            column_cells: The saved ``column_cells`` (position -> cells), absent in files before schema 9.

        Returns:
            The restored DataFrame.
        """
        if not csv_text.strip("\r\n"):
            return pd.DataFrame()
        header = _read_header(csv_text)
        dtypes = self._saved_mapping(column_dtypes, "column_dtypes")
        categoricals = self._saved_mapping(column_categoricals, "column_categoricals")
        cells = self._saved_cells(column_cells, len(header))

        saved = [dtype if isinstance(dtype := dtypes.get(str(label)), str) else None for label in header]
        infos = [info if isinstance(info := categoricals.get(str(label)), dict) else None for label in header]
        as_text: dict[Hashable, type] = {
            position: str
            for position, dtype in enumerate(saved)
            if position in cells or dtype in _TEXT_DTYPES or (dtype == "category" and infos[position])
        }
        data = _read_columns(csv_text, len(header), as_text)
        self._keep_text_that_inference_changes(csv_text, data, [
            position
            for position, dtype in enumerate(saved)
            if position not in as_text and dtype in (None, "object", "category")
        ])

        for position, values in cells.items():
            if len(values) != len(data):
                self.logger.warning(
                    "Ignoring column_cells for column '%s': %d cells for %d rows", header[position], len(values), len(data),
                )
                continue
            values = [np.nan if value is None else value for value in values]
            data[position] = pd.Series(values, index=data.index, dtype=object)

        for position, dtype_str in enumerate(saved):
            if dtype_str is None or dtype_str == str(data[position].dtype):
                continue
            try:
                data[position] = self._restore_column(data[position], dtype_str, infos[position])
            except (AttributeError, ValueError, TypeError, OverflowError) as error:
                self.logger.warning(
                    "Could not restore dtype '%s' for column '%s': %s", dtype_str, header[position], error,
                )

        data.columns = header
        return data

    def _saved_mapping(self, value: object, key: str) -> dict[str, Any]:
        """Return a saved per-column mapping, or an empty one when it is missing or damaged."""
        if isinstance(value, dict):
            return value
        if value is not None:
            self.logger.warning("Ignoring %s: it is not a mapping", key)
        return {}

    def _saved_cells(self, value: object, column_count: int) -> dict[int, list[Any]]:
        """Return the usable entries of ``column_cells``, keyed by column position."""
        positions = {str(position): position for position in range(column_count)}
        usable: dict[int, list[Any]] = {}
        for key, cells in self._saved_mapping(value, "column_cells").items():
            if (key in positions and isinstance(cells, list)
                    and all(cell is None or isinstance(cell, str | int | float) for cell in cells)):
                usable[positions[key]] = cells
            else:
                self.logger.warning("Ignoring column_cells entry '%s': not a list of cells of an existing column", key)
        return usable

    def _keep_text_that_inference_changes(self, csv_text: str, data: pd.DataFrame, positions: list[int]) -> None:
        """Replace inferred columns with their CSV text where the inferred values do not spell it.

        For columns with no usable saved type: "object" columns of files without ``column_cells`` (builds on
        pandas 2 saved text that way), and files from before dtypes were saved. "007" read as the number 7
        would otherwise be saved as "7".
        """
        positions = [position for position in positions if not isinstance(data[position].dtype, pd.StringDtype)]
        if not positions:
            return
        dtypes: dict[Hashable, type] = dict.fromkeys(positions, str)
        text = _read_columns(csv_text, len(data.columns), dtypes, positions)
        for position in positions:
            if not _same_text(data[position], text[position]):
                data[position] = text[position]

    def _restore_column(self, column: pd.Series, dtype_str: str, categorical: dict[str, Any] | None) -> pd.Series | pd.Categorical:
        """Cast one column back to the dtype it had at save time.

        `pd.read_csv` re-infers a column from plain text, which loses any
        dtype it can't recover on its own -- notably datetime64 (reads back
        as a string column) and category (reads back as its underlying value
        type). Both are routinely produced by transform expressions
        (`to_datetime`/`cut`/`qcut` are whitelisted transform functions). See
        #208.

        Raises:
            ValueError, TypeError, OverflowError: If the values no longer fit the dtype (e.g. a hand-edited CSV).
        """
        if dtype_str == "category":
            # Without categorical metadata (a file saved before it was tracked), categorize the values as read.
            return self._restore_categorical_column(column, categorical) if categorical else column.astype("category")
        dtype = pd.api.types.pandas_dtype(dtype_str)
        if dtype_str.startswith("datetime64"):
            # ISO8601 rather than a format inferred from the first cell: to_csv can vary it from chunk to chunk.
            if isinstance(dtype, pd.DatetimeTZDtype):
                return pd.to_datetime(column, utc=True, format="ISO8601").dt.tz_convert(dtype.tz).astype(dtype)
            return pd.to_datetime(column, format="ISO8601").astype(dtype)
        _check_cast_keeps_values(column, dtype)
        return column.astype(dtype)

    def _restore_categorical_column(self, series: pd.Series, info: dict[str, Any]) -> pd.Categorical:
        """Reconstruct the exact categories and `ordered` flag from saved metadata.

        The CSV round trip only gives back each cell's text, so cells are
        mapped back to their original category by matching that text against
        the category's own text (datetimes by value) rather than treating the
        text itself as the category (which is what a plain
        `astype("category")` does, and is how this silently dropped ordered
        `Interval` categories from `cut`/`qcut`).

        Raises:
            ValueError: If a cell matches no category, or two categories have the same text.
        """
        ordered = bool(info.get("ordered", False))
        subtype = info.get("subtype", "object")
        if info.get("kind") == "interval":
            closed = info.get("closed", "right")
            subtype = info.get("subtype", "float64")
            lefts = _restore_scalar_index(info.get("left", []), subtype)
            rights = _restore_scalar_index(info.get("right", []), subtype)
            categories: pd.Index = pd.IntervalIndex.from_arrays(lefts, rights, closed=closed)
        else:
            categories = _restore_scalar_index(info.get("categories", []), subtype)

        present = series.notna().to_numpy()
        if isinstance(categories, pd.DatetimeIndex):
            keys = categories.tz_localize("UTC") if categories.tz is None else categories.tz_convert("UTC")
            cells = pd.DatetimeIndex(pd.to_datetime(series[present], utc=True, format="ISO8601"))
            found = keys.get_indexer(cells.as_unit(keys.unit))
        else:
            keys = pd.Index(categories.astype(str))
            if not keys.is_unique:
                raise ValueError("two categories have the same text")
            found = keys.get_indexer(pd.Index(series[present].astype(str)))
        if (found < 0).any():
            raise ValueError("some cells match no saved category")

        codes = np.full(len(series), -1)
        codes[present] = found
        return pd.Categorical.from_codes(codes, categories=categories, ordered=ordered)
