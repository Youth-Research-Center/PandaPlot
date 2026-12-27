"""Preview and Apply of the Analysis Operations and Preprocessing panels are disabled until their inputs are valid (#414).

The panels run on the real application services: events go through the real EventBus and commands through the real
executor. Only the background scheduler is held back, so a test decides when a pending analysis finishes.
"""

from collections.abc import Callable, Iterator

import pandas as pd
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from pandaplot.analysis import PreprocessingMethod
from pandaplot.app import build_app_context
from pandaplot.gui.components.common.number_input import NumberInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind
from pandaplot.gui.components.sidebar.analysis.analysis_panel import AnalysisPanel
from pandaplot.gui.components.sidebar.preprocessing.preprocessing_panel import PreprocessingPanel
from pandaplot.models.events import UIEvents
from pandaplot.models.project import Project
from pandaplot.models.project.items import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.autosave import AutoSaveManager
from tests.commands.project.conftest import SyncTaskScheduler

NAME_REASON = "Please enter a result column name."
COLUMN_REASON = "Please select at least one column."
RANGE_REASON = "Output max must be greater than output min."
NO_DATASET_REASON = "No dataset selected."
Panel = AnalysisPanel | PreprocessingPanel


class HeldScheduler:
    """Keeps background tasks until `finish()` runs them, like a computation that takes a while."""

    def __init__(self) -> None:
        self._held: list[Callable[[], object]] = []

    def run_task(self, *args, **kwargs) -> None:
        self._held.append(lambda: SyncTaskScheduler().run_task(*args, **kwargs))

    def finish(self) -> None:
        held, self._held = self._held, []
        assert held, "no background task is pending"
        for task in held:
            task()


@pytest.fixture
def context(qapp: QApplication) -> Iterator[AppContext]:
    context = build_app_context()
    project = Project(name="P")
    project.add_item(Dataset(id="ds-1", name="One", data=pd.DataFrame({"a": [1.0, 2.0, 3.0, 4.0], "b": [4.0, 6.0, 9.0, 13.0]})))
    project.add_item(Dataset(id="ds-empty", name="Empty", data=pd.DataFrame()))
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


def _show(panel: Panel, qtbot: QtBot) -> None:
    qtbot.addWidget(panel, before_close_func=lambda widget: widget.unsubscribe_all())
    panel.resize(400, 1200)
    panel.show()
    qtbot.waitUntil(panel.isVisible)


@pytest.fixture
def analysis(context: AppContext, qtbot: QtBot) -> AnalysisPanel:
    panel = AnalysisPanel(context)
    _show(panel, qtbot)
    return panel


@pytest.fixture
def preprocessing(context: AppContext, qtbot: QtBot) -> PreprocessingPanel:
    panel = PreprocessingPanel(context)
    _show(panel, qtbot)
    return panel


def _open_tab(context: AppContext, tab_id: str, tab_type: str = "dataset") -> None:
    context.event_bus.emit(UIEvents.TAB_CHANGED, {"tab_index": 0, "tab_type": tab_type, "tab_id": tab_id, "tab_title": tab_id})


def _click(button: PButton, qtbot: QtBot) -> None:
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)


def _retype(widget, text: str, qtbot: QtBot) -> None:
    edit = widget._edit if isinstance(widget, NumberInput) else widget
    edit.selectAll()
    qtbot.keyClick(edit, Qt.Key.Key_Delete)
    if text:
        qtbot.keyClicks(edit, text)


def _click_column(panel: PreprocessingPanel, row: int, qtbot: QtBot) -> None:
    rect = panel.column_list.visualItemRect(panel.column_list.item(row))
    qtbot.mouseClick(panel.column_list.viewport(), Qt.MouseButton.LeftButton, pos=rect.topLeft() + QPoint(5, 5))


def _assert_blocked(panel: Panel, reason: str) -> None:
    """Neither button works, and the reason is on both (tooltip, read out as the description) and in the panel."""
    for button in (panel.preview_btn, panel.apply_btn):
        assert not button.isEnabled()
        assert button.toolTip() == reason
    assert panel.status_message.kind() is StatusKind.INFO
    assert panel.status_message.message() == reason


