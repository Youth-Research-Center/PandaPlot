"""Tests for model-level chart state snapshot/restore helpers."""

import numpy as np

from pandaplot.models.chart.fit_style import FitStyle
from pandaplot.models.chart.series_style import LineSeriesStyle
from pandaplot.models.project.items.chart import (
    Chart,
    restore_chart_state,
    snapshot_chart_state,
)


def _make_chart():
    chart = Chart(name="My Chart")
    chart.add_data_series("ds1", "x", "y", label="s1", style=LineSeriesStyle(color="#112233"))
    return chart


def test_restore_reverts_config_type_and_series_but_keeps_the_name():
    chart = _make_chart()
    snap = snapshot_chart_state(chart)

    chart.config["x_label"] = "changed"
    chart.chart_type = "scatter"
    chart.name = "Renamed"
    chart.data_series[0].style.color = "#ffffff"

    restore_chart_state(chart, snap)

    assert chart.config["x_label"] == ""
    assert chart.chart_type == "line"
    # Renaming has its own command, so a restore must not undo it.
    assert "name" not in snap
    assert chart.name == "Renamed"
    assert chart.data_series[0].style.color == "#112233"


def test_snapshot_is_a_deep_copy_of_config():
    chart = _make_chart()
    snap = snapshot_chart_state(chart)
    chart.config["title"] = "mutated after snapshot"
    assert snap["config"]["title"] == "My Chart"


def test_restore_recreates_removed_series():
    chart = _make_chart()
    snap = snapshot_chart_state(chart)
    chart.data_series.clear()
    restore_chart_state(chart, snap)
    assert len(chart.data_series) == 1
    assert chart.data_series[0].label == "s1"


def test_restore_reverts_background_style_fields():
    chart = _make_chart()
    snap = snapshot_chart_state(chart)

    chart.style["figure_background_color"] = "#000000"
    chart.style["axes_background_color"] = "#111111"

    restore_chart_state(chart, snap)

    assert chart.style["figure_background_color"] == "#ffffff"
    assert chart.style["axes_background_color"] == "#ffffff"


def test_restore_only_touches_fit_style_fields():
    chart = _make_chart()
    chart.add_fit_series(
        "ds1", x_data=np.array([1.0]), y_data=np.array([2.0]),
        label="Fit", style=FitStyle(color="#ff0000", line_width=2.0, fit_type="Linear"),
    )
    snap = snapshot_chart_state(chart)

    next(s for s in chart.data_series if s.is_fit).style.color = "#00ff00"
    next(s for s in chart.data_series if s.is_fit).style.line_width = 5.0

    restore_chart_state(chart, snap)

    assert next(s for s in chart.data_series if s.is_fit).style.color == "#ff0000"
    assert next(s for s in chart.data_series if s.is_fit).style.line_width == 2.0


def test_restore_reverts_fit_alpha():
    """Regression: fit opacity (alpha) must be part of the snapshot/restore
    cycle, same as color and line_width -- otherwise Revert silently leaves
    an opacity edit in place. Post-#304, a fit's opacity is the generic
    DataSeries.alpha field (FitStyle carries no alpha of its own)."""
    chart = _make_chart()
    chart.add_fit_series(
        source_dataset_id="ds1",
        x_data=np.array([1.0]), y_data=np.array([2.0]),
        label="Linear",
        style=FitStyle(),
        alpha=1.0,
    )
    snap = snapshot_chart_state(chart)

    next(s for s in chart.data_series if s.is_fit).alpha = 0.3

    restore_chart_state(chart, snap)

    assert next(s for s in chart.data_series if s.is_fit).alpha == 1.0


def test_restore_reverts_fit_label():
    """Regression (#187): the fit's label -- editable via the same Data-tab
    field used for data-series labels -- was never snapshotted (only
    `fit.style` was), so Undo left a fit-data label edit in place even
    though the equivalent data-series edit correctly reverted."""
    chart = _make_chart()
    chart.add_fit_series(
        "ds1", x_data=np.array([1.0]), y_data=np.array([2.0]),
        label="Original Fit", style=FitStyle(fit_type="Linear"),
    )
    snap = snapshot_chart_state(chart)

    next(s for s in chart.data_series if s.is_fit).label = "Renamed Fit"

    restore_chart_state(chart, snap)

    assert next(s for s in chart.data_series if s.is_fit).label == "Original Fit"


