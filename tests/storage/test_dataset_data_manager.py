"""Tests for DatasetDataManager's CSV-backed save/load round trip.

Regression coverage for #208: dataset columns are saved as plain CSV, which
has no type system, so a naive round trip silently downgrades any dtype
`pd.read_csv` can't re-infer on its own -- notably datetime64 and category,
both routinely produced by transform expressions (`to_datetime`/`cut`/
`qcut` are whitelisted functions in TransformColumnCommand's safe eval
environment).
"""
import datetime as dt
import json
import logging
import zipfile
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from pandaplot.analysis import DescriptiveStatsEngine, StatsEngine, StatTestType
from pandaplot.models.project import Project
from pandaplot.models.project.items.column_role import ColumnRole
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.items.formula_column import FormulaColumnSpec
from pandaplot.storage.dataset_data_manager import DatasetDataManager
from pandaplot.storage.item_data_manager_factory import ItemDataManagerFactory
from pandaplot.storage.project_data_manager import ProjectDataManager


def _round_trip(dataset: Dataset, tmp_path) -> Dataset:
    manager = DatasetDataManager()
    zip_path = tmp_path / "dataset.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        manager.save(dataset, zf, "items/ds")
    with zipfile.ZipFile(zip_path, "r") as zf:
        return manager.load(Dataset, zf, "items/ds", schema_version=1)


def test_round_trip_preserves_plain_numeric_and_string_columns(tmp_path):
    df = pd.DataFrame({"x": [1, 2, 3], "label": ["a", "b", "c"]})
    dataset = Dataset(id="ds", name="Data", data=df)

    loaded = _round_trip(dataset, tmp_path)

    pd.testing.assert_frame_equal(loaded.data, df)


def test_round_trip_preserves_column_roles_by_stable_id(tmp_path):
    dataset = Dataset(id="ds", name="Data", data=pd.DataFrame({"x": [1], "y": [2]}))
    x_id = dataset.column_id("x")
    y_id = dataset.column_id("y")
    dataset.set_column_role(x_id, ColumnRole.CONTROLLED)
    dataset.set_column_role(y_id, ColumnRole.MEASURED)

    loaded = _round_trip(dataset, tmp_path)

    assert loaded.column_ids == dataset.column_ids
    assert loaded.column_roles == {
        x_id: ColumnRole.CONTROLLED,
        y_id: ColumnRole.MEASURED,
    }


def test_round_trip_preserves_measured_variable_group_names(tmp_path):
    dataset = Dataset(id="ds", name="Data", data=pd.DataFrame({"Trial1": [1], "Trial2": [2]}))
    trial_ids = [dataset.column_id("Trial1"), dataset.column_id("Trial2")]
    dataset.set_column_roles({column_id: ColumnRole.MEASURED for column_id in trial_ids})
    dataset.set_column_measurement_groups({column_id: "Velocity" for column_id in trial_ids})

    loaded = _round_trip(dataset, tmp_path)

    assert loaded.column_measurement_groups == {
        column_id: "Velocity" for column_id in trial_ids
    }


def test_round_trip_preserves_datetime_column_dtype(tmp_path):
    """A datetime column (e.g. from a `to_datetime(...)` transform) must
    still be datetime64 after save/load, not degrade to a plain string."""
    df = pd.DataFrame({
        "x": [1, 2, 3],
        "dt_col": pd.to_datetime(["2020-01-01", "2020-01-02", "2020-01-03"]),
    })
    dataset = Dataset(id="ds", name="Data", data=df)

    loaded = _round_trip(dataset, tmp_path)

    assert pd.api.types.is_datetime64_any_dtype(loaded.data["dt_col"])
    assert list(loaded.data["dt_col"]) == list(df["dt_col"])


def test_round_trip_preserves_category_column_dtype(tmp_path):
    """A categorical column from `cut(...)` must keep its exact ordered
    Interval categories after save/load, not just any CategoricalDtype --
    `str(dtype)` collapses to "category", losing `ordered` and the
    categories themselves unless separately persisted (#208 follow-up)."""
    df = pd.DataFrame({
        "x": [1, 2, 3, 4],
        "bucket": pd.cut([1, 2, 3, 4], bins=2),
    })
    dataset = Dataset(id="ds", name="Data", data=df)

    loaded = _round_trip(dataset, tmp_path)

    pd.testing.assert_series_equal(loaded.data["bucket"], df["bucket"])
    assert loaded.data["bucket"].dtype.ordered is True


