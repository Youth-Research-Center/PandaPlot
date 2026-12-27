"""The actions of the chart panels (Transform, Analysis, Signal, Fit) are disabled until their inputs are valid (#833).

Like `test_panel_action_readiness.py`, the panels run on the real application services, EventBus and command executor.
"""

from collections.abc import Iterator

import numpy as np
import pandas as pd
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from pandaplot.analysis import AnalysisType
from pandaplot.app import build_app_context
from pandaplot.commands.project.dataset.edit_batch_command import EditBatchCommand
from pandaplot.gui.components.common.number_input import NumberInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind
from pandaplot.gui.components.sidebar.chart_analysis.chart_analysis_panel import ChartAnalysisPanel
from pandaplot.gui.components.sidebar.chart_signal.chart_signal_analysis_panel import ChartSignalAnalysisPanel
from pandaplot.gui.components.sidebar.chart_transform.chart_transform_panel import ChartTransformPanel
from pandaplot.gui.components.sidebar.fit.fit_panel import CUSTOM_SERIES_SENTINEL, FitPanel
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.models.events import ChartEvents, UIEvents
from pandaplot.models.project import Project
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.items.chart import Chart
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.autosave import AutoSaveManager
from pandaplot.services.fit.fit_service import CUSTOM_FUNCTION_FIT, FIT_CATEGORIES
from tests.gui.sidebar.test_panel_action_readiness import HeldScheduler

NO_CHART = "No chart selected."
ADD_SERIES = "Please add a line or scatter series to this chart."
FORMULA_TYPO = "The formula has a typo, for example a missing bracket, quote or operator."
END_AFTER_START = "End index must be greater than start index."
RUN_FIRST = "Run the analysis first."
FIT_FIRST = "Perform a fit first."


def _add_chart(project: Project, chart_id: str, chart_type: str, columns: tuple[tuple[str, str], ...]) -> None:
    dataset = project.find_item("ds-1")
    assert isinstance(dataset, Dataset)
    chart = Chart(id=chart_id, name=chart_id, chart_type=chart_type)
    for x, y in columns:
        x_id, y_id = dataset.column_id(x), dataset.column_id(y)
        assert x_id is not None and y_id is not None
        chart.add_data_series(dataset_id="ds-1", x_column_id=x_id, y_column_id=y_id, x_column=x, y_column=y, label=y)
    project.add_item(chart)


@pytest.fixture
def context(qapp: QApplication) -> Iterator[AppContext]:
    context = build_app_context()
    project = Project(name="P")
    t = np.linspace(1.0, 10.0, 20)
    dates = pd.date_range("2024-01-01", periods=20)
    project.add_item(Dataset(id="ds-1", name="One", data=pd.DataFrame({"t": t, "a": t * 2 + 1, "b": t ** 2, "day": dates})))
    _add_chart(project, "chart-1", "line", (("t", "a"), ("t", "b")))
    _add_chart(project, "chart-empty", "line", ())
    _add_chart(project, "chart-bar", "bar", (("t", "a"),))
    _add_chart(project, "chart-hist", "hist", (("t", "a"),))
    _add_chart(project, "chart-pie", "pie", (("t", "a"),))
    _add_chart(project, "chart-date", "line", (("t", "day"),))
    context.app_state.load_project(project)
    try:
        yield context
    finally:
        context.get_manager(AutoSaveManager).stop()
        context.app_state.mark_saved()


@pytest.fixture
def scheduler(context: AppContext, monkeypatch: pytest.MonkeyPatch) -> HeldScheduler:
    held = HeldScheduler()
    monkeypatch.setattr(context.task_scheduler, "run_task", held.run_task)
    return held


def _show(panel: SidebarPanel, qtbot: QtBot) -> None:
    qtbot.addWidget(panel, before_close_func=lambda widget: widget.unsubscribe_all())
    panel.resize(500, 1600)
    panel.show()
    qtbot.waitUntil(panel.isVisible)


