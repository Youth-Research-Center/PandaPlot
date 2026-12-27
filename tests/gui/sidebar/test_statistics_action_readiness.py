"""Run, Compute and Add to Project of the statistics panels are disabled until they can work (#829).

A report disappears once it no longer describes the inputs (#833).

Like `test_panel_action_readiness.py`, the panels run on the real application services, EventBus and command executor.
"""

from collections.abc import Iterator
from types import SimpleNamespace

import pandas as pd
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QListWidget
from pytestqt.qtbot import QtBot

from pandaplot.analysis import StatTestType
from pandaplot.app import build_app_context
from pandaplot.commands.project.dataset.add_columns_command import AddColumnsCommand
from pandaplot.commands.project.dataset.delete_columns_command import DeleteColumnsCommand
from pandaplot.commands.project.dataset.edit_command import EditCommand
from pandaplot.commands.project.dataset.rename_column_command import RenameColumnCommand
from pandaplot.gui.components.common.number_input import NumberInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind
from pandaplot.gui.components.sidebar.statistics.descriptive_panel import DescriptiveStatsPanel
from pandaplot.gui.components.sidebar.statistics.statistics_panel import StatisticsPanel
from pandaplot.models.events import DatasetEvents, UIEvents
from pandaplot.models.project import Project
from pandaplot.models.project.items import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.autosave import AutoSaveManager

NO_DATASET = "No dataset selected."
ONE_COLUMN = "Please select a column."
TWO_COLUMNS = "Please select two different columns."
TWO_GROUPS = "Please select at least 2 group columns."
ANY_COLUMN = "Please select at least one column."
RUN_FIRST = "Run the test first."
COMPUTE_FIRST = "Compute the statistics first."
Panel = StatisticsPanel | DescriptiveStatsPanel


@pytest.fixture
def context(qapp: QApplication) -> Iterator[AppContext]:
    context = build_app_context()
    project = Project(name="P")
    data = pd.DataFrame({"a": [1.0, 2.0, 3.0, 4.0], "b": [4.0, 6.0, 9.0, 13.0], "c": [2.0, 1.0, 5.0, 3.0]})
    project.add_item(Dataset(id="ds-1", name="One", data=data))
    project.add_item(Dataset(id="ds-2", name="Two", data=data * 10))
    project.add_item(Dataset(id="ds-text", name="Text", data=pd.DataFrame({"t": ["x", "y"]})))
    context.app_state.load_project(project)
    try:
        yield context
    finally:
        context.get_manager(AutoSaveManager).stop()
        context.app_state.mark_saved()


def _show(panel: Panel, qtbot: QtBot) -> None:
    qtbot.addWidget(panel, before_close_func=lambda widget: widget.unsubscribe_all())
    panel.resize(400, 1200)
    panel.show()
    qtbot.waitUntil(panel.isVisible)


@pytest.fixture
def statistics(context: AppContext, qtbot: QtBot) -> StatisticsPanel:
    panel = StatisticsPanel(context)
    _show(panel, qtbot)
    return panel


@pytest.fixture
def descriptive(context: AppContext, qtbot: QtBot) -> DescriptiveStatsPanel:
    panel = DescriptiveStatsPanel(context)
    _show(panel, qtbot)
    return panel


@pytest.fixture(params=["statistics", "descriptive"])
def panel(request: pytest.FixtureRequest) -> Panel:
    return request.getfixturevalue(request.param)


def _open_tab(context: AppContext, tab_id: str | None, tab_type: str | None = "dataset") -> None:
    context.event_bus.emit(UIEvents.TAB_CHANGED, {"tab_index": 0, "tab_type": tab_type, "tab_id": tab_id, "tab_title": "t"})


def _click(button: PButton, qtbot: QtBot) -> None:
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)


def _click_row(rows: QListWidget, row: int, qtbot: QtBot, modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier) -> None:
    rect = rows.visualItemRect(rows.item(row))
    qtbot.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, modifier, pos=rect.topLeft() + QPoint(5, 5))


