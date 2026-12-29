"""Tests that the Preprocessing, Analysis and Chart Analysis panels keep each tab's inputs (#548).

Tab switches, tab closes and project changes are driven through a real EventBus.
"""
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from PySide6.QtWidgets import QApplication

from pandaplot.analysis import AnalysisType
from pandaplot.commands.base_command import CommandResult
from pandaplot.gui.components.sidebar.analysis.analysis_panel import AnalysisPanel
from pandaplot.gui.components.sidebar.chart_analysis.chart_analysis_panel import ChartAnalysisPanel
from pandaplot.gui.components.sidebar.preprocessing.preprocessing_panel import PreprocessingPanel
from pandaplot.models.events import AnalysisEvents, ProjectEvents, UIEvents
from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.project.items.chart import Chart
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.project import Project
from pandaplot.models.state.app_context import AppContext
from pandaplot.models.state.app_state import AppState
from tests.gui.theme_testing import design_tokens


@pytest.fixture(scope="module", autouse=True)
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def project():
    project = Project(name="P")
    t = np.linspace(0.0, 10.0, 101)
    dataset_a = Dataset(id="ds-a", name="A", data=pd.DataFrame({"t": t, "sq": t**2, "cube": t**3}))
    project.add_item(dataset_a)
    project.add_item(Dataset(id="ds-b", name="B", data=pd.DataFrame({"u": t[:50], "v": t[:50] * 2.0})))
    column_ids = {name: dataset_a.column_id(name) or "" for name in ("t", "sq", "cube")}
    for chart_id, label in (("chart-a", "Squared"), ("chart-b", "Doubled")):
        chart = Chart(id=chart_id, name=chart_id)
        chart.add_data_series(
            dataset_id="ds-a", x_column_id=column_ids["t"], y_column_id=column_ids["sq"],
            x_column="t", y_column="sq", label=label,
        )
        chart.add_data_series(
            dataset_id="ds-a", x_column_id=column_ids["t"], y_column_id=column_ids["cube"],
            x_column="t", y_column="cube", label=f"{label} cubed",
        )
        project.add_item(chart)
    return project


@pytest.fixture
def app_context(project):
    ctx = Mock(spec=AppContext)
    ctx.event_bus = EventBus()
    ctx.get_manager.return_value.get_design_tokens.return_value = design_tokens()
    app_state = Mock(spec=AppState)
    app_state.current_project = project
    ctx.get_app_state.return_value = app_state
    return ctx


def switch_tab(app_context, tab_type: str, tab_id: str) -> None:
    app_context.event_bus.emit(UIEvents.TAB_CHANGED, {"tab_type": tab_type, "tab_id": tab_id})


def close_tab(app_context, tab_id: str) -> None:
    app_context.event_bus.emit(UIEvents.TAB_CLOSED, {"tab_id": tab_id, "tab_type": None})


def select_columns(panel: PreprocessingPanel, *names: str) -> None:
    panel.column_list.clearSelection()
    for row in range(panel.column_list.count()):
        item = panel.column_list.item(row)
        item.setSelected(item.text() in names)


# -- Preprocessing -----------------------------------------------------------


@pytest.fixture
def preprocessing(app_context):
    panel = PreprocessingPanel(app_context)
    yield panel
    panel.close()


def test_preprocessing_keeps_each_tabs_inputs(app_context, preprocessing):
    panel = preprocessing
    switch_tab(app_context, "dataset", "ds-a")
    panel.method_combo.setCurrentIndex(panel.method_combo.findData("minmax"))
    panel.range_min_spin.setValue(-2.0)
    panel.range_max_spin.setValue(5.0)
    select_columns(panel, "sq", "cube")
    panel.replace_check.setChecked(True)

    switch_tab(app_context, "dataset", "ds-b")

    assert panel.method_combo.currentData() == "center"
    assert panel.selected_columns() == []
    assert panel.replace_check.isChecked() is False
    assert [panel.column_list.item(row).text() for row in range(panel.column_list.count())] == ["u", "v"]
    panel.method_combo.setCurrentIndex(panel.method_combo.findData("robust"))
    select_columns(panel, "v")

    switch_tab(app_context, "dataset", "ds-a")

    assert panel.method_combo.currentData() == "minmax"
    assert panel.range_min_spin.value() == -2.0
    assert panel.range_max_spin.value() == 5.0
    assert sorted(panel.selected_columns()) == ["cube", "sq"]
    assert panel.replace_check.isChecked() is True

    switch_tab(app_context, "dataset", "ds-b")

    assert panel.method_combo.currentData() == "robust"
    assert panel.selected_columns() == ["v"]
    assert panel.replace_check.isChecked() is False


