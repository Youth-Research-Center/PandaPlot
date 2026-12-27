"""Undo and redo while a background task computes a result that will become an undoable command (#303)."""

import logging
import threading
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from pandaplot.analysis import SignalAnalysisType
from pandaplot.commands.background_task_command import BackgroundTaskCommand
from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.commands.project.chart.chart_signal_analysis_command import ChartSignalAnalysisCommand
from pandaplot.commands.project.dataset.analysis_command import AnalysisCommand
from pandaplot.commands.project.dataset.signal_analysis_command import SignalAnalysisCommand
from pandaplot.commands.project.fit.perform_fit_command import PerformFitCommand
from pandaplot.commands.project.item.rename_item_command import RenameItemCommand
from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.events.event_types import AppEvents
from pandaplot.models.project.items.chart import Chart
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.project import Project
from pandaplot.models.state import AppContext, AppState
from pandaplot.services.fit.fit_service import FitService
from pandaplot.services.qtasks.cancellation import CancellationToken
from pandaplot.services.qtasks.task_scheduler import TaskScheduler
from tests.commands.project.conftest import SyncTaskScheduler


class DeferredTaskScheduler:
    """Runs a task, with production's callback order, only when run_next() is called."""

    def __init__(self) -> None:
        self.queued: list[dict] = []

    def run_task(self, task, task_arguments=None, **callbacks) -> CancellationToken:
        token = callbacks.pop("cancellation_token", None) or CancellationToken()
        self.queued.append({"task": task, "task_arguments": task_arguments, "cancellation_token": token, **callbacks})
        return token

    def run_next(self) -> None:
        SyncTaskScheduler().run_task(**self.queued.pop(0))


class Env:
    """Real project, event bus, app state and executor; only the UI and the thread pool are replaced."""

    def __init__(self) -> None:
        t = np.linspace(0, 1, 200, endpoint=False)
        self.project = Project(name="P")
        self.dataset = Dataset(id="ds-1", name="Data", data=pd.DataFrame({"x": t, "y": np.sin(2 * np.pi * 5 * t)}))
        self.project.add_item(self.dataset)
        x_id, y_id = self.dataset.column_id("x"), self.dataset.column_id("y")
        assert x_id is not None and y_id is not None
        chart = Chart(id="chart-1", name="C")
        chart.add_data_series(
            dataset_id="ds-1", x_column_id=x_id, y_column_id=y_id,
            x_column="x", y_column="y", label="Y",
        )
        self.project.add_item(chart)

        self.event_bus = EventBus()
        self.app_state = AppState(self.event_bus)
        self.app_state.load_project(self.project)
        self.executor = CommandExecutor(on_history_changed=lambda: self.event_bus.emit(AppEvents.HISTORY_CHANGED))
        self.scheduler = DeferredTaskScheduler()
        self.app_context = Mock(spec=AppContext)
        self.app_context.event_bus = self.event_bus
        self.app_context.get_app_state.return_value = self.app_state
        self.app_context.get_command_executor.return_value = self.executor
        self.app_context.get_task_scheduler.return_value = self.scheduler
        self.app_context.get_ui_controller.return_value = Mock()

        # What the Edit menu would show: can_undo() as of each HISTORY_CHANGED.
        self.menu_undo_states: list[bool] = []
        self.event_bus.subscribe(AppEvents.HISTORY_CHANGED, lambda _data: self.menu_undo_states.append(self.executor.can_undo()))

    def rename(self, name: str) -> None:
        assert self.executor.execute_command(RenameItemCommand(self.app_context, "ds-1", name))

    def analysis(self, **kwargs) -> AnalysisCommand:
        return AnalysisCommand(self.app_context, "ds-1", {
            "analysis_type": "derivative", "x_column": "x", "y_column": "y", "new_column_name": "dydx",
        }, **kwargs)

    def signal(self) -> SignalAnalysisCommand:
        return SignalAnalysisCommand(self.app_context, "ds-1", SignalAnalysisType.FFT, "y", sampling_rate=200)

    def chart_signal(self) -> ChartSignalAnalysisCommand:
        return ChartSignalAnalysisCommand(self.app_context, "chart-1", 0, SignalAnalysisType.FFT, sampling_rate=200)

    def content(self) -> tuple[list[str], int]:
        return list(self.dataset.data.columns), len(self.project.get_all_items())