def test_round_trip_preserves_ordered_numeric_category_from_qcut(tmp_path):
    df = pd.DataFrame({
        "x": range(8),
        "quartile": pd.qcut(range(8), q=4),
    })
    dataset = Dataset(id="ds", name="Data", data=df)

    loaded = _round_trip(dataset, tmp_path)

    pd.testing.assert_series_equal(loaded.data["quartile"], df["quartile"])
    assert loaded.data["quartile"].dtype.ordered is True


def test_round_trip_preserves_unordered_string_category(tmp_path):
    df = pd.DataFrame({
        "label": pd.Categorical(["b", "a", "b", "c"], categories=["c", "b", "a"]),
    })
    dataset = Dataset(id="ds", name="Data", data=df)

    loaded = _round_trip(dataset, tmp_path)

    pd.testing.assert_series_equal(loaded.data["label"], df["label"])
    assert loaded.data["label"].dtype.ordered is False
    assert list(loaded.data["label"].cat.categories) == ["c", "b", "a"]


def test_round_trip_preserves_bool_column_dtype(tmp_path):
    df = pd.DataFrame({"x": [1, 2, 3], "is_even": [False, True, False]})
    dataset = Dataset(id="ds", name="Data", data=df)

    loaded = _round_trip(dataset, tmp_path)

    assert loaded.data["is_even"].dtype == bool
    assert list(loaded.data["is_even"]) == [False, True, False]


def test_dataset_with_no_data_round_trips_without_error(tmp_path):
    dataset = Dataset(id="ds", name="Empty", data=None)
    dataset.data = None  # bypass the constructor's empty-DataFrame default

    loaded = _round_trip(dataset, tmp_path)

    # Dataset.__init__ treats a None `data` argument as "start with an
    # empty DataFrame" (see Dataset.__init__), so that's what a "no data"
    # save/load round trip is expected to produce too.
    assert loaded.id == "ds"
    assert loaded.name == "Empty"
    pd.testing.assert_frame_equal(loaded.data, pd.DataFrame())


def test_round_trip_preserves_formula_columns(tmp_path):
    """A formula column's expression and live flag are part of the dataset
    (#154) -- without them a reopened project holds the computed values but
    could never recompute them."""
    df = pd.DataFrame({"a": [1.0, 2.0, 3.0], "a_x2": [2.0, 4.0, 6.0]})
    dataset = Dataset(id="ds", name="Data", data=df)
    a_id = dataset.column_id("a")
    dataset.set_formula_column(dataset.column_id("a_x2"), FormulaColumnSpec(
        expression="x * 2", transform_type="column", source_column_ids=[a_id], live=True,
    ))

    loaded = _round_trip(dataset, tmp_path)

    spec = loaded.formula_column_by_name("a_x2")
    assert spec is not None
    assert spec.expression == "x * 2"
    assert spec.live is True
    # The source still resolves to the same column after the round trip.
    assert loaded.column_name(spec.source_column_ids[0]) == "a"


def test_round_trip_of_a_dataset_saved_before_formula_columns_existed(tmp_path):
    df = pd.DataFrame({"a": [1.0, 2.0]})
    dataset = Dataset(id="ds", name="Data", data=df)

    loaded = _round_trip(dataset, tmp_path)

    assert loaded.formula_columns == {}


def test_round_trip_preserves_timestamps_and_metadata(tmp_path):
    dataset = Dataset(name="ds", data=pd.DataFrame({"x": [1, 2]}))
    dataset.created_at = "2024-01-02T03:04:05"
    dataset.modified_at = "2024-02-03T04:05:06"
    dataset.metadata = {"note": "kept"}

    loaded = _round_trip(dataset, tmp_path)

    assert loaded.created_at == "2024-01-02T03:04:05"
    assert loaded.modified_at == "2024-02-03T04:05:06"
    assert loaded.metadata == {"note": "kept"}


# -- Exact round trips through the real project file (#643) -------------------


def _project_manager() -> ProjectDataManager:
    factory = ItemDataManagerFactory()
    factory.register("dataset", Dataset, DatasetDataManager(), "dataset")
    return ProjectDataManager(factory)


