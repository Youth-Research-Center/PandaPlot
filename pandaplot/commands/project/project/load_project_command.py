import os
from collections.abc import Callable
from typing import Any, override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.project.unsaved_changes import (
    confirm_discard_unsaved_changes,
    flush_pending_edits,
    remember_session_project,
)
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.project import Project
from pandaplot.models.state.app_context import AppContext
from pandaplot.models.state.app_state import AppState
from pandaplot.services.data_managers.project_manager import ProjectManager
from pandaplot.services.qtasks import TaskScheduler
from pandaplot.utils.error_messages import describe_error, describe_failure
from pandaplot.utils.examples import is_in_examples_dir


def _same_path(a: str | None, b: str | None) -> bool:
    """Compare two project file paths for "is this the same file", tolerant
    of relative-vs-absolute and symlink differences."""
    if not a or not b:
        return False
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


class LoadProjectCommand(Command):
    """
    Command to load a project into the application state.
    This command follows the MVC pattern by:
    - Being triggered by UI components
    - Using services (ProjectManager) to load data
    - Updating app state which emits events to update UI
    """

    def __init__(self, app_context: AppContext, file_path: str,
                 on_loaded: Callable[[Project], None] | None = None,
                 *, as_untitled_copy: bool = False, on_finished: Callable[[], None] | None = None):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()
        self.task_scheduler: TaskScheduler = app_context.get_task_scheduler()
        self.project_manager = app_context.get_manager(ProjectManager)
        self.file_path = file_path
        # Called after the project has been loaded into app state (e.g. so the
        # caller can restore session tabs once the project is actually ready).
        self.on_loaded = on_loaded
        # Called once the background load has ended, whether it succeeded, failed or was
        # discarded (after on_loaded on success), e.g. so startup can continue either way.
        self.on_finished = on_finished
        # Open the file's contents as an unsaved, untitled project: no file
        # path (so Save asks where to save), no "already open" shortcut, and
        # not remembered as the session's last project. Files inside the
        # bundled examples directory always open this way, however they were
        # reached (File > Open, Recent Projects, session restore), because
        # bundled examples must never be written back to (#607).
        self.as_untitled_copy = as_untitled_copy or is_in_examples_dir(file_path)
        self.previous_project: Project | None = None
        self.previous_file_path: str | None = None
        # Whether the previous project had unsaved changes, so undo() can
        # restore that dirty state rather than letting load_project() reset
        # it to "no changes" -- see undo().
        self.previous_was_modified = False
        self.loaded_project: Project | None = None
        # Whether loaded_project had unsaved changes when undo() last swapped
        # away from it (e.g. a note edit flushed during that same undo()),
        # so redo()'s cached fast path can restore that dirty state rather
        # than letting load_project() reset it to "no changes".
        self.loaded_project_was_modified = False
        # AppState.modification_revision as of the moment the background
        # load task was kicked off -- see _on_load_result.
        self._dispatch_revision: int = 0

        # Task state
        self.is_loading = False

    @override
    def marks_project_modified(self) -> bool:
        """Loading a project sets AppState's modified flag explicitly (via
        load_project, called from _on_load_result) -- not a project edit
        itself."""
        return False

    @override
    def display_name(self) -> str:
        return "Open project"

    @override
    def occupies_undo_slot(self) -> bool:
        """execute() only starts the load. _on_load_result() records the command
        with the executor once the project is installed, so a load that fails or
        is declined leaves the undo and redo history as it was."""
        return False

    @override
    def execute(self) -> CommandResult:
        """Execute the load project command."""
        try:
            self.logger.info("Executing LoadProjectCommand")

            # Prevent concurrent loads
            if self.is_loading:
                self.logger.warning("Load operation already in progress")
                self.ui_controller.show_info_message("Load In Progress", "A project load is already in progress.")
                return CommandResult.FAILURE

            # Guards shared by every load path (File > Open, recent projects,
            # example projects, session restore): reloading the file that is
            # already open is skipped so its undo history is not discarded,
            # and replacing a modified project is confirmed below. An
            # untitled copy is a new project, so it is never "already open".
            if (
                not self.as_untitled_copy
                and self.app_state.has_project
                and _same_path(self.app_state.project_file_path, self.file_path)
            ):
                self.logger.info("'%s' is already open; skipping reload", self.file_path)
                return CommandResult.NOOP

            if not flush_pending_edits(self.app_context):
                self.ui_controller.show_error_message(
                    "Open Project",
                    "One or more open notes could not be saved. Save them manually before continuing.",
                )
                return CommandResult.FAILURE

            if self.app_state.has_project and self.app_state.is_modified:
                should_continue = confirm_discard_unsaved_changes(
                    self.app_context,
                    title="Open Project",
                    discard_message="Opening a new project will close the current project.\nAny unsaved changes will be lost.\n\nDo you want to continue?",
                )
                if not should_continue:
                    self.logger.info("Load project cancelled by user (unsaved changes)")
                    return CommandResult.NOOP

            # Show starting message
            self.ui_controller.show_info_message("Load Starting", f"Starting to load project from:\n{self.file_path}")

            # Start background load operation. The old project stays active
            # and editable while this runs -- capture its modification
            # revision now so _on_load_result can tell whether a *new* edit
            # landed during the load (one the confirmation above never
            # covered) and needs its own confirmation before being discarded.
            self._dispatch_revision = self.app_state.modification_revision
            self.is_loading = True

            # Run load in background thread
            self.task_scheduler.run_task(
                task=self._load_project_task,
                task_arguments={},
                on_result=self._on_load_result,
                on_error=self._on_load_error,
                on_finished=self._on_load_finished,
                on_progress=self._on_load_progress,
            )

            return CommandResult.SUCCESS  # Command initiated successfully

        except Exception as e:
            self.logger.exception("Failed to initiate project load")
            self.ui_controller.show_error_message("Load Project Error", "Couldn't open the project.", error=e)
            self.is_loading = False  # Reset flag on error
            return CommandResult.FAILURE

    def _load_project_task(self, progress_callback: Callable[[float], None], **kwargs) -> dict:
        """
        Load task function to be run in a background thread.
        Returns a dictionary with success status and any error message.

        Args:
            progress_callback: Optional callback for progress updates

        Returns:
            dict: {'success': bool, 'error': str or None, 'project': Project or None, 'file_path': str or None}
        """
        self.logger.debug("Starting project load task")
        try:
            if progress_callback:
                progress_callback(0.1)  # Starting load

            if not self.file_path:
                return {
                    "success": False,
                    "error": "No file path provided for loading.",
                    "error_description": describe_failure("No file was chosen to open."),
                    "project": None,
                    "file_path": None,
                }

            if progress_callback:
                progress_callback(0.2)  # File path validated

            # Note: No PROJECT_LOADING event exists yet, but could be added to ProjectEvents if needed
            # For now, we'll skip the loading event and just load the project

            if progress_callback:
                progress_callback(0.3)  # Event emitted

            # Load the project using the data manager
            loaded_project = self.project_manager.load_project(self.file_path)

            if progress_callback:
                progress_callback(0.7)  # Project loaded from file

            if not loaded_project:
                return {
                    "success": False,
                    "error": f"Failed to load project from {self.file_path}",
                    "error_description": describe_failure("The project could not be loaded from this file."),
                    "project": None,
                    "file_path": self.file_path,
                }

            if progress_callback:
                progress_callback(0.9)  # Load validation complete

            self.logger.info(f"Successfully loaded project '{loaded_project.name}' from {self.file_path}")

            if progress_callback:
                progress_callback(1.0)  # Finished

            return {"success": True, "error": None, "project": loaded_project, "file_path": self.file_path}

        except Exception as e:
            error_msg = f"Error during project load: {e!s}"
            self.logger.exception(error_msg)
            return {
                "success": False,
                "error": error_msg,
                "error_description": describe_error(e),
                "project": None,
                "file_path": self.file_path,
            }

    def _on_load_result(self, result: dict):
        """Handle successful completion of load task."""
        try:
            self.is_loading = False

            if result.get("success", False):
                project = result.get("project")
                file_path = result.get("file_path")

                if project and file_path:
                    # A note left mid-debounce when this callback fires would
                    # otherwise read as an unchanged modification_revision
                    # below, the same race execute()'s own pre-dispatch check
                    # needed flushing for (see flush_pending_edits). A
                    # flush failure here means that edit is still stuck
                    # unsaved -- must not install the loaded project over it.
                    if not flush_pending_edits(self.app_context):
                        self.ui_controller.show_error_message(
                            "Open Project",
                            "One or more open notes could not be saved. "
                            "Save them manually before opening a different project.",
                        )
                        self.logger.warning(
                            "Discarding loaded project '%s': a pending note edit could "
                            "not be flushed during the load",
                            project.name,
                        )
                        return

                    # A command executed against the still-active old project
                    # while this load ran in the background bumps
                    # modification_revision -- an edit the confirmation
                    # shown before dispatch (if any) never covered. Installing
                    # the loaded project now would silently discard it, so
                    # re-confirm before doing that instead of assuming the
                    # original answer still applies.
                    # Goes through the shared guard, so an untitled project edited meanwhile
                    # is offered Save As like any other replacement of it.
                    if (
                        self.app_state.has_project
                        and self.app_state.modification_revision != self._dispatch_revision
                        and not confirm_discard_unsaved_changes(
                            self.app_context,
                            title="Open Project",
                            discard_message="The current project changed while the new one was loading.\n"
                            "Loading it now will discard those additional changes.\n\n"
                            "Do you want to continue?",
                        )
                    ):
                        self.logger.info(
                            "Discarding loaded project '%s': the current project changed "
                            "during the load and the user declined to discard it",
                            project.name,
                        )
                        return

                    # Project.from_dict deserializes project_file_path from
                    # project.json's own record of where IT was saved from.
                    # If the .pplot file was since moved or copied, that
                    # stored path no longer matches where it was just
                    # opened from -- stamp it with the path this command
                    # actually loaded from so later "already open"
                    # comparisons and Save target the right file.
                    # An untitled copy deliberately has no path, so Save
                    # prompts for a location instead of writing to file_path.
                    project.project_file_path = None if self.as_untitled_copy else file_path

                    # Store the state being replaced for undo. Taken now, not at
                    # dispatch, because the old project could still be edited or
                    # saved while the new one loaded.
                    self.previous_project = self.app_state.current_project
                    self.previous_file_path = self.app_state.project_file_path
                    self.previous_was_modified = self.app_state.is_modified

                    # Update app state with the loaded project
                    self.app_state.load_project(project)

                    # Store the loaded project for redo
                    self.loaded_project = project
                    self.app_context.get_command_executor().record_completed(self)

                    # Remember this project so it can be restored on next launch. An
                    # untitled copy has no file to restore from, so record "no project",
                    # as NewProjectCommand does; keeping the previous path would reopen a
                    # project the user had already replaced.
                    remember_session_project(self.app_context, None if self.as_untitled_copy else file_path)

                    self.logger.info(f"Project '{project.name}' loaded successfully from '{file_path}'")

                    # Items that failed to deserialize are silently dropped from the
                    # hierarchy by ProjectDataManager.load() -- warn instead of letting
                    # the project just open with fewer items than its manifest lists.
                    failed_item_ids = getattr(project, "failed_item_ids", [])
                    if failed_item_ids:
                        self.logger.warning(
                            "Project '%s' loaded with %d item(s) missing: %s",
                            project.name, len(failed_item_ids), failed_item_ids,
                        )
                        self.ui_controller.show_warning_message(
                            "Some Items Failed to Load",
                            f"Project '{project.name}' loaded, but {len(failed_item_ids)} "
                            "item(s) could not be read and are missing from the project:\n\n"
                            + "\n".join(failed_item_ids)
                            + "\n\nSee the log for details. Saving the project now will "
                            "remove these items permanently.",
                        )

                    if self.on_loaded:
                        try:
                            self.on_loaded(project)
                        except Exception:
                            self.logger.exception("on_loaded callback failed")
                else:
                    self.logger.error("Missing project or file path in load result")
                    self.ui_controller.show_error_message(
                        "Load Failed",
                        "Couldn't open the project.",
                        error=describe_failure("The project could not be loaded from this file."),
                    )
            else:
                self.logger.error("Load failed: %s", result.get("error", "Unknown load error"))
                self.ui_controller.show_error_message(
                    "Load Failed",
                    "Couldn't open the project.",
                    error=result.get("error_description") or describe_failure("The project could not be loaded."),
                )

        except Exception as e:
            self.logger.exception("Error handling load result")
            self.ui_controller.show_error_message("Load Error", "Couldn't open the project.", error=e)

    def _on_load_error(self, error_info: tuple[Any, Any, str]):
        """Handle error during load task."""
        try:
            self.is_loading = False
            error_type, error_value, error_traceback = error_info
            self.logger.error("Load task error: %s: %s", error_type.__name__, error_value)
            self.logger.error("Traceback: %s", error_traceback)

            self.ui_controller.show_error_message("Load Project Error", "Couldn't open the project.", error=error_value)

        except Exception:
            self.logger.exception("Error handling load error")

    def _on_load_finished(self):
        """Handle completion of load task (success or failure)."""
        try:
            self.is_loading = False
            self.logger.info("Load task finished")

        except Exception:
            self.logger.exception("Error in load finished handler")
        if self.on_finished is not None:
            try:
                self.on_finished()
            except Exception:
                self.logger.exception("on_finished callback failed")

    def _on_load_progress(self, progress: float):
        """Handle progress updates from load task."""
        try:
            # Log the progress for now - could update a progress bar if UI supports it
            if progress <= 1.0:
                percentage = int(progress * 100)
                self.logger.debug(f"Load progress: {percentage}%")

        except Exception:
            self.logger.exception("Error handling load progress")

    def undo(self) -> CommandResult:
        """Undo the load project command."""
        # A note edited in the currently-installed project, right before
        # this undo, can still be mid-debounce -- no EditNoteCommand has run
        # yet to invalidate anything, so nothing else protects this swap
        # (see PR #352 review).
        if not flush_pending_edits(self.app_context):
            self.ui_controller.show_error_message(
                "Open Project",
                "One or more open notes could not be saved. Save them manually before undoing.",
            )
            # ABORTED, not FAILURE: CommandExecutor.undo() moves the command
            # to the redo stack regardless of result, so FAILURE would
            # record this load as undone (and installable via a later Redo)
            # even though nothing actually changed (see PR #352 review).
            return CommandResult.ABORTED

        # Capture loaded_project's dirty state (the flush above may have
        # just set it) before swapping away from it -- otherwise a later
        # redo() would reinstall this exact project via load_project(),
        # which unconditionally reports it as clean, silently discarding
        # that it actually has unsaved content.
        self.loaded_project_was_modified = self.app_state.is_modified

        if self.previous_project is not None:
            # load_project() unconditionally resets is_modified to False
            # (correct for a fresh disk load), so restore the dirty state
            # the previous project actually had before this command
            # replaced it.
            self.app_state.load_project(self.previous_project)
            if self.previous_was_modified:
                self.app_state.mark_modified()
            remember_session_project(self.app_context, self.previous_project.project_file_path)
        else:
            self.app_state.close_project()
            remember_session_project(self.app_context, None)
        return CommandResult.SUCCESS

    def redo(self) -> CommandResult:
        """Redo the load project command."""
        if self.is_loading:
            self.logger.warning("Cannot redo load command while load is in progress")
            return CommandResult.FAILURE

        # Same race as undo(), on the cached-loaded_project fast path below
        # -- a note edited in the project that's about to be replaced must
        # be flushed first (see PR #352 review).
        if not flush_pending_edits(self.app_context):
            self.ui_controller.show_error_message(
                "Open Project",
                "One or more open notes could not be saved. Save them manually before redoing.",
            )
            # ABORTED, not FAILURE -- see the matching undo() comment above.
            return CommandResult.ABORTED

        # Refresh previous_was_modified in case this flush just dirtied
        # whatever project is currently active -- otherwise a later undo()
        # of this redo would restore a stale (pre-flush) dirty flag instead
        # of the current one.
        self.previous_was_modified = self.app_state.is_modified

        if self.loaded_project is not None:
            # We have a cached project, load it directly without file I/O
            self.app_state.load_project(self.loaded_project)
            if self.loaded_project_was_modified:
                self.app_state.mark_modified()
            # Saving the project restored by undo() records its path in the session
            # without clearing the redo history, so put the session back on the
            # project that is installed now. Use its current path: an untitled copy
            # has none, unless it was saved to a file since it was loaded.
            remember_session_project(self.app_context, self.loaded_project.project_file_path)
            return CommandResult.SUCCESS
        else:
            # Re-execute if we don't have the loaded project cached
            return self.execute()

    @override
    def cleanup(self) -> None:
        """Release the whole-Project references held for undo/redo once this
        command is dropped from the stacks for good (see Command.cleanup)."""
        self.previous_project = None
        self.loaded_project = None
