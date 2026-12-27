"""build_app_context tells the user why the undo/redo history was reset."""
from unittest.mock import Mock

import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.base_command import Command, CommandResult, CommandStateCorruptedError
from pandaplot.gui.controllers.ui_controller import UIController


class CorruptingCommand(Command):
    def __init__(self, fail_on: str):
        super().__init__()
        self.fail_on = fail_on

    def _run(self, operation: str) -> CommandResult:
        if operation == self.fail_on:
            raise CommandStateCorruptedError("item orphaned")
        return CommandResult.SUCCESS

    def execute(self) -> CommandResult:
        return self._run("execute")

    def undo(self) -> CommandResult:
        return self._run("undo")

    def redo(self) -> CommandResult:
        return self._run("redo")

    def display_name(self) -> str:
        return "Move item"


@pytest.mark.parametrize(
    ("operation", "title", "message"),
    [
        (
            "execute",
            "Action Failed",
            ("Could not complete or fully reverse 'Move item', so the project may be partly changed. "
            "The undo/redo history has been reset."),
        ),
        ("undo", "Undo", "Could not undo 'Move item': an unexpected error occurred. The undo/redo history has been reset."),
        ("redo", "Redo", "Could not redo 'Move item': an unexpected error occurred. The undo/redo history has been reset."),
    ],
)
def test_history_reset_message_names_the_failed_operation(monkeypatch, operation, title, message):
    app_context = build_app_context()
    show_warning = Mock()
    monkeypatch.setattr(app_context.get_manager(UIController), "show_warning_message", show_warning)
    executor = app_context.get_command_executor()

    executor.execute_command(CorruptingCommand(operation))
    if operation != "execute":
        executor.undo()
    if operation == "redo":
        executor.redo()

    show_warning.assert_called_once_with(title, message)
