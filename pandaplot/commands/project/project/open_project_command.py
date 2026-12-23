from typing import override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.project.load_project_command import LoadProjectCommand
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.config.config_manager import ConfigManager
from pandaplot.services.data_managers.project_manager import ProjectManager


class OpenProjectCommand(Command):
    """
    Command to open a project file through a file dialog.
    This command follows the MVC pattern by:
    1. Using UIController to show file dialog (UI interaction)
    2. Delegating to LoadProjectCommand for actual loading (business logic)
    3. Handling user cancellation gracefully
    """

    def __init__(self, app_context: AppContext):
        super().__init__()
        self.app_context = app_context
        self.project_manager = app_context.get_manager(ProjectManager)
        self.load_command: LoadProjectCommand | None = None
        self.was_executed = False

    @override
    def marks_project_modified(self) -> bool:
        """Delegates all state changes to LoadProjectCommand / AppState."""
        return False

    @override
    def occupies_undo_slot(self) -> bool:
        """The wrapped LoadProjectCommand records itself for undo once the
        project is installed."""
        return False

    @override
    def execute(self) -> CommandResult:
        """Execute the open project command."""
        try:
            self.logger.info("Executing OpenProjectCommand")
            # Show file dialog to user
            file_path = self.app_context.ui_controller.show_open_project_dialog()

            if file_path is None:
                # User cancelled the dialog -- expected, not an error.
                self.logger.info("Open project cancelled by user")
                self.was_executed = False
                return CommandResult.NOOP

            self.logger.info(f"Opening project: {file_path}")

            # Validate the file before attempting to load
            if not self.project_manager.validate_project_file(file_path):
                self.logger.warning(
                    "OpenProjectCommand.execute: '%s' is not a valid project file",
                    file_path,
                )
                self.app_context.ui_controller.show_error_message(
                    "Invalid Project File", f"The selected file is not a valid project file:\n{file_path}"
                )
                self.was_executed = False
                return CommandResult.FAILURE

            # Create and execute load command. The "already open"/unsaved-
            # changes checks live in LoadProjectCommand itself (shared by
            # every load path, not just this file-dialog-driven one) -- see
            # its execute() for why.
            self.load_command = LoadProjectCommand(self.app_context, file_path)
            load_result = self.load_command.execute()
            if load_result is not CommandResult.SUCCESS:
                self.logger.info(
                    "OpenProjectCommand.execute: LoadProjectCommand returned %s for '%s'",
                    load_result, file_path,
                )
                self.was_executed = False
                return load_result

            self.was_executed = True
            self.logger.info(f"Project opened successfully: {file_path}")

            # Update recent projects list in config
            try:
                cfg_manager = self.app_context.get_manager(ConfigManager)
                if cfg_manager:
                    cfg = cfg_manager.config
                    paths = list(cfg.recent_projects)
                    # Prepend new path, remove duplicates
                    if file_path in paths:
                        paths.remove(file_path)
                    paths.insert(0, file_path)
                    cfg_manager.update({"recent_projects": paths[:50]}, save=True)
            except Exception as e:  # noqa: BLE001
                self.logger.warning("Failed to update recent projects list: %s", e)

            return CommandResult.SUCCESS

        except Exception as e:
            self.logger.exception("Failed to open project")
            self.app_context.ui_controller.show_error_message("Open Project Error", "Couldn't open the project.", error=e)
            self.was_executed = False
            return CommandResult.FAILURE

    def undo(self) -> CommandResult:
        """Undo the open project command."""
        if self.was_executed and self.load_command:
            result = self.load_command.undo()
            self.logger.info("Open project command undone")
            return result
        else:
            self.logger.debug("Nothing to undo for open project command")
            return CommandResult.NOOP

    def redo(self) -> CommandResult:
        """Redo the open project command."""
        if self.was_executed and self.load_command:
            result = self.load_command.redo()
            self.logger.info("Open project command redone")
            return result
        else:
            # Re-execute the command (will show dialog again)
            self.logger.debug("Re-executing open project command")
            return self.execute()

    @override
    def cleanup(self) -> None:
        """Release the wrapped LoadProjectCommand's undo snapshots once this
        command is dropped from the stacks for good (see Command.cleanup)."""
        if self.load_command:
            try:
                self.load_command.cleanup()
            except Exception:
                self.logger.exception("Error cleaning up wrapped LoadProjectCommand")
            self.load_command = None
