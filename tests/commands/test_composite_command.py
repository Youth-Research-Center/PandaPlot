from unittest.mock import Mock

import pytest

from pandaplot.commands import Command, CommandExecutor, CommandResult, CommandStateCorruptedError, CompositeCommand, MacroCommand
from pandaplot.commands.project.item import MoveItemCommand
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.project import Project
from pandaplot.models.project.items import Folder, Note
from pandaplot.models.state import AppContext, AppState


class SimpleCommand(Command):
    """Test command recording each call and returning configurable results."""

    def __init__(
        self,
        name: str,
        *,
        execute_result: CommandResult = CommandResult.SUCCESS,
        undo_result: CommandResult = CommandResult.SUCCESS,
        redo_result: CommandResult = CommandResult.SUCCESS,
        execute_exception: Exception | None = None,
        undo_exception: Exception | None = None,
        redo_exception: Exception | None = None,
        marks_modified: bool = True,
        occupies_slot: bool = True,
    ):
        super().__init__()
        self.name = name
        self.execute_result = execute_result
        self.undo_result = undo_result
        self.redo_result = redo_result
        self.execute_exception = execute_exception
        self.undo_exception = undo_exception
        self.redo_exception = redo_exception
        self._marks_modified = marks_modified
        self._occupies_slot = occupies_slot

        self.executed_count = 0
        self.undone_count = 0
        self.redone_count = 0
        self.cleanup_count = 0

    def execute(self) -> CommandResult:
        self.executed_count += 1
        if self.execute_exception:
            raise self.execute_exception
        return self.execute_result

    def undo(self) -> CommandResult:
        self.undone_count += 1
        if self.undo_exception:
            raise self.undo_exception
        return self.undo_result

    def redo(self) -> CommandResult:
        self.redone_count += 1
        if self.redo_exception:
            raise self.redo_exception
        return self.redo_result

    def marks_project_modified(self) -> bool:
        return self._marks_modified

    def occupies_undo_slot(self) -> bool:
        return self._occupies_slot

    def cleanup(self) -> None:
        self.cleanup_count += 1

    def __repr__(self):
        return f"SimpleCommand({self.name})"


def test_alias_macro_command():
    assert MacroCommand is CompositeCommand


def test_empty_composite_command_execute():
    cmd = CompositeCommand()
    assert repr(cmd) == "CompositeCommand(count=0)"
    assert cmd.execute() is CommandResult.NOOP
    assert cmd.undo() is CommandResult.NOOP
    assert cmd.redo() is CommandResult.NOOP


def test_composite_command_forward_execution():
    call_order: list[str] = []

    class TrackedCommand(SimpleCommand):
        def execute(self) -> CommandResult:
            call_order.append(f"exec_{self.name}")
            return super().execute()

    cmd1 = TrackedCommand("c1")
    cmd2 = TrackedCommand("c2")
    composite = CompositeCommand([cmd1, cmd2])

    assert composite.execute() is CommandResult.SUCCESS
    assert call_order == ["exec_c1", "exec_c2"]
    assert cmd1.executed_count == 1
    assert cmd2.executed_count == 1


def test_composite_command_add_command():
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2")
    composite = CompositeCommand()
    composite.add_command(cmd1)
    composite.add_command(cmd2)

    assert len(composite.commands) == 2
    assert composite.execute() is CommandResult.SUCCESS
    assert cmd1.executed_count == 1
    assert cmd2.executed_count == 1


def test_composite_command_rollback_on_failure():
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2", execute_result=CommandResult.FAILURE)
    cmd3 = SimpleCommand("c3")

    composite = CompositeCommand([cmd1, cmd2, cmd3])
    result = composite.execute()

    assert result is CommandResult.FAILURE
    assert cmd1.executed_count == 1
    assert cmd1.undone_count == 1  # Rolled back
    assert cmd2.executed_count == 1
    assert cmd2.undone_count == 0  # Failed during execute, not rolled back
    assert cmd3.executed_count == 0  # Never reached


def test_composite_command_rollback_on_exception():
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2", execute_exception=RuntimeError("exec error"))
    cmd3 = SimpleCommand("c3")

    composite = CompositeCommand([cmd1, cmd2, cmd3])
    result = composite.execute()

    assert result is CommandResult.FAILURE
    assert cmd1.executed_count == 1
    assert cmd1.undone_count == 1
    assert cmd2.executed_count == 1
    assert cmd2.undone_count == 0
    assert cmd3.executed_count == 0


