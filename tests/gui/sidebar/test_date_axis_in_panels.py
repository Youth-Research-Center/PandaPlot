"""The Fit and Chart Signal Analysis panels with a chart whose X axis holds dates."""

import pandas as pd
import pytest

from pandaplot.analysis import SignalAnalysisType
from pandaplot.app import build_app_context
from pandaplot.gui.components.sidebar.chart.series_result_messages import format_series_point
from pandaplot.gui.components.sidebar.chart_signal.chart_signal_analysis_panel import ChartSignalAnalysisPanel
from pandaplot.gui.components.sidebar.fit.fit_panel import FitPanel
from pandaplot.models.project import Project
from pandaplot.models.project.items import Chart, Dataset


@pytest.fixture
def dated_chart(qapp):
    app_context = build_app_context()
    project = Project("P")
    app_context.get_app_state().load_project(project)
    data = pd.DataFrame({"t": pd.date_range("2024-01-01", periods=8), "y": [0.0, 1, 0, 1, 0, 1, 0, 1]})
    dataset = Dataset(name="D", data=data)
    project.add_item(dataset)
    chart = Chart(name="C")
    chart.add_data_series(
        dataset_id=dataset.id, x_column_id=dataset.column_id("t"), y_column_id=dataset.column_id("y"),
        x_column="t", y_column="y", label="y",
    )
    project.add_item(chart)
    return app_context, chart


def test_fit_panel_says_why_it_cannot_fit_dates(qtbot, dated_chart):
    app_context, chart = dated_chart
    panel = FitPanel(app_context)
    qtbot.addWidget(panel)

    panel.load_chart_object(chart)

    assert "'t' contains dates" in panel.fit_availability_label.text()
    assert not panel.fit_button.isEnabled()


def test_sampling_rate_of_daily_data_is_in_hertz(qtbot, dated_chart):
    app_context, chart = dated_chart
    panel = ChartSignalAnalysisPanel(app_context)
    qtbot.addWidget(panel)
    panel.current_chart = chart
    panel.current_chart_id = chart.id
    panel._populate_sources()
    panel.analysis_combo.setCurrentIndex(panel.analysis_combo.findData(SignalAnalysisType.FFT))
    panel._refresh_sampling_rate_default()

    assert panel.sampling_rate.value() == pytest.approx(1 / 86400, rel=1e-3)
    assert panel.start_value_label.text() == "x=2024-01-01 00:00:00, y=0"


def test_point_label_of_a_number_is_unchanged():
    assert format_series_point(0.123456, 2.0) == "x=0.1235, y=2"