@pytest.fixture
def transform(context: AppContext, qtbot: QtBot) -> ChartTransformPanel:
    panel = ChartTransformPanel(context)
    _show(panel, qtbot)
    return panel


@pytest.fixture
def analysis(context: AppContext, qtbot: QtBot) -> ChartAnalysisPanel:
    panel = ChartAnalysisPanel(context)
    _show(panel, qtbot)
    return panel


@pytest.fixture
def signal(context: AppContext, scheduler: HeldScheduler, qtbot: QtBot) -> ChartSignalAnalysisPanel:
    panel = ChartSignalAnalysisPanel(context)
    _show(panel, qtbot)
    return panel


@pytest.fixture
def fit(context: AppContext, scheduler: HeldScheduler, qtbot: QtBot) -> FitPanel:
    panel = FitPanel(context)
    _show(panel, qtbot)
    return panel


def _open_tab(context: AppContext, tab_id: str, tab_type: str = "chart") -> None:
    context.event_bus.emit(UIEvents.TAB_CHANGED, {"tab_index": 0, "tab_type": tab_type, "tab_id": tab_id, "tab_title": tab_id})


def _click(button: PButton, qtbot: QtBot) -> None:
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)


def _retype(widget, text: str, qtbot: QtBot) -> None:
    edit = widget._edit if isinstance(widget, NumberInput) else widget
    edit.selectAll()
    qtbot.keyClick(edit, Qt.Key.Key_Delete)
    if text:
        qtbot.keyClicks(edit, text)


def _choose_fit(panel: FitPanel, name: str) -> None:
    category = next(category for category, names in FIT_CATEGORIES.items() if name in names)
    panel.fit_category_combo.setCurrentText(category)
    panel.fit_type_combo.setCurrentIndex(panel.fit_type_combo.findData(name))


def _actions(panel: SidebarPanel) -> tuple[PButton, PButton]:
    if isinstance(panel, ChartSignalAnalysisPanel):
        return panel.run_btn, panel.add_btn
    assert isinstance(panel, ChartTransformPanel | ChartAnalysisPanel)
    return panel.preview_btn, panel.apply_btn


def _assert_blocked(panel: SidebarPanel, reason: str, *buttons: PButton) -> None:
    """The buttons do not work, and the reason is on them (tooltip, read out as the description) and in the panel."""
    for button in buttons:
        assert not button.isEnabled()
        assert button.toolTip() == reason
    assert panel.status_message.isVisible()
    assert panel.status_message.kind() is StatusKind.INFO
    assert panel.status_message.message() == reason


def _assert_ready(*buttons: PButton) -> None:
    for button in buttons:
        assert button.isEnabled()
        assert button.toolTip() == ""


@pytest.mark.parametrize("name", ["transform", "analysis", "signal"])
class TestSeriesSource:
    """What the three panels with a series picker have in common."""

    @pytest.fixture
    def panel(self, request: pytest.FixtureRequest, name: str) -> SidebarPanel:
        return request.getfixturevalue(name)

    def test_untouched_panel_without_a_chart_says_why(self, panel):
        _assert_blocked(panel, NO_CHART, *_actions(panel))

    @pytest.mark.parametrize(
        ("chart_id", "reason"),
        [
            ("chart-empty", ADD_SERIES),
            ("chart-bar", ADD_SERIES),
            ("chart-hist", "Please fit a curve to this chart, or open a chart with a line or scatter series."),
            ("chart-pie", "This chart type has no series that can be used here. Open a chart with a line or scatter series."),
        ],
    )
    def test_chart_without_a_usable_series_says_what_to_do(self, panel, context, chart_id, reason):
        _open_tab(context, chart_id)
        _assert_blocked(panel, reason, *_actions(panel))

    def test_adding_a_series_and_leaving_the_chart(self, panel, context, qtbot):
        _open_tab(context, "chart-empty")
        project = context.app_state.current_project
        chart, dataset = project.find_item("chart-empty"), project.find_item("ds-1")
        assert isinstance(chart, Chart)
        assert isinstance(dataset, Dataset)
        x_id, y_id = dataset.column_id("t"), dataset.column_id("a")
        assert x_id is not None and y_id is not None
        chart.add_data_series(dataset_id="ds-1", x_column_id=x_id, y_column_id=y_id, label="a")
        context.event_bus.emit(ChartEvents.CHART_UPDATED, {"chart_id": chart.id, "chart": chart, "update_type": "series_added"})
        if isinstance(panel, ChartTransformPanel):
            _retype(panel.expression_text, "y", qtbot)

        _assert_ready(_actions(panel)[0])
        assert panel.status_message.message() == ""

        _open_tab(context, "ds-1", "dataset")
        _assert_blocked(panel, NO_CHART, *_actions(panel))


