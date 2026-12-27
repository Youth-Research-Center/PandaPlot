"""Tests for EditChartCommand: undo, redo and merging of chart edits that are already on the chart."""

import logging
from unittest.mock import Mock

import pytest

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.commands.project.chart import EditChartCommand
from pandaplot.models.chart.series_style import LineSeriesStyle
from pandaplot.models.events import ChartEvents
from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.project.items.chart import Chart, snapshot_chart_state


class Editor:
    """Edits a chart the way the panel does: write, then execute a command from the last state to the new one."""

    def __init__(self):
        self.chart = Chart(name="Chart")
        self.chart.add_data_series("ds1", "x", "y", style=LineSeriesStyle(color="#112233"))
        self.project = Mock()
        self.project.find_item.return_value = self.chart
        app_state = Mock(has_project=True, current_project=self.project)
        self.context = Mock()
        self.context.get_app_state.return_value = app_state
        self.context.event_bus = EventBus()
        self.updates: list[dict] = []
        self.context.event_bus.subscribe(ChartEvents.CHART_UPDATED, self.updates.append)
        self.executor = CommandExecutor()
        self.committed = snapshot_chart_state(self.chart)

    def command(self, title: str, session: object | None = None) -> EditChartCommand:
        self.chart.config.title = title
        before, self.committed = self.committed, snapshot_chart_state(self.chart)
        return EditChartCommand(self.context, self.chart.id, before=before, after=self.committed, session=session)

    def edit(self, title: str, session: object | None = None) -> None:
        assert self.executor.execute_command(self.command(title, session))

    @property
    def title(self) -> str:
        return self.chart.config.title


@pytest.fixture
def editor() -> Editor:
    return Editor()


def test_undo_restores_the_state_before_the_edit(editor):
    editor.chart.data_series[0].style.color = "#ffffff"
    command = editor.command("Edited")
    assert command.execute() is CommandResult.SUCCESS
    assert editor.title == "Edited"

    assert command.undo() is CommandResult.SUCCESS
    assert (editor.title, editor.chart.data_series[0].style.color) == ("Chart", "#112233")


def test_redo_restores_the_state_after_the_edit(editor):
    command = editor.command("Edited")
    command.execute()
    command.undo()
    assert command.redo() is CommandResult.SUCCESS
    assert editor.title == "Edited"


def test_only_undo_and_redo_ask_the_panels_to_reload(editor):
    command = editor.command("Edited")
    command.execute()
    command.undo()
    command.redo()
    assert [update["chart_id"] for update in editor.updates] == [editor.chart.id] * 3
    assert editor.updates[0]["update_type"] == "config_updated"
    assert [update.get("chart") for update in editor.updates] == [None, editor.chart, editor.chart]


def test_execute_reports_a_missing_chart(editor, caplog):
    command = editor.command("Edited")
    command.chart_id = "missing"
    editor.project.find_item.return_value = None

    with caplog.at_level(logging.WARNING):
        assert command.execute() is CommandResult.FAILURE
    assert "missing" in caplog.text
    editor.context.get_ui_controller.return_value.show_error_message.assert_called_once()
    assert editor.updates == []


@pytest.mark.parametrize("operation", ["undo", "redo"])
def test_a_command_that_released_its_snapshots_changes_nothing(editor, caplog, operation):
    command = editor.command("Edited")
    command.execute()
    command.cleanup()
    assert (command.before, command.after) == (None, None)

    with caplog.at_level(logging.WARNING):
        assert getattr(command, operation)() is CommandResult.ABORTED
    assert editor.chart.id in caplog.text
    assert editor.title == "Edited"


def test_edits_of_one_session_are_one_step(editor):
    session = object()
    for title in ("a", "ab", "abc"):
        editor.edit(title, session)

    assert len(editor.executor.undo_stack) == 1
    for _ in range(2):
        assert editor.executor.undo()
        assert editor.title == "Chart"
        assert editor.executor.redo()
        assert editor.title == "abc"


@pytest.mark.parametrize("sessions", [(None, None), (object(), object()), (None, object()), (object(), None)])
def test_edits_of_different_sessions_are_separate_steps(editor, sessions):
    for title, session in zip(("a", "ab"), sessions, strict=True):
        editor.edit(title, session)
    assert len(editor.executor.undo_stack) == 2


def test_edits_with_a_gap_between_them_are_separate_steps(editor):
    """Something else changed the chart in between, so one step would undo that change too."""
    session = object()
    editor.edit("a", session)
    editor.chart.config.subtitle = "Changed elsewhere"
    editor.committed = snapshot_chart_state(editor.chart)
    editor.edit("ab", session)

    assert len(editor.executor.undo_stack) == 2
    assert editor.executor.undo()
    assert (editor.title, editor.chart.config.subtitle) == ("a", "Changed elsewhere")


def test_edits_of_another_chart_or_of_another_kind_do_not_merge(editor):
    session = object()
    first, second = editor.command("a", session), editor.command("ab", session)
    second.chart_id = "other"
    assert not first.merge_with(second)
    assert not first.merge_with(Mock(spec=Command))


def test_a_session_that_ends_where_it_began_leaves_no_step(editor):
    title, session = editor.title, object()
    editor.edit("a", session)
    editor.edit(title, session)
    assert not editor.executor.can_undo()

    editor.edit("ab", session)
    assert len(editor.executor.undo_stack) == 1
    assert editor.executor.undo()
    assert editor.title == title
