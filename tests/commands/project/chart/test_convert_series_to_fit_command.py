"""Tests for ConvertSeriesToFitCommand execute/undo/redo."""

import json
import logging
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.project.chart.convert_series_to_fit_command import (
    ConvertSeriesToFitCommand,
)
from pandaplot.models.chart.fit_style import FitStyle
from pandaplot.models.chart.series_type import SeriesType
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.items.chart import Chart, YAxis


@pytest.fixture
def dataset():
    df = pd.DataFrame({
        "x": [1.0, 2.0, 3.0],
        "y": [10.0, 20.0, 30.0],
        "y_lower": [9.0, 19.0, 29.0],
        "y_upper": [11.0, 21.0, 31.0],
    })
    return Dataset(id="ds-1", name="DS", data=df)


@pytest.fixture
def chart_with_series(dataset):
    chart = Chart(id="chart-1", name="C")
    series = chart.add_data_series(
        dataset.id,
        x_column_id=dataset.column_id("x"),
        y_column_id=dataset.column_id("y"),
        label="My Series",
    )
    return chart, series


@pytest.fixture
def app_context_with_chart(chart_with_series, dataset):
    chart, _ = chart_with_series
    project = Mock()

    def _find_item(item_id):
        if item_id == chart.id:
            return chart
        if item_id == dataset.id:
            return dataset
        return None

    project.find_item.side_effect = _find_item

    app_state = Mock()
    app_state.has_project = True
    app_state.current_project = project

    app_context = Mock()
    app_context.get_app_state.return_value = app_state
    app_context.event_bus = Mock()
    return app_context, chart


def test_execute_moves_series_to_fit_data(app_context_with_chart):
    app_context, chart = app_context_with_chart
    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)

    assert command.execute() is CommandResult.SUCCESS
    # The converted series is now a FIT-type entry IN data_series (the
    # unified list, #304) -- not removed from it -- so the count stays 1;
    # [s for s in chart.data_series if s.is_fit] is just a read-only filtered view over data_series.
    assert len(chart.data_series) == 1
    assert len([s for s in chart.data_series if s.is_fit]) == 1

    fit = next(s for s in chart.data_series if s.is_fit)
    assert fit is chart.data_series[0]
    assert fit.series_type == SeriesType.FIT
    assert fit.dataset_id == "ds-1"
    assert fit.style.fit_type == "Custom"
    assert fit.label == "My Series"
    np.testing.assert_array_equal(fit.precomputed_x_data, np.array([1.0, 2.0, 3.0]))
    np.testing.assert_array_equal(fit.precomputed_y_data, np.array([10.0, 20.0, 30.0]))
    assert fit.style.confidence_lower is None
    assert fit.style.confidence_upper is None
    assert isinstance(fit.style, FitStyle)
    assert fit.style.is_manual is True


def test_execute_snapshots_confidence_columns_when_given(app_context_with_chart, dataset):
    app_context, chart = app_context_with_chart
    command = ConvertSeriesToFitCommand(
        app_context, chart_id="chart-1", series_index=0,
        confidence_lower_column_id=dataset.column_id("y_lower"),
        confidence_upper_column_id=dataset.column_id("y_upper"),
    )

    assert command.execute() is CommandResult.SUCCESS

    fit = next(s for s in chart.data_series if s.is_fit)
    np.testing.assert_array_equal(fit.style.confidence_lower, np.array([9.0, 19.0, 29.0]))
    np.testing.assert_array_equal(fit.style.confidence_upper, np.array([11.0, 21.0, 31.0]))
    assert fit.style.confidence_lower_column_id == dataset.column_id("y_lower")
    assert fit.style.confidence_upper_column_id == dataset.column_id("y_upper")


