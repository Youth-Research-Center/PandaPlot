"""Adding rows and changing a column's type keep the meaning of the data (#795)."""
import pandas as pd
import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.project.dataset.add_rows_columns_command import AddRowsColumnsCommand
from pandaplot.commands.project.dataset.add_rows_command import AddRowsCommand
from pandaplot.commands.project.dataset.change_column_dtype_command import ChangeColumnDtypeCommand
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.project import Project
from pandaplot.utils.errors import UserFacingError


@pytest.fixture
def ctx(qtbot, monkeypatch):
    app_context = build_app_context()
    app_context.app_state.load_project(Project(name="P"))
    app_context.errors = []
    ui = app_context.get_ui_controller()
    monkeypatch.setattr(ui, "show_info_message", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(ui, "show_warning_message", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(ui, "show_error_message", lambda *_args, error=None, **_kwargs: app_context.errors.append(error))
    return app_context


def _add(ctx, data: pd.DataFrame) -> Dataset:
    dataset = Dataset(id="d", data=data)
    ctx.app_state.current_project.add_item(dataset)
    return dataset


@pytest.mark.parametrize("make, new", [
    (lambda c: AddRowsCommand(c, "d", reference_positions=[0], side="below"), [1]),
    (lambda c: AddRowsCommand(c, "d", reference_positions=[1], side="below"), [2]),
    (lambda c: AddRowsColumnsCommand(c, dataset_id="d", target_rows=4, target_columns=1), [2, 3]),
])
def test_adding_rows_keeps_every_column_type(ctx, make, new):
    data = pd.DataFrame({
        "category": pd.Series(["a", "b"], dtype="category"),
        "flag_category": pd.Series([True, False], dtype="category"),
        "duration": pd.to_timedelta(["1h", "2h"]),
        "date": pd.to_datetime(["2024-01-01", "2024-01-02"]),
        "zoned": pd.to_datetime(["2024-01-01", "2024-01-02"], utc=True),
        "float32": pd.Series([1, 2], dtype="float32"),
        "int8": pd.Series([1, 2], dtype="int8"),
        "nullable": pd.Series([1, 2], dtype="Int64"),
        "flag": [True, False],
        "text": ["x", "y"],
        "object": pd.Series(["x", 1], dtype="object"),
    })
    dataset = _add(ctx, data)
    executor = ctx.get_command_executor()

    assert executor.execute_command(make(ctx))

    assert dataset.data.dtypes.to_dict() == data.dtypes.to_dict()
    for position in new:
        row = dataset.data.iloc[position]
        assert row[["category", "flag_category", "duration", "date", "zoned"]].isna().all()
        assert row[["float32", "int8", "nullable", "flag", "text", "object"]].tolist() == [0, 0, 0, False, "", ""]
    assert executor.undo()
    pd.testing.assert_frame_equal(dataset.data, data)


@pytest.mark.parametrize("values, expected", [
    ([2020, 2021], ["2020-01-01", "2021-01-01"]),
    ([2020.0, None], ["2020-01-01", None]),
    ([20240131, 20240201], ["2024-01-31", "2024-02-01"]),
    ([1704067200000000, 1704153600000000], ["2024-01-01", "2024-01-02"]),
    ([1704067200000000000, 1704153600000000000], ["2024-01-01", "2024-01-02"]),
])
def test_numbers_with_a_clear_meaning_become_those_dates(ctx, values, expected):
    dataset = _add(ctx, pd.DataFrame({"a": values}))

    assert ctx.get_command_executor().execute_command(ChangeColumnDtypeCommand(ctx, "d", 0, "datetime64[ns]"))

    assert pd.api.types.is_datetime64_any_dtype(dataset.data["a"].dtype)
    assert dataset.data["a"].tolist() == [pd.Timestamp(day) if day else pd.NaT for day in expected]


def test_dates_survive_a_round_trip_through_integers(ctx):
    dates = pd.to_datetime(["2024-01-01 00:00", "2024-01-02 12:30"])
    dataset = _add(ctx, pd.DataFrame({"a": dates}))
    executor = ctx.get_command_executor()

    assert executor.execute_command(ChangeColumnDtypeCommand(ctx, "d", 0, "int64"))
    assert executor.execute_command(ChangeColumnDtypeCommand(ctx, "d", 0, "datetime64[ns]"))

    assert dataset.data["a"].tolist() == dates.tolist()


@pytest.mark.parametrize("values, target, example", [
    ([1, 2, 45000], "datetime64[ns]", "1"),
    ([20241331, 20240101], "datetime64[ns]", "20241331"),
    ([2020.5, 2021.0], "datetime64[ns]", "2020.5"),
    ([1.0, 2.5, 3.5], "int64", "2.5"),
    ([1.0, float("inf")], "int64", "inf"),
])
def test_a_refused_conversion_names_a_value_and_changes_nothing(ctx, values, target, example):
    data = pd.DataFrame({"a": values})
    dataset = _add(ctx, data.copy())

    assert ctx.get_command_executor().execute_command(ChangeColumnDtypeCommand(ctx, "d", 0, target)) is False

    pd.testing.assert_frame_equal(dataset.data, data)
    (error,) = ctx.errors
    assert isinstance(error, UserFacingError) and f"such as {example}." in str(error)


def test_whole_numbers_still_become_integers(ctx):
    dataset = _add(ctx, pd.DataFrame({"a": [1.0, None, 3.0]}))

    assert ctx.get_command_executor().execute_command(ChangeColumnDtypeCommand(ctx, "d", 0, "int64"))

    pd.testing.assert_series_equal(dataset.data["a"], pd.Series([1, None, 3], dtype="Int64", name="a"))


def test_a_category_column_becomes_a_true_false_column(ctx):
    dataset = _add(ctx, pd.DataFrame({"a": pd.Series(["yes", "no"], dtype="category")}))

    assert ctx.get_command_executor().execute_command(ChangeColumnDtypeCommand(ctx, "d", 0, "bool"))

    pd.testing.assert_series_equal(dataset.data["a"], pd.Series([True, False], name="a"))
