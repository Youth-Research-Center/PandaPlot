"""Date/time parsing and formatting helpers shared by editors, pandas models and project lists."""

import datetime
from typing import Any

import pandas as pd


def parse_timestamp_or_nat(value: Any) -> pd.Timestamp:
    """Parse a date/time value, returning NaT for blank or invalid input."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return pd.NaT
    try:
        return pd.Timestamp(value)
    except (ValueError, TypeError):
        return pd.NaT


def format_local_timestamp(timestamp: float) -> str:
    """Format a POSIX timestamp, such as a file's modification time, in local time for display."""
    return datetime.datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")  # noqa: DTZ006 -- shown to the user, never compared
