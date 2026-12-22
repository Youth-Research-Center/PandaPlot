"""Tests for PredictionCommand: background dispatch, result and error reporting, staleness."""

import threading
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from pandaplot.analysis import ForecastModel, PredictionConfig, PredictionEngine
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.commands.project.dataset.prediction_command import STALE_PROJECT_MESSAGE, PredictionCommand
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.project import Project
from pandaplot.models.state import AppContext, AppState
from tests.commands.project.conftest import DeferredTaskScheduler, SyncTaskScheduler

CONFIG = PredictionConfig(models=(ForecastModel.LINEAR_TREND,), horizon=3)


def _project() -> tuple[Project, Dataset]:
    project = Project(name="P")
    steps = np.arange(30.0)
    dataset = Dataset(id="ds-1", name="Measurements", data=pd.DataFrame({"t": steps, "level": 4.0 + 2.0 * steps}))
    project.add_item(dataset)
    return project, dataset


@pytest.fixture
def context():
    project, dataset = _project()
    app_context = Mock(spec=AppContext)
    app_state = Mock(spec=AppState)
    app_state.current_project = project
    app_state.has_project = True
    app_context.get_app_state.return_value = app_state
    app_context.get_task_scheduler.return_value = SyncTaskScheduler()
    app_context.get_command_executor.return_value = CommandExecutor()
    return app_context, project, dataset


def _command(app_context, *, x_column="t", y_column="level", on_complete=None) -> PredictionCommand:
    return PredictionCommand(app_context, "ds-1", x_column=x_column, y_column=y_column, config=CONFIG, on_complete=on_complete)


class TestPredictionCommand:
    def test_forecast_is_reported_without_touching_the_project_or_history(self, context):
        app_context, project, _ = context
        executor: CommandExecutor = app_context.get_command_executor()
        outcomes = []
        command = _command(app_context, on_complete=outcomes.append)
        items_before = [item.id for item in project.get_root_items()]

        assert executor.execute_command(command) is True

        assert outcomes == [CommandResult.SUCCESS]
        assert command.error is None
        assert command.result is not None
        np.testing.assert_allclose(command.result.forecast, 4.0 + 2.0 * np.arange(30.0, 33.0), rtol=1e-6)
        assert (command.result.x_label, command.result.y_label) == ("t", "level")
        assert [item.id for item in project.get_root_items()] == items_before
        assert executor.undo_stack == []
        assert command.occupies_undo_slot() is False
        assert command.marks_project_modified() is False
        assert command._is_running is False

    @pytest.mark.parametrize(
        ("x_column", "y_column", "message"),
        [
            ("missing", "level", "Column not found: missing"),
            ("t", "t", "X and Y are the same column"),
        ],
    )
    def test_invalid_columns_fail_before_dispatch(self, context, x_column, y_column, message):
        app_context, _, _ = context
        outcomes = []
        command = _command(app_context, x_column=x_column, y_column=y_column, on_complete=outcomes.append)

        assert command.execute() is CommandResult.FAILURE

        assert message in command.error
        assert outcomes == []
        assert command._is_running is False

    def test_duplicate_column_labels_fail_with_a_clear_message(self, context):
        app_context, _, dataset = context
        dataset.data = pd.DataFrame(np.arange(60.0).reshape(30, 2), columns=["t", "t"]).assign(level=np.arange(30.0))
        command = _command(app_context)

        assert command.execute() is CommandResult.FAILURE
        assert command.error == "More than one column is named t. Rename one of them first."

    def test_missing_dataset_and_project_fail(self, context):
        app_context, _, _ = context
        command = PredictionCommand(app_context, "other", x_column="t", y_column="level", config=CONFIG)
        assert command.execute() is CommandResult.FAILURE
        assert command.error == "The dataset is not available."

        app_context.get_app_state.return_value.current_project = None
        command = _command(app_context)
        assert command.execute() is CommandResult.FAILURE
        assert command.error == "No project is open."

    def test_engine_refusal_is_reported_through_on_complete(self, context):
        app_context, _, dataset = context
        dataset.data = dataset.data.iloc[:4].copy()
        outcomes = []
        command = _command(app_context, on_complete=outcomes.append)

        assert command.execute() is CommandResult.SUCCESS

        assert outcomes == [CommandResult.FAILURE]
        assert command.result is None
        assert command.error is not None and "At least 5 are needed" in command.error

    def test_result_of_a_replaced_project_is_discarded(self, context):
        app_context, _, _ = context
        scheduler = DeferredTaskScheduler()
        app_context.get_task_scheduler.return_value = scheduler
        outcomes = []
        command = _command(app_context, on_complete=outcomes.append)
        assert command.execute() is CommandResult.SUCCESS

        app_context.get_app_state.return_value.current_project = _project()[0]
        scheduler.flush()

        assert outcomes == [CommandResult.FAILURE]
        assert command.result is None
        assert command.error == STALE_PROJECT_MESSAGE

    def test_the_task_works_on_copies_of_the_columns(self, context):
        app_context, _, dataset = context
        scheduler = DeferredTaskScheduler()
        app_context.get_task_scheduler.return_value = scheduler
        command = _command(app_context)
        command.execute()

        dataset.data["level"] = 0.0  # an edit on the main thread while the forecast waits
        scheduler.flush()

        assert command.result is not None
        np.testing.assert_allclose(command.result.y_observed, 4.0 + 2.0 * np.arange(30.0))

    def test_second_execute_while_running_is_refused(self, context):
        app_context, _, _ = context
        app_context.get_task_scheduler.return_value = DeferredTaskScheduler()
        command = _command(app_context)
        assert command.execute() is CommandResult.SUCCESS

        assert command.execute() is CommandResult.FAILURE
        assert command.error == "A forecast is already running."

    def test_dispatch_error_resets_the_running_flag(self, context):
        app_context, _, _ = context
        scheduler = Mock()
        scheduler.run_task.side_effect = RuntimeError("thread pool gone")
        app_context.get_task_scheduler.return_value = scheduler
        command = _command(app_context)

        assert command.execute() is CommandResult.FAILURE

        assert command._is_running is False
        assert command.error is not None
        assert "thread pool gone" not in command.error

    def test_model_libraries_are_imported_on_the_calling_thread_before_dispatch(self, context, monkeypatch):
        app_context, _, _ = context
        scheduler = DeferredTaskScheduler()
        app_context.get_task_scheduler.return_value = scheduler
        loads = []

        def load_libraries(models):
            loads.append((tuple(models), threading.get_ident(), len(scheduler.pending)))

        monkeypatch.setattr(PredictionEngine, "load_libraries", staticmethod(load_libraries))
        command = _command(app_context)

        assert command.execute() is CommandResult.SUCCESS

        assert loads == [(CONFIG.models, threading.get_ident(), 0)]
        assert len(scheduler.pending) == 1

    def test_a_missing_library_fails_without_dispatching(self, context, monkeypatch):
        app_context, _, _ = context
        scheduler = DeferredTaskScheduler()
        app_context.get_task_scheduler.return_value = scheduler

        def load_libraries(_models):
            raise ImportError("No module named 'sklearn'")

        monkeypatch.setattr(PredictionEngine, "load_libraries", staticmethod(load_libraries))
        outcomes = []
        command = _command(app_context, on_complete=outcomes.append)

        assert command.execute() is CommandResult.FAILURE

        assert command.error is not None
        assert scheduler.pending == []
        assert outcomes == []
        assert command._is_running is False

    def test_cleanup_drops_the_result(self, context):
        app_context, _, _ = context
        command = _command(app_context)
        command.execute()
        assert command.result is not None

        command.cleanup()

        assert command.result is None