def test_rollback_logs_error_when_a_compensating_undo_returns_failure_without_raising(caplog):
    """_rollback() (used to undo a partial execute()/redo()) only caught
    exceptions from the compensating undo() call, silently treating a
    CommandResult.FAILURE return the same as success. Project commands
    normally signal trouble by returning FAILURE, not by raising, so a
    failed rollback could go completely unlogged (see PR #333 review).
    A failed rollback also makes the composite raise: something did change,
    which FAILURE would deny (#376)."""
    cmd1 = SimpleCommand("c1", undo_result=CommandResult.FAILURE)
    cmd2 = SimpleCommand("c2", execute_result=CommandResult.FAILURE)

    composite = CompositeCommand([cmd1, cmd2])
    with caplog.at_level("ERROR"), pytest.raises(CommandStateCorruptedError, match="partially-executed"):
        composite.execute()

    assert cmd1.undone_count == 1  # rollback was attempted
    assert any(
        "rolling back" in record.message and "SimpleCommand" in record.message
        for record in caplog.records
    )


def test_rollback_undo_logs_error_when_a_compensating_redo_returns_failure_without_raising(caplog):
    """Same gap as _rollback(), but in _rollback_undo() (used to re-apply a
    partial undo())."""
    cmd1 = SimpleCommand("c1", undo_result=CommandResult.FAILURE)
    cmd2 = SimpleCommand("c2", redo_result=CommandResult.FAILURE)

    composite = CompositeCommand([cmd1, cmd2])
    composite.execute()

    with caplog.at_level("ERROR"), pytest.raises(CommandStateCorruptedError, match="partially-undone"):
        composite.undo()

    assert cmd2.undone_count == 1
    assert cmd2.redone_count == 1  # rollback (re-apply) was attempted
    assert any("rolling back" in record.message for record in caplog.records)


def test_rollback_logs_error_when_a_compensating_undo_returns_noop(caplog):
    """NOOP from the compensating undo() means it changed no state either --
    just as much a failed compensation as an explicit FAILURE, since the
    sub-command being rolled back had just been successfully executed and
    so must have had real state to undo (see PR #333 review)."""
    cmd1 = SimpleCommand("c1", undo_result=CommandResult.NOOP)
    cmd2 = SimpleCommand("c2", execute_result=CommandResult.FAILURE)

    composite = CompositeCommand([cmd1, cmd2])
    with caplog.at_level("ERROR"), pytest.raises(CommandStateCorruptedError, match="partially-executed"):
        composite.execute()

    assert cmd1.undone_count == 1
    assert any(
        "rolling back" in record.message and "SimpleCommand" in record.message
        for record in caplog.records
    )


def test_rollback_undo_logs_error_when_a_compensating_redo_returns_noop(caplog):
    cmd1 = SimpleCommand("c1", undo_result=CommandResult.FAILURE)
    cmd2 = SimpleCommand("c2", redo_result=CommandResult.NOOP)

    composite = CompositeCommand([cmd1, cmd2])
    composite.execute()

    with caplog.at_level("ERROR"), pytest.raises(CommandStateCorruptedError, match="partially-undone"):
        composite.undo()

    assert cmd2.redone_count == 1
    assert any("rolling back" in record.message for record in caplog.records)


def test_composite_command_undo_reverse_order():
    call_order: list[str] = []

    class TrackedCommand(SimpleCommand):
        def undo(self) -> CommandResult:
            call_order.append(f"undo_{self.name}")
            return super().undo()

    cmd1 = TrackedCommand("c1")
    cmd2 = TrackedCommand("c2")
    cmd3 = TrackedCommand("c3")

    composite = CompositeCommand([cmd1, cmd2, cmd3])
    assert composite.execute() is CommandResult.SUCCESS

    call_order.clear()
    assert composite.undo() is CommandResult.SUCCESS
    assert call_order == ["undo_c3", "undo_c2", "undo_c1"]
    assert cmd1.undone_count == 1
    assert cmd2.undone_count == 1
    assert cmd3.undone_count == 1


def test_composite_command_undo_stops_and_rolls_back_on_failure():
    """undo() mirrors execute()'s all-or-nothing contract: a FAILURE result
    must never leave a partial mutation behind (see PR #333 review, which
    pointed out that a partial undo failure previously changed real project
    state without CommandExecutor ever marking the project modified, since
    it only does that for a non-FAILURE result). undo() processes
    self._executed in reverse order, so with [c1, c2, c3] it visits c3
    first; c3 undoes successfully, then c2 fails, so c1 (earlier in the
    order) is never reached and c3's successful undo is rolled back
    (re-applied) before ABORTED is returned."""
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2", undo_result=CommandResult.FAILURE)
    cmd3 = SimpleCommand("c3")

    composite = CompositeCommand([cmd1, cmd2, cmd3])
    composite.execute()

    assert composite.undo() is CommandResult.ABORTED
    assert cmd3.undone_count == 1
    assert cmd3.redone_count == 1  # rolled back: re-applied after cmd2 failed
    assert cmd2.undone_count == 1
    assert cmd1.undone_count == 0  # never reached


