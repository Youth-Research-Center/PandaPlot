"""The actions of the Transform and Signal Analysis panels are disabled until their inputs are valid (#833).

Like `test_panel_action_readiness.py`, the panels run on the real application services, EventBus and command executor.
"""

from collections.abc import Iterator

import numpy as np
import pandas as pd
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from pandaplot.analysis import SignalAnalysisType
from pandaplot.app import build_app_context
from pandaplot.commands.project.dataset.delete_columns_command import DeleteColumnsCommand
from pandaplot.commands.project.dataset.edit_command import EditCommand
from pandaplot.gui.components.common.number_input import NumberInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.gui.components.sidebar.signal.signal_panel import SignalPanel
from pandaplot.gui.components.sidebar.transform.transform_panel import TransformPanel
from pandaplot.models.events import UIEvents
from pandaplot.models.project import Project
from pandaplot.models.project.items import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.autosave import AutoSaveManager
from tests.gui.sidebar.test_panel_action_readiness import HeldScheduler

NO_DATASET = "No dataset selected."
RUN_FIRST = "Run the analysis first."
ALREADY_ADDED = "These results were already added. Run the analysis again to add new results."
FORMULA_TYPO = "The formula has a typo, for example a missing bracket, quote or operator."


@pytest.fixture
def context(qapp: QApplication) -> Iterator[AppContext]:
    context = build_app_context()
    project = Project(name="P")
    samples = np.sin(np.linspace(0.0, 20.0, 64))
    project.add_item(Dataset(id="ds-1", name="One", data=pd.DataFrame({"a": samples, "b": samples * 2, "t": ["x"] * 64})))
    project.add_item(Dataset(id="ds-text", name="Text", data=pd.DataFrame({"t": ["x", "y"]})))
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


def _show(panel: SidebarPanel, qtbot: QtBot) -> None:
    qtbot.addWidget(panel, before_close_func=lambda widget: widget.unsubscribe_all())
    panel.resize(400, 1400)
    panel.show()
    qtbot.waitUntil(panel.isVisible)


@pytest.fixture
def transform(context: AppContext, qtbot: QtBot) -> TransformPanel:
    panel = TransformPanel(context)
    _show(panel, qtbot)
    return panel


@pytest.fixture
def signal(context: AppContext, scheduler: HeldScheduler, qtbot: QtBot) -> SignalPanel:
    panel = SignalPanel(context)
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


def _click_column(panel: TransformPanel, row: int, qtbot: QtBot) -> None:
    rect = panel.source_column_list.visualItemRect(panel.source_column_list.item(row))
    qtbot.mouseClick(panel.source_column_list.viewport(), Qt.MouseButton.LeftButton, pos=rect.topLeft() + QPoint(5, 5))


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