def test_preprocessing_clears_the_preview_on_every_switch(app_context, preprocessing):
    panel = preprocessing
    switch_tab(app_context, "dataset", "ds-a")
    select_columns(panel, "sq")
    panel.preview()
    assert "Column: sq" in panel.preview_text.toPlainText()

    switch_tab(app_context, "dataset", "ds-b")
    assert panel.preview_text.toPlainText() == ""
    assert panel.status_message.message() == ""

    switch_tab(app_context, "dataset", "ds-a")
    assert panel.preview_text.toPlainText() == ""


def test_preprocessing_closing_a_tab_drops_its_context(app_context, preprocessing):
    panel = preprocessing
    switch_tab(app_context, "dataset", "ds-a")
    panel.method_combo.setCurrentIndex(panel.method_combo.findData("maxabs"))
    select_columns(panel, "sq")
    switch_tab(app_context, "dataset", "ds-b")

    close_tab(app_context, "ds-a")
    switch_tab(app_context, "dataset", "ds-a")

    assert panel.method_combo.currentData() == "center"
    assert panel.selected_columns() == []


def test_preprocessing_closing_the_active_tab_resets_the_panel(app_context, preprocessing):
    panel = preprocessing
    switch_tab(app_context, "dataset", "ds-a")
    panel.method_combo.setCurrentIndex(panel.method_combo.findData("maxabs"))
    select_columns(panel, "sq")

    close_tab(app_context, "ds-a")

    assert panel.current_dataset is None
    assert panel.method_combo.currentData() == "center"
    assert panel.column_list.count() == 0
    # The closed tab's inputs are not saved back when the next tab is shown.
    switch_tab(app_context, "dataset", "ds-b")
    switch_tab(app_context, "dataset", "ds-a")
    assert panel.method_combo.currentData() == "center"


@pytest.mark.parametrize("event", [ProjectEvents.PROJECT_LOADED, ProjectEvents.PROJECT_CLOSED])
def test_preprocessing_project_change_drops_every_context(app_context, preprocessing, event):
    panel = preprocessing
    switch_tab(app_context, "dataset", "ds-a")
    panel.method_combo.setCurrentIndex(panel.method_combo.findData("maxabs"))
    switch_tab(app_context, "dataset", "ds-b")

    app_context.event_bus.emit(event, {})
    switch_tab(app_context, "dataset", "ds-a")

    assert panel.method_combo.currentData() == "center"


def test_preprocessing_follows_a_rename_and_drops_a_removed_column(app_context, project, preprocessing):
    panel = preprocessing
    dataset = project.find_item("ds-a")
    switch_tab(app_context, "dataset", "ds-a")
    select_columns(panel, "sq", "cube")
    switch_tab(app_context, "dataset", "ds-b")

    dataset.rename_column("sq", "square")
    dataset.set_data(dataset.data.rename(columns={"sq": "square"}).drop(columns=["cube"]))
    switch_tab(app_context, "dataset", "ds-a")

    assert panel.selected_columns() == ["square"]


# -- Analysis ----------------------------------------------------------------


@pytest.fixture
def analysis(app_context):
    panel = AnalysisPanel(app_context)
    yield panel
    panel.close()