def test_composite_command_undo_stops_and_rolls_back_on_exception():
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2", undo_exception=RuntimeError("undo error"))
    cmd3 = SimpleCommand("c3")

    composite = CompositeCommand([cmd1, cmd2, cmd3])
    composite.execute()

    assert composite.undo() is CommandResult.ABORTED
    assert cmd3.undone_count == 1
    assert cmd3.redone_count == 1
    assert cmd2.undone_count == 1
    assert cmd1.undone_count == 0


class RecordingCommand(SimpleCommand):
    """Applies or removes its name in a shared `applied` set and records each successful undo() and redo() in `calls`.

    Fails when it is asked to apply or remove something twice, so a test sees a wrong replay.
    """

    def __init__(self, name: str, applied: set[str], calls: list[str], **kwargs):
        super().__init__(name, **kwargs)
        self.applied = applied
        self.calls = calls

    def execute(self) -> CommandResult:
        self._apply()
        return super().execute()

    def undo(self) -> CommandResult:
        result = super().undo()
        if result is CommandResult.SUCCESS:
            assert self.name in self.applied
            self.applied.remove(self.name)
            self.calls.append(f"undo_{self.name}")
        return result

    def redo(self) -> CommandResult:
        result = super().redo()
        if result is CommandResult.SUCCESS:
            self._apply()
            self.calls.append(f"redo_{self.name}")
        return result

    def _apply(self) -> None:
        assert self.name not in self.applied
        self.applied.add(self.name)


FAILURES = pytest.mark.parametrize("failure", [CommandResult.FAILURE, RuntimeError("boom")], ids=["returns_failure", "raises"])
NESTED = pytest.mark.parametrize("nested", [False, True], ids=["flat", "nested"])


class TestRetryAfterACompleteRollback:
    """#817: a composite that put everything back can be undone or redone again once the cause is gone."""

    @pytest.fixture
    def applied(self) -> set[str]:
        return set()

    @pytest.fixture
    def calls(self) -> list[str]:
        return []

    @staticmethod
    def _break(command: SimpleCommand, operation: str, failure: CommandResult | Exception) -> None:
        setattr(command, f"{operation}_exception" if isinstance(failure, Exception) else f"{operation}_result", failure)

    @staticmethod
    def _repair(command: SimpleCommand, operation: str) -> None:
        setattr(command, f"{operation}_exception", None)
        setattr(command, f"{operation}_result", CommandResult.SUCCESS)

    @staticmethod
    def _composite(commands: list[RecordingCommand], *, nested: bool) -> CompositeCommand:
        """The three commands in one composite, or with the first two in a composite of their own."""
        if nested:
            return CompositeCommand([CompositeCommand(commands[:2]), commands[2]])
        return CompositeCommand(commands)

    @FAILURES
    @NESTED
    def test_undo(self, applied, calls, failure, nested):
        commands = [RecordingCommand(name, applied, calls) for name in "abc"]
        composite = self._composite(commands, nested=nested)
        on_history_changed, on_project_modified, on_error = Mock(), Mock(), Mock()
        executor = CommandExecutor(on_history_changed, on_project_modified, on_error)
        assert executor.execute_command(composite) is True
        on_project_modified.reset_mock()
        self._break(commands[0], "undo", failure)

        for _ in range(2):  # failing again keeps it retryable
            calls.clear()
            on_history_changed.reset_mock()
            assert executor.undo() is False
            assert calls == ["undo_c", "undo_b", "redo_b", "redo_c"]
            assert applied == {"a", "b", "c"}
            assert executor.undo_stack == [composite]
            assert executor.redo_stack == []
            on_history_changed.assert_called_once_with()
        on_project_modified.assert_not_called()
        on_error.assert_not_called()

        self._repair(commands[0], "undo")
        calls.clear()
        assert executor.undo() is True
        assert calls == ["undo_c", "undo_b", "undo_a"]
        assert applied == set()
        on_project_modified.assert_called_once_with()

        calls.clear()
        assert executor.redo() is True
        assert calls == ["redo_a", "redo_b", "redo_c"]
        assert applied == {"a", "b", "c"}

    @FAILURES
    @NESTED
    def test_redo(self, applied, calls, failure, nested):
        commands = [RecordingCommand(name, applied, calls) for name in "abc"]
        composite = self._composite(commands, nested=nested)
        on_history_changed, on_project_modified, on_error = Mock(), Mock(), Mock()
        executor = CommandExecutor(on_history_changed, on_project_modified, on_error)
        assert executor.execute_command(composite) is True
        assert executor.undo() is True
        on_project_modified.reset_mock()
        self._break(commands[2], "redo", failure)

        for _ in range(2):
            calls.clear()
            on_history_changed.reset_mock()
            assert executor.redo() is False
            assert calls == ["redo_a", "redo_b", "undo_b", "undo_a"]
            assert applied == set()
            assert executor.undo_stack == []
            assert executor.redo_stack == [composite]
            on_history_changed.assert_called_once_with()
        on_project_modified.assert_not_called()
        on_error.assert_not_called()

        self._repair(commands[2], "redo")
        calls.clear()
        assert executor.redo() is True
        assert calls == ["redo_a", "redo_b", "redo_c"]
        assert applied == {"a", "b", "c"}
        on_project_modified.assert_called_once_with()

        calls.clear()
        assert executor.undo() is True
        assert calls == ["undo_c", "undo_b", "undo_a"]
        assert applied == set()

    @FAILURES
    def test_a_failure_inside_the_inner_composite_of_a_redo(self, applied, calls, failure):
        commands = [RecordingCommand(name, applied, calls) for name in "abc"]
        composite = CompositeCommand([commands[0], CompositeCommand(commands[1:])])
        composite.execute()
        composite.undo()
        self._break(commands[2], "redo", failure)

        calls.clear()
        assert composite.redo() is CommandResult.ABORTED
        assert calls == ["redo_a", "redo_b", "undo_b", "undo_a"]

        self._repair(commands[2], "redo")
        assert composite.redo() is CommandResult.SUCCESS
        assert applied == {"a", "b", "c"}

    @FAILURES
    def test_an_inner_composite_that_cannot_roll_back_corrupts_the_outer(self, applied, calls, failure):
        commands = [RecordingCommand(name, applied, calls) for name in "abc"]
        composite = self._composite(commands, nested=True)
        composite.execute()
        self._break(commands[0], "undo", failure)
        self._break(commands[1], "redo", RuntimeError("compensation failed"))

        with pytest.raises(CommandStateCorruptedError, match="partially-undone"):
            composite.undo()

        assert calls == ["undo_c", "undo_b"]  # the outer composite does not attempt a rollback of its own