def _project_round_trip(data: pd.DataFrame, tmp_path) -> pd.DataFrame:
    project = Project(name="p")
    project.add_item(Dataset(id="ds", name="Data", data=data))
    path = str(tmp_path / "p.pplot")
    manager = _project_manager()
    manager.save(project, path)
    loaded = manager.load(path)
    assert loaded.failed_item_ids == []
    return _data_of(loaded)


def _data_of(project: Project) -> pd.DataFrame:
    dataset = project.find_item("ds")
    assert isinstance(dataset, Dataset)
    return dataset.data


def _assert_same(actual: pd.DataFrame, expected: pd.DataFrame) -> None:
    pd.testing.assert_frame_equal(actual, expected, check_exact=True)


def _strings(*values) -> pd.Series:
    return pd.Series(list(values), dtype="str")


def _objects(*values) -> pd.Series:
    return pd.Series(list(values), dtype=object)


def _categories(values, categories=None, *, ordered: bool = False) -> pd.Series:
    return pd.Series(pd.Categorical(values, categories=categories, ordered=ordered))


def _timestamps(*values, tz: str | None = None) -> pd.DatetimeIndex:
    index = pd.DatetimeIndex([pd.Timestamp(value) for value in values])
    return index.tz_localize(tz) if tz else index


EXACT_CASES = {
    "text_numbers_beside_a_blank": lambda: pd.DataFrame({"t": _strings("007", "1.50", "120", None)}),
    "text_missing_markers": lambda: pd.DataFrame({"t": _strings("NA", "nan", "None", "NULL", "x")}),
    "text_empty_strings": lambda: pd.DataFrame({"t": _strings("", "a", ""), "u": _strings("", "", None)}),
    "text_whitespace_one_column": lambda: pd.DataFrame({"t": _strings("a", "  ", "\t", "b")}),
    "text_line_breaks": lambda: pd.DataFrame({"t": _strings("a\nb", "a\r\nb", "a\rb", 'q"q', "a,b")}),
    "text_nul_character": lambda: pd.DataFrame({"t": _strings("a\x00b", "c")}),
    "string_dtype": lambda: pd.DataFrame({"t": pd.Series(["007", "", None], dtype="string")}),
    "object_mixed": lambda: pd.DataFrame({"o": _objects(1, "a", 2.5)}),
    "object_bool_none_empty": lambda: pd.DataFrame({"o": _objects(*[True, np.nan, "", "007", 7, float("inf")])}),
    "object_text_looking_numeric": lambda: pd.DataFrame({"o": _objects("007", "120")}),
    "object_all_missing": lambda: pd.DataFrame({"o": _objects(np.nan, np.nan)}),
    "category_ints_with_missing": lambda: pd.DataFrame({"c": _categories([1, None, 2])}),
    "category_datetimes": lambda: pd.DataFrame({"c": _categories(_timestamps("2020-01-01", "2020-01-02 12:30:00.5"))}),
    "category_timezone": lambda: pd.DataFrame(
        {"c": _categories(_timestamps("2020-01-01", "2020-07-01", tz="Europe/Paris"), ordered=True)}
    ),
    "category_numeric_text": lambda: pd.DataFrame({"c": _categories(["007", "NA", "007"])}),
    "category_empty_na_nan_and_missing": lambda: pd.DataFrame({"c": _categories(["", "NA", "nan", None])}),
    "category_float32": lambda: pd.DataFrame({"c": _categories(np.array([0.1, 0.2], dtype="float32"))}),
    "category_nul_character": lambda: pd.DataFrame({"c": _categories(["a\x00b", "a"])}),
    "interval_dates_fractional": lambda: pd.DataFrame(
        {"c": pd.Series(pd.cut(_timestamps("2020-01-01 00:00:00.5", "2020-02-01", "2020-03-01"), bins=2))}
    ),
    "interval_timezone": lambda: pd.DataFrame(
        {"c": pd.Series(pd.cut(_timestamps("2020-01-01 00:00:00.5", "2020-03-01", tz="Europe/Paris"), bins=2))}
    ),
    "int64_beyond_float_precision": lambda: pd.DataFrame({"i": pd.array([2**53 + 1, None], dtype="Int64")}),
    "uint64_extreme": lambda: pd.DataFrame({"i": pd.array([2**64 - 1, None], dtype="UInt64")}),
    "float64_exact": lambda: pd.DataFrame(
        {"f": np.random.default_rng(0).random(20_000) * 10.0 ** np.random.default_rng(1).integers(-30, 30, 20_000)}
    ),
    "infinities": lambda: pd.DataFrame({"f": [np.inf, -np.inf, np.nan], "o": _objects(np.inf, -np.inf, "inf")}),
    "typed_columns_without_rows": lambda: pd.DataFrame({
        "i": pd.Series([], dtype="int64"), "b": pd.Series([], dtype="bool"), "f": pd.Series([], dtype="float64"),
        "t": pd.Series([], dtype="str"), "o": pd.Series([], dtype=object), "n": pd.Series([], dtype="Int64"),
    }),
    "datetimes_and_timedeltas": lambda: pd.DataFrame({
        "d": _timestamps("2020-01-01", "NaT", "2020-01-02 01:02:03.000004"),
        "z": _timestamps("2020-01-01", "2020-07-01", "NaT", tz="Europe/Paris"),
        "s": pd.to_timedelta(["1 days 2s", None, "3h"]),
        "empty": pd.to_datetime([None, None, None]),
    }),
    "nullable_and_bool": lambda: pd.DataFrame({
        "b": [True, False], "n": pd.array([True, None], dtype="boolean"), "f": pd.array([0.1, None], dtype="Float64"),
        "i": pd.array([-128, None], dtype="Int8"), "s": pd.array([0.1, None], dtype="float32"),
    }),
    "whitespace_label_without_rows": lambda: pd.DataFrame({"  ": pd.Series([], dtype="str")}),
    "no_columns": lambda: pd.DataFrame(),
}