@pytest.mark.parametrize("name", ["analysis", "signal"])
def test_date_values_are_explained_by_running(request, name, context, qtbot):
    """The columns are not checked while choosing: the click still explains dates as Y values (#799)."""
    panel = request.getfixturevalue(name)
    _open_tab(context, "chart-date")
    run = _actions(panel)[0]
    _assert_ready(run)

    _click(run, qtbot)

    assert panel.status_message.kind() is StatusKind.ERROR
    assert "'day' contains dates" in panel.status_message.message()


class TestChartTransformPanel:
    @pytest.mark.parametrize(("expression", "reason"), [("", "Please enter an expression."), ("y * (2", FORMULA_TYPO)])
    def test_expression_is_checked_while_typing(self, transform, context, qtbot, expression, reason):
        _open_tab(context, "chart-1")
        _assert_blocked(transform, "Please enter an expression.", *_actions(transform))

        _retype(transform.expression_text, expression, qtbot)
        _assert_blocked(transform, reason, *_actions(transform))

        _retype(transform.expression_text, "y * 2", qtbot)
        _assert_ready(*_actions(transform))
        assert transform.status_message.message() == ""

        _click(transform.clear_btn, qtbot)
        _assert_blocked(transform, "Please enter an expression.", *_actions(transform))

    def test_typing_never_evaluates_the_expression(self, transform, context, qtbot, monkeypatch):
        def fail(*_args, **_kwargs):
            raise AssertionError("the expression was evaluated while typing")

        monkeypatch.setattr("pandaplot.services.transform.expression_engine.evaluate_expression", fail)
        _open_tab(context, "chart-1")
        _retype(transform.expression_text, "y * 2", qtbot)
        _assert_ready(*_actions(transform))

    def test_any_input_clears_the_error_of_a_failed_preview(self, transform, context, qtbot):
        _open_tab(context, "chart-1")
        for edit in (
            lambda: _retype(transform.expression_text, "y + 1", qtbot),
            lambda: transform.source_combo.setCurrentIndex(1),
            lambda: transform.target_combo.setCurrentIndex(1),
            lambda: _retype(transform.result_name, "n", qtbot),
        ):
            _retype(transform.expression_text, "no_such_name + y", qtbot)
            _click(transform.preview_btn, qtbot)
            assert transform.status_message.kind() is StatusKind.ERROR
            _assert_ready(*_actions(transform))

            edit()

            assert transform.status_message.message() == ""
            _assert_ready(*_actions(transform))

    def test_success_survives_the_series_it_adds(self, transform, context, qtbot):
        _open_tab(context, "chart-1")
        _retype(transform.expression_text, "y * 2", qtbot)

        _click(transform.apply_btn, qtbot)

        assert len(context.app_state.current_project.find_item("chart-1").data_series) == 3
        assert transform.status_message.kind() is StatusKind.SUCCESS
        _assert_ready(*_actions(transform))


