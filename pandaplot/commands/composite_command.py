from collections.abc import Iterable

from pandaplot.commands.base_command import Command, CommandResult, CommandStateCorruptedError


class CompositeCommand(Command):
    """A command that composes multiple sub-commands into a single atomic
    undo/redo unit on the CommandExecutor stack.

    `execute()`, `undo()`, and `redo()` are all-or-nothing: each stops at the
    first sub-command that fails (returns FAILURE or ABORTED, or raises) and
    rolls back whatever it already did *this call* (undoing a partial
    execute()/redo(), or re-applying a partial undo()). A sub-command that
    returned NOOP made no change, so it's excluded from the set the next call
    operates on.

    After such a rollback `execute()` returns FAILURE, while `undo()` and
    `redo()` return ABORTED and keep the set they replay, so CommandExecutor
    leaves the composite on the stack it came from and the user can try again.

    A composite shows no message itself, because it can't tell whether the
    sub-command already did. A sub-command whose `undo()` or `redo()` fails
    must therefore tell the user, or the undo or redo would silently do
    nothing.

    `execute()` rejects (raises `ValueError`, before running any sub-command)
    any sub-command whose `occupies_undo_slot()` is False. Such a
    sub-command's real effect isn't synchronous within execute() -- it
    finishes its own undo tracking later via a separate, independent
    `execute_command()` call (see `Command.occupies_undo_slot()`) -- and a
    composite can't fold that into a single atomic undo/redo unit either
    way: claiming a stack slot would mean undo() runs on a sub-command with
    nothing of its own to undo yet, while declining one would silently
    strand any OTHER, genuinely synchronous sub-command that already
    executed for real with no undo entry ever created for it. Rejecting the
    composition upfront is the only choice that doesn't corrupt one or the
    other.

    `cleanup()` invokes `cleanup()` on every configured sub-command.

    FAILURE and ABORTED both promise that nothing net changed, so when a
    rollback doesn't fully succeed `execute()`/`undo()`/`redo()` raise
    `CommandStateCorruptedError` instead. When a sub-command raises that
    error itself, even during a rollback, it is passed on at once without
    rolling back the rest: the project is already in an unknown state, and
    undoing the siblings could lose more.

    Caveat: a sub-command that leaves a partial mutation behind and still
    reports FAILURE (or raises an ordinary exception) is a bug in that
    sub-command, which a generic composite can't detect or repair. A retry
    would run on top of that mutation.
    """

    def __init__(self, commands: Iterable[Command] | None = None, *, display_name: str | None = None):
        super().__init__()
        self.commands: list[Command] = list(commands) if commands is not None else []
        self._executed: list[Command] = []
        self._custom_display_name = display_name

    def display_name(self) -> str:
        if self._custom_display_name:
            return self._custom_display_name
        return super().display_name()

    def add_command(self, command: Command) -> None:
        """Add a sub-command to the composite."""
        self.commands.append(command)

    def marks_project_modified(self) -> bool:
        if not self.commands:
            return True
        if not self._executed:
            return True
        return any(cmd.marks_project_modified() for cmd in self._executed)

    def execute(self) -> CommandResult:
        for cmd in self.commands:
            if not cmd.occupies_undo_slot():
                raise ValueError(
                    f"CompositeCommand cannot compose {cmd.__class__.__name__}, whose "
                    "occupies_undo_slot() is False: its real effect isn't synchronous within "
                    "execute() -- it completes its own undo tracking later via a separate, "
                    "independent execute_command() call, which a composite has no way to fold "
                    "into a single atomic undo/redo unit."
                )

        executed: list[Command] = []

        for cmd in self.commands:
            try:
                res = cmd.execute()
            except CommandStateCorruptedError:
                raise
            except Exception:
                self.logger.exception("Sub-command %s raised exception during execute(); rolling back %d completed sub-commands", cmd.__class__.__name__, len(executed))
                self._require_rolled_back(cmd, "executed", rolled_back=self._rollback(executed))
                return CommandResult.FAILURE

            if res is CommandResult.FAILURE:
                self.logger.warning(
                    "Sub-command %s failed during execute(); rolling back %d completed sub-commands",
                    cmd.__class__.__name__, len(executed),
                )
                self._require_rolled_back(cmd, "executed", rolled_back=self._rollback(executed))
                return CommandResult.FAILURE

            if res is not CommandResult.NOOP:
                executed.append(cmd)

        self._executed = executed
        if not self.commands or not executed:
            return CommandResult.NOOP
        return CommandResult.SUCCESS

    def undo(self) -> CommandResult:
        undone: list[Command] = []

        for cmd in reversed(self._executed):
            try:
                res = cmd.undo()
            except CommandStateCorruptedError:
                raise
            except Exception:
                self.logger.exception("Sub-command %s raised exception during undo()", cmd.__class__.__name__)
                res = CommandResult.FAILURE

            if res in (CommandResult.FAILURE, CommandResult.ABORTED):
                self.logger.warning(
                    "Sub-command %s reported %s during undo(); rolling back %d undone sub-commands",
                    cmd.__class__.__name__, res, len(undone),
                )
                self._require_rolled_back(cmd, "undone", rolled_back=self._rollback_undo(undone))
                # Everything is applied again, so _executed stays as it is for a retry.
                return CommandResult.ABORTED

            if res is not CommandResult.NOOP:
                undone.append(cmd)

        self._executed = list(reversed(undone))
        if not self._executed:
            return CommandResult.NOOP
        return CommandResult.SUCCESS

    def redo(self) -> CommandResult:
        redone: list[Command] = []

        for cmd in self._executed:
            try:
                res = cmd.redo()
            except CommandStateCorruptedError:
                raise
            except Exception:
                self.logger.exception("Sub-command %s raised exception during redo()", cmd.__class__.__name__)
                res = CommandResult.FAILURE

            if res in (CommandResult.FAILURE, CommandResult.ABORTED):
                self.logger.warning(
                    "Sub-command %s reported %s during redo(); rolling back %d redone sub-commands",
                    cmd.__class__.__name__, res, len(redone),
                )
                self._require_rolled_back(cmd, "redone", rolled_back=self._rollback(redone))
                # Everything is undone again, so _executed stays as it is for a retry.
                return CommandResult.ABORTED

            if res is not CommandResult.NOOP:
                redone.append(cmd)

        self._executed = redone
        if not redone:
            return CommandResult.NOOP
        return CommandResult.SUCCESS

    def cleanup(self) -> None:
        for cmd in self.commands:
            try:
                cmd.cleanup()
            except Exception:
                self.logger.exception("Error cleaning up sub-command %s", cmd.__class__.__name__)

    @staticmethod
    def _require_rolled_back(cmd: Command, partial_state: str, *, rolled_back: bool) -> None:
        """Raise if a rollback after `cmd` didn't fully succeed, because
        FAILURE and ABORTED would then wrongly promise that nothing changed."""
        if not rolled_back:
            raise CommandStateCorruptedError(
                f"Failed to fully roll back after {cmd.__class__.__name__}: composite may be left in a partially-{partial_state} state"
            )

    def _rollback(self, executed: list[Command]) -> bool:
        """Returns whether every compensating undo() call fully succeeded
        (reported SUCCESS, didn't raise)."""
        all_succeeded = True
        for cmd in reversed(executed):
            try:
                res = cmd.undo()
                if res is not CommandResult.SUCCESS:
                    # NOOP is just as much a failed compensation as FAILURE
                    # here: cmd was just successfully executed/redone, so it
                    # must have had real state to undo -- NOOP means it
                    # didn't, and is still applied.
                    self.logger.error(
                        "Sub-command %s reported %s (not SUCCESS) while rolling back; it may remain "
                        "applied outside this composite's undo/redo tracking from here on",
                        cmd.__class__.__name__, res,
                    )
                    all_succeeded = False
            except CommandStateCorruptedError:
                raise
            except Exception:
                self.logger.exception("Error rolling back sub-command %s", cmd.__class__.__name__)
                all_succeeded = False
        return all_succeeded

    def _rollback_undo(self, undone: list[Command]) -> bool:
        """Re-apply sub-commands already undone earlier in this same undo()
        call, so a failure partway through never leaves a partial mutation
        in place. Mirrors _rollback(), but redo()es instead of undo()ing
        since it's reversing an undo rather than an execute()/redo().
        Returns whether every compensating redo() call fully succeeded --
        see _rollback()'s docstring."""
        all_succeeded = True
        for cmd in reversed(undone):
            try:
                res = cmd.redo()
                if res is not CommandResult.SUCCESS:
                    self.logger.error(
                        "Sub-command %s reported %s (not SUCCESS) while rolling back (re-applying); "
                        "it may remain undone outside this composite's undo/redo tracking from here on",
                        cmd.__class__.__name__, res,
                    )
                    all_succeeded = False
            except CommandStateCorruptedError:
                raise
            except Exception:
                self.logger.exception("Error rolling back (re-applying) sub-command %s", cmd.__class__.__name__)
                all_succeeded = False
        return all_succeeded

    def __repr__(self):
        return f"{self.__class__.__name__}(count={len(self.commands)})"


MacroCommand = CompositeCommand