def test_composite_command_undo_excludes_noop_subcommands_from_replay_set():
    """A sub-command that returns NOOP from undo() reversed no state, so it
    must not be replayed by a later redo() (see PR #333 review)."""
    cmd_noop = SimpleCommand("noop", undo_result=CommandResult.NOOP)
    cmd_real = SimpleCommand("real")

    composite = CompositeCommand([cmd_noop, cmd_real])
    composite.execute()

    assert composite.undo() is CommandResult.SUCCESS  # cmd_real did undo

    cmd_noop.redone_count = 0
    cmd_real.redone_count = 0

    assert composite.redo() is CommandResult.SUCCESS
    assert cmd_noop.redone_count == 0  # excluded: nothing was undone to redo
    assert cmd_real.redone_count == 1


def test_composite_command_undo_stops_and_rolls_back_on_aborted():
    """ABORTED means the sub-command made no net change and put itself back
    exactly where it was (see CommandResult docstring), so the composite must roll back what it
    already undid this call and report ABORTED itself, while leaving
    _executed untouched so a later retry sees the exact same sub-commands
    (see PR #373 review, prompted by MoveItemCommand.undo() now returning
    ABORTED after a recovered rollback)."""
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2", undo_result=CommandResult.ABORTED)
    cmd3 = SimpleCommand("c3")

    composite = CompositeCommand([cmd1, cmd2, cmd3])
    composite.execute()

    assert composite.undo() is CommandResult.ABORTED
    assert cmd3.undone_count == 1
    assert cmd3.redone_count == 1  # rolled back: re-applied after cmd2 aborted
    assert cmd2.undone_count == 1
    assert cmd1.undone_count == 0  # never reached

    # The composite must stay retryable: _executed keeps its full pre-call
    # membership.
    assert composite._executed == [cmd1, cmd2, cmd3]


def test_composite_command_redo_stops_and_rolls_back_on_aborted():
    """Mirrors the undo() case: an ABORTED sub-command during redo() means no
    net change, so the composite rolls back the redone prefix, reports
    ABORTED, and leaves _executed as the still-undone set."""
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2", redo_result=CommandResult.ABORTED)

    composite = CompositeCommand([cmd1, cmd2])
    composite.execute()
    composite.undo()

    cmd1.undone_count = 0
    cmd2.undone_count = 0

    assert composite.redo() is CommandResult.ABORTED
    assert cmd1.redone_count == 1
    assert cmd1.undone_count == 1  # rolled back: undone again after cmd2 aborted
    assert cmd2.redone_count == 1

    # Composite stays retryable: nothing net changed, so _executed must still
    # be the same pending-redo set as before this call.
    assert composite._executed == [cmd1, cmd2]


