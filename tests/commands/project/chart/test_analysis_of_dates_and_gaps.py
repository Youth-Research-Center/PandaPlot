"""Analysis of chart series with a date X axis, unusable cells or a secondary Y axis, against real app objects."""

import numpy as np
import pandas as pd
import pytest

from pandaplot.analysis import AnalysisType, SignalAnalysisType
from pandaplot.app import build_app_context
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.project.chart.analyze_chart_series_command import AnalyzeChartSeriesCommand
from pandaplot.commands.project.chart.chart_signal_analysis_command import ChartSignalAnalysisCommand
from pandaplot.commands.project.chart.series_xy import quick_plot_y_axis
from pandaplot.models.project import Project
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.items.chart import YAxis
from pandaplot.utils.errors import UserFacingError

DAYS = pd.Series(pd.date_range("2024-01-01", periods=4))


@pytest.fixture
def add_chart(qapp):
    app_context = build_app_context()
    project = Project("P")
    app_context.get_app_state().load_project(project)

    def add(x, y, *, y_axis=YAxis.PRIMARY):
        dataset = Dataset(name="D", data=pd.DataFrame({"t": x, "y": y}))
        project.add_item(dataset)
        chart = Chart(name="C")
        chart.add_data_series(
            dataset_id=dataset.id, x_column_id=dataset.column_id("t"), y_column_id=dataset.column_id("y"),
            x_column="t", y_column="y", label="y",
        )
        chart.data_series[0].y_axis = y_axis
        project.add_item(chart)
        return app_context, chart

    return add


def _analyze(app_context, chart, analysis_type, **parameters):
    command = AnalyzeChartSeriesCommand(app_context, chart.id, 0, analysis_type, parameters=parameters)
    return command.run_analysis()[0]


def test_derivative_of_a_date_axis_is_per_day_and_keeps_the_dates(add_chart):
    result = _analyze(*add_chart(DAYS, [0.0, 1.0, 2.0, 3.0]), AnalysisType.DERIVATIVE)

    assert list(result.columns) == ["t", "d(y)/dt (per day)"]
    assert result["t"].tolist() == DAYS.tolist()
    np.testing.assert_allclose(result["d(y)/dt (per day)"], 1.0)


def test_derivative_of_a_segment_keeps_the_matching_dates(add_chart):
    result = _analyze(*add_chart(DAYS, [0.0, 1.0, 2.0, 3.0]), AnalysisType.DERIVATIVE, start_index=1, end_index=3)

    assert result["t"].tolist() == DAYS.iloc[1:3].tolist()


def test_integral_of_a_date_axis_is_in_days(add_chart):
    result = _analyze(*add_chart(DAYS, [1.0, 1.0, 1.0, 1.0]), AnalysisType.INTEGRAL)

    np.testing.assert_allclose(result["∫ y dt (days)"], [0, 1, 2, 3])


@pytest.mark.parametrize("dates", [DAYS, DAYS.dt.tz_localize("Europe/Zagreb"), DAYS - DAYS[0]], ids=["dates", "time zone", "durations"])
def test_interpolation_of_a_date_axis_returns_the_same_kind_of_x(add_chart, dates):
    result = _analyze(*add_chart(dates, [0.0, 1.0, 2.0, 3.0]), AnalysisType.INTERPOLATION, method="linear", num_points=7)

    assert result["t"].iloc[1] == dates.iloc[0] + pd.Timedelta(hours=12)
    assert result["t"].iloc[-1] == dates.iloc[-1]
    np.testing.assert_allclose(result["y (interpolated)"], np.arange(7) / 2)


@pytest.mark.parametrize("bad", ["n/a?", np.inf, None])
def test_an_unusable_cell_is_left_out(add_chart, bad):
    result = _analyze(*add_chart([0, 1, 2, 3, 4], [1, 1, bad, 1, 1]), AnalysisType.INTEGRAL)

    assert result["t"].tolist() == [0, 1, 3, 4]
    np.testing.assert_allclose(result["∫ y dt"], [0, 1, 3, 4])


def test_a_date_y_column_is_refused(add_chart):
    with pytest.raises(UserFacingError, match="'y' contains dates"):
        _analyze(*add_chart([0, 1, 2, 3], DAYS), AnalysisType.DERIVATIVE)


def test_resolve_point_returns_the_date(add_chart):
    app_context, chart = add_chart(DAYS, [0.0, 1.0, 2.0, 3.0])

    assert AnalyzeChartSeriesCommand(app_context, chart.id, 0, AnalysisType.DERIVATIVE).resolve_point(2) == (DAYS[2], 2.0)


def _plot_peaks(qtbot, app_context, chart, **parameters):
    finished = []
    command = ChartSignalAnalysisCommand(
        app_context, chart.id, 0, SignalAnalysisType.PEAKS, parameters=parameters,
        plot_result=True, plot_target_chart_id=chart.id, on_complete=finished.append,
    )
    app_context.get_command_executor().execute_command(command)
    qtbot.waitUntil(lambda: bool(finished))
    assert finished == [CommandResult.SUCCESS]
    project = app_context.get_app_state().current_project
    return project.find_item(command.result_dataset_id), chart.data_series[-1]


def test_peaks_are_plotted_at_their_x_position_on_the_source_axis(add_chart, qtbot):
    heights = [0, 0, 0, 5, 0, 0, 9, 0, 0, 0]
    app_context, chart = add_chart(np.arange(100.0, 110.0), heights, y_axis=YAxis.SECONDARY)

    dataset, series = _plot_peaks(qtbot, app_context, chart, start_index=4, end_index=10)

    assert (series.dataset_id, series.x_column, series.y_column, series.y_axis) == (dataset.id, "t", "Value", YAxis.SECONDARY)
    assert dataset.data[["t", "Value", "Index"]].to_numpy().tolist() == [[106.0, 9.0, 2.0]]


def test_peaks_on_a_date_axis_are_plotted_at_their_dates(add_chart, qtbot):
    app_context, chart = add_chart(DAYS, [0.0, 0.0, 4.0, 0.0])

    dataset, _series = _plot_peaks(qtbot, app_context, chart)

    assert dataset.data["t"].tolist() == [DAYS[2]]


def test_only_results_on_the_same_scale_use_the_source_axis(add_chart):
    _app_context, chart = add_chart([0, 1], [0, 1], y_axis=YAxis.SECONDARY)

    assert quick_plot_y_axis(chart, 0, chart.id, AnalysisType.SMOOTHING) is YAxis.SECONDARY
    assert quick_plot_y_axis(chart, 0, chart.id, AnalysisType.DERIVATIVE) is YAxis.PRIMARY
    assert quick_plot_y_axis(chart, 0, "another chart", AnalysisType.SMOOTHING) is YAxis.PRIMARY
    assert quick_plot_y_axis(chart, 5, chart.id, AnalysisType.SMOOTHING) is YAxis.PRIMARY
    assert quick_plot_y_axis(None, 0, None, AnalysisType.SMOOTHING) is YAxis.PRIMARY