class TestChartAnalysisPanel:
    @staticmethod
    def _choose(panel: ChartAnalysisPanel, operation: AnalysisType) -> None:
        panel.operation_combo.setCurrentIndex(panel.operation_combo.findData(operation))

    def test_segment_must_not_end_before_it_starts(self, analysis, context, qtbot):
        _open_tab(context, "chart-1")
        _assert_ready(*_actions(analysis))
        assert analysis.status_message.message() == ""

        _retype(analysis.start_index, "9", qtbot)
        _retype(analysis.end_index, "5", qtbot)
        _assert_blocked(analysis, "End index must not be less than start index.", *_actions(analysis))

        _retype(analysis.end_index, "9", qtbot)
        _assert_blocked(analysis, END_AFTER_START, *_actions(analysis))

        self._choose(analysis, AnalysisType.INTEGRAL)  # defined for one point
        _assert_ready(*_actions(analysis))
        _click(analysis.preview_btn, qtbot)
        assert "Result: 1 points" in analysis.preview_text.toPlainText()

        self._choose(analysis, AnalysisType.INTERPOLATION)
        _assert_blocked(analysis, END_AFTER_START, *_actions(analysis))

        _retype(analysis.end_index, "15", qtbot)
        _assert_ready(*_actions(analysis))

    def test_any_input_clears_the_error_of_a_failed_preview(self, analysis, context, qtbot, monkeypatch):
        def fail(*_args, **_kwargs):
            raise ValueError("boom")

        monkeypatch.setattr("pandaplot.commands.project.chart.analyze_chart_series_command.AnalyzeChartSeriesCommand.run_analysis", fail)
        _open_tab(context, "chart-1")
        smoothing, interpolation = AnalysisType.SMOOTHING, AnalysisType.INTERPOLATION
        for operation, edit in (
            (AnalysisType.DERIVATIVE, lambda: analysis.method_combo.setCurrentIndex(1)),
            (AnalysisType.DERIVATIVE, lambda: self._choose(analysis, AnalysisType.INTEGRAL)),
            (smoothing, lambda: _retype(analysis.window_length_spin, "5", qtbot)),
            (smoothing, lambda: _retype(analysis.poly_order_spin, "2", qtbot)),
            (smoothing, lambda: analysis.smooth_method_combo.setCurrentIndex(1)),
            (smoothing, lambda: _retype(analysis.window_spin, "4", qtbot)),
            (interpolation, lambda: analysis.interp_method_combo.setCurrentIndex(1)),
            (interpolation, lambda: _retype(analysis.num_points_spin, "50", qtbot)),
            (interpolation, lambda: _retype(analysis.start_index, "2", qtbot)),
            (interpolation, lambda: _retype(analysis.end_index, "12", qtbot)),
            (interpolation, lambda: analysis.source_combo.setCurrentIndex(1)),
            (interpolation, lambda: _retype(analysis.result_name, "n", qtbot)),
        ):
            self._choose(analysis, operation)
            _click(analysis.preview_btn, qtbot)
            assert analysis.status_message.kind() is StatusKind.ERROR
            _assert_ready(*_actions(analysis))

            edit()

            assert analysis.status_message.message() == ""
            _assert_ready(*_actions(analysis))

    def test_success_survives_the_plot_it_adds(self, analysis, context, qtbot):
        _open_tab(context, "chart-1")
        analysis.plot_target_combo.setCurrentIndex(analysis.plot_target_combo.findData("chart-1"))

        _click(analysis.apply_btn, qtbot)

        assert len(context.app_state.current_project.find_item("chart-1").data_series) == 3
        assert analysis.status_message.kind() is StatusKind.SUCCESS
        _assert_ready(*_actions(analysis))


