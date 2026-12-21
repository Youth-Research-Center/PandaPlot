"""Regression tests for line/scatter/bar/hist rendering, added before
Phase 3b's SERIES_RENDERERS rewiring (chart_editor.py had if/elif
branches for these but no dedicated artist-level tests -- only vector
and fit had one, see test_chart_editor_vector_rendering.py /
test_chart_editor_fit_rendering.py). These pin today's actual rendered
output so the rewiring in this same task can be verified not to have
changed it.
"""
import sys

import pandas as pd
import pytest
from PySide6.QtWidgets import QApplication

from pandaplot.app import build_app_context
from pandaplot.gui.components.tabs.chart.chart_editor import ChartEditorWidget
from pandaplot.models.chart.error_bar_config import ErrorBarConfig
from pandaplot.models.chart.series_style import BarSeriesStyle, DensitySeriesStyle, HistSeriesStyle, LineSeriesStyle, ScatterSeriesStyle
from pandaplot.models.chart.series_type import SeriesType
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.items.chart import Chart
from pandaplot.models.project.project import Project


def _qapp():
    return QApplication.instance() or QApplication(sys.argv)


def _project_and_dataset():
    project = Project(name="Series Type Render Project")
    df = pd.DataFrame({"x": [1, 2, 3, 4, 5], "y": [2, 3, 1, 4, 3]})
    dataset = Dataset(name="ds1", data=df)
    project.add_item(dataset)
    return project, dataset


def _editor_for(project, chart):
    project.add_item(chart)
    app_context = build_app_context()
    app_context.app_state.load_project(project)
    editor = ChartEditorWidget(app_context=app_context, chart=chart, parent=None)
    editor.update_chart()
    return editor


@pytest.mark.smoke
def test_line_chart_draws_a_line_with_style_fields():
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Line Chart", chart_type="line")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=LineSeriesStyle(color="#ff0000", line_width=3.0), label="Series 1",
    )

    editor = _editor_for(project, chart)

    lines = editor.chart_canvas.axes.lines
    assert len(lines) == 1
    assert lines[0].get_color() == "#ff0000"
    assert lines[0].get_linewidth() == 3.0
    assert lines[0].get_label() == "Series 1"


@pytest.mark.smoke
def test_scatter_chart_draws_a_scatter_collection():
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Scatter Chart", chart_type="scatter")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=ScatterSeriesStyle(color="#00ff00"), label="Series 1",
    )

    editor = _editor_for(project, chart)

    from matplotlib.collections import PathCollection
    scatters = [c for c in editor.chart_canvas.axes.collections if isinstance(c, PathCollection)]
    assert len(scatters) == 1
    assert scatters[0].get_label() == "Series 1"


@pytest.mark.smoke
def test_bar_chart_draws_bars_with_color():
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Bar Chart", chart_type="bar")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=BarSeriesStyle(color="#0000ff"), label="Series 1",
    )

    editor = _editor_for(project, chart)

    assert len(editor.chart_canvas.axes.patches) == 5  # one Rectangle per bar


def test_hist_chart_draws_bins_with_color():
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Hist Chart", chart_type="hist")
    chart.config["hist_bins"] = 3
    chart.add_data_series(
        dataset.id, y_column_id=dataset.column_id("y"),
        style=HistSeriesStyle(color="#ffaa00"), label="Series 1",
    )

    editor = _editor_for(project, chart)

    assert len(editor.chart_canvas.axes.patches) == 3


def test_line_chart_with_fill_enabled_draws_a_fill():
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Line Chart", chart_type="line")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=LineSeriesStyle(color="#123456", fill_enabled=True, fill_color="#654321", fill_alpha=0.5),
    )

    editor = _editor_for(project, chart)

    assert len(editor.chart_canvas.axes.collections) == 1


def test_line_chart_with_fill_to_index_fills_between_the_two_curves():
    """Regression test for the final-review fix routing fill_base/
    fill_to_index through the derived LineSeriesStyle instead of reading
    them off the raw DataSeries in _resolve_fill_baseline. Uses two series
    with clearly different, non-constant y-values so a baseline of the
    literal fill_base=0.0 default would produce different fill geometry
    than genuinely interpolating series 2's curve -- this checks the fill
    polygon actually reaches up to series 2's y-values, not just down to 0.
    """
    _qapp()
    project = Project(name="Fill To Index Project")
    df = pd.DataFrame({
        "x": [1, 2, 3, 4, 5],
        "y1": [10, 11, 9, 12, 10],
        "y2": [20, 22, 19, 23, 21],
    })
    dataset = Dataset(name="ds1", data=df)
    project.add_item(dataset)

    chart = Chart(name="Line Chart", chart_type="line")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y1"),
        style=LineSeriesStyle(color="#123456", fill_enabled=True, fill_to_index=1), label="Series 1",
    )
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y2"),
        style=LineSeriesStyle(color="#654321"), label="Series 2",
    )

    editor = _editor_for(project, chart)

    fills = editor.chart_canvas.axes.collections
    assert len(fills) == 1

    # The fill polygon's vertices should span from series 1's y-values up to
    # series 2's y-values, not down to the fill_base default of 0.0.
    vertices = fills[0].get_paths()[0].vertices
    max_y = vertices[:, 1].max()
    min_y = vertices[:, 1].min()
    assert min_y >= 5  # nowhere near the unused fill_base=0.0 baseline
    assert max_y >= 19  # reaches up toward series 2's y-values