@pytest.mark.parametrize("build", EXACT_CASES.values(), ids=EXACT_CASES.keys())
def test_project_round_trip_is_exact(build, tmp_path):
    data = build()

    _assert_same(_project_round_trip(data.copy(), tmp_path), data)


def test_datetime_text_format_may_change_between_csv_chunks(tmp_path):
    """to_csv formats datetimes per chunk of rows, so a long column can mix date-only and date-time text."""
    values = pd.date_range("2020-01-01", periods=100_000, freq="D").append(_timestamps("2300-01-01 12:30:00"))
    data = pd.DataFrame({"d": values})

    _assert_same(_project_round_trip(data.copy(), tmp_path), data)


def test_blank_and_non_string_labels_keep_their_dtypes(tmp_path):
    data = pd.DataFrame({0: _strings("007", "1"), "": pd.to_datetime(["2020-01-01", "2020-01-02"])})

    loaded = _project_round_trip(data, tmp_path)

    assert list(loaded.columns) == ["0", "Unnamed: 1"]
    _assert_same(loaded, data.set_axis(loaded.columns, axis=1))


@pytest.mark.parametrize("labels", [["a", "a"], [1, "1"]], ids=["duplicate", "int_and_str"])
def test_colliding_labels_keep_every_column(labels, tmp_path):
    data = pd.concat([_strings("007", "x"), pd.Series([1.5, 2.5]), _objects(1, "1")], axis=1)
    data.columns = [*labels, labels[0]]

    loaded = _project_round_trip(data, tmp_path)

    assert loaded.shape == (2, 3)
    _assert_same(loaded, data.set_axis(loaded.columns, axis=1))


def test_object_column_of_dates_loads_as_text(tmp_path):
    data = pd.DataFrame({"o": _objects(dt.date(2020, 1, 2), None)})

    loaded = _project_round_trip(data, tmp_path)

    assert loaded["o"].tolist()[0] == "2020-01-02"
    assert pd.isna(loaded["o"].tolist()[1])


def test_numpy_datetime_in_an_object_column_is_not_turned_into_an_integer(tmp_path):
    data = pd.DataFrame({"o": _objects(np.datetime64("2020-01-02T00:00:00", "ns"), "x")})

    loaded = _project_round_trip(data, tmp_path)

    assert loaded["o"].tolist()[0].startswith("2020-01-02")


