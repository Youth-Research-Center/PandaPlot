"""Undoing the creation of an item closes the tab that shows it (#502)."""

from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest
from pytestqt.qtbot import QtBot

from pandaplot.analysis import SignalAnalysisResult, SignalAnalysisType
from pandaplot.analysis.stats_types import StatTestType
from pandaplot.commands.base_command import Command
from pandaplot.commands.project.dataset.apply_signal_analysis_result_command import ApplySignalAnalysisResultCommand
from pandaplot.commands.project.dataset.create_empty_dataset_command import CreateEmptyDatasetCommand
from pandaplot.commands.project.dataset.descriptive_stats_command import DescriptiveStatsCommand
from pandaplot.commands.project.dataset.statistical_test_command import StatisticalTestCommand
from pandaplot.commands.project.note.create_note_command import CreateNoteCommand
from pandaplot.gui.components.tabs.tab_container import TabContainer
from pandaplot.gui.main_window import PandaMainWindow
from pandaplot.models.project.items import Dataset
from pandaplot.models.state import AppContext
from tests.e2e.test_gui_workflows import import_csv, new_project

SOURCE_ID = "source-dataset"


def _signal_command(context: AppContext) -> Command:
    result = SignalAnalysisResult(
        analysis_type=next(iter(SignalAnalysisType)), analysis_name="FFT", source_columns=["y"], data=pd.DataFrame({"f": [0.0, 1.0]}),
    )
    return ApplySignalAnalysisResultCommand(context, None, None, result)


COMMANDS: dict[str, Callable[[AppContext], Command]] = {
    "note": lambda context: CreateNoteCommand(context),
    "new dataset": lambda context: CreateEmptyDatasetCommand(context, dataset_name="Empty"),
    "descriptive statistics": lambda context: DescriptiveStatsCommand(context, SOURCE_ID, ["x", "y"], include_report=True),
    "statistical test": lambda context: StatisticalTestCommand(context, SOURCE_ID, StatTestType.PAIRED_T, ["x", "y"]),
    "signal result": _signal_command,
}


def _assert_undo_closes_new_tabs(app_window: PandaMainWindow, qtbot: QtBot, create: Callable[[], None]) -> None:
    context = app_window.app_context
    project = context.app_state.current_project
    assert project is not None
    tabs = context.get_manager(TabContainer)
    before = {item.id for item in project.get_all_items()}
    create()
    created = [item.id for item in project.get_all_items() if item.id not in before]
    assert created
    for item_id in created:
        tabs.open_tab(item_id)
    assert set(created) <= set(tabs.tabs)

    assert context.get_command_executor().undo()

    assert all(project.find_item(item_id) is None for item_id in created)
    qtbot.waitUntil(lambda: not set(created) & set(tabs.tabs))


@pytest.mark.parametrize("name", COMMANDS)
def test_undoing_a_creation_closes_its_tabs(app_window: PandaMainWindow, qtbot: QtBot, name: str) -> None:
    new_project(qtbot, app_window)
    context = app_window.app_context
    source = Dataset(id=SOURCE_ID, name="Source", data=pd.DataFrame({"x": [1.0, 2.0, 3.0, 4.0], "y": [2.0, 4.0, 5.0, 9.0]}))
    project = context.app_state.current_project
    assert project is not None
    project.add_item(source)

    def create() -> None:
        assert context.get_command_executor().execute_command(COMMANDS[name](context))

    _assert_undo_closes_new_tabs(app_window, qtbot, create)


def test_undoing_the_only_import_closes_its_tab_and_disables_dataset_actions(
    app_window: PandaMainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    new_project(qtbot, app_window)

    def create() -> None:
        import_csv(qtbot, app_window, monkeypatch, tmp_path)
        assert app_window.main_menu.add_rows_columns_action.isEnabled()

    _assert_undo_closes_new_tabs(app_window, qtbot, create)

    assert not app_window.main_menu.add_rows_columns_action.isEnabled()