def test_restore_reverts_a_manual_fits_source_and_data_edits():
    """Regression test (PR #309 review): a manually-converted fit's
    dataset/X/Y/confidence source columns and x_data/y_data are editable
    from the Data tab (#298 follow-up), same as a data series -- Reset
    (and ApplyChartPropertiesCommand's own undo/redo) must revert those
    edits too, not just style/label."""
    chart = _make_chart()
    chart.add_fit_series(
        "ds1", x_data=np.array([1.0, 2.0]), y_data=np.array([3.0, 4.0]),
        label="Custom Fit",
        style=FitStyle(fit_type="Custom", is_manual=True),
        source_x_column_id="x-col", source_y_column_id="y-col",
    )
    snap = snapshot_chart_state(chart)

    fit = next(s for s in chart.data_series if s.is_fit)
    fit.dataset_id = "ds2"
    fit.x_column_id = "x-col-2"
    fit.y_column_id = "y-col-2"
    fit.precomputed_x_data = np.array([99.0, 98.0])
    fit.precomputed_y_data = np.array([97.0, 96.0])

    restore_chart_state(chart, snap)

    restored = next(s for s in chart.data_series if s.is_fit)
    assert restored.dataset_id == "ds1"
    assert restored.x_column_id == "x-col"
    assert restored.y_column_id == "y-col"
    np.testing.assert_array_equal(restored.precomputed_x_data, np.array([1.0, 2.0]))
    np.testing.assert_array_equal(restored.precomputed_y_data, np.array([3.0, 4.0]))


def test_snapshot_restore_round_trips_fit_series():
    """(#304) FIT series live in data_series now, not a separate fit_data
    list -- snapshot/restore must round-trip them through data_series
    alone, same as any other series."""
    chart = Chart(name="c", chart_type="line")
    chart.add_fit_series(
        source_dataset_id="ds1", x_data=np.array([1.0]), y_data=np.array([2.0]),
        label="Fit", style=FitStyle(color="#123456"),
    )
    snap = snapshot_chart_state(chart)
    chart.data_series.clear()
    assert [s for s in chart.data_series if s.is_fit] == []

    restore_chart_state(chart, snap)
    assert len([s for s in chart.data_series if s.is_fit]) == 1
    assert next(s for s in chart.data_series if s.is_fit).style.color == "#123456"


def test_restore_reverts_fit_line_style():
    """Regression test for a bug that survived until this phase: only
    color/line_width/alpha were snapshotted, so line_style silently kept
    whatever the user changed it to even after Revert/Cancel."""
    chart = _make_chart()
    chart.add_fit_series(
        "ds1", x_data=np.array([1.0]), y_data=np.array([2.0]),
        label="Fit", style=FitStyle(line_style="solid", fit_type="Linear"),
    )
    snap = snapshot_chart_state(chart)

    next(s for s in chart.data_series if s.is_fit).style.line_style = "dotted"

    restore_chart_state(chart, snap)

    assert next(s for s in chart.data_series if s.is_fit).style.line_style == "solid"


def test_snapshot_shares_fit_arrays_instead_of_copying_them():
    from pandaplot.models.chart.fit_style import FitStyle

    chart = Chart(id="c", name="c")
    fit = chart.add_fit_series(
        "ds", np.array([1.0, 2.0]), np.array([3.0, 4.0]), "Fit",
        FitStyle(fit_type="Linear", confidence_lower=np.array([2.0, 3.0]), confidence_upper=np.array([4.0, 5.0])),
    )

    snapshot = snapshot_chart_state(chart)
    copied = snapshot["data_series"][0]

    assert copied is not fit
    assert copied.style is not fit.style
    assert copied.precomputed_x_data is fit.precomputed_x_data
    assert copied.style.confidence_lower is fit.style.confidence_lower
    # Everything else is still an independent copy.
    copied.style.fit_params["a"] = 1
    assert "a" not in fit.style.fit_params