def test_analysis_keeps_each_tabs_inputs(app_context, analysis):
    panel = analysis
    switch_tab(app_context, "dataset", "ds-a")
    panel.analysis_type_combo.setCurrentText("Smoothing")
    panel.smooth_method_combo.setCurrentText("Rolling Mean")
    panel.window_spin.setValue(9)
    panel.x_column_combo.setCurrentText("sq")
    panel.y_column_combo.setCurrentText("cube")
    panel.start_index.setValue(5)
    panel.end_index.setValue(60)
    panel.result_column_name.setText("my_result")
    panel.replace_existing.setChecked(True)

    switch_tab(app_context, "dataset", "ds-b")

    assert panel.analysis_type_combo.currentText() == "Derivative"
    assert (panel.x_column_combo.currentText(), panel.y_column_combo.currentText()) == ("u", "v")
    assert (panel.start_index.value(), panel.end_index.value()) == (1, 50)
    assert panel.result_column_name.text() == "v_derivative"
    assert panel.replace_existing.isChecked() is False
    panel.analysis_type_combo.setCurrentText("Interpolation")
    panel.interp_method_combo.setCurrentText("Nearest")
    panel.num_points_spin.setValue(250)
    panel.end_index.setValue(30)

    switch_tab(app_context, "dataset", "ds-a")

    assert panel.analysis_type_combo.currentText() == "Smoothing"
    assert panel.smooth_method_combo.currentText() == "Rolling Mean"
    assert panel.window_spin.value() == 9
    assert (panel.x_column_combo.currentText(), panel.y_column_combo.currentText()) == ("sq", "cube")
    assert (panel.start_index.value(), panel.end_index.value()) == (5, 60)
    assert panel.result_column_name.text() == "my_result"
    assert panel.replace_existing.isChecked() is True

    switch_tab(app_context, "dataset", "ds-b")

    assert panel.analysis_type_combo.currentText() == "Interpolation"
    assert panel.interp_method_combo.currentText() == "Nearest"
    assert panel.num_points_spin.value() == 250
    assert panel.end_index.value() == 30
    assert panel.result_column_name.text() == "v_interpolation"


def test_analysis_restores_savitzky_golay_parameters(app_context, analysis):
    panel = analysis
    switch_tab(app_context, "dataset", "ds-a")
    panel.analysis_type_combo.setCurrentText("Smoothing")
    panel.window_length_spin.setValue(21)
    panel.poly_order_spin.setValue(4)
    switch_tab(app_context, "dataset", "ds-b")

    switch_tab(app_context, "dataset", "ds-a")

    assert panel.smooth_method_combo.currentText() == "Savitzky-Golay"
    assert (panel.window_length_spin.value(), panel.poly_order_spin.value()) == (21, 4)


def test_analysis_clears_the_preview_on_every_switch(app_context, analysis):
    panel = analysis
    switch_tab(app_context, "dataset", "ds-a")
    panel.preview_analysis()
    assert "Analysis Preview" in panel.preview_text.toPlainText()

    switch_tab(app_context, "dataset", "ds-b")
    assert panel.preview_text.toPlainText() == ""
    assert panel.status_message.message() == ""

    switch_tab(app_context, "dataset", "ds-a")
    assert panel.preview_text.toPlainText() == ""


def test_analysis_closing_a_tab_drops_its_context(app_context, analysis):
    panel = analysis
    switch_tab(app_context, "dataset", "ds-a")
    panel.analysis_type_combo.setCurrentText("Integral")
    panel.result_column_name.setText("kept?")
    switch_tab(app_context, "dataset", "ds-b")

    close_tab(app_context, "ds-a")
    switch_tab(app_context, "dataset", "ds-a")

    assert panel.analysis_type_combo.currentText() == "Derivative"
    assert panel.result_column_name.text() == "sq_derivative"
    assert (panel.x_column_combo.currentText(), panel.y_column_combo.currentText()) == ("t", "sq")


def test_analysis_closing_the_active_tab_resets_the_panel(app_context, analysis):
    panel = analysis
    switch_tab(app_context, "dataset", "ds-a")
    panel.analysis_type_combo.setCurrentText("Integral")

    close_tab(app_context, "ds-a")

    assert panel.current_dataset is None
    assert panel.analysis_type_combo.currentText() == "Derivative"
    assert panel.x_column_combo.count() == 0
    switch_tab(app_context, "dataset", "ds-b")
    switch_tab(app_context, "dataset", "ds-a")
    assert panel.analysis_type_combo.currentText() == "Derivative"


