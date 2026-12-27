"""Command that opens the Settings dialog."""

from typing import override

from PySide6.QtWidgets import QWidget

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.gui.core.widget_extension import unsubscribe_widget_tree
from pandaplot.models.state.app_context import AppContext


class ShowSettingsDialogCommand(Command):
    """Opens the modal Settings dialog and disposes of it once it is closed.

    The undoable edit is the `ChangeSettingsCommand` the dialog runs on Apply, OK or Reset to Defaults.
    """

    def __init__(self, app_context: AppContext, *, parent: QWidget | None) -> None:
        """Create the command.

        Args:
            app_context: Application context.
            parent: Parent widget of the dialog.
        """
        super().__init__()
        self.app_context = app_context
        self.parent = parent

    @override
    def occupies_undo_slot(self) -> bool:
        """Opening the dialog changes nothing, so it must neither be undoable nor clear the redo history."""
        return False

    @override
    def marks_project_modified(self) -> bool:
        """Settings belong to the application, not to the project."""
        return False

    @override
    def execute(self) -> CommandResult:
        """Show the dialog until the user closes it.

        Returns:
            SUCCESS once the dialog was shown, whether it was saved or cancelled; FAILURE if it could not be opened.
        """
        # Imported here because the dialog's module imports ChangeSettingsCommand from this package.
        from pandaplot.gui.dialogs.settings_dialog import SettingsDialog

        try:
            dialog = SettingsDialog(self.app_context, self.parent)
            try:
                dialog.exec()
            finally:
                # The dialog has a parent, so without this every opening would stay alive and subscribed to events.
                unsubscribe_widget_tree(dialog)
                dialog.deleteLater()
        except Exception as error:
            self.logger.exception("Failed to open the Settings dialog")
            self.app_context.get_ui_controller().show_error_message("Settings", "Couldn't open the settings.", error=error)
            return CommandResult.FAILURE
        return CommandResult.SUCCESS

    @override
    def undo(self) -> CommandResult:
        """Unreachable via CommandExecutor (no undo slot); there is nothing to undo."""
        return CommandResult.NOOP

    @override
    def redo(self) -> CommandResult:
        """Unreachable via CommandExecutor (no undo slot); there is nothing to redo."""
        return CommandResult.NOOP