def _retype(number: NumberInput, text: str, qtbot: QtBot) -> None:
    number._edit.selectAll()
    qtbot.keyClicks(number._edit, text)


def _choose_test(panel: StatisticsPanel, test_type: StatTestType) -> None:
    panel.test_type_combo.setCurrentIndex(panel.test_type_combo.findData(test_type))


def _assert_blocked(panel: Panel, reason: str) -> None:
    for button in (panel.run_btn, panel.add_btn):
        assert not button.isEnabled()
        assert button.toolTip() == reason
    assert panel.status_message.isVisible()
    assert panel.status_message.isEnabled()
    assert panel.status_message.kind() is StatusKind.INFO
    assert panel.status_message.message() == reason


def _assert_can_run(panel: Panel) -> None:
    """Run works, and Add still waits for a result."""
    assert panel.run_btn.isEnabled()
    assert panel.run_btn.toolTip() == ""
    assert not panel.add_btn.isEnabled()
    assert panel.add_btn.toolTip() == (RUN_FIRST if isinstance(panel, StatisticsPanel) else COMPUTE_FIRST)
    assert panel.status_message.message() == ""


def _assert_can_add(panel: Panel) -> None:
    for button in (panel.run_btn, panel.add_btn):
        assert button.isEnabled()
        assert button.toolTip() == ""


def _explode(*_args, **_kwargs):
    raise ValueError("boom")