def test_composite_command_undo_raises_when_rollback_after_aborted_also_fails():
    """If the compensating redo() (re-applying an earlier sibling after cmd2
    aborted) itself fails, the composite may be left partially undone -- a
    genuinely uncertain state, not the no-op ABORTED promises. Must raise
    (not silently return ABORTED) so CommandExecutor invalidates history
    instead of trusting a partial rollback (see PR #373 review)."""
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2", undo_result=CommandResult.ABORTED)
    cmd3 = SimpleCommand("c3", redo_exception=RuntimeError("compensation failed"))

    composite = CompositeCommand([cmd1, cmd2, cmd3])
    composite.execute()

    with pytest.raises(CommandStateCorruptedError, match="partially-undone"):
        composite.undo()

    assert cmd3.undone_count == 1
    assert cmd3.redone_count == 1  # compensation attempted (and failed)
    assert cmd2.undone_count == 1
    assert cmd1.undone_count == 0  # never reached


def test_composite_command_redo_raises_when_rollback_after_aborted_also_fails():
    """Mirrors the undo() case: if the compensating undo() during a redo()
    rollback also fails, the composite may be partially redone, so it must
    raise rather than return ABORTED."""

    class FlakyUndoAfterRedo(SimpleCommand):
        """undo() succeeds the first time (the setup undo() below) but fails
        once the command has actually been redone -- i.e. specifically
        during the compensating rollback this test is targeting."""

        def undo(self) -> CommandResult:
            if self.redone_count > 0:
                self.undone_count += 1
                raise RuntimeError("compensation failed")
            return super().undo()

    cmd1 = FlakyUndoAfterRedo("c1")
    cmd2 = SimpleCommand("c2", redo_result=CommandResult.ABORTED)

    composite = CompositeCommand([cmd1, cmd2])
    composite.execute()
    assert composite.undo() is CommandResult.SUCCESS

    with pytest.raises(CommandStateCorruptedError, match="partially-redone"):
        composite.redo()

    assert cmd1.redone_count == 1
    assert cmd1.undone_count == 2  # compensation attempted (and failed)
    assert cmd2.redone_count == 1


def test_composite_command_redo_forward_order():
    call_order: list[str] = []

    class TrackedCommand(SimpleCommand):
        def redo(self) -> CommandResult:
            call_order.append(f"redo_{self.name}")
            return super().redo()

    cmd1 = TrackedCommand("c1")
    cmd2 = TrackedCommand("c2")

    composite = CompositeCommand([cmd1, cmd2])
    composite.execute()
    composite.undo()

    call_order.clear()
    assert composite.redo() is CommandResult.SUCCESS
    assert call_order == ["redo_c1", "redo_c2"]
    assert cmd1.redone_count == 1
    assert cmd2.redone_count == 1


def test_composite_command_redo_rollback_on_failure():
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2", redo_result=CommandResult.FAILURE)

    composite = CompositeCommand([cmd1, cmd2])
    composite.execute()
    composite.undo()

    # Reset undone counters to verify redo rollback
    cmd1.undone_count = 0
    cmd2.undone_count = 0

    assert composite.redo() is CommandResult.ABORTED
    assert cmd1.redone_count == 1
    assert cmd1.undone_count == 1  # Rolled back during redo
    assert cmd2.redone_count == 1


def test_composite_command_redo_excludes_noop_subcommands_from_replay_set():
    """A sub-command that returns NOOP from redo() made no change, so it
    must not be retained in the replay set: composite.undo() must not undo
    it afterwards, and it must not count toward marks_project_modified()
    (see PR #333 review)."""
    cmd_noop = SimpleCommand("noop", redo_result=CommandResult.NOOP, marks_modified=True)
    cmd_real = SimpleCommand("real", marks_modified=False)

    composite = CompositeCommand([cmd_noop, cmd_real])
    composite.execute()
    composite.undo()

    assert composite.redo() is CommandResult.SUCCESS  # cmd_real did redo
    assert composite.marks_project_modified() is False  # only cmd_real is in the replay set

    cmd_noop.undone_count = 0
    cmd_real.undone_count = 0
    composite.undo()
    assert cmd_noop.undone_count == 0
    assert cmd_real.undone_count == 1


def test_composite_command_redo_all_noop_reports_noop():
    cmd1 = SimpleCommand("c1", redo_result=CommandResult.NOOP)
    cmd2 = SimpleCommand("c2", redo_result=CommandResult.NOOP)

    composite = CompositeCommand([cmd1, cmd2])
    composite.execute()
    composite.undo()

    assert composite.redo() is CommandResult.NOOP


def test_composite_command_cleanup():
    cmd1 = SimpleCommand("c1")
    cmd2 = Mock(spec=Command)
    cmd2.cleanup.side_effect = RuntimeError("cleanup error")
    cmd3 = SimpleCommand("c3")

    composite = CompositeCommand([cmd1, cmd2, cmd3])
    composite.cleanup()

    assert cmd1.cleanup_count == 1
    cmd2.cleanup.assert_called_once()
    assert cmd3.cleanup_count == 1


