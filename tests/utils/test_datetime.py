"""Dates are read as entered, or refused: pandas alone fills in missing parts and swaps day and month."""

import warnings

import numpy as np
import pandas as pd
import pytest

from pandaplot.utils.datetime import parse_timestamp, parse_timestamp_or_nat
from pandaplot.utils.errors import UserFacingError


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2024-01-31", "2024-01-31"),
        (" 2024/1/5 ", "2024-01-05"),
        ("20240131", "2024-01-31"),
        ("2024", "2024-01-01"),
        ("2024-02", "2024-02-01"),
        ("0001-01-01", "0001-01-01"),
        ("5 Jan 2024", "2024-01-05"),
        ("2024-01-05T10:20:30.123456789", "2024-01-05 10:20:30.123456789"),
        ("10:30 2024-01-05", "2024-01-05 10:30"),
        # Dotted dates are day first, whatever the day is.
        ("01.02.2024", "2024-02-01"),
        ("31.12.2024", "2024-12-31"),
        ("1. 2. 2024. 10:30", "2024-02-01 10:30"),
        ("1.2.68", "2068-02-01"),
        ("1.2.69", "1969-02-01"),
        # Only one reading is possible.
        ("13/02/2024", "2024-02-13"),
        ("02/13/2024 10:30 PM", "2024-02-13 22:30"),
        ("03-03-2024", "2024-03-03"),
    ],
)
def test_dates_are_read_as_entered(value, expected):
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # pandas warns when it guesses the order of day and month.
        assert parse_timestamp(value) == pd.Timestamp(expected)


def test_a_time_zone_is_kept():
    assert parse_timestamp("2024-01-05 10:30+01:00") == pd.Timestamp("2024-01-05T09:30Z")
    assert parse_timestamp("01.02.2024 10:30+01:00") == pd.Timestamp("2024-02-01T09:30Z")


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("01/02/2024", "two different dates"),
        ("1-2-2024", "two different dates"),
        ("1/2/24 10:30", "two different dates"),
        ("24-01-05", "two different dates"),
        ("Jan", "not a complete date"),
        ("5 May 10:30", "not a complete date"),
        ("2/3", "not a complete date"),
        ("10:30", "not a complete date"),
        ("12:30 PM", "not a complete date"),
        ("10:30+0100", "not a complete date"),
        ("now", "not a complete date"),
        ("today", "not a complete date"),
        ("32.1.2024", "not a valid date"),
        ("1.13.2024", "not a valid date"),
        ("2024-02-30", "not a valid date"),
        ("junk", "not a valid date"),
        (5, "not a valid date"),
        (None, "not a valid date"),
    ],
)
def test_anything_else_is_refused(value, message):
    with pytest.raises(UserFacingError, match=message):
        parse_timestamp(value)
    assert parse_timestamp_or_nat(value) is pd.NaT


@pytest.mark.parametrize("value", ["", "  ", "NaT", pd.NaT, pd.NA, [1]])
def test_blank_and_missing_input_is_nat(value):
    assert parse_timestamp_or_nat(value) is pd.NaT


def test_date_objects_are_accepted():
    expected = pd.Timestamp("2024-01-05")

    assert parse_timestamp(expected) == expected
    assert parse_timestamp(expected.to_pydatetime()) == expected
    assert parse_timestamp(expected.date()) == expected
    assert parse_timestamp(np.datetime64("2024-01-05")) == expected