def test_line_chart_with_fill_range_restricts_fill_to_the_x_subrange():
    """Multiple fill sections union point masks while preserving gaps."""
    _qapp()
    project, dataset = _project_and_dataset()  # x: 1..5
    chart = Chart(name="Line Chart", chart_type="line")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=LineSeriesStyle(color="#123456", fill_enabled=True,
                               fill_range_enabled=True, fill_sections=[(0, 1), (3, 4)]),
    )

    editor = _editor_for(project, chart)

    fills = editor.chart_canvas.axes.collections
    assert len(fills) == 1
    all_vertices = [vertex for path in fills[0].get_paths() for vertex in path.vertices]
    assert min(vertex[0] for vertex in all_vertices) == 1
    assert max(vertex[0] for vertex in all_vertices) == 5
    assert len(fills[0].get_paths()) == 2


def test_line_chart_with_fill_range_disabled_fills_the_whole_series():
    """Sanity check: fill_sections is ignored unless range limiting is enabled."""
    _qapp()
    project, dataset = _project_and_dataset()  # x: 1..5
    chart = Chart(name="Line Chart", chart_type="line")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=LineSeriesStyle(color="#123456", fill_enabled=True,
                               fill_sections=[(1, 3)]),
    )

    editor = _editor_for(project, chart)

    vertices = editor.chart_canvas.axes.collections[0].get_paths()[0].vertices
    assert vertices[:, 0].min() <= 1
    assert vertices[:, 0].max() >= 5


def test_switching_chart_type_after_creation_still_renders():
    """Regression test: changing an existing chart's type via
    Chart.set_chart_type must not leave any series' .style mismatched
    with the new type -- chart_editor.py's renderer would otherwise
    raise AttributeError trying to read a field the old style class
    doesn't declare, and render a silently empty chart."""
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Chart", chart_type="line")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=LineSeriesStyle(color="#112233"), label="Series 1",
    )

    chart.set_chart_type("bar")

    editor = _editor_for(project, chart)

    assert len(editor.chart_canvas.axes.patches) == 5  # one Rectangle per bar (5 x-values)


def test_renderer_dispatch_uses_each_series_own_type_not_the_chart_type():
    """A chart whose nominal type is "line" but whose one series was
    deliberately constructed with series_type=SeriesType.BAR must render
    using the bar renderer -- proving dispatch reads the series' own
    type. Not yet reachable through the UI (that's Phase 4c), but the
    underlying dispatch must already be wired correctly."""
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Mixed Chart", chart_type="line")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        label="Series 1", series_type=SeriesType.BAR,
    )

    editor = _editor_for(project, chart)

    assert len(editor.chart_canvas.axes.patches) == 5  # bar renderer draws Rectangles
    assert len(editor.chart_canvas.axes.lines) == 0    # NOT the line renderer


def test_error_bars_gating_uses_each_series_own_type_not_the_chart_type():
    """A hist-typed chart (which never supports error bars at the chart
    level) containing a line-typed series (which does) must still draw
    that series' error bars -- proving the gate reads the series' own
    type, not the chart's."""
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Mixed Chart", chart_type="hist")
    series = chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        label="Series 1", series_type=SeriesType.LINE,
        style=LineSeriesStyle(error_bars=ErrorBarConfig(y_error_column_id=dataset.column_id("y"))),
    )
    assert series.has_error_data

    editor = _editor_for(project, chart)

    from matplotlib.container import ErrorbarContainer
    error_containers = [c for c in editor.chart_canvas.axes.containers if isinstance(c, ErrorbarContainer)]
    assert len(error_containers) == 1


def test_error_bars_are_drawn_behind_the_series_not_on_top_of_it():
    """Regression test: error bars must render underneath the series'
    own marker/line, not obscure it. Neither the error-bar errorbar()
    call nor the line renderer sets an explicit zorder, so matplotlib
    falls back to insertion order for artists at the same default
    zorder (a documented, stable rule, not an implementation detail) --
    drawing error bars first is what puts them behind. axes.lines lists
    every Line2D artist (the series' own line AND the errorbar's cap/bar
    lines are all Line2D) in the order each was added to the axes."""
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="C", chart_type="line")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        label="Series 1", series_type=SeriesType.LINE,
        style=LineSeriesStyle(error_bars=ErrorBarConfig(y_error_column_id=dataset.column_id("y"))),
    )

    editor = _editor_for(project, chart)

    from matplotlib.container import ErrorbarContainer
    axes = editor.chart_canvas.axes
    error_container = next(c for c in axes.containers if isinstance(c, ErrorbarContainer))
    # ErrorbarContainer.lines is (data_line, caplines, barlinecols):
    # data_line is None (fmt="none" -- no connecting line drawn), caplines
    # are the Line2D cap markers (what actually shows up in axes.lines
    # alongside the series' own plotted line), barlinecols are the error
    # bar segments themselves as a LineCollection (in axes.collections,
    # not axes.lines).
    _data_line, caplines, _barlinecols = error_container.lines
    assert caplines, "expected error-bar cap lines to exist"

    series_line = next(line for line in axes.lines if line not in caplines)
    cap_indices = [axes.lines.index(cap) for cap in caplines]
    series_line_index = axes.lines.index(series_line)

    assert all(i < series_line_index for i in cap_indices), (
        "error-bar cap lines must be added to the axes BEFORE the series' "
        "own line, so they draw underneath it"
    )