def test_descriptive_statistics_and_test_results_survive_reload(tmp_path):
    source = pd.DataFrame({"x": [1.0, 2.0, 3.0, 4.5, 7.0], "y": [2.0, 1.0, 4.0, 3.0, 9.0]})
    results = [
        DescriptiveStatsEngine.describe([source["x"], source["y"]]).to_dataframe(),
        StatsEngine.run_test(StatTestType.PEARSON, [source["x"], source["y"]]).to_dataframe(),
    ]

    for data in results:
        _assert_same(_project_round_trip(data.copy(), tmp_path), data)


# -- Files written by earlier builds, and damaged files -----------------------


def _write_project(path, csv_text: str, column_dtypes: dict | None, *, categoricals: dict | None = None,
                   cells: object = None, schema_version: int = 8) -> str:
    """Write a project file by hand, in the shape an earlier build (no ``column_cells``) saved it."""
    metadata = {"id": "ds", "name": "Data", "has_data": True}
    if column_dtypes is not None:
        metadata["column_dtypes"] = column_dtypes
        metadata["column_categoricals"] = categoricals or {}
    if cells is not None:
        metadata["column_cells"] = cells
    project = {
        "id": "p", "name": "p", "schema_version": schema_version,
        "root": {"id": "root", "items": [{"id": "ds"}]},
        "item_files": {"ds": {"type": "dataset", "path": "items/ds.dataset"}},
    }
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("project.json", json.dumps(project))
        zf.writestr("items/ds.dataset.json", json.dumps(metadata))
        zf.writestr("items/ds.dataset.csv", csv_text)
    return str(path)


def _load_data(path: str) -> pd.DataFrame:
    project = _project_manager().load(path)
    assert project.failed_item_ids == []
    return _data_of(project)


def test_version_8_file_loads_text_from_its_csv(tmp_path):
    path = _write_project(tmp_path / "old.pplot", "t,n\n007,1\nNA,2\n,3\n", {"t": "str", "n": "int64"})

    _assert_same(_load_data(path), pd.DataFrame({"t": _strings("007", "NA", None), "n": [1, 2, 3]}))


def test_old_object_columns_keep_types_only_where_the_text_survives(tmp_path):
    """Builds on pandas 2 saved text columns as "object"."""
    csv_text = "code,count,flag,mixed,price,marker\n007,1,True,1,1.50,NA\n12,2,,a,2,3\n"
    path = _write_project(tmp_path / "old.pplot", csv_text,
                          dict.fromkeys(["code", "count", "flag", "mixed", "price", "marker"], "object"))

    _assert_same(_load_data(path), pd.DataFrame({
        "code": _objects("007", "12"),
        "count": _objects(1, 2),
        "flag": _objects(*[True, np.nan]),
        "mixed": _objects("1", "a"),
        "price": _objects("1.50", "2"),
        "marker": _objects("NA", "3"),
    }))


def test_file_without_column_dtypes_keeps_text_the_inferred_type_would_change(tmp_path):
    path = _write_project(tmp_path / "old.pplot", "code,x\n007,1.5\n008,\n", None)

    _assert_same(_load_data(path), pd.DataFrame({"code": _strings("007", "008"), "x": [1.5, np.nan]}))


def test_old_category_without_category_metadata_keeps_numeric_categories(tmp_path):
    path = _write_project(tmp_path / "old.pplot", "c\n1\n2\n", {"c": "category"})

    _assert_same(_load_data(path), pd.DataFrame({"c": _categories([1, 2])}))


@pytest.mark.parametrize(
    "cells",
    [{"0": ["only one"]}, {"0": "ab"}, {"0": [["nested"], 1]}, {"7": [1, 2]}, {"x": [1, 2]}, ["not", "a", "dict"]],
    ids=["wrong_length", "not_a_list", "not_scalars", "unknown_position", "bad_position", "not_a_dict"],
)
def test_bad_column_cells_keep_the_csv_text(cells, tmp_path, caplog):
    path = _write_project(tmp_path / "bad.pplot", "o\n007\nb\n", {"o": "object"}, cells=cells, schema_version=9)

    with caplog.at_level(logging.WARNING):
        data = _load_data(path)

    _assert_same(data, pd.DataFrame({"o": _objects("007", "b")}))
    assert "column_cells" in caplog.text


