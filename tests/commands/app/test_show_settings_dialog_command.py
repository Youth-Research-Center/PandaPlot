"""Tests for ShowSettingsDialogCommand; the real dialog is opened in tests/e2e/test_gui_workflows.py."""

from unittest.mock import Mock

import pytest

from pandaplot.commands.app.show_settings_dialog_command import ShowSettingsDialogCommand
from pandaplot.commands.base_command import CommandResult
from pandaplot.models.state.app_context import AppContext


@pytest.fixture
def app_context() -> Mock:
    return Mock(spec=AppContext)


def test_opening_settings_is_not_a_project_edit(app_context: Mock) -> None:
    command = ShowSettingsDialogCommand(app_context, parent=None)

    assert command.occupies_undo_slot() is False
    assert command.marks_project_modified() is False
    assert command.undo() is CommandResult.NOOP
    assert command.redo() is CommandResult.NOOP


def test_a_dialog_that_cannot_be_built_is_reported_to_the_user(app_context: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    error = RuntimeError("broken config")
    monkeypatch.setattr("pandaplot.gui.dialogs.settings_dialog.SettingsDialog", Mock(side_effect=error))

    assert ShowSettingsDialogCommand(app_context, parent=None).execute() is CommandResult.FAILURE

    app_context.get_ui_controller().show_error_message.assert_called_once_with("Settings", "Couldn't open the settings.", error=error)