@pytest.mark.parametrize("event", [ProjectEvents.PROJECT_LOADED, ProjectEvents.PROJECT_CLOSED])
def test_analysis_project_change_drops_every_context(app_context, analysis, event):
    panel = analysis
    switch_tab(app_context, "dataset", "ds-a")
    panel.analysis_type_combo.setCurrentText("Integral")
    switch_tab(app_context, "dataset", "ds-b")

    app_context.event_bus.emit(event, {})
    switch_tab(app_context, "dataset", "ds-a")

    assert panel.analysis_type_combo.currentText() == "Derivative"


def test_analysis_follows_a_rename_drops_a_removed_column_and_clamps_the_range(app_context, project, analysis):
    panel = analysis
    dataset = project.find_item("ds-a")
    switch_tab(app_context, "dataset", "ds-a")
    panel.x_column_combo.setCurrentText("sq")
    panel.y_column_combo.setCurrentText("cube")
    panel.start_index.setValue(40)
    panel.end_index.setValue(100)
    switch_tab(app_context, "dataset", "ds-b")

    dataset.rename_column("sq", "square")
    dataset.set_data(dataset.data.rename(columns={"sq": "square"}).drop(columns=["cube"]).head(60))
    switch_tab(app_context, "dataset", "ds-a")

    assert panel.x_column_combo.currentText() == "square"
    # "cube" is gone, so Y falls back to the default second column.
    assert panel.y_column_combo.currentText() == "square"
    assert panel.start_index.value() == 40
    assert panel.end_index.value() == 60


# -- Chart Analysis ----------------------------------------------------------


@pytest.fixture
def chart_analysis(app_context):
    panel = ChartAnalysisPanel(app_context)
    yield panel
    panel.close()


def test_chart_analysis_keeps_each_tabs_inputs(app_context, project, chart_analysis):
    panel = chart_analysis
    other_chart = project.find_item("chart-b")
    switch_tab(app_context, "chart", "chart-a")
    panel.source_combo.setCurrentIndex(1)
    panel.operation_combo.setCurrentIndex(panel.operation_combo.findData(AnalysisType.SMOOTHING))
    panel.smooth_method_combo.setCurrentIndex(panel.smooth_method_combo.findData("rolling_mean"))
    panel.window_spin.setValue(17)
    panel.start_index.setValue(10)
    panel.end_index.setValue(70)
    panel.result_name.setText("smoothed")
    panel.plot_result_cb.setChecked(False)

    switch_tab(app_context, "chart", "chart-b")

    assert panel.source_combo.currentText() == "Doubled"
    assert panel.operation_combo.currentData() == AnalysisType.DERIVATIVE
    assert (panel.start_index.value(), panel.end_index.value()) == (0, 100)
    assert panel.result_name.text() == ""
    assert panel.plot_result_cb.isChecked() is True
    panel.operation_combo.setCurrentIndex(panel.operation_combo.findData(AnalysisType.INTERPOLATION))
    panel.num_points_spin.setValue(321)
    panel.plot_target_combo.setCurrentIndex(panel.plot_target_combo.findData("chart-a"))

    switch_tab(app_context, "chart", "chart-a")

    assert panel.source_combo.currentText() == "Squared cubed"
    assert panel.source_combo.currentData() == 1
    assert panel.operation_combo.currentData() == AnalysisType.SMOOTHING
    assert panel.smooth_method_combo.currentData() == "rolling_mean"
    assert panel.window_spin.value() == 17
    assert (panel.start_index.value(), panel.end_index.value()) == (10, 70)
    assert panel.result_name.text() == "smoothed"
    assert panel.plot_result_cb.isChecked() is False
    assert panel._selected_source() == 1

    switch_tab(app_context, "chart", "chart-b")

    assert panel.operation_combo.currentData() == AnalysisType.INTERPOLATION
    assert panel.num_points_spin.value() == 321
    assert panel.plot_target_combo.currentData() == "chart-a"
    assert panel.current_chart is other_chart