class TestBothPanels:
    def test_untouched_panel_without_a_dataset_says_why_without_an_error(self, panel):
        _assert_blocked(panel, NO_DATASET)

    def test_opening_running_and_leaving_a_dataset_tab(self, panel, context, qtbot):
        _open_tab(context, "ds-1")
        _assert_can_run(panel)

        _click(panel.run_btn, qtbot)
        _assert_can_add(panel)
        report = panel.results_text.toPlainText()
        assert report

        _open_tab(context, None, None)
        _assert_blocked(panel, NO_DATASET)
        assert panel.results_text.toPlainText() == report

        _open_tab(context, "ds-1")
        _assert_can_add(panel)
        assert panel.status_message.message() == ""
        assert panel.results_text.toPlainText() == report

    def test_dataset_without_numeric_columns(self, panel, context):
        _open_tab(context, "ds-text")
        _assert_blocked(panel, ONE_COLUMN if isinstance(panel, StatisticsPanel) else ANY_COLUMN)

    def test_clear_needs_a_new_run(self, panel, context, qtbot):
        _open_tab(context, "ds-1")
        _click(panel.run_btn, qtbot)

        _click(panel.clear_btn, qtbot)

        _assert_can_run(panel)
        assert panel.results_text.toPlainText() == ""

    def test_clear_without_a_dataset_keeps_the_reason(self, panel, qtbot):
        _click(panel.clear_btn, qtbot)
        _assert_blocked(panel, NO_DATASET)

    def test_success_and_report_survive_a_column_added_to_the_dataset(self, panel, context, qtbot):
        _open_tab(context, "ds-1")
        if isinstance(panel, StatisticsPanel):
            _choose_test(panel, StatTestType.ONE_WAY_ANOVA)
            _click_row(panel.group_list, 1, qtbot)
            _click_row(panel.group_list, 2, qtbot, Qt.KeyboardModifier.ControlModifier)
        _click(panel.run_btn, qtbot)
        _click(panel.add_btn, qtbot)
        message, report = panel.status_message.message(), panel.results_text.toPlainText()
        assert panel.status_message.kind() is StatusKind.SUCCESS

        assert context.get_command_executor().execute_command(AddColumnsCommand(context, "ds-1", ["d"], [2]))

        assert panel.status_message.kind() is StatusKind.SUCCESS
        assert panel.status_message.message() == message
        assert panel.results_text.toPlainText() == report
        _assert_can_add(panel)

    def test_changing_an_input_clears_the_error_of_a_failed_add(self, panel, context, qtbot, monkeypatch):
        _open_tab(context, "ds-1")
        _click(panel.run_btn, qtbot)
        monkeypatch.setattr("pandaplot.commands.project.dataset.statistical_test_command.StatsEngine.run_test", _explode)
        monkeypatch.setattr("pandaplot.commands.project.dataset.descriptive_stats_command.DescriptiveStatsEngine.describe", _explode)
        monkeypatch.setattr(context.ui_controller, "show_error_message", lambda *_args, **_kwargs: None)
        _click(panel.add_btn, qtbot)
        assert panel.status_message.kind() is StatusKind.ERROR

        if isinstance(panel, StatisticsPanel):
            _retype(panel.alpha_spin, "0.1", qtbot)
        else:
            _retype(panel.digits_spin, "3", qtbot)

        _assert_can_run(panel)

    def test_context_from_a_tab_widget_leaves_the_panel_usable(self, panel, context):
        """`update_context()` used to disable the whole panel, which a later tab event did not undo."""
        panel.update_context(None)
        _assert_blocked(panel, NO_DATASET)
        assert panel.isEnabled()

        _open_tab(context, "ds-1")
        _assert_can_run(panel)

        panel.update_context(SimpleNamespace())
        _assert_blocked(panel, NO_DATASET)

        panel.update_context(SimpleNamespace(dataset=context.app_state.current_project.find_item("ds-2")))
        _assert_can_run(panel)

    def test_another_dataset_needs_its_own_run(self, panel, context, qtbot):
        """The report of one dataset must not stay on screen, or be added, once another dataset is shown."""
        _open_tab(context, "ds-1")
        _click(panel.run_btn, qtbot)
        old_report = panel.results_text.toPlainText()

        _open_tab(context, "ds-2")

        _assert_can_run(panel)
        assert panel.last_result is None
        assert panel.results_text.toPlainText() == ""

        created = []
        context.event_bus.subscribe(DatasetEvents.DATASET_CREATED, created.append)
        _click(panel.run_btn, qtbot)
        report = panel.results_text.toPlainText()
        assert report not in ("", old_report)
        _click(panel.add_btn, qtbot)
        assert len(created) == 1
        pd.testing.assert_frame_equal(created[0]["dataset_data"], panel.last_result.to_dataframe())

    def test_another_dataset_after_a_tab_without_one_clears_the_report(self, panel, context, qtbot):
        _open_tab(context, "ds-1")
        _click(panel.run_btn, qtbot)
        _open_tab(context, None, None)
        _open_tab(context, "ds-2")
        _assert_can_run(panel)
        assert panel.results_text.toPlainText() == ""

    def test_editing_the_data_clears_the_report(self, panel, context, qtbot):
        executor = context.get_command_executor()
        edit = EditCommand(context, "ds-1", (0, 0), 1.0, 50.0)
        for change in (lambda: executor.execute_command(edit), executor.undo, executor.redo):
            _open_tab(context, "ds-1")
            _click(panel.run_btn, qtbot)
            _assert_can_add(panel)

            assert change()

            _assert_can_run(panel)
            assert panel.results_text.toPlainText() == ""

    def test_editing_the_data_behind_another_tab_clears_the_report(self, panel, context, qtbot):
        _open_tab(context, "ds-1")
        _click(panel.run_btn, qtbot)
        _open_tab(context, None, None)

        assert context.get_command_executor().execute_command(EditCommand(context, "ds-1", (0, 0), 1.0, 50.0))

        _assert_blocked(panel, NO_DATASET)
        assert panel.results_text.toPlainText() == ""
        _open_tab(context, "ds-1")
        _assert_can_run(panel)

    def test_editing_another_dataset_keeps_the_report(self, panel, context, qtbot):
        _open_tab(context, "ds-1")
        _click(panel.run_btn, qtbot)

        assert context.get_command_executor().execute_command(EditCommand(context, "ds-2", (0, 0), 10.0, 50.0))

        _assert_can_add(panel)
        assert panel.results_text.toPlainText()

    def test_renaming_a_used_column_and_undoing_it_keeps_the_result(self, panel, context, qtbot):
        _open_tab(context, "ds-1")
        _click(panel.run_btn, qtbot)
        report = panel.results_text.toPlainText()

        assert context.get_command_executor().execute_command(RenameColumnCommand(context, "ds-1", 0, "zeta"))
        _assert_can_add(panel)
        assert context.get_command_executor().undo()
        _assert_can_add(panel)
        assert panel.results_text.toPlainText() == report

    def test_a_reloaded_dataset_with_the_same_id_clears_the_report(self, panel, context, qtbot):
        _open_tab(context, "ds-1")
        _click(panel.run_btn, qtbot)
        project = Project(name="Q")
        project.add_item(Dataset(id="ds-1", name="One", data=pd.DataFrame({"a": [9.0, 1.0, 4.0], "b": [4.0, 6.0, 9.0], "c": [2.0, 1.0, 5.0]})))
        context.app_state.load_project(project)

        _open_tab(context, "ds-1")

        _assert_can_run(panel)
        assert panel.results_text.toPlainText() == ""