def _assert_ready(panel: Panel) -> None:
    for button in (panel.preview_btn, panel.apply_btn):
        assert button.isEnabled()
        assert button.toolTip() == ""


class TestAnalysisPanel:
    def test_untouched_panel_without_a_dataset_says_why_without_an_error(self, analysis):
        _assert_blocked(analysis, NO_DATASET_REASON)

    def test_opening_and_leaving_a_dataset_tab_updates_the_buttons(self, analysis, context):
        _open_tab(context, "ds-1")
        _assert_ready(analysis)
        assert analysis.status_message.message() == ""

        _open_tab(context, "chart-1", "chart")
        _assert_blocked(analysis, NO_DATASET_REASON)

    def test_dataset_without_columns_is_not_ready(self, analysis, context):
        _open_tab(context, "ds-1")
        _open_tab(context, "ds-empty")
        _assert_blocked(analysis, "Please select both X and Y columns.")

    def test_clearing_and_retyping_the_result_name(self, analysis, context, qtbot):
        _open_tab(context, "ds-1")

        _retype(analysis.result_column_name, "", qtbot)
        _assert_blocked(analysis, NAME_REASON)

        _retype(analysis.result_column_name, "   ", qtbot)
        _assert_blocked(analysis, NAME_REASON)

        _retype(analysis.result_column_name, "slope", qtbot)
        _assert_ready(analysis)
        assert analysis.status_message.message() == ""

    def test_clear_leaves_an_empty_name_and_says_so(self, analysis, context, qtbot):
        _open_tab(context, "ds-1")
        _click(analysis.clear_btn, qtbot)
        _assert_blocked(analysis, NAME_REASON)

    def test_success_survives_the_refresh_after_applying(self, analysis, context, scheduler, qtbot):
        _open_tab(context, "ds-1")
        _retype(analysis.result_column_name, "slope", qtbot)

        _click(analysis.apply_btn, qtbot)
        assert not analysis.apply_btn.isEnabled()
        assert analysis.preview_btn.isEnabled()
        scheduler.finish()

        assert "slope" in analysis.current_dataset.data.columns
        assert analysis.status_message.kind() is StatusKind.SUCCESS
        _assert_ready(analysis)

    def test_editing_while_pending_does_not_enable_apply(self, analysis, context, scheduler, qtbot):
        _open_tab(context, "ds-1")
        _click(analysis.apply_btn, qtbot)

        _retype(analysis.result_column_name, "other", qtbot)

        assert not analysis.apply_btn.isEnabled()
        scheduler.finish()
        _assert_ready(analysis)

    def test_finishing_on_a_tab_without_a_dataset_keeps_apply_disabled(self, analysis, context, scheduler, qtbot):
        _open_tab(context, "ds-1")
        _click(analysis.apply_btn, qtbot)
        _open_tab(context, "chart-1", "chart")

        scheduler.finish()

        assert not analysis.busy_spinner.is_running
        assert analysis.status_message.kind() is StatusKind.SUCCESS
        assert not analysis.apply_btn.isEnabled()
        assert analysis.apply_btn.toolTip() == NO_DATASET_REASON

        _open_tab(context, "ds-1")
        _assert_ready(analysis)

    def test_failing_after_the_name_was_cleared_keeps_apply_disabled(self, analysis, context, scheduler, qtbot, monkeypatch):
        _open_tab(context, "ds-1")
        monkeypatch.setattr("pandaplot.commands.project.dataset.analysis_command.AnalysisCommand._execute_analysis", _explode)
        monkeypatch.setattr(context.ui_controller, "show_error_message", lambda *_args, **_kwargs: None)
        _click(analysis.apply_btn, qtbot)
        _retype(analysis.result_column_name, "", qtbot)

        scheduler.finish()

        assert analysis.status_message.kind() is StatusKind.ERROR
        assert not analysis.apply_btn.isEnabled()
        assert analysis.apply_btn.toolTip() == NAME_REASON

    def test_changing_a_parameter_clears_the_error_it_caused(self, analysis, context, qtbot, monkeypatch):
        _open_tab(context, "ds-1")
        analysis.analysis_type_combo.setCurrentText("Smoothing")
        analysis.smooth_method_combo.setCurrentText("Rolling Mean")
        monkeypatch.setattr(analysis, "execute_analysis_preview", _explode)
        for edit in (
            lambda: _retype(analysis.window_spin, "7", qtbot),
            lambda: _retype(analysis.end_index, "3", qtbot),
            lambda: analysis.x_column_combo.setCurrentIndex(1),
            lambda: analysis.replace_existing.click(),
            lambda: analysis.smooth_method_combo.setCurrentText("Savitzky-Golay"),
            lambda: _retype(analysis.poly_order_spin, "2", qtbot),
        ):
            _click(analysis.preview_btn, qtbot)
            assert analysis.status_message.kind() is StatusKind.ERROR

            edit()

            assert analysis.status_message.message() == ""

    def test_editing_a_ready_panel_keeps_the_preview(self, analysis, context, qtbot):
        _open_tab(context, "ds-1")
        _click(analysis.preview_btn, qtbot)
        assert "Analysis Preview" in analysis.preview_text.toPlainText()

        _retype(analysis.result_column_name, "slope", qtbot)

        assert "Analysis Preview" in analysis.preview_text.toPlainText()