def test_chart_analysis_clears_the_preview_on_every_switch(app_context, chart_analysis):
    panel = chart_analysis
    switch_tab(app_context, "chart", "chart-a")
    panel.preview()
    assert "Operation: Derivative" in panel.preview_text.toPlainText()

    switch_tab(app_context, "chart", "chart-b")
    assert panel.preview_text.toPlainText() == ""
    assert panel.status_message.message() == ""

    switch_tab(app_context, "chart", "chart-a")
    assert panel.preview_text.toPlainText() == ""


def test_chart_analysis_closing_a_tab_drops_its_context(app_context, chart_analysis):
    panel = chart_analysis
    switch_tab(app_context, "chart", "chart-a")
    panel.operation_combo.setCurrentIndex(panel.operation_combo.findData(AnalysisType.INTEGRAL))
    panel.result_name.setText("kept?")
    switch_tab(app_context, "chart", "chart-b")

    close_tab(app_context, "chart-a")
    switch_tab(app_context, "chart", "chart-a")

    assert panel.operation_combo.currentData() == AnalysisType.DERIVATIVE
    assert panel.result_name.text() == ""


def test_chart_analysis_closing_the_active_tab_resets_the_panel(app_context, chart_analysis):
    panel = chart_analysis
    switch_tab(app_context, "chart", "chart-a")
    panel.operation_combo.setCurrentIndex(panel.operation_combo.findData(AnalysisType.INTEGRAL))

    close_tab(app_context, "chart-a")

    assert panel.current_chart is None
    assert panel.source_combo.count() == 0
    assert panel.operation_combo.currentData() == AnalysisType.DERIVATIVE
    switch_tab(app_context, "chart", "chart-b")
    switch_tab(app_context, "chart", "chart-a")
    assert panel.operation_combo.currentData() == AnalysisType.DERIVATIVE


@pytest.mark.parametrize("event", [ProjectEvents.PROJECT_LOADED, ProjectEvents.PROJECT_CLOSED])
def test_chart_analysis_project_change_drops_every_context(app_context, chart_analysis, event):
    panel = chart_analysis
    switch_tab(app_context, "chart", "chart-a")
    panel.operation_combo.setCurrentIndex(panel.operation_combo.findData(AnalysisType.INTEGRAL))
    switch_tab(app_context, "chart", "chart-b")

    app_context.event_bus.emit(event, {})
    switch_tab(app_context, "chart", "chart-a")

    assert panel.operation_combo.currentData() == AnalysisType.DERIVATIVE


def test_chart_analysis_follows_the_series_when_the_list_is_reordered(app_context, project, chart_analysis):
    panel = chart_analysis
    chart = project.find_item("chart-a")
    switch_tab(app_context, "chart", "chart-a")
    panel.source_combo.setCurrentIndex(1)
    cubed = chart.data_series[1]
    switch_tab(app_context, "chart", "chart-b")

    chart.data_series.reverse()
    switch_tab(app_context, "chart", "chart-a")

    assert chart.data_series[panel._selected_source()] is cubed
    assert panel.source_combo.currentText() == "Squared cubed"


def test_chart_analysis_falls_back_to_the_default_series_and_range_when_the_series_is_gone(app_context, project, chart_analysis):
    panel = chart_analysis
    chart = project.find_item("chart-a")
    switch_tab(app_context, "chart", "chart-a")
    panel.source_combo.setCurrentIndex(1)
    panel.operation_combo.setCurrentIndex(panel.operation_combo.findData(AnalysisType.INTEGRAL))
    panel.start_index.setValue(30)
    panel.end_index.setValue(40)
    switch_tab(app_context, "chart", "chart-b")

    del chart.data_series[1]
    switch_tab(app_context, "chart", "chart-a")

    assert panel.source_combo.currentText() == "Squared"
    assert (panel.start_index.value(), panel.end_index.value()) == (0, 100)
    assert panel.operation_combo.currentData() == AnalysisType.INTEGRAL


def test_chart_analysis_chart_update_does_not_restore_or_reset_inputs(app_context, project, chart_analysis):
    panel = chart_analysis
    switch_tab(app_context, "chart", "chart-a")
    panel.operation_combo.setCurrentIndex(panel.operation_combo.findData(AnalysisType.INTEGRAL))
    panel.result_name.setText("typed")

    panel._on_chart_updated({"chart": project.find_item("chart-a")})

    assert panel.operation_combo.currentData() == AnalysisType.INTEGRAL
    assert panel.result_name.text() == "typed"