def test_composite_command_marks_project_modified_is_a_method():
    """marks_project_modified is a method on Command, not a property."""
    c_false1 = SimpleCommand("f1", marks_modified=False)
    c_false2 = SimpleCommand("f2", marks_modified=False)
    c_true = SimpleCommand("t1", marks_modified=True)

    comp_all_false = CompositeCommand([c_false1, c_false2])
    comp_all_false.execute()
    assert comp_all_false.marks_project_modified() is False

    comp_mixed = CompositeCommand([c_false1, c_true])
    comp_mixed.execute()
    assert comp_mixed.marks_project_modified() is True


def test_composite_command_marks_project_modified_defaults_true_when_empty():
    assert CompositeCommand().marks_project_modified() is True


def test_composite_command_execute_noop_handling():
    cmd1 = SimpleCommand("c1", execute_result=CommandResult.NOOP)
    cmd2 = SimpleCommand("c2", execute_result=CommandResult.NOOP)

    composite = CompositeCommand([cmd1, cmd2])
    assert composite.execute() is CommandResult.NOOP


def test_composite_command_skips_undo_redo_for_noop_subcommands():
    """A sub-command that returned NOOP during execute() never had a real
    effect, so it must not be undone/redone -- doing so could invoke undo()
    on a command that never captured state to restore (see PR #325 review)."""
    cmd_noop = SimpleCommand("noop", execute_result=CommandResult.NOOP)
    cmd_real = SimpleCommand("real")

    composite = CompositeCommand([cmd_noop, cmd_real])
    assert composite.execute() is CommandResult.SUCCESS  # not all NOOP

    assert composite.undo() is CommandResult.SUCCESS
    assert cmd_noop.undone_count == 0
    assert cmd_real.undone_count == 1

    assert composite.redo() is CommandResult.SUCCESS
    assert cmd_noop.redone_count == 0
    assert cmd_real.redone_count == 1


def test_composite_command_marks_project_modified_ignores_noop_subcommands():
    cmd_noop = SimpleCommand("noop", execute_result=CommandResult.NOOP, marks_modified=True)
    cmd_real = SimpleCommand("real", marks_modified=False)

    composite = CompositeCommand([cmd_noop, cmd_real])
    composite.execute()

    assert composite.marks_project_modified() is False


def test_composite_command_occupies_undo_slot_defaults_true():
    assert CompositeCommand().occupies_undo_slot() is True


def test_composite_command_occupies_undo_slot_true_when_all_subcommands_opt_in():
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2")

    composite = CompositeCommand([cmd1, cmd2])
    composite.execute()

    assert composite.occupies_undo_slot() is True


def test_composite_command_rejects_a_non_slot_occupying_subcommand_before_executing_any():
    """occupies_undo_slot()==False means a sub-command's real effect isn't
    synchronous within execute() -- it completes its own undo tracking
    later via a separate, independent execute_command() call (see
    Command.occupies_undo_slot()). A composite containing one can't
    represent a complete, atomic action either way: if the composite then
    claimed a stack slot, undo() would be invoked on a sub-command with
    nothing of its own to undo yet; if it declined one (as an earlier,
    incorrect fix here did), any OTHER, genuinely synchronous sub-command
    that already executed for real would become permanently untracked --
    applied, but with no undo entry ever created for it (see PR #333
    review). So such a sub-command must be rejected before anything in the
    composite executes, not discovered afterward."""
    tracked = SimpleCommand("tracked")
    deferred = SimpleCommand("deferred", occupies_slot=False)

    composite = CompositeCommand([tracked, deferred])

    with pytest.raises(ValueError, match="occupies_undo_slot"):
        composite.execute()

    assert tracked.executed_count == 0  # rejected before anything ran
    assert deferred.executed_count == 0


def test_command_executor_integration():
    executor = CommandExecutor()
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2")
    composite = CompositeCommand([cmd1, cmd2])

    # Execute
    assert executor.execute_command(composite) is True
    assert len(executor.undo_stack) == 1
    assert executor.undo_stack[0] is composite
    assert cmd1.executed_count == 1
    assert cmd2.executed_count == 1

    # Undo
    assert executor.undo() is True
    assert len(executor.undo_stack) == 0
    assert len(executor.redo_stack) == 1
    assert cmd1.undone_count == 1
    assert cmd2.undone_count == 1

    # Redo
    assert executor.redo() is True
    assert len(executor.undo_stack) == 1
    assert len(executor.redo_stack) == 0
    assert cmd1.redone_count == 1
    assert cmd2.redone_count == 1