class TestStatisticsPanel:
    def test_two_columns_must_differ(self, statistics, context, qtbot):
        _open_tab(context, "ds-1")
        _choose_test(statistics, StatTestType.INDEPENDENT_T)
        _assert_can_run(statistics)

        statistics.column_combos[1].setCurrentText("a")
        _assert_blocked(statistics, TWO_COLUMNS)

        statistics.column_combos[0].setCurrentText("c")
        _assert_can_run(statistics)

        _click(statistics.run_btn, qtbot)
        _assert_can_add(statistics)
        statistics.column_combos[0].setCurrentText("a")
        _assert_blocked(statistics, TWO_COLUMNS)

    def test_groups_need_two_columns(self, statistics, context, qtbot):
        _open_tab(context, "ds-1")
        _choose_test(statistics, StatTestType.ONE_WAY_ANOVA)
        _assert_can_run(statistics)

        _click_row(statistics.group_list, 2, qtbot)
        _assert_blocked(statistics, TWO_GROUPS)

        _click_row(statistics.group_list, 0, qtbot, Qt.KeyboardModifier.ControlModifier)
        _assert_can_run(statistics)

    def test_changing_the_test_changes_what_is_needed(self, statistics, context, qtbot):
        _open_tab(context, "ds-1")
        _choose_test(statistics, StatTestType.INDEPENDENT_T)
        statistics.column_combos[1].setCurrentText("a")

        _choose_test(statistics, StatTestType.ONE_SAMPLE_T)
        _assert_can_run(statistics)
        _click(statistics.run_btn, qtbot)

        _choose_test(statistics, StatTestType.ONE_WAY_ANOVA)
        _assert_can_run(statistics)

    def test_removing_the_only_other_column(self, statistics, context):
        _open_tab(context, "ds-1")
        _choose_test(statistics, StatTestType.INDEPENDENT_T)

        assert context.get_command_executor().execute_command(DeleteColumnsCommand(context, "ds-1", ["b", "c"]))

        _assert_blocked(statistics, TWO_COLUMNS)

        assert context.get_command_executor().undo()
        statistics.column_combos[1].setCurrentText("b")
        _assert_can_run(statistics)

    def test_changing_any_input_clears_the_report(self, statistics, context, qtbot):
        _open_tab(context, "ds-1")
        _choose_test(statistics, StatTestType.INDEPENDENT_T)
        for edit in (
            lambda: _retype(statistics.alpha_spin, "0.01", qtbot),
            lambda: statistics.alternative_combo.setCurrentText("less"),
            lambda: statistics.equal_var_check.click(),
            lambda: statistics.column_combos[1].setCurrentText("c"),
            lambda: _choose_test(statistics, StatTestType.ONE_SAMPLE_T),
            lambda: _retype(statistics.popmean_spin, "3", qtbot),
        ):
            _click(statistics.run_btn, qtbot)
            _assert_can_add(statistics)
            assert statistics.results_text.toPlainText()

            edit()

            _assert_can_run(statistics)
            assert statistics.last_result is None
            assert statistics.results_text.toPlainText() == ""

    def test_changing_any_input_clears_the_error_of_a_failed_run(self, statistics, context, qtbot, monkeypatch):
        monkeypatch.setattr("pandaplot.commands.project.dataset.statistical_test_command.StatsEngine.run_test", _explode)
        _open_tab(context, "ds-1")
        _choose_test(statistics, StatTestType.INDEPENDENT_T)
        for edit in (
            lambda: _retype(statistics.alpha_spin, "0.01", qtbot),
            lambda: statistics.alternative_combo.setCurrentText("less"),
            lambda: statistics.equal_var_check.click(),
            lambda: statistics.column_combos[1].setCurrentText("c"),
            lambda: _choose_test(statistics, StatTestType.ONE_SAMPLE_T),
            lambda: _retype(statistics.popmean_spin, "3", qtbot),
        ):
            _click(statistics.run_btn, qtbot)
            assert statistics.status_message.kind() is StatusKind.ERROR
            assert statistics.add_btn.toolTip() == RUN_FIRST

            edit()

            _assert_can_run(statistics)


