import logging
from collections.abc import Callable
from typing import Any, override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.utils.error_messages import describe_error, describe_failure


class BackgroundTaskCommand(Command):
    """Base class for commands that dispatch asynchronous computations to a
    background thread via TaskScheduler.

    Provides a shared scaffold for:
    - _is_running re-entrancy protection.
    - Default non-undoable command behaviors (occupies_undo_slot=False,
      marks_project_modified=False, default undo/redo no-ops).
    - Standard outcome dictionary wrapping for thread signal safety
      ({"success": bool, "result": Any, "error": str | None}; failures also carry "error_description": ErrorDescription).
    - Dispatch project capturing and staleness checking.
    - Uniform completion callback notification (_notify_complete).
    """

    def __init__(self, on_complete: Callable[[CommandResult], None] | None = None):
        super().__init__()
        self.on_complete = on_complete
        self._is_running = False
        self._dispatch_project = None

    @override
    def occupies_undo_slot(self) -> bool:
        """Background dispatch commands do not occupy undo slots by default;
        the real undoable effect (if any) is applied via a separate command when
        the background computation finishes."""
        return False

    @override
    def marks_project_modified(self) -> bool:
        """Background dispatch commands do not mark project modified by default."""
        return False

    @override
    def undo(self) -> CommandResult:
        """Default no-op for non-undoable background dispatch commands."""
        return CommandResult.SUCCESS

    @override
    def redo(self) -> CommandResult:
        """Default no-op for non-undoable background dispatch commands."""
        return CommandResult.SUCCESS

    def _notify_complete(self, result: CommandResult) -> None:
        """Invoke on_complete callback if set."""
        if self.on_complete:
            self.on_complete(result)

    def _capture_dispatch_project(self, app_context) -> None:
        """Capture the active project at dispatch time to detect mid-computation project switches."""
        self._dispatch_project = app_context.get_app_state().current_project

    def _is_project_stale(self, app_context) -> bool:
        """Check if the current project differs from the project active at dispatch time."""
        return app_context.get_app_state().current_project is not self._dispatch_project

    @staticmethod
    def _run_task_safely(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Helper to run a function safely in a background thread task, catching
        exceptions and returning a standard signal-friendly outcome dictionary."""
        try:
            res = fn(*args, **kwargs)
            if res is None:
                return {
                    "success": False,
                    "result": None,
                    "error": "Computation returned no result",
                    "error_description": describe_failure("The calculation returned no result."),
                }
            return {"success": True, "result": res, "error": None}
        except Exception as e:
            logging.getLogger("BackgroundTaskCommand").exception("Background computation failed")
            return {"success": False, "result": None, "error": str(e), "error_description": describe_error(e)}

    def _dispatch_task(
        self,
        task_scheduler,
        task: Callable[..., Any],
        task_arguments: dict[str, Any] | None = None,
        on_result: Callable[[Any], None] | None = None,
        on_error: Callable[[Any], None] | None = None,
        on_finished: Callable[[], None] | None = None,
        *,
        hold_undo_on: CommandExecutor | None = None,
    ) -> None:
        """Dispatch a background task via task_scheduler with _is_running lifecycle tracking.

        Pass the CommandExecutor as hold_undo_on when a callback applies the
        result as an undoable command: undo and redo are then held from the
        dispatch until the task has finished, failed or been cancelled. Leave
        it out for a task that adds nothing to the undo history.
        """
        self._is_running = True
        hold = hold_undo_on.begin_async_operation() if hold_undo_on is not None else None

        def _release_undo():
            if hold_undo_on is not None:
                hold_undo_on.end_async_operation(hold)

        def _finished_wrapper():
            # Reset before invoking the caller's on_finished, not after: that
            # callback may itself dispatch a new execution of this same
            # command, which the re-entrancy guard must not reject.
            self._is_running = False
            try:
                if on_finished:
                    on_finished()
            finally:
                _release_undo()

        try:
            task_scheduler.run_task(
                task=task,
                task_arguments=task_arguments,
                on_result=on_result,
                on_error=on_error,
                on_finished=_finished_wrapper,
            )
        except Exception:
            # run_task can raise synchronously (e.g. reserved task_arguments
            # keys) before ever scheduling the task -- _finished_wrapper never
            # runs in that case, so reset here instead of leaving _is_running
            # permanently stuck at True.
            self._is_running = False
            _release_undo()
            raise