def test_fit_data_is_independent_of_later_source_mutations(app_context_with_chart, dataset):
    app_context, chart = app_context_with_chart
    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)

    assert command.execute() is CommandResult.SUCCESS
    fit = next(s for s in chart.data_series if s.is_fit)

    original_x = fit.precomputed_x_data.copy()
    original_y = fit.precomputed_y_data.copy()

    # Mutate the source DataFrame in place, mirroring EditCommand's
    # iloc-based cell edit. If precomputed_x_data/y_data alias the
    # DataFrame's block memory (e.g. via a non-copying to_numpy()), this
    # mutation would leak into the "frozen" fit data.
    dataset.data.iloc[0, dataset.data.columns.get_loc("x")] = 999.0
    dataset.data.iloc[0, dataset.data.columns.get_loc("y")] = 888.0

    np.testing.assert_array_equal(fit.precomputed_x_data, original_x)
    np.testing.assert_array_equal(fit.precomputed_y_data, original_y)
    assert fit.precomputed_x_data[0] != 999.0
    assert fit.precomputed_y_data[0] != 888.0


def test_execute_out_of_range_returns_failure(app_context_with_chart, caplog):
    app_context, chart = app_context_with_chart
    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=5)

    with caplog.at_level(logging.WARNING):
        assert command.execute() is CommandResult.FAILURE
    assert len(chart.data_series) == 1
    assert len([s for s in chart.data_series if s.is_fit]) == 0
    app_context.get_ui_controller.return_value.show_error_message.assert_called_once()


def test_execute_logs_a_warning_when_chart_not_found(caplog):
    project = Mock()
    project.find_item.return_value = None
    app_state = Mock()
    app_state.has_project = True
    app_state.current_project = project
    app_context = Mock()
    app_context.get_app_state.return_value = app_state
    app_context.event_bus = Mock()

    command = ConvertSeriesToFitCommand(app_context, chart_id="missing", series_index=0)

    with caplog.at_level(logging.WARNING):
        assert command.execute() is CommandResult.FAILURE
    assert "missing" in caplog.text


def test_undo_restores_the_original_series(app_context_with_chart, chart_with_series):
    app_context, chart = app_context_with_chart
    _, original_series = chart_with_series

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)
    command.execute()

    command.undo()

    assert len(chart.data_series) == 1
    assert len([s for s in chart.data_series if s.is_fit]) == 0
    restored = chart.data_series[0]
    assert restored.dataset_id == original_series.dataset_id
    assert restored.x_column_id == original_series.x_column_id
    assert restored.y_column_id == original_series.y_column_id
    assert restored.label == original_series.label


def test_undo_restores_the_original_series_at_its_original_position(app_context_with_chart, dataset):
    """With another series present, undo must reinsert the converted
    series at its original z-order index, not just anywhere -- this
    exercises the real-index bookkeeping (series_index)
    directly, per Task 9's real-index-vs-equality lesson."""
    app_context, chart = app_context_with_chart
    chart.add_data_series(
        dataset.id,
        x_column_id=dataset.column_id("x"),
        y_column_id=dataset.column_id("y"),
        label="Second Series",
    )
    # chart.data_series is now [My Series, Second Series].

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=1)
    assert command.execute() is CommandResult.SUCCESS

    # "Second Series" was replaced in-place by its FIT counterpart, so
    # data_series still holds 2 entries: [My Series, <fit>].
    assert len(chart.data_series) == 2
    assert len([s for s in chart.data_series if s.is_fit]) == 1

    command.undo()

    assert len(chart.data_series) == 2
    assert len([s for s in chart.data_series if s.is_fit]) == 0
    assert chart.data_series[0].label == "My Series"
    assert chart.data_series[1].label == "Second Series"


def test_redo_converts_again(app_context_with_chart):
    app_context, chart = app_context_with_chart
    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)

    command.execute()
    command.undo()
    command.redo()

    assert len(chart.data_series) == 1
    assert len([s for s in chart.data_series if s.is_fit]) == 1