# -- Review follow-ups ---------------------------------------------------------


def reload_same_project(app_context, project) -> None:
    """Emit the PROJECT_LOADED that Save As (or a first save) sends for the project already open."""
    app_context.event_bus.emit(ProjectEvents.PROJECT_LOADED, {"project": project, "previous_project": project})


def test_preprocessing_keeps_its_dataset_and_inputs_when_the_same_project_is_reloaded(app_context, project, preprocessing):
    panel = preprocessing
    switch_tab(app_context, "dataset", "ds-a")
    panel.method_combo.setCurrentIndex(panel.method_combo.findData("maxabs"))
    select_columns(panel, "sq")

    reload_same_project(app_context, project)

    assert panel.current_dataset_id == "ds-a"
    assert panel.method_combo.currentData() == "maxabs"
    assert panel.selected_columns() == ["sq"]


def test_analysis_keeps_its_dataset_and_inputs_when_the_same_project_is_reloaded(app_context, project, analysis):
    panel = analysis
    switch_tab(app_context, "dataset", "ds-a")
    panel.analysis_type_combo.setCurrentText("Integral")
    panel.y_column_combo.setCurrentText("cube")

    reload_same_project(app_context, project)

    assert panel.current_dataset_id == "ds-a"
    assert panel.analysis_type_combo.currentText() == "Integral"
    assert (panel.x_column_combo.currentText(), panel.y_column_combo.currentText()) == ("t", "cube")


def test_chart_analysis_keeps_its_chart_and_inputs_when_the_same_project_is_reloaded(app_context, project, chart_analysis):
    panel = chart_analysis
    switch_tab(app_context, "chart", "chart-a")
    panel.source_combo.setCurrentIndex(1)
    panel.result_name.setText("kept")

    reload_same_project(app_context, project)

    assert panel.current_chart is project.find_item("chart-a")
    assert panel._selected_source() == 1
    assert panel.result_name.text() == "kept"
    assert panel.apply_btn.isEnabled() is True


def test_analysis_closing_the_active_tab_resets_the_row_range(app_context, analysis):
    panel = analysis
    switch_tab(app_context, "dataset", "ds-a")
    panel.start_index.setValue(40)
    panel.end_index.setValue(90)

    close_tab(app_context, "ds-a")

    assert (panel.start_index.value(), panel.end_index.value()) == (0, 0)
    assert (panel.start_index.maximum(), panel.end_index.maximum()) == (0, 0)


def test_analysis_apply_finishing_after_a_tab_switch_does_not_show_its_message_on_the_new_tab(app_context, analysis):
    panel = analysis
    executor = app_context.get_command_executor.return_value
    executor.execute_command.return_value = True
    switch_tab(app_context, "dataset", "ds-a")
    panel.apply_analysis()
    command = executor.execute_command.call_args.args[0]
    published = []
    app_context.event_bus.subscribe(AnalysisEvents.ANALYSIS_COMPLETED, published.append)

    switch_tab(app_context, "dataset", "ds-b")
    command.on_complete(CommandResult.SUCCESS)

    assert panel.status_message.message() == ""
    assert [event["dataset_id"] for event in published] == ["ds-a"]
    assert panel.apply_btn.isEnabled() is True
    assert panel._pending_analysis_command is None


def dataset_a_frame(rows: int) -> pd.DataFrame:
    """The columns of dataset A with ``rows`` rows."""
    t = np.linspace(0.0, 10.0, rows)
    return pd.DataFrame({"t": t, "sq": t**2, "cube": t**3})


def test_analysis_whole_range_follows_rows_added_while_the_tab_was_inactive(app_context, project, analysis):
    panel = analysis
    switch_tab(app_context, "dataset", "ds-a")
    panel.start_index.setValue(5)
    switch_tab(app_context, "dataset", "ds-b")

    project.find_item("ds-a").set_data(dataset_a_frame(201))
    switch_tab(app_context, "dataset", "ds-a")

    assert (panel.start_index.value(), panel.end_index.value()) == (5, 201)


