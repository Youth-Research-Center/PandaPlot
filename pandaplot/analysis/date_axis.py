"""Conversion between date X values and the numbers the analysis operations need."""

import pandas as pd

SECONDS_PER_DAY = 86400.0


def is_date_axis(values: pd.Series) -> bool:
    """Return whether `values` holds dates or durations rather than numbers."""
    return pd.api.types.is_datetime64_any_dtype(values.dtype) or pd.api.types.is_timedelta64_dtype(values.dtype)


def elapsed_days(values: pd.Series) -> pd.Series:
    """Return date or duration `values` as days since their earliest value."""
    return (values - values.min()) / pd.Timedelta(days=1)


def dates_from_elapsed_days(days: pd.Series, source: pd.Series) -> pd.Series:
    """Return `days`, counted from the earliest value of `source`, as the same kind of values as `source`."""
    return source.min() + pd.to_timedelta(days, unit="D").dt.round("us")