class TestTransformPanel:
    @staticmethod
    def _open_ready(panel: TransformPanel, context: AppContext, qtbot: QtBot) -> None:
        _open_tab(context, "ds-1")
        if not panel.get_selected_columns():
            _click_column(panel, 0, qtbot)
        assert panel.get_selected_columns() == ["a"]
        _retype(panel.new_column_name, "double", qtbot)
        _retype(panel.function_text, "x * 2", qtbot)

    def test_untouched_panel_without_a_dataset_says_why(self, transform):
        _assert_blocked(transform, NO_DATASET, transform.preview_btn, transform.apply_btn)

    def test_opening_and_leaving_a_dataset_tab(self, transform, context, qtbot):
        self._open_ready(transform, context, qtbot)
        _assert_ready(transform.preview_btn, transform.apply_btn)
        assert transform.status_message.message() == ""

        _open_tab(context, "chart-1", "chart")
        _assert_blocked(transform, NO_DATASET, transform.preview_btn, transform.apply_btn)

    def test_dataset_without_columns(self, transform, context):
        _open_tab(context, "ds-empty")
        _assert_blocked(transform, "This dataset has no columns.", transform.preview_btn, transform.apply_btn)

    def test_source_column_is_needed(self, transform, context, qtbot):
        self._open_ready(transform, context, qtbot)

        _click_column(transform, 0, qtbot)
        _assert_blocked(transform, "Please select a source column.", transform.preview_btn, transform.apply_btn)

        _click_column(transform, 1, qtbot)
        _assert_ready(transform.preview_btn, transform.apply_btn)
        assert transform.status_message.message() == ""

    @pytest.mark.parametrize(
        ("function", "reason"),
        [("", "Please enter a function."), ("x * (2", FORMULA_TYPO), ("(y := x)", "Formulas cannot use assignments with :=.")],
    )
    def test_function_is_checked_while_typing(self, transform, context, qtbot, function, reason):
        self._open_ready(transform, context, qtbot)

        _retype(transform.function_text, function, qtbot)
        _assert_blocked(transform, reason, transform.preview_btn, transform.apply_btn)

        _retype(transform.function_text, "x + 1", qtbot)
        _assert_ready(transform.preview_btn, transform.apply_btn)
        assert transform.status_message.message() == ""

    def test_typing_never_evaluates_the_function(self, transform, context, qtbot, monkeypatch):
        def fail(*_args, **_kwargs):
            raise AssertionError("the function was evaluated while typing")

        monkeypatch.setattr("pandaplot.services.transform.expression_engine.evaluate_expression", fail)
        self._open_ready(transform, context, qtbot)
        _assert_ready(transform.preview_btn, transform.apply_btn)

    def test_preview_works_without_a_column_name(self, transform, context, qtbot):
        self._open_ready(transform, context, qtbot)

        _retype(transform.new_column_name, "", qtbot)
        _assert_ready(transform.preview_btn)
        _assert_blocked(transform, "Please enter a name for the new column.", transform.apply_btn)

        _click(transform.preview_btn, qtbot)
        assert "Transformed:" in transform.preview_text.toPlainText()
        _assert_blocked(transform, "Please enter a name for the new column.", transform.apply_btn)

        _retype(transform.new_column_name, "c", qtbot)
        _assert_ready(transform.preview_btn, transform.apply_btn)
        assert "Transformed:" in transform.preview_text.toPlainText()

    def test_existing_column_name_needs_the_replace_option(self, transform, context, qtbot):
        self._open_ready(transform, context, qtbot)

        _retype(transform.new_column_name, "b", qtbot)
        _assert_ready(transform.preview_btn)
        _assert_blocked(
            transform, "Column 'b' already exists. Choose a different name or enable replace option.", transform.apply_btn
        )

        transform.replace_column_check.click()
        _assert_ready(transform.apply_btn)
        assert transform.status_message.message() == ""

        transform.replace_column_check.click()
        assert context.get_command_executor().execute_command(DeleteColumnsCommand(context, "ds-1", ["b"]))
        _assert_ready(transform.apply_btn)

        assert context.get_command_executor().undo()
        assert not transform.apply_btn.isEnabled()

    def test_an_error_that_only_running_can_find_is_cleared_by_the_next_change(self, transform, context, qtbot):
        self._open_ready(transform, context, qtbot)
        for edit in (
            lambda: _retype(transform.function_text, "cols['missing']", qtbot),
            lambda: transform.preview_rows_combo.setCurrentText("10"),
            lambda: transform.formula_column_check.click(),
            lambda: transform.live_recompute_check.click(),
            lambda: _retype(transform.new_column_name, "other", qtbot),
        ):
            _retype(transform.function_text, "no_such_name + x", qtbot)
            _assert_ready(transform.preview_btn, transform.apply_btn)
            _click(transform.preview_btn, qtbot)
            assert transform.status_message.kind() is StatusKind.ERROR
            assert transform.preview_btn.isEnabled()

            edit()

            assert transform.status_message.message() == ""

    def test_applying_adds_the_column_and_asks_for_the_next_function(self, transform, context, qtbot):
        self._open_ready(transform, context, qtbot)

        _click(transform.apply_btn, qtbot)

        assert "double" in context.app_state.current_project.find_item("ds-1").data.columns
        assert not transform.apply_btn.isEnabled()
        assert transform.status_message.kind() is StatusKind.INFO


