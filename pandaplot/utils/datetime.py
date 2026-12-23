"""Date/time parsing helpers shared by editors and pandas models."""

import re
from datetime import date
from typing import Any

import numpy as np
import pandas as pd
from pandas.api.typing import NaTType

from pandaplot.utils.errors import UserFacingError

_EXAMPLE = "for example 2026-01-31"
# A numeric day, month and year with the year last: 31.12.2026, 31. 12. 2026., 12/31/26, 01-02-2026 10:30.
_YEAR_LAST = re.compile(r"(\d{1,2})([./-])\s*(\d{1,2})\2\s*(\d{4}|\d{2})(?:\.?$|\.?[\sT]+(.*))")
_TIME = re.compile(r"T?\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?\s*([ap]m\b)?\s*(z\b|[+-]\d{2}:?\d{2}\b)?", re.IGNORECASE)


def _year_first(text: str) -> str:
    """Rewrite a numeric date that ends with its year so that pandas cannot swap its day and month.

    Dotted dates are day first everywhere. pandas reads them month first, but only when the day is 12 or less.
    """
    match = _YEAR_LAST.fullmatch(text)
    if match is None:
        return text
    first, separator, second, year, time = match.groups()
    day, month = int(first), int(second)
    if separator != ".":
        # 24-01-05 can also be year first.
        year_may_be_first = separator == "-" and len(year) == 2
        if year_may_be_first or (day != month and day <= 12 and month <= 12):
            raise UserFacingError(f"'{text}' could mean two different dates. Put the year first, {_EXAMPLE}.")
        if month > 12:
            day, month = month, day
    if len(year) == 2:
        # The usual two-digit rule: 00-68 is 2000-2068 and 69-99 is 1969-1999.
        year = str(int(year) + (2000 if int(year) < 69 else 1900))
    return f"{year}-{month:02d}-{day:02d} {time or ''}".strip()


def parse_timestamp(value: Any) -> pd.Timestamp:
    """Parse a complete date, with or without a time, without guessing what it means.

    Args:
        value: Text, or a date/time object.

    Returns:
        The timestamp, with a time zone if the value has one.

    Raises:
        UserFacingError: If the value is not a date, has no year, or could mean two different dates.
    """
    text = str(value).strip()
    quoted = f"'{text[:40]}...'" if len(text) > 40 else f"'{text}'"
    if not isinstance(value, str | date | np.datetime64):
        raise UserFacingError(f"{quoted} is not a valid date. Use a date such as 2026-01-31.")
    try:
        timestamp = pd.Timestamp(_year_first(text) if isinstance(value, str) else value)
    except UserFacingError:
        raise
    except (ValueError, TypeError) as e:
        raise UserFacingError(f"{quoted} is not a valid date. Use a date such as 2026-01-31.") from e
    if isinstance(timestamp, NaTType):
        raise UserFacingError(f"{quoted} is not a valid date. Use a date such as 2026-01-31.")
    if isinstance(value, str):
        # pandas fills in what is missing: year 1 for "Jan" and today's date for "10:30" and "now".
        date_text = _TIME.sub("", text).strip()
        if not date_text or date_text.lower() in {"now", "today"} or (timestamp.year == 1 and "0001" not in date_text):
            raise UserFacingError(f"{quoted} is not a complete date. Enter the year, month and day, {_EXAMPLE}.")
    return timestamp


def parse_timestamp_or_nat(value: Any) -> pd.Timestamp | NaTType:
    """Parse a date/time value like ``parse_timestamp()``, returning NaT for blank or invalid input."""
    try:
        return parse_timestamp(value)
    except UserFacingError:
        return pd.NaT