class TestChartSignalPanel:
    def test_segment_needs_two_points(self, signal, context, qtbot):
        _open_tab(context, "chart-1")
        _assert_ready(signal.run_btn)
        assert signal.add_btn.toolTip() == RUN_FIRST

        _retype(signal.end_index, "0", qtbot)
        _assert_blocked(signal, END_AFTER_START, *_actions(signal))

        _retype(signal.end_index, "12", qtbot)
        _assert_ready(signal.run_btn)
        assert signal.status_message.message() == ""

    def test_running_adding_and_the_way_back(self, signal, context, scheduler, qtbot):
        _open_tab(context, "chart-1")
        _click(signal.run_btn, qtbot)
        assert not signal.run_btn.isEnabled()
        _retype(signal.nfft_spin, "64", qtbot)
        assert not signal.run_btn.isEnabled()
        scheduler.finish()
        _assert_ready(signal.run_btn)
        assert not signal.add_btn.isEnabled()

        _click(signal.run_btn, qtbot)
        scheduler.finish()
        _assert_ready(*_actions(signal))

        signal.plot_result_cb.setChecked(False)
        _click(signal.add_btn, qtbot)
        assert signal.status_message.kind() is StatusKind.SUCCESS
        _assert_ready(signal.run_btn)
        assert not signal.add_btn.isEnabled()
        assert signal.add_btn.toolTip() == "These results were already added. Run the analysis again to add new results."

    def test_changing_the_source_data_needs_a_new_run(self, signal, context, scheduler, qtbot):
        _open_tab(context, "chart-1")
        _click(signal.run_btn, qtbot)
        scheduler.finish()
        _assert_ready(*_actions(signal))

        assert context.get_command_executor().execute_command(EditBatchCommand(context, "ds-1", 0, 1, [[50.0]]))

        _assert_ready(signal.run_btn)
        assert not signal.add_btn.isEnabled()
        assert signal.add_btn.toolTip() == RUN_FIRST

    def test_any_input_clears_the_error_of_a_failed_run(self, signal, context, scheduler, qtbot, monkeypatch):
        def fail(*_args, **_kwargs):
            raise ValueError("boom")

        monkeypatch.setattr("pandaplot.commands.project.chart.chart_signal_analysis_command.SignalEngine.run_analysis", fail)
        _open_tab(context, "chart-1")
        for edit in (
            lambda: _retype(signal.sampling_rate, "500", qtbot),
            lambda: _retype(signal.nfft_spin, "64", qtbot),
            lambda: _retype(signal.start_index, "2", qtbot),
            lambda: signal.source_combo.setCurrentIndex(1),
        ):
            _click(signal.run_btn, qtbot)
            scheduler.finish()
            assert signal.status_message.kind() is StatusKind.ERROR

            edit()

            assert signal.status_message.message() == ""
            _assert_ready(signal.run_btn)

    def test_a_failed_start_releases_the_busy_state(self, signal, context, qtbot, monkeypatch):
        def fail(*_args, **_kwargs):
            raise RuntimeError("thread pool shut down")

        monkeypatch.setattr(context.task_scheduler, "run_task", fail)
        _open_tab(context, "chart-1")

        _click(signal.run_btn, qtbot)

        assert signal.status_message.kind() is StatusKind.ERROR
        assert signal.busy_spinner.is_running is False
        _assert_ready(signal.run_btn)