@pytest.fixture
def env() -> Env:
    return Env()


@pytest.mark.parametrize("kind", ["analysis", "signal", "chart_signal"])
class TestCommandsWhoseResultIsUndoable:
    def test_undo_waits_for_the_result_and_then_removes_it(self, env, kind):
        env.rename("Renamed")
        before = env.content()
        older = env.executor.undo_stack[0]
        env.menu_undo_states.clear()

        assert env.executor.execute_command(getattr(env, kind)())

        assert env.menu_undo_states
        assert not any(env.menu_undo_states)
        assert env.executor.can_undo() is False
        assert env.executor.undo() is False
        assert env.dataset.name == "Renamed"
        assert env.executor.undo_stack == [older]
        assert env.executor.redo_stack == []

        env.menu_undo_states.clear()
        env.scheduler.run_next()

        # Undo only comes back once the result is on the stack.
        assert env.content() != before
        assert len(env.executor.undo_stack) == 2
        assert env.menu_undo_states.count(True) == 1
        assert env.menu_undo_states[-1] is True

        assert env.executor.undo() is True
        assert env.content() == before
        assert env.dataset.name == "Renamed"

    def test_redo_waits_and_keeps_its_entry_when_the_task_fails(self, env, kind):
        env.rename("Renamed")
        env.executor.undo()
        undone = env.executor.redo_stack[0]

        env.executor.execute_command(getattr(env, kind)())
        assert env.executor.can_redo() is False
        assert env.executor.redo() is False
        assert env.executor.redo_stack == [undone]
        assert env.executor.undo_stack == []
        assert env.dataset.name == "Data"

        env.scheduler.queued[0]["task"] = Mock(side_effect=RuntimeError("boom"))
        env.scheduler.run_next()

        assert env.executor.can_redo() is True
        assert env.executor.redo() is True
        assert env.dataset.name == "Renamed"

    def test_undo_returns_when_the_task_is_cancelled(self, env, kind):
        env.rename("Renamed")
        env.executor.execute_command(getattr(env, kind)())
        assert env.executor.can_undo() is False

        env.scheduler.queued[0]["cancellation_token"].cancel()
        env.scheduler.run_next()

        assert env.executor.can_undo() is True

    def test_undo_is_not_held_when_the_dispatch_fails(self, env, kind):
        env.rename("Renamed")
        env.scheduler.run_task = Mock(side_effect=RuntimeError("no threads"))
        command = getattr(env, kind)()
        assert env.executor.execute_command(command) is False
        env.scheduler.run_task.assert_called_once()
        assert env.executor.can_undo() is True

    def test_undo_returns_when_the_project_was_replaced_meanwhile(self, env, kind):
        env.executor.execute_command(getattr(env, kind)())
        env.app_state.load_project(Project(name="Other"))
        env.scheduler.run_next()
        assert env.executor.undo_stack == []

        env.app_state.load_project(env.project)
        env.rename("Renamed")
        assert env.executor.can_undo() is True

    def test_clearing_the_history_meanwhile_does_not_unbalance_the_hold(self, env, kind):
        env.rename("Renamed")
        env.executor.execute_command(getattr(env, kind)())
        env.executor.clear_history()
        env.scheduler.run_next()
        assert len(env.executor.undo_stack) == 1
        assert env.executor.can_undo() is True

        env.executor.execute_command(env.signal())
        assert env.executor.can_undo() is False