@pytest.mark.parametrize(
    ("csv_text", "dtype", "categoricals", "kept"),
    [
        ("v\n1\nseven\n", "Int64", {}, ["1", "seven"]),
        ("v\n1\n2.5\n", "int64", {}, [1.0, 2.5]),
        ("v\nTrue\nNA\n", "bool", {}, ["True", "NA"]),
        ("v\n2020-01-01\nsoon\n", "datetime64[us]", {}, ["2020-01-01", "soon"]),
        ("v\na\nz\n", "category",
         {"v": {"kind": "value", "ordered": False, "subtype": "str", "categories": ["a", "b"]}}, ["a", "z"]),
        ("v\n1\n1\n", "category",
         {"v": {"kind": "value", "ordered": False, "subtype": "object", "categories": [1, "1"]}}, ["1", "1"]),
    ],
    ids=["nullable_int", "truncating_int", "bool", "datetime", "unknown_category", "ambiguous_category"],
)
def test_values_that_do_not_fit_the_saved_dtype_are_kept(csv_text, dtype, categoricals, kept, tmp_path, caplog):
    path = _write_project(tmp_path / "bad.pplot", csv_text, {"v": dtype}, categoricals=categoricals)

    with caplog.at_level(logging.WARNING):
        data = _load_data(path)

    assert data["v"].tolist() == kept
    assert "Could not restore dtype" in caplog.text


@pytest.mark.parametrize("column_dtypes", [["not", "a", "dict"], {"v": 7}], ids=["not_a_dict", "not_a_string"])
def test_damaged_column_dtypes_do_not_drop_the_dataset(column_dtypes, tmp_path):
    path = _write_project(tmp_path / "bad.pplot", "v\n1\n2\n", column_dtypes)

    _assert_same(_load_data(path), pd.DataFrame({"v": [1, 2]}))


def test_saved_column_cells_hold_only_ambiguous_columns(tmp_path):
    data = pd.DataFrame({"n": [1, 2], "t": _strings("a", "b"), "e": _strings("", "b"), "o": _objects(1, "b")})
    _project_round_trip(data, tmp_path)

    with zipfile.ZipFile(tmp_path / "p.pplot") as zf:
        metadata = json.loads(zf.read("items/ds.dataset.json"))

    assert metadata["column_cells"] == {"2": ["", "b"], "3": [1, "b"]}


# -- Category and timedelta values that JSON cannot hold (#782) ----------------


def _category_column(categories: list, *, ordered: bool) -> pd.DataFrame:
    """A column holding every category and a missing value, in an order that is not the category order."""
    cells = [categories[-1], None, *categories]
    return pd.DataFrame({
        "n": range(len(cells)),
        "c": pd.Categorical(cells, categories=categories, ordered=ordered),
    })


def _timedeltas(values: list[int], unit: str) -> pd.TimedeltaIndex:
    return pd.TimedeltaIndex(np.array(values, dtype="int64").astype(f"timedelta64[{unit}]"))


EXACT_CATEGORIES = {
    "dates": [dt.date(2020, 5, 1), dt.date(999, 1, 1), dt.date(2021, 1, 2)],
    "timedelta_s": list(_timedeltas([86_400, -1, 10**12], "s")),
    "timedelta_ms": list(_timedeltas([1, -86_400_001, 10**13], "ms")),
    "timedelta_us": list(_timedeltas([1, -1, 90_000_000_000], "us")),
    "timedelta_ns": list(_timedeltas([1, -84_546_242_116_020_990, 17_581_277_973_295_000, 655_012_000], "ns")),
    "timedelta_whole_days": list(_timedeltas([86_400, 172_800], "s")),
    "timedelta_intervals": list(pd.cut(pd.to_timedelta(["1D", "2D 1s", "5D", "-1D"]), 3).categories),
    "timedelta_ns_intervals": list(pd.IntervalIndex.from_breaks(_timedeltas([-1001, 1, 655_012_000, 10**15 + 1], "ns"))),
}


@pytest.mark.parametrize("ordered", [False, True], ids=["unordered", "ordered"])
@pytest.mark.parametrize("categories", EXACT_CATEGORIES.values(), ids=EXACT_CATEGORIES.keys())
def test_categories_json_cannot_hold_round_trip_exactly(categories, ordered, tmp_path):
    data = _category_column(categories, ordered=ordered)

    _assert_same(_project_round_trip(data.copy(), tmp_path), data)