class TestSignalPanel:
    @staticmethod
    def _run(panel: SignalPanel, scheduler: HeldScheduler, qtbot: QtBot) -> None:
        _click(panel.run_btn, qtbot)
        scheduler.finish()
        _assert_ready(panel.run_btn, panel.add_btn)

    def _assert_can_run(self, panel: SignalPanel, add_reason: str = RUN_FIRST) -> None:
        _assert_ready(panel.run_btn)
        assert not panel.add_btn.isEnabled()
        assert panel.add_btn.toolTip() == add_reason

    def test_untouched_panel_without_a_dataset_says_why(self, signal):
        _assert_blocked(signal, NO_DATASET, signal.run_btn, signal.add_btn)

    def test_opening_and_leaving_a_dataset_tab(self, signal, context):
        _open_tab(context, "ds-1")
        self._assert_can_run(signal)
        assert signal.status_message.message() == ""

        _open_tab(context, "ds-text")
        _assert_blocked(signal, "This dataset has no numeric columns.", signal.run_btn, signal.add_btn)

        _open_tab(context, "chart-1", "chart")
        _assert_blocked(signal, NO_DATASET, signal.run_btn, signal.add_btn)

    def test_clear_keeps_the_reason(self, signal, qtbot):
        _click(signal.clear_btn, qtbot)
        _assert_blocked(signal, NO_DATASET, signal.run_btn, signal.add_btn)

    def test_deleting_the_numeric_columns_and_undoing_it(self, signal, context):
        _open_tab(context, "ds-1")
        assert context.get_command_executor().execute_command(DeleteColumnsCommand(context, "ds-1", ["a", "b"]))
        _assert_blocked(signal, "This dataset has no numeric columns.", signal.run_btn, signal.add_btn)

        assert context.get_command_executor().undo()
        self._assert_can_run(signal)

    def test_a_column_that_becomes_numeric_is_offered(self, signal, context):
        """An edit replaces the message instead of leaving "no numeric columns" on screen."""
        _open_tab(context, "ds-text")
        dataset = context.app_state.current_project.find_item("ds-text")
        dataset.data["t"] = [1.0, 2.0]
        assert context.get_command_executor().execute_command(EditCommand(context, "ds-text", (0, 0), 1.0, 5.0))
        self._assert_can_run(signal)
        assert signal.status_message.message() == ""

    def test_running_and_adding(self, signal, context, scheduler, qtbot):
        _open_tab(context, "ds-1")
        _click(signal.run_btn, qtbot)
        assert not signal.run_btn.isEnabled()
        assert not signal.add_btn.isEnabled()
        _retype(signal.sampling_rate, "500", qtbot)
        assert not signal.run_btn.isEnabled()
        assert not signal.add_btn.isEnabled()
        scheduler.finish()
        self._assert_can_run(signal)  # the result was for the old sampling rate

        self._run(signal, scheduler, qtbot)
        _click(signal.add_btn, qtbot)
        self._assert_can_run(signal, ALREADY_ADDED)
        assert signal.status_message.kind() is StatusKind.SUCCESS

        _retype(signal.sampling_rate, "250", qtbot)
        assert signal.status_message.kind() is StatusKind.SUCCESS

        self._run(signal, scheduler, qtbot)

    def test_any_input_clears_the_error_of_a_failed_run(self, signal, context, scheduler, qtbot, monkeypatch):
        def fail(*_args, **_kwargs):
            raise ValueError("boom")

        monkeypatch.setattr("pandaplot.commands.project.dataset.signal_analysis_command.SignalEngine.run_analysis", fail)
        _open_tab(context, "ds-1")
        for method, edit in (
            (SignalAnalysisType.FFT, lambda: _retype(signal.sampling_rate, "500", qtbot)),
            (SignalAnalysisType.FFT, lambda: signal.column_combo.setCurrentText("b")),
            (SignalAnalysisType.STFT, lambda: signal.window_combo.setCurrentIndex(1)),
            (SignalAnalysisType.STFT, lambda: _retype(signal.nperseg_spin, "16", qtbot)),
            (SignalAnalysisType.PEAKS, lambda: _retype(signal.height_spin, "2", qtbot)),
        ):
            signal.analysis_combo.setCurrentIndex(signal.analysis_combo.findData(method))
            _click(signal.run_btn, qtbot)
            scheduler.finish()
            assert signal.status_message.kind() is StatusKind.ERROR
            self._assert_can_run(signal)

            edit()

            assert signal.status_message.message() == ""
            self._assert_can_run(signal)