class TestPreprocessingPanel:
    def test_untouched_panel_without_a_dataset_says_why_without_an_error(self, preprocessing):
        _assert_blocked(preprocessing, NO_DATASET_REASON)

    def test_selecting_a_column_makes_it_ready(self, preprocessing, context, qtbot):
        _open_tab(context, "ds-1")
        _assert_blocked(preprocessing, COLUMN_REASON)

        _click_column(preprocessing, 0, qtbot)
        _assert_ready(preprocessing)
        assert preprocessing.status_message.message() == ""

        _open_tab(context, "chart-1", "chart")
        _assert_blocked(preprocessing, NO_DATASET_REASON)

    def test_output_range_that_is_not_increasing(self, preprocessing, context, qtbot):
        _open_tab(context, "ds-1")
        _click_column(preprocessing, 0, qtbot)
        combo = preprocessing.method_combo
        combo.setCurrentIndex(combo.findData(PreprocessingMethod.MINMAX.value))
        _assert_ready(preprocessing)

        _retype(preprocessing.range_min_spin, "1", qtbot)
        _assert_blocked(preprocessing, RANGE_REASON)

        _retype(preprocessing.range_max_spin, "5", qtbot)
        _assert_ready(preprocessing)

        _retype(preprocessing.range_max_spin, "0", qtbot)
        _assert_blocked(preprocessing, RANGE_REASON)
        combo.setCurrentIndex(combo.findData(PreprocessingMethod.CENTER.value))  # has no output range
        _assert_ready(preprocessing)

    def test_success_survives_the_refresh_that_deselects_the_columns(self, preprocessing, context, qtbot):
        _open_tab(context, "ds-1")
        _click_column(preprocessing, 0, qtbot)

        _click(preprocessing.apply_btn, qtbot)

        assert len(preprocessing.current_dataset.data.columns) == 3
        assert preprocessing.status_message.kind() is StatusKind.SUCCESS
        assert preprocessing.status_message.message() == "Preprocessing applied to 1 column(s)."
        # The new column rebuilt the list, so nothing is selected any more.
        assert not preprocessing.apply_btn.isEnabled()
        assert preprocessing.apply_btn.toolTip() == COLUMN_REASON

    def test_changing_an_input_clears_the_error_of_a_failed_preview(self, preprocessing, context, qtbot, monkeypatch):
        _open_tab(context, "ds-1")
        _click_column(preprocessing, 0, qtbot)
        monkeypatch.setattr("pandaplot.gui.components.sidebar.preprocessing.preprocessing_panel.PreprocessingEngine.transform", _explode)
        for edit in (lambda: preprocessing.replace_check.click(), lambda: _click_column(preprocessing, 1, qtbot)):
            _click(preprocessing.preview_btn, qtbot)
            assert preprocessing.status_message.kind() is StatusKind.ERROR

            edit()

            assert preprocessing.status_message.message() == ""
            _assert_ready(preprocessing)


def _explode(*_args, **_kwargs):
    raise ValueError("boom")