class TestDescriptivePanel:
    def test_needs_a_column(self, descriptive, context, qtbot):
        _open_tab(context, "ds-1")
        _click_row(descriptive.column_list, 0, qtbot)
        _click(descriptive.run_btn, qtbot)
        report = descriptive.results_text.toPlainText()

        assert report

        _click_row(descriptive.column_list, 0, qtbot, Qt.KeyboardModifier.ControlModifier)
        _assert_blocked(descriptive, ANY_COLUMN)
        assert descriptive.results_text.toPlainText() == ""

        _click(descriptive.select_all_btn, qtbot)
        _assert_can_run(descriptive)

    def test_changing_an_input_of_the_statistics_clears_the_report(self, descriptive, context, qtbot):
        _open_tab(context, "ds-1")
        for edit in (
            lambda: _retype(descriptive.digits_spin, "3", qtbot),
            lambda: _click_row(descriptive.column_list, 1, qtbot),
        ):
            _click(descriptive.run_btn, qtbot)
            _assert_can_add(descriptive)

            edit()

            _assert_can_run(descriptive)
            assert descriptive.results_text.toPlainText() == ""

    def test_the_note_option_and_the_order_of_selection_keep_the_report(self, descriptive, context, qtbot):
        _open_tab(context, "ds-1")
        _click_row(descriptive.column_list, 2, qtbot)
        _click_row(descriptive.column_list, 0, qtbot, Qt.KeyboardModifier.ControlModifier)
        _click(descriptive.run_btn, qtbot)
        report = descriptive.results_text.toPlainText()

        descriptive.report_check.click()
        assert context.get_command_executor().execute_command(AddColumnsCommand(context, "ds-1", ["d"], [0]))

        _assert_can_add(descriptive)
        assert descriptive.results_text.toPlainText() == report

    def test_changing_any_input_clears_the_error_of_a_failed_computation(self, descriptive, context, qtbot, monkeypatch):
        monkeypatch.setattr("pandaplot.commands.project.dataset.descriptive_stats_command.DescriptiveStatsEngine.describe", _explode)
        _open_tab(context, "ds-1")
        for edit in (
            lambda: _retype(descriptive.digits_spin, "4", qtbot),
            lambda: descriptive.report_check.click(),
            lambda: _click_row(descriptive.column_list, 1, qtbot),
        ):
            _click(descriptive.run_btn, qtbot)
            assert descriptive.status_message.kind() is StatusKind.ERROR
            assert descriptive.add_btn.toolTip() == COMPUTE_FIRST

            edit()

            _assert_can_run(descriptive)
