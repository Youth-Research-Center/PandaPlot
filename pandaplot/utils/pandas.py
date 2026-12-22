"""Pandaplot pandas utilities."""
import math
import operator
from decimal import Decimal, InvalidOperation
from typing import Any

import numpy as np
import pandas as pd

from pandaplot.utils.datetime import parse_timestamp_or_nat
from pandaplot.utils.errors import UserFacingError

# Spellings other programs use for an empty cell. Only columns that are not text read them as missing.
_MISSING_MARKERS = frozenset({"nan", "na", "n/a", "#n/a", "<na>", "nat", "null", "none"})
_TRUE_WORDS = frozenset({"true", "t", "yes", "y", "on", "1"})
_FALSE_WORDS = frozenset({"false", "f", "no", "n", "off", "0"})
_NUMBER_HINT = "Use a point for decimals and no thousands separators, for example 1234.5."
_MAX_INTEGER_DIGITS = 30
_MAX_QUOTED_LENGTH = 40


def _quoted(value: Any) -> str:
    text = str(value)
    return f"'{text[:_MAX_QUOTED_LENGTH]}...'" if len(text) > _MAX_QUOTED_LENGTH else f"'{text}'"


def _is_blank(value: Any) -> bool:
    return isinstance(value, str) and not value.strip()


def _is_missing(value: Any) -> bool:
    if isinstance(value, str):
        return _is_blank(value) or value.strip().lower() in _MISSING_MARKERS
    return value is None or (pd.api.types.is_scalar(value) and pd.isna(value))


def _to_integer(value: Any, dtype: Any) -> int:
    try:
        number = operator.index(value)
    except TypeError:
        try:
            exact = Decimal(value.strip()) if isinstance(value, str) else Decimal(float(value))
        except (InvalidOperation, ValueError, TypeError) as e:
            raise UserFacingError(f"{_quoted(value)} is not a number. {_NUMBER_HINT}") from e
        # The digit limit also keeps int() from expanding an input such as 1e999999999.
        if not exact.is_finite() or exact.adjusted() > _MAX_INTEGER_DIGITS:
            raise UserFacingError(f"{_quoted(value)} is too large for this column.") from None
        if exact != exact.to_integral_value():
            raise UserFacingError(
                f"{_quoted(value)} is not a whole number, and this column holds whole numbers only. "
                "Convert the column to decimal numbers first."
            ) from None
        number = int(exact)
    limits = np.iinfo(getattr(dtype, "numpy_dtype", dtype))
    if not limits.min <= number <= limits.max:
        raise UserFacingError(f"{_quoted(value)} is outside the range this column can hold ({limits.min} to {limits.max}).")
    return number


def _to_float(value: Any, dtype: Any) -> float:
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError) as e:
        raise UserFacingError(f"{_quoted(value)} is not a number. {_NUMBER_HINT}") from e
    typed_infinity = "inf" in str(value).lower()
    if not typed_infinity and (math.isinf(number) or abs(number) > float(np.finfo(getattr(dtype, "numpy_dtype", dtype)).max)):
        raise UserFacingError(f"{_quoted(value)} is too large for this column.")
    return number


def _to_bool(value: Any) -> bool:
    word = str(value).strip().lower()
    if word in _TRUE_WORDS:
        return True
    if word in _FALSE_WORDS:
        return False
    raise UserFacingError(f"{_quoted(value)} is not a true/false value. Enter true or false.")


def _to_datetime(value: Any, dtype: Any) -> pd.Timestamp:
    timestamp = parse_timestamp_or_nat(value)
    if pd.isna(timestamp):
        raise UserFacingError(f"{_quoted(value)} is not a valid date. Use a date such as 2026-01-31.")
    timezone = getattr(dtype, "tz", None)
    if timezone is None:
        if timestamp.tzinfo is not None:
            raise UserFacingError(f"{_quoted(value)} has a time zone, but this column's dates do not.")
    elif timestamp.tzinfo is not None:
        timestamp = timestamp.tz_convert(timezone)
    else:
        try:
            timestamp = timestamp.tz_localize(timezone, ambiguous="raise", nonexistent="raise")
        except ValueError as e:
            raise UserFacingError(
                f"{_quoted(value)} is skipped or repeated by a clock change in this column's time zone. Add an offset, for example +01:00."
            ) from e
    try:
        # The column's unit limits its range, for example datetime64[ns] ends in 2262.
        pd.array([timestamp], dtype=dtype)
    except (ValueError, TypeError, OverflowError) as e:
        raise UserFacingError(f"{_quoted(value)} is outside the range of dates this column can hold.") from e
    return timestamp


def convert_value(value: Any, target_dtype: Any) -> Any:
    """Convert a typed or pasted value to a column's data type without changing what it means.

    Blank input clears the cell: it becomes a missing value, or an empty string in a text column. In a numeric,
    true/false or date column, markers such as "NA" and "NaN" also count as missing.

    Args:
        value: The value to convert, usually text.
        target_dtype: The dtype of the column that receives it.

    Returns:
        The converted value. A column of any other type gets the value as text.

    Raises:
        UserFacingError: If the column cannot hold the value unchanged.
    """
    types = pd.api.types
    if types.is_bool_dtype(target_dtype):
        if _is_missing(value):
            if isinstance(target_dtype, np.dtype):
                raise UserFacingError("This true/false column cannot hold an empty cell. Enter true or false.")
            return np.nan
        return _to_bool(value)
    if types.is_integer_dtype(target_dtype):
        return np.nan if _is_missing(value) else _to_integer(value, target_dtype)
    if types.is_float_dtype(target_dtype):
        return np.nan if _is_missing(value) else _to_float(value, target_dtype)
    if types.is_datetime64_any_dtype(target_dtype):
        return pd.NaT if _is_missing(value) else _to_datetime(value, target_dtype)
    return "" if _is_blank(value) else str(value)