class TestFitPanel:
    @staticmethod
    def _use_custom_function(panel: FitPanel, qtbot: QtBot, function: str = "a*x + b", parameters: str = "a, b", fixed: str = "") -> None:
        _choose_fit(panel, CUSTOM_FUNCTION_FIT)
        _retype(panel.custom_function_edit, function, qtbot)
        _retype(panel.custom_params_edit, parameters, qtbot)
        _retype(panel.initial_guess_edit, fixed, qtbot)

    def test_untouched_panel_without_a_chart_says_why(self, fit):
        _assert_blocked(fit, NO_CHART, fit.fit_button)
        assert not fit.apply_button.isEnabled()
        assert fit.apply_button.toolTip() == FIT_FIRST

    def test_opening_and_leaving_a_chart(self, fit, context):
        _open_tab(context, "chart-1")
        _assert_ready(fit.fit_button)
        assert fit.status_message.message() == ""

        _open_tab(context, "ds-1", "dataset")
        _assert_blocked(fit, NO_CHART, fit.fit_button)

    def test_chart_without_series(self, fit, context):
        _open_tab(context, "chart-empty")
        fit.series_combo.setCurrentIndex(-1)
        _assert_blocked(fit, "Select a chart series with valid data to perform a fit.", fit.fit_button)

    def test_a_reason_next_to_the_input_is_not_repeated(self, fit, context, qtbot):
        _open_tab(context, "chart-date")
        assert not fit.fit_button.isEnabled()
        assert fit.fit_availability_label.isVisible()
        assert "'day' contains dates" in fit.fit_availability_label.text()
        assert fit.fit_button.toolTip() == fit.fit_availability_label.text()
        assert fit.status_message.message() == ""

        _open_tab(context, "chart-1")
        fit.range_auto_check.click()
        _retype(fit.range_max_spin, "-5", qtbot)
        assert not fit.fit_button.isEnabled()
        assert fit.range_warning_label.isVisible()
        assert fit.fit_button.toolTip() == fit.range_warning_label.text()
        assert fit.status_message.message() == ""

        _retype(fit.range_max_spin, "50", qtbot)
        _assert_ready(fit.fit_button)

    def test_missing_scipy_is_explained(self, context, qtbot, monkeypatch):
        monkeypatch.setattr(FitPanel, "_check_scipy_available", lambda _self: False)
        panel = FitPanel(context)
        _show(panel, qtbot)
        reason = "SciPy is not installed. To enable curve fitting, install it with: pip install scipy"
        _assert_blocked(panel, reason, panel.fit_button)

        _open_tab(context, "chart-1")
        _click(panel.clear_button, qtbot)
        _assert_blocked(panel, reason, panel.fit_button)

    @pytest.mark.parametrize(
        ("function", "parameters", "fixed", "reason"),
        [
            ("", "a, b", "", "Please enter a custom function."),
            ("a*x + b", "", "", "Please enter the parameter names."),
            ("a*(x + b", "a, b", "", "The custom function has a typo, for example a missing bracket or operator."),
            ("a*x + c", "a, b", "", "'c' in the custom function is neither a parameter nor an available function."),
            ("a*x + b", "a, b", "b=two", "The value of 'b' must be a number."),
            ("a*x + b", "a, b", "a=1, b=2", "At least one fit parameter must remain free."),
        ],
    )
    def test_custom_function_is_checked_while_typing(self, fit, context, qtbot, function, parameters, fixed, reason):
        _open_tab(context, "chart-1")
        self._use_custom_function(fit, qtbot)
        _assert_ready(fit.fit_button)

        self._use_custom_function(fit, qtbot, function, parameters, fixed)
        _assert_blocked(fit, reason, fit.fit_button)

        self._use_custom_function(fit, qtbot)
        _assert_ready(fit.fit_button)
        assert fit.status_message.message() == ""

        self._use_custom_function(fit, qtbot, function, parameters, fixed)
        _choose_fit(fit, "Linear")
        _assert_ready(fit.fit_button)

    def test_typing_does_not_read_the_columns_again(self, fit, context, qtbot, monkeypatch):
        _open_tab(context, "chart-1")
        _choose_fit(fit, CUSTOM_FUNCTION_FIT)

        def fail(*_args, **_kwargs):
            raise AssertionError("the columns were read while typing")

        monkeypatch.setattr(fit, "get_current_data", fail)
        _retype(fit.custom_function_edit, "a*x", qtbot)
        _retype(fit.custom_params_edit, "a", qtbot)
        _assert_ready(fit.fit_button)

    def test_custom_parameters_decide_how_many_points_are_needed(self, fit, context, qtbot):
        project = context.app_state.current_project
        project.add_item(Dataset(id="ds-3", name="Three", data=pd.DataFrame({"x": [1.0, 2.0, 3.0], "y": [2.0, 4.0, 7.0]})))
        _open_tab(context, "chart-1")
        fit.series_combo.setCurrentIndex(fit.series_combo.findData(CUSTOM_SERIES_SENTINEL))
        fit.custom_dataset_combo.setCurrentIndex(fit.custom_dataset_combo.findData("ds-3"))
        self._use_custom_function(fit, qtbot, "a*x**3 + b*x**2 + c*x + d", "a, b, c, d")
        reason = "At least 4 valid (x, y) data points are required for this fit."
        _assert_blocked(fit, reason, fit.fit_button)
        assert fit.data_points_warning_icon.isVisible()

        _retype(fit.initial_guess_edit, "d=0", qtbot)
        _assert_ready(fit.fit_button)
        assert not fit.data_points_warning_icon.isVisible()

    def test_editing_the_source_data_updates_the_button(self, fit, context):
        _open_tab(context, "chart-1")
        executor = context.get_command_executor()
        assert executor.execute_command(EditBatchCommand(context, "ds-1", 0, 1, [[None]] * 20))
        _assert_blocked(fit, "At least 2 valid (x, y) data points are required for this fit.", fit.fit_button)

        assert executor.undo()
        _assert_ready(fit.fit_button)

        fit.hide()
        assert executor.redo()
        fit.show()
        assert not fit.fit_button.isEnabled()

    def _fail_a_fit(self, fit: FitPanel, scheduler: HeldScheduler, qtbot: QtBot) -> None:
        _click(fit.fit_button, qtbot)
        assert not fit.fit_button.isEnabled()
        scheduler.finish()
        assert fit.status_message.kind() is StatusKind.ERROR
        assert fit.results_text.toPlainText() == ""
        _assert_ready(fit.fit_button)

    def test_any_input_clears_the_error_of_a_failed_fit(self, fit, context, scheduler, qtbot):
        _open_tab(context, "chart-1")
        for edit in (
            lambda: _choose_fit(fit, "Linear"),
            lambda: fit.range_auto_check.click(),
            lambda: _retype(fit.range_max_spin, "50", qtbot),
            lambda: _retype(fit.custom_function_edit, "a*x + b", qtbot),
            lambda: _retype(fit.initial_guess_edit, "b=1", qtbot),
            lambda: _retype(fit.fit_points_spin, "100", qtbot),
            lambda: fit.confidence_check.click(),
            lambda: fit.r_squared_check.click(),
            lambda: fit.series_combo.setCurrentIndex(1),
            lambda: _click(fit.clear_button, qtbot),
        ):
            self._use_custom_function(fit, qtbot, "arctan2(a*x) + b")  # valid text, but the call lacks an argument
            self._fail_a_fit(fit, scheduler, qtbot)

            edit()

            assert fit.status_message.message() == ""

    def test_theme_change_keeps_the_error(self, fit, context, scheduler, qtbot):
        _open_tab(context, "chart-1")
        self._use_custom_function(fit, qtbot, "arctan2(a*x) + b")
        self._fail_a_fit(fit, scheduler, qtbot)

        fit._apply_theme()

        assert fit.status_message.kind() is StatusKind.ERROR

    def test_fitting_applying_and_clearing(self, fit, context, scheduler, qtbot):
        _open_tab(context, "chart-1")
        _click(fit.fit_button, qtbot)
        _retype(fit.fit_points_spin, "100", qtbot)
        assert not fit.fit_button.isEnabled()
        _click(fit.clear_button, qtbot)
        assert fit.busy_spinner.is_running

        scheduler.finish()

        assert not fit.busy_spinner.is_running
        assert "Fit Type: Linear" in fit.results_text.toPlainText()
        _assert_ready(fit.fit_button, fit.apply_button)

        _click(fit.clear_button, qtbot)
        assert not fit.apply_button.isEnabled()
        assert fit.apply_button.toolTip() == FIT_FIRST