def test_analysis_chosen_end_row_is_kept_when_rows_were_added(app_context, project, analysis):
    panel = analysis
    switch_tab(app_context, "dataset", "ds-a")
    panel.end_index.setValue(60)
    switch_tab(app_context, "dataset", "ds-b")

    project.find_item("ds-a").set_data(dataset_a_frame(201))
    switch_tab(app_context, "dataset", "ds-a")

    assert panel.end_index.value() == 60


def test_analysis_range_covers_rows_added_to_a_dataset_that_was_empty(app_context, project, analysis):
    panel = analysis
    project.find_item("ds-a").set_data(dataset_a_frame(0))
    switch_tab(app_context, "dataset", "ds-a")
    switch_tab(app_context, "dataset", "ds-b")

    project.find_item("ds-a").set_data(dataset_a_frame(20))
    switch_tab(app_context, "dataset", "ds-a")

    assert (panel.start_index.value(), panel.end_index.value()) == (1, 20)


def test_analysis_automatic_result_name_follows_the_restored_y_column(app_context, project, analysis):
    panel = analysis
    dataset = project.find_item("ds-a")
    switch_tab(app_context, "dataset", "ds-a")
    panel.y_column_combo.setCurrentText("cube")
    assert panel.result_column_name.text() == "cube_derivative"
    switch_tab(app_context, "dataset", "ds-b")

    dataset.rename_column("cube", "cubed")
    dataset.set_data(dataset.data.rename(columns={"cube": "cubed"}))
    switch_tab(app_context, "dataset", "ds-a")
    assert panel.y_column_combo.currentText() == "cubed"
    assert panel.result_column_name.text() == "cubed_derivative"
    switch_tab(app_context, "dataset", "ds-b")

    dataset.set_data(dataset.data.drop(columns=["cubed"]))
    switch_tab(app_context, "dataset", "ds-a")
    assert panel.y_column_combo.currentText() == "sq"
    assert panel.result_column_name.text() == "sq_derivative"


def test_analysis_result_name_is_not_taken_from_another_tab_when_a_dataset_has_no_columns(app_context, project, analysis):
    panel = analysis
    empty = Dataset(id="ds-empty", name="Empty")
    project.add_item(empty)
    switch_tab(app_context, "dataset", "ds-a")
    assert panel.result_column_name.text() == "sq_derivative"

    switch_tab(app_context, "dataset", "ds-empty")
    assert panel.result_column_name.text() == ""
    switch_tab(app_context, "dataset", "ds-a")
    empty.set_data(pd.DataFrame({"u": [1.0, 2.0], "v": [3.0, 4.0]}))
    switch_tab(app_context, "dataset", "ds-empty")

    assert panel.result_column_name.text() == "v_derivative"


@pytest.mark.parametrize("typed", ["my_result", ""])
def test_analysis_typed_result_name_is_kept_when_the_y_column_is_removed(app_context, project, analysis, typed):
    panel = analysis
    dataset = project.find_item("ds-a")
    switch_tab(app_context, "dataset", "ds-a")
    panel.y_column_combo.setCurrentText("cube")
    panel.result_column_name.setText(typed)
    switch_tab(app_context, "dataset", "ds-b")

    dataset.set_data(dataset.data.drop(columns=["cube"]))
    switch_tab(app_context, "dataset", "ds-a")

    assert panel.y_column_combo.currentText() == "sq"
    assert panel.result_column_name.text() == typed


@pytest.mark.parametrize(("chosen_end", "expected_end"), [(None, 200), (70, 70)])
def test_chart_analysis_segment_end_after_points_were_added(app_context, project, chart_analysis, chosen_end, expected_end):
    panel = chart_analysis
    switch_tab(app_context, "chart", "chart-a")
    panel.start_index.setValue(10)
    if chosen_end is not None:
        panel.end_index.setValue(chosen_end)
    switch_tab(app_context, "chart", "chart-b")

    project.find_item("ds-a").set_data(dataset_a_frame(201))
    switch_tab(app_context, "chart", "chart-a")

    assert (panel.start_index.value(), panel.end_index.value()) == (10, expected_end)