class TestOverlappingWork:
    def test_undo_waits_for_every_pending_task(self, env):
        env.rename("Renamed")
        env.executor.execute_command(env.analysis())
        env.executor.execute_command(env.signal())

        env.scheduler.run_next()
        assert env.executor.can_undo() is False
        env.scheduler.run_next()
        assert env.executor.can_undo() is True

    def test_edits_made_meanwhile_work_and_stay_in_the_history(self, env):
        env.executor.execute_command(env.analysis())
        env.rename("Meanwhile")
        assert env.dataset.name == "Meanwhile"
        assert env.executor.undo() is False

        env.scheduler.run_next()
        assert env.executor.undo() is True
        assert "dydx" not in env.dataset.data.columns
        assert env.dataset.name == "Meanwhile"
        assert env.executor.undo() is True
        assert env.dataset.name == "Data"

    def test_raising_completion_callback_does_not_leave_undo_held(self, env):
        env.rename("Renamed")
        on_complete = Mock(side_effect=RuntimeError("callback bug"))
        env.executor.execute_command(env.analysis(on_complete=on_complete))
        with pytest.raises(RuntimeError, match="callback bug"):
            env.scheduler.run_next()
        assert env.executor.can_undo() is True

    def test_analysis_started_from_a_completion_callback_holds_undo_again(self, env):
        env.executor.execute_command(env.analysis(on_complete=lambda _result: env.executor.execute_command(env.signal())))
        env.scheduler.run_next()
        assert env.executor.can_undo() is False
        env.scheduler.run_next()
        assert env.executor.can_undo() is True
        assert len(env.executor.undo_stack) == 2


class TestCommandsThatDoNotHoldUndo:
    def test_fit_preview(self, env):
        env.rename("Renamed")
        fit = PerformFitCommand(FitService(), "linear", env.dataset.data["x"], env.dataset.data["y"], task_scheduler=env.scheduler)
        assert env.executor.execute_command(fit)
        assert len(env.scheduler.queued) == 1
        assert env.executor.undo() is True
        assert env.dataset.name == "Data"

    @pytest.mark.parametrize("kind", ["signal", "chart_signal"])
    def test_signal_preview(self, env, kind):
        env.rename("Renamed")
        getattr(env, kind)().run_analysis_async(Mock())
        assert len(env.scheduler.queued) == 1
        assert env.executor.can_undo() is True


class _Dispatcher(BackgroundTaskCommand):
    def execute(self) -> CommandResult:
        return CommandResult.SUCCESS


class _Edit(Command):
    def execute(self) -> CommandResult:
        return CommandResult.SUCCESS

    def undo(self) -> CommandResult:
        return CommandResult.SUCCESS

    def redo(self) -> CommandResult:
        return CommandResult.SUCCESS


def test_raising_finished_callback_does_not_leave_undo_held():
    executor = CommandExecutor()
    executor.execute_command(_Edit())
    with pytest.raises(RuntimeError, match="finished bug"):
        _Dispatcher()._dispatch_task(
            SyncTaskScheduler(), task=lambda progress_callback: 1,
            on_finished=Mock(side_effect=RuntimeError("finished bug")), hold_undo_on=executor,
        )
    assert executor.can_undo() is True


def test_real_scheduler_releases_undo_on_the_main_thread_when_a_callback_raises(qtbot, caplog):
    """PySide logs an exception raised in a slot and still delivers `finished`."""
    threads = []
    executor = CommandExecutor(on_history_changed=lambda: threads.append(threading.current_thread()))
    executor.execute_command(_Edit())
    scheduler = TaskScheduler()
    release = threading.Event()

    def task(progress_callback):
        assert release.wait(10)
        return 1

    def on_result(_value):
        raise RuntimeError("result bug")

    try:
        with caplog.at_level(logging.CRITICAL), qtbot.captureExceptions() as exceptions:
            _Dispatcher()._dispatch_task(scheduler, task=task, on_result=on_result, hold_undo_on=executor)
            assert executor.undo() is False
            release.set()
            qtbot.waitUntil(executor.can_undo, timeout=10000)
        assert [str(exc[1]) for exc in exceptions] == ["result bug"]
        assert set(threads) == {threading.current_thread()}
    finally:
        release.set()
        assert scheduler.threadpool.waitForDone(10000)


class TestExecutorHold:
    def test_every_token_must_be_returned_and_a_second_return_is_ignored(self):
        changes = []
        executor = CommandExecutor(on_history_changed=lambda: changes.append(executor.can_undo()))
        executor.execute_command(_Edit())
        changes.clear()

        first = executor.begin_async_operation()
        second = executor.begin_async_operation()
        executor.end_async_operation(first)
        executor.end_async_operation(first)
        assert executor.can_undo() is False
        executor.end_async_operation(second)
        assert executor.can_undo() is True
        assert changes == [False, False, False, True]
        executor.end_async_operation(second)
        executor.begin_async_operation()
        assert executor.can_undo() is False
