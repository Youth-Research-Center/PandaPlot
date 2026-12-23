"""Default rows for growing a dataset."""
from typing import Any

import pandas as pd


def _default_value(dtype: Any) -> Any:
    """What a new cell of a column with this dtype holds: zero, False, empty text, or missing."""
    # Categorical first: a category of booleans also counts as a bool dtype.
    if isinstance(dtype, pd.CategoricalDtype):
        return None
    if pd.api.types.is_bool_dtype(dtype):
        return False
    if pd.api.types.is_numeric_dtype(dtype):
        return 0
    if pd.api.types.is_object_dtype(dtype) or pd.api.types.is_string_dtype(dtype):
        return ""
    return None


def default_rows(data: pd.DataFrame, count: int) -> pd.DataFrame:
    """Build `count` new rows whose columns have the dtypes of `data`, so adding them changes no column's type.

    Columns that cannot hold zero or empty text (dates, durations, categories) get missing values.
    """
    columns = [pd.Series([_default_value(dtype)] * count, dtype=dtype) for dtype in data.dtypes]
    rows = pd.concat(columns, axis=1) if columns else pd.DataFrame(index=range(count))
    rows.columns = data.columns
    return rows