def test_datetime_x_column_is_coerced_to_numeric_and_json_safe(app_context_with_chart):
    """Regression test for final-review Fix 1 (#298): a non-numeric (e.g.
    datetime64) source column must not be snapshotted as-is into the
    FIT-type DataSeries's precomputed_x_data/precomputed_y_data.
    Chart.to_dict() calls .tolist() on those arrays and the project save
    path json.dumps()s the result with no
    custom encoder, so a raw datetime64 dtype would make the project
    fail to save -- and since ProjectDataManager.save() truncates the
    zip before writing, a failed save can destroy the previously-saved
    project file.
    """
    app_context, chart = app_context_with_chart

    project = app_context.get_app_state.return_value.current_project
    datetime_dataset = Dataset(
        id="ds-datetime",
        name="DS-Datetime",
        data=pd.DataFrame({
            "x": pd.to_datetime(["2024-01-01", "2024-01-02", "2024-01-03"]),
            "y": [10.0, 20.0, 30.0],
        }),
    )
    original_find_item = project.find_item.side_effect

    def _find_item(item_id):
        if item_id == datetime_dataset.id:
            return datetime_dataset
        return original_find_item(item_id)

    project.find_item.side_effect = _find_item

    datetime_series = chart.add_data_series(
        datetime_dataset.id,
        x_column_id=datetime_dataset.column_id("x"),
        y_column_id=datetime_dataset.column_id("y"),
        label="Datetime Series",
    )
    series_index = chart.data_series.index(datetime_series)

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=series_index)

    assert command.execute() is CommandResult.SUCCESS

    fit = next(f for f in [s for s in chart.data_series if s.is_fit] if f.label == "Datetime Series")
    assert np.issubdtype(fit.precomputed_x_data.dtype, np.number)
    assert np.issubdtype(fit.precomputed_y_data.dtype, np.number)

    # Must round-trip through Chart.to_dict() -> json.dumps() without
    # raising (this is what the project save path does).
    json.dumps(chart.to_dict())


def test_wholly_non_numeric_x_column_fails_instead_of_producing_an_all_nan_fit(app_context_with_chart):
    """A source column that's genuinely non-numeric (every value fails to
    coerce) must reject the conversion with the existing "could not read
    source data" error, not silently succeed with an all-NaN fit curve
    that renders nothing and gives the user no indication anything went
    wrong -- recoverable only via undo."""
    app_context, chart = app_context_with_chart

    project = app_context.get_app_state.return_value.current_project
    text_dataset = Dataset(
        id="ds-text",
        name="DS-Text",
        data=pd.DataFrame({
            "x": ["alpha", "beta", "gamma"],
            "y": [10.0, 20.0, 30.0],
        }),
    )
    original_find_item = project.find_item.side_effect

    def _find_item(item_id):
        if item_id == text_dataset.id:
            return text_dataset
        return original_find_item(item_id)

    project.find_item.side_effect = _find_item

    text_series = chart.add_data_series(
        text_dataset.id,
        x_column_id=text_dataset.column_id("x"),
        y_column_id=text_dataset.column_id("y"),
        label="Text Series",
    )
    series_index = chart.data_series.index(text_series)

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=series_index)

    assert command.execute() is CommandResult.FAILURE
    assert not any(f.label == "Text Series" for f in [s for s in chart.data_series if s.is_fit])
    assert any(s.label == "Text Series" for s in chart.data_series)
    app_context.get_ui_controller.return_value.show_error_message.assert_called_once()


def test_a_non_empty_but_unresolvable_confidence_column_fails_the_whole_conversion(app_context_with_chart, dataset):
    """A confidence column id must be either empty ("no confidence band",
    valid) or resolve to real numeric data -- a non-empty pick that
    fails to resolve (e.g. wholly non-numeric) must reject the WHOLE
    conversion, not silently succeed with a confidence_lower_column_id
    that points at a column the fit's confidence_lower array doesn't
    actually reflect."""
    app_context, chart = app_context_with_chart
    dataset.data["label"] = ["a", "b", "c"]
    dataset._sync_column_ids()

    command = ConvertSeriesToFitCommand(
        app_context, chart_id="chart-1", series_index=0,
        confidence_lower_column_id=dataset.column_id("label"),
    )

    assert command.execute() is CommandResult.FAILURE
    assert len([s for s in chart.data_series if s.is_fit]) == 0
    assert len(chart.data_series) == 1


