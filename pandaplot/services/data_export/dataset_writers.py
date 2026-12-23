"""Writers for the export formats whose pandas defaults change the data."""
import io
import json
import math
from typing import Any

import numpy as np
import pandas as pd

from pandaplot.utils.errors import UserFacingError


def _json_value(value: Any) -> Any:
    """A JSON value that keeps what the cell holds.

    Dates use ISO 8601. JSON has no infinity, so it is written as the text "Infinity" or "-Infinity".
    """
    if not pd.api.types.is_scalar(value):
        return [_json_value(item) for item in value] if isinstance(value, (list, tuple, np.ndarray)) else str(value)
    if pd.isna(value):
        return None
    if isinstance(value, (np.float16, np.float32)):
        value = float(str(value))  # The short form: 0.1, not 0.10000000149011612.
    elif isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if isinstance(value, (bool, int, float, str)):
        return value
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _json_column(column: pd.Series) -> list[Any]:
    # Iterating over a Series widens float32 to float64, so take those from the array.
    values = column.to_numpy() if column.dtype in (np.float16, np.float32) else column
    return [_json_value(value) for value in values]


def write_json_records(data: pd.DataFrame, path: str) -> None:
    """Write one JSON object per row, with numbers at full precision.

    Raises:
        UserFacingError: If two columns have the same name, because an object cannot hold both.
    """
    names = [str(name) for name in data.columns]
    if len(set(names)) != len(names):
        raise UserFacingError("Column names must be unique to export as JSON.")
    columns = [_json_column(data.iloc[:, position]) for position in range(len(names))]
    records = [dict(zip(names, row, strict=True)) for row in zip(*columns, strict=True)]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(records, handle, indent=2, ensure_ascii=False, allow_nan=False)


def write_excel(data: pd.DataFrame, path: str) -> None:
    """Write an Excel workbook in which text stays text.

    openpyxl turns text that starts with "=" into a formula, and text such as "#N/A" into an error value.
    """
    # In memory, and closed only on success: closing a writer whose export failed hides the reason.
    buffer = io.BytesIO()
    writer = pd.ExcelWriter(buffer, engine="openpyxl")
    data.to_excel(writer, index=False)
    for sheet in writer.sheets.values():
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type in ("f", "e"):
                    cell.data_type = "s"
    writer.close()
    with open(path, "wb") as handle:
        handle.write(buffer.getbuffer())


def write_html(data: pd.DataFrame, path: str) -> None:
    """Write an HTML table with numbers at full precision and text in full."""
    with pd.option_context("display.max_colwidth", None):
        data.to_html(path, index=False, float_format=str)