def test_command_executor_does_not_mark_project_modified_after_partial_undo_failure():
    """A failed undo() must never leave real project mutations unmarked --
    otherwise the app could sit there reporting no unsaved changes while
    project content actually differs from disk (see PR #333 review). Since
    CompositeCommand's undo() is atomic (rolls back to fully applied on any
    sub-command failure), an ABORTED result correctly means nothing changed,
    so the executor is right not to call on_project_modified for it -- there
    is nothing to mark dirty."""
    on_project_modified = Mock()
    executor = CommandExecutor(on_project_modified=on_project_modified)
    cmd1 = SimpleCommand("c1", undo_result=CommandResult.FAILURE)
    cmd2 = SimpleCommand("c2")
    composite = CompositeCommand([cmd1, cmd2])

    executor.execute_command(composite)
    on_project_modified.reset_mock()

    assert executor.undo() is False  # the composite aborted
    assert cmd2.undone_count == 1
    assert cmd2.redone_count == 1  # rolled back -- no net change
    on_project_modified.assert_not_called()


def _corrupted() -> CommandStateCorruptedError:
    return CommandStateCorruptedError("item orphaned")


def _assert_history_reset(executor: CommandExecutor, on_project_modified: Mock, on_error: Mock, operation: str) -> None:
    assert executor.undo_stack == []
    assert executor.redo_stack == []
    on_project_modified.assert_called_once_with()
    on_error.assert_called_once_with("Batch", operation)


def _executor_with_hooks() -> tuple[CommandExecutor, Mock, Mock]:
    on_project_modified = Mock()
    on_error = Mock()
    return CommandExecutor(on_project_modified=on_project_modified, on_undo_redo_error=on_error), on_project_modified, on_error


def test_corrupted_subcommand_in_execute_propagates_without_touching_siblings():
    """#376: the project is already in an unknown state, so rolling the
    siblings back could do further damage."""
    error = _corrupted()
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2", execute_exception=error)
    composite = CompositeCommand([cmd1, cmd2], display_name="Batch")
    executor, on_project_modified, on_error = _executor_with_hooks()

    with pytest.raises(CommandStateCorruptedError) as raised:
        composite.execute()

    assert raised.value is error
    assert cmd1.undone_count == 0

    assert executor.execute_command(composite) is False
    _assert_history_reset(executor, on_project_modified, on_error, "execute")


def test_corrupted_subcommand_in_undo_propagates_without_touching_siblings():
    error = _corrupted()
    cmd1 = SimpleCommand("c1", undo_exception=error)
    cmd2 = SimpleCommand("c2")
    composite = CompositeCommand([cmd1, cmd2], display_name="Batch")
    composite.execute()

    with pytest.raises(CommandStateCorruptedError) as raised:
        composite.undo()

    assert raised.value is error
    assert cmd2.undone_count == 1
    assert cmd2.redone_count == 0


def test_corrupted_subcommand_in_redo_propagates_without_touching_siblings():
    error = _corrupted()
    cmd1 = SimpleCommand("c1")
    cmd2 = SimpleCommand("c2", redo_exception=error)
    composite = CompositeCommand([cmd1, cmd2], display_name="Batch")
    composite.execute()
    composite.undo()
    assert cmd1.undone_count == 1

    with pytest.raises(CommandStateCorruptedError) as raised:
        composite.redo()

    assert raised.value is error
    assert cmd1.redone_count == 1
    assert cmd1.undone_count == 1  # only the setup undo(), no rollback


@pytest.mark.parametrize("failure", [{"execute_result": CommandResult.FAILURE}, {"execute_exception": ValueError("bad")}])
def test_execute_raises_when_rolling_back_after_a_failure_also_fails(failure):
    cmd1 = SimpleCommand("c1", undo_exception=RuntimeError("compensation failed"))
    composite = CompositeCommand([cmd1, SimpleCommand("c2", **failure)], display_name="Batch")
    executor, on_project_modified, on_error = _executor_with_hooks()

    assert executor.execute_command(composite) is False

    assert cmd1.undone_count == 1  # one rollback, not a second one for the raise
    _assert_history_reset(executor, on_project_modified, on_error, "execute")


@pytest.mark.parametrize("failure", [{"undo_result": CommandResult.FAILURE}, {"undo_exception": ValueError("bad")}])
def test_undo_raises_when_rolling_back_after_a_failure_also_fails(failure):
    cmd2 = SimpleCommand("c2", redo_exception=RuntimeError("compensation failed"))
    composite = CompositeCommand([SimpleCommand("c1", **failure), cmd2], display_name="Batch")
    executor, on_project_modified, on_error = _executor_with_hooks()
    assert executor.execute_command(composite) is True
    on_project_modified.reset_mock()

    assert executor.undo() is False

    assert cmd2.redone_count == 1
    _assert_history_reset(executor, on_project_modified, on_error, "undo")