def test_a_column_with_some_unconvertible_values_still_succeeds(app_context_with_chart):
    """Only a WHOLLY unusable column is rejected -- a column with some
    real numeric values alongside a few unconvertible ones still
    converts fine (NaN mixed with real data is normal/expected)."""
    app_context, chart = app_context_with_chart

    project = app_context.get_app_state.return_value.current_project
    mixed_dataset = Dataset(
        id="ds-mixed",
        name="DS-Mixed",
        data=pd.DataFrame({
            "x": ["1.0", "not-a-number", "3.0"],
            "y": [10.0, 20.0, 30.0],
        }),
    )
    original_find_item = project.find_item.side_effect

    def _find_item(item_id):
        if item_id == mixed_dataset.id:
            return mixed_dataset
        return original_find_item(item_id)

    project.find_item.side_effect = _find_item

    mixed_series = chart.add_data_series(
        mixed_dataset.id,
        x_column_id=mixed_dataset.column_id("x"),
        y_column_id=mixed_dataset.column_id("y"),
        label="Mixed Series",
    )
    series_index = chart.data_series.index(mixed_series)

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=series_index)

    assert command.execute() is CommandResult.SUCCESS
    fit = next(f for f in [s for s in chart.data_series if s.is_fit] if f.label == "Mixed Series")
    assert fit.precomputed_x_data[0] == 1.0
    assert np.isnan(fit.precomputed_x_data[1])
    assert fit.precomputed_x_data[2] == 3.0


def test_empty_series_label_falls_back_to_custom_fit(app_context_with_chart, dataset):
    """Regression test for final-review Fix 3 (#298): an empty (but
    normal/supported) series label must not produce an unlabeled fit --
    fit cards render `fit.label` with no fallback, unlike
    series cards.
    """
    app_context, chart = app_context_with_chart

    unlabeled_series = chart.add_data_series(
        dataset.id,
        x_column_id=dataset.column_id("x"),
        y_column_id=dataset.column_id("y"),
        label="",
    )
    series_index = chart.data_series.index(unlabeled_series)

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=series_index)

    assert command.execute() is CommandResult.SUCCESS

    fit = [s for s in chart.data_series if s.is_fit][-1]
    assert fit.label == "Custom Fit"


def test_cleanup_releases_bookkeeping(app_context_with_chart):
    app_context, _chart = app_context_with_chart
    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)
    command.execute()

    assert command.removed_series is not None
    assert command._fit is not None

    command.cleanup()
    assert command.removed_series is None
    assert command._fit is None


def test_the_fit_keeps_the_series_opacity_visibility_and_column_names(app_context_with_chart):
    """The fit takes over the series' slot, so it keeps the generic
    DataSeries fields the series had -- not just dataset/ids/label/axis."""
    app_context, chart = app_context_with_chart
    series = chart.data_series[0]
    series.alpha = 0.4
    series.visible = False
    series.x_column = "x"
    series.y_column = "y"

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)
    assert command.execute() is CommandResult.SUCCESS

    fit = chart.data_series[0]
    assert fit.series_type == SeriesType.FIT
    assert fit.alpha == 0.4
    assert fit.visible is False
    assert fit.x_column == "x"
    assert fit.y_column == "y"


def test_converting_an_existing_fit_is_refused_and_leaves_it_untouched(app_context_with_chart):
    app_context, chart = app_context_with_chart
    chart.data_series.clear()
    auto_fit = chart.add_fit_series(
        "ds-1", x_data=np.array([1.0, 2.0]), y_data=np.array([5.0, 6.0]),
        label="Linear Fit", style=FitStyle(fit_type="Linear", fit_params={"a": 1.0}),
    )

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)

    assert command.execute() is CommandResult.FAILURE
    assert chart.data_series[0] is auto_fit
    assert auto_fit.style.fit_type == "Linear"
    np.testing.assert_array_equal(auto_fit.precomputed_y_data, np.array([5.0, 6.0]))
    app_context.get_ui_controller.return_value.show_error_message.assert_called_once()


@pytest.mark.parametrize("chart_type", ["colormap", "scatter3d"])
def test_converting_on_a_chart_type_that_does_not_allow_fits_is_refused(app_context_with_chart, chart_type):
    app_context, chart = app_context_with_chart
    chart.set_chart_type(chart_type)
    original_type = chart.data_series[0].series_type

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)

    assert command.execute() is CommandResult.FAILURE
    assert chart.data_series[0].series_type == original_type
    app_context.get_ui_controller.return_value.show_error_message.assert_called_once()