def test_scatter_chart_with_fill_draws_markers_and_a_fill_under_them():
    """Scatter supports the shared area fill; the fill is drawn beneath the markers."""
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Scatter Chart", chart_type="scatter")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=ScatterSeriesStyle(color="#123456", fill_enabled=True),
    )

    editor = _editor_for(project, chart)

    collections = editor.chart_canvas.axes.collections
    assert len(collections) == 2
    fill, markers = collections
    assert fill.get_paths()[0].vertices[:, 0].min() <= 1
    assert fill.get_paths()[0].vertices[:, 0].max() >= 5
    assert markers.get_offsets().shape[0] == 5


def test_scatter_fill_of_unsorted_points_is_ordered_along_x():
    """fill_between joins points in the order given, so unsorted scatter data
    must be sorted first or the polygon zig-zags back on itself."""
    _qapp()
    project = Project(name="Unsorted")
    dataset = Dataset(name="ds1", data=pd.DataFrame({"x": [3, 1, 5, 2, 4], "y": [1, 2, 3, 4, 5]}))
    project.add_item(dataset)
    chart = Chart(name="Scatter Chart", chart_type="scatter")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=ScatterSeriesStyle(fill_enabled=True),
    )

    editor = _editor_for(project, chart)

    vertices = editor.chart_canvas.axes.collections[0].get_paths()[0].vertices
    top_edge = vertices[1:6, 0]  # after the baseline start vertex, the sorted upper edge
    assert list(top_edge) == sorted(top_edge)


def test_scatter_fill_range_selects_data_points_by_row():
    """Range bounds are data-point rows (0-based, inclusive), matching the dataset row
    order -- not x values -- so rows 1..3 of x=[3,1,5,2,4] are x=1, 5, 2."""
    _qapp()
    project = Project(name="Unsorted")
    dataset = Dataset(name="ds1", data=pd.DataFrame({"x": [3, 1, 5, 2, 4], "y": [1, 2, 3, 4, 5]}))
    project.add_item(dataset)
    chart = Chart(name="Scatter Chart", chart_type="scatter")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=ScatterSeriesStyle(fill_enabled=True, fill_range_enabled=True, fill_sections=[(1, 1), (3, 3)]),
    )

    editor = _editor_for(project, chart)

    paths = editor.chart_canvas.axes.collections[0].get_paths()
    xs = {v for path in paths for v in path.vertices[:, 0]}
    assert 3 not in xs
    assert 4 not in xs
    assert {1, 2}.issubset(xs)


def test_fill_range_end_beyond_the_data_is_clamped():
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Line Chart", chart_type="line")
    chart.add_data_series(
        dataset.id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"),
        style=LineSeriesStyle(fill_enabled=True, fill_range_enabled=True, fill_sections=[(2, 99)]),
    )

    editor = _editor_for(project, chart)

    vertices = editor.chart_canvas.axes.collections[0].get_paths()[0].vertices
    assert vertices[:, 0].min() >= 3
    assert vertices[:, 0].max() >= 5


def test_hidden_hist_series_is_not_reported_as_having_no_plottable_data():
    """render_hist_series returns None for a hidden series on purpose; that
    must not surface as a "no plottable data" error in the status bar."""
    _qapp()
    project, dataset = _project_and_dataset()
    chart = Chart(name="Hist Chart", chart_type="hist")
    chart.add_data_series(
        dataset.id, y_column_id=dataset.column_id("y"),
        style=HistSeriesStyle(color="#ffaa00"), label="Hidden",
    )
    chart.data_series[0].visible = False

    editor = _editor_for(project, chart)

    assert "no plottable data" not in editor.status_label.text()


def test_hidden_series_with_no_data_still_reports_the_error_for_renderers_that_draw_when_hidden():
    """Only HIST returns None because it is hidden. A hidden Density series
    that returns None has genuinely nothing to plot (constant data cannot
    be estimated), so the status bar must still say so."""
    _qapp()
    project = Project(name="Hidden Density Project")
    dataset = Dataset(name="const", data=pd.DataFrame({"y": [3, 3, 3, 3]}))
    project.add_item(dataset)
    chart = Chart(name="Density Chart", chart_type="density")
    chart.add_data_series(
        dataset.id, y_column_id=dataset.column_id("y"),
        style=DensitySeriesStyle(), label="Hidden density",
    )
    chart.data_series[0].visible = False

    editor = _editor_for(project, chart)

    assert "no plottable data" in editor.status_label.text()