@pytest.mark.parametrize("failure", [{"redo_result": CommandResult.FAILURE}, {"redo_exception": ValueError("bad")}])
def test_redo_raises_when_rolling_back_after_a_failure_also_fails(failure):
    cmd1 = SimpleCommand("c1")
    composite = CompositeCommand([cmd1, SimpleCommand("c2", **failure)], display_name="Batch")
    executor, on_project_modified, on_error = _executor_with_hooks()
    assert executor.execute_command(composite) is True
    assert executor.undo() is True
    on_project_modified.reset_mock()
    cmd1.undo_result = CommandResult.FAILURE

    assert executor.redo() is False

    assert cmd1.undone_count == 2  # the setup undo() and one rollback
    _assert_history_reset(executor, on_project_modified, on_error, "redo")


@pytest.mark.parametrize("operation", ["execute", "undo", "redo"])
def test_a_rollback_stops_at_a_corrupted_subcommand(operation):
    """The same rule applies when a compensating call is what corrupts the project."""
    error = _corrupted()
    if operation == "undo":
        commands = [SimpleCommand("c1", undo_result=CommandResult.FAILURE), SimpleCommand("c2"), SimpleCommand("c3")]
        corrupting, untouched = commands[1], commands[2]
        corrupting.redo_exception = error
    else:
        commands = [SimpleCommand("c1"), SimpleCommand("c2"), SimpleCommand("c3")]
        corrupting, untouched = commands[1], commands[0]
    composite = CompositeCommand(commands)
    if operation == "execute":
        commands[2].execute_result = CommandResult.FAILURE
    else:
        composite.execute()
    if operation == "redo":
        composite.undo()
        commands[2].redo_result = CommandResult.FAILURE
    if operation != "undo":
        corrupting.undo_exception = error
    undone_before = untouched.undone_count

    with pytest.raises(CommandStateCorruptedError) as raised:
        getattr(composite, operation)()

    assert raised.value is error
    if operation == "undo":
        assert untouched.redone_count == 0
    else:
        assert untouched.undone_count == undone_before


class TestCompositeOfRealMoves:
    """#376: two real MoveItemCommands on a real Project, where one note can
    no longer be attached anywhere."""

    @pytest.fixture
    def setup(self):
        project = Project(name="p")
        source, target = Folder(id="source", name="Source"), Folder(id="target", name="Target")
        project.add_item(source)
        project.add_item(target)
        for note_id in ("a", "b"):
            project.add_item(Note(id=note_id, name=note_id), parent_id="source")

        app_context = Mock(spec=AppContext)
        app_state = Mock(spec=AppState)
        app_state.event_bus = Mock()
        app_state.has_project = True
        app_state.current_project = project
        app_context.get_app_state.return_value = app_state
        app_context.get_ui_controller.return_value = Mock(spec=UIController)

        composite = CompositeCommand(
            [
                MoveItemCommand(app_context, item_id=note_id, item_type="note", source_folder_id="source", target_folder_id="target")
                for note_id in ("a", "b")
            ],
            display_name="Batch",
        )
        executor, on_project_modified, on_error = _executor_with_hooks()
        executor.execute_command(SimpleCommand("earlier"))
        on_project_modified.reset_mock()
        return project, source, target, composite, executor, on_project_modified, on_error

    @staticmethod
    def _refuse(monkeypatch, project, note_id):
        original = project.add_item

        def add_item(item, *args, **kwargs):
            if item.id == note_id:
                raise RuntimeError("boom")
            return original(item, *args, **kwargs)

        monkeypatch.setattr(project, "add_item", add_item)

    def test_execute(self, setup, monkeypatch):
        project, source, target, composite, executor, on_project_modified, on_error = setup
        self._refuse(monkeypatch, project, "b")

        assert executor.execute_command(composite) is False

        # "b" is lost, "a" stays where its own move put it.
        assert list(source.items) == []
        assert list(target.items) == ["a"]
        _assert_history_reset(executor, on_project_modified, on_error, "execute")

    def test_undo(self, setup, monkeypatch):
        project, source, target, composite, executor, on_project_modified, on_error = setup
        assert executor.execute_command(composite) is True
        on_project_modified.reset_mock()
        self._refuse(monkeypatch, project, "a")

        assert executor.undo() is False

        assert list(source.items) == ["b"]
        assert list(target.items) == []
        _assert_history_reset(executor, on_project_modified, on_error, "undo")

    def test_redo(self, setup, monkeypatch):
        project, source, target, composite, executor, on_project_modified, on_error = setup
        assert executor.execute_command(composite) is True
        assert executor.undo() is True
        on_project_modified.reset_mock()
        self._refuse(monkeypatch, project, "b")

        assert executor.redo() is False

        assert list(source.items) == []
        assert list(target.items) == ["a"]
        _assert_history_reset(executor, on_project_modified, on_error, "redo")