def test_converting_an_existing_fit_on_a_disallowed_chart_type_reports_already_a_fit(app_context_with_chart):
    """Minor 5 (round-2 review): converting an already-FIT series is the
    more specific, more useful error -- report "already a fit" even when
    the chart's type also happens to disallow fits, rather than the
    generic "Fits aren't available on <type> charts." message."""
    app_context, chart = app_context_with_chart
    chart.data_series.clear()
    auto_fit = chart.add_fit_series(
        "ds-1", x_data=np.array([1.0, 2.0]), y_data=np.array([5.0, 6.0]),
        label="Linear Fit", style=FitStyle(fit_type="Linear", fit_params={"a": 1.0}),
    )
    chart.set_chart_type("colormap")

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)

    assert command.execute() is CommandResult.FAILURE
    assert chart.data_series[0] is auto_fit
    app_context.get_ui_controller.return_value.show_error_message.assert_called_once_with(
        "Convert to Fit Error", "That entry is already a fit."
    )


def test_redo_refuses_without_corrupting_data_series_if_chart_type_changed_since_undo(app_context_with_chart):
    """Round-2 review (Minor 2): if the chart's type was switched to one
    that disallows fits between an undo and a later redo, redo() must
    refuse cleanly -- via ABORTED -- rather than leave a phantom entry on
    the undo stack whose series_index no longer matches what's really at
    that position in chart.data_series."""
    app_context, chart = app_context_with_chart

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)

    assert command.execute() is CommandResult.SUCCESS
    assert command.undo() is CommandResult.SUCCESS
    series_after_undo = list(chart.data_series)

    chart.set_chart_type("colormap")

    assert command.redo() is CommandResult.ABORTED
    assert chart.data_series == series_after_undo


def test_converting_a_fill_target_keeps_dependent_fills_pointing_at_its_slot(app_context_with_chart, dataset):
    app_context, chart = app_context_with_chart
    other = chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"), label="Other",
    )
    other.style.fill_to_index = 0

    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)
    assert command.execute() == CommandResult.SUCCESS
    assert other.style.fill_to_index == 0

    assert command.undo() == CommandResult.SUCCESS
    assert chart.data_series[1].style.fill_to_index == 0


@pytest.mark.parametrize("y_axis, twin_axis, tag", [
    (YAxis.PRIMARY, YAxis.SECONDARY, "Y₂"), (YAxis.SECONDARY, YAxis.PRIMARY, "Y₁"),
])
def test_twin_y_trace_stays_as_its_own_series(app_context_with_chart, dataset, y_axis, twin_axis, tag):
    """A fit has no twin Y column, but converting must not remove a visible trace (#797)."""
    app_context, chart = app_context_with_chart
    series = chart.data_series[0]
    series.y_axis = y_axis
    series.style.twin_y_column_id = dataset.column_id("y_upper")
    series.style.twin_y_color = "#123456"
    series.style.fill_enabled = True
    series.style.line_width = 5.0
    chart.add_data_series(dataset.id, label="other")
    before = chart.to_dict()["data_series"]
    command = ConvertSeriesToFitCommand(app_context, chart_id="chart-1", series_index=0)

    assert command.execute() is CommandResult.SUCCESS

    assert [s.is_fit for s in chart.data_series] == [True, False, False]
    twin = chart.data_series[2]
    assert (twin.dataset_id, twin.x_column_id, twin.y_column_id) == (dataset.id, dataset.column_id("x"), dataset.column_id("y_upper"))
    assert (twin.y_axis, twin.label, twin.has_twin_y_column) == (twin_axis, f"My Series ({tag})", False)
    assert (twin.style.color, twin.style.line_width, twin.style.fill_enabled) == ("#123456", 5.0, False)
    after = chart.to_dict()["data_series"]

    for _ in range(2):
        assert command.undo() is CommandResult.SUCCESS
        assert chart.to_dict()["data_series"] == before
        assert command.redo() is CommandResult.SUCCESS
        assert chart.to_dict()["data_series"] == after