TEXT_CATEGORIES = {
    "decimal": [Decimal("1.50"), Decimal(-2)],
    "tuple": [(1, 2), (3, 4)],
    "mixed": [dt.date(2020, 1, 1), "x", 1, Decimal("2.5")],
    "date_and_empty_text": [dt.date(2020, 1, 1), ""],
    "datetime_among_text": [dt.datetime(2020, 1, 1), "x"],  # noqa: DTZ001 -- a naive cell value
    "period": list(pd.period_range("2020-01", periods=2, freq="M")),
    "bytes": [b"ab", b""],
}


@pytest.mark.parametrize("ordered", [False, True], ids=["unordered", "ordered"])
@pytest.mark.parametrize("categories", TEXT_CATEGORIES.values(), ids=TEXT_CATEGORIES.keys())
def test_other_categories_become_text_categories_in_the_same_order(categories, ordered, tmp_path, caplog):
    data = _category_column(categories, ordered=ordered)

    with caplog.at_level(logging.WARNING):
        loaded = _project_round_trip(data.copy(), tmp_path)

    texts = [str(category) for category in categories]
    _assert_same(loaded, _category_column(texts, ordered=ordered))
    assert "as text" in caplog.text


def test_categories_with_the_same_text_load_as_a_text_column(tmp_path, caplog):
    data = _category_column([Decimal(1), "1"], ordered=True)

    with caplog.at_level(logging.WARNING):
        loaded = _project_round_trip(data, tmp_path)

    _assert_same(loaded, pd.DataFrame({"n": range(4), "c": _strings("1", None, "1", "1")}))
    assert "Could not restore dtype" in caplog.text


@pytest.mark.parametrize(
    ("values", "unit"),
    [
        ([1, -84_546_242_116_020_990, 17_581_277_973_295_000, None], "ns"),
        ([2**63 - 1, -(2**63) + 1, None], "ns"),
        ([10**16, -(10**16), 1], "us"),
        ([10**14, -1, None], "s"),
        ([9_223_372_800_000, None], "ms"),
        ([None, None], "s"),
    ],
    ids=["six_digit_fraction_ns", "extreme_ns", "beyond_292_years_us", "large_s", "large_ms", "all_missing"],
)
def test_timedelta_columns_round_trip_exactly(values, unit, tmp_path):
    iso_nat = np.iinfo("int64").min
    data = pd.DataFrame({"d": pd.Series(_timedeltas([iso_nat if value is None else value for value in values], unit))})

    _assert_same(_project_round_trip(data.copy(), tmp_path), data)


@pytest.mark.parametrize("categorical", [False, True], ids=["plain", "category"])
def test_timedelta_that_to_csv_cannot_format_does_not_stop_the_save(categorical, tmp_path):
    column = pd.Series(_timedeltas([-66_413_598_259_380, 5], "s"))
    data = pd.DataFrame({"d": column.astype("category") if categorical else column, "n": [1, 2]})

    _assert_same(_project_round_trip(data.copy(), tmp_path), data)


def test_column_whose_types_cannot_be_recorded_does_not_stop_the_save(tmp_path, caplog, monkeypatch):
    def fail(_dtype):
        raise RuntimeError("boom")

    monkeypatch.setattr("pandaplot.storage.dataset_data_manager._serialize_categorical_dtype", fail)
    data = pd.DataFrame({"c": _categories(["a", "b"]), "n": [1, 2]})

    with caplog.at_level(logging.WARNING):
        loaded = _project_round_trip(data.copy(), tmp_path)

    assert loaded["c"].tolist() == ["a", "b"]
    assert loaded["n"].tolist() == [1, 2]
    assert "boom" in caplog.text


def test_older_timedelta_file_without_cells_loads_from_its_text(tmp_path):
    path = _write_project(tmp_path / "old.pplot", "d\n1 days 00:00:02\n\n", {"d": "timedelta64[us]"})

    loaded = _load_data(path)

    assert loaded["d"].dtype == "timedelta64[us]"
    assert loaded["d"].iloc[0] == pd.Timedelta("1 days 2s")
    assert pd.isna(loaded["d"].iloc[1])
