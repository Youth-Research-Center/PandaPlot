"""convert_value() keeps what the user entered, or refuses it with a message (it used to truncate or blank it)."""

import numpy as np
import pandas as pd
import pytest

from pandaplot.utils.errors import UserFacingError
from pandaplot.utils.pandas import convert_value


@pytest.mark.parametrize(
    ("value", "dtype", "expected"),
    [
        ("42", "int64", 42),
        (" -7 ", "int64", -7),
        ("1e3", "int64", 1000),
        ("3.0", "int64", 3),
        (3.0, "int64", 3),
        (np.int64(5), "int64", 5),
        ("9007199254740993", "int64", 9007199254740993),
        ("9007199254740993", "Int64", 9007199254740993),
        ("9007199254740993.0", "int64", 9007199254740993),
        ("-128", "int8", -128),
        ("1.5", "float64", 1.5),
        ("-2e-5", "Float64", -2e-5),
        ("inf", "float64", float("inf")),
        ("007", "str", "007"),
        ("nan", "str", "nan"),
        ("NA", "object", "NA"),
        ("  ", "str", ""),
        ("b", "category", "b"),
    ],
)
def test_values_that_fit_are_stored_exactly(value, dtype, expected):
    result = convert_value(value, pd.api.types.pandas_dtype(dtype))

    assert result == expected
    assert type(result) is type(expected)


@pytest.mark.parametrize("dtype", ["bool", "boolean"])
@pytest.mark.parametrize(
    ("value", "expected"),
    [("true", True), (" TRUE ", True), ("t", True), ("yes", True), ("1", True), (True, True), ("no", False), ("F", False), ("0", False), (0, False)],
)
def test_boolean_words(value, expected, dtype):
    assert convert_value(value, pd.api.types.pandas_dtype(dtype)) is expected


@pytest.mark.parametrize("dtype", ["int64", "Int64", "float64", "Float64", "boolean", "datetime64[ns]"])
@pytest.mark.parametrize("value", ["", "  ", "NA", "nan", "#N/A", None, pd.NA])
def test_blank_and_missing_markers_clear_the_cell(value, dtype):
    assert pd.isna(convert_value(value, pd.api.types.pandas_dtype(dtype)))


@pytest.mark.parametrize(
    ("value", "dtype", "message"),
    [
        ("3.7", "int64", "not a whole number"),
        (3.7, "Int64", "not a whole number"),
        ("1,5", "int64", "point for decimals"),
        ("1,5", "float64", "point for decimals"),
        ("1 000", "float64", "not a number"),
        ("abc", "int64", "not a number"),
        ("abc", "float64", "not a number"),
        ("99999999999999999999", "int64", "outside the range"),
        ("3000000000", "int32", "outside the range"),
        ("3000000000", "Int32", "outside the range"),
        ("-1", "uint8", "outside the range"),
        ("1e999999999", "int64", "too large"),
        ("inf", "int64", "too large"),
        ("1e400", "float64", "too large"),
        ("1e300", "float32", "too large"),
        ("maybe", "bool", "not a true/false value"),
        ("2", "boolean", "not a true/false value"),
        ("", "bool", "cannot hold an empty cell"),
        ("junk", "datetime64[ns]", "not a valid date"),
        ("9999-01-01", "datetime64[ns]", "outside the range of dates"),
        ("2026-01-01T00:00:00Z", "datetime64[ns]", "has a time zone"),
        ("2026-03-29 02:30", "datetime64[ns, Europe/Zagreb]", "clock change"),
    ],
)
def test_values_that_do_not_fit_are_refused(value, dtype, message):
    with pytest.raises(UserFacingError, match=message):
        convert_value(value, pd.api.types.pandas_dtype(dtype))


def test_dates_use_the_time_zone_of_the_column():
    dtype = pd.api.types.pandas_dtype("datetime64[ns, Europe/Zagreb]")

    assert convert_value("2026-01-31 12:00", dtype) == pd.Timestamp("2026-01-31 12:00", tz="Europe/Zagreb")
    assert convert_value("2026-01-31T12:00Z", dtype) == pd.Timestamp("2026-01-31 13:00", tz="Europe/Zagreb")


def test_a_long_value_is_shortened_in_the_message():
    with pytest.raises(UserFacingError) as error:
        convert_value("x" * 500, np.dtype("float64"))

    assert len(str(error.value)) < 200
