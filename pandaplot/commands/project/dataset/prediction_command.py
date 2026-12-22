"""
Command that runs a forecast on a background thread.

Fitting and comparing several models can take seconds, so `execute()` copies
the two columns, imports the model libraries on the main thread (see
`PredictionEngine.load_libraries`), hands the columns to the TaskScheduler and
returns once the work is dispatched. The finished `PredictionResult` is stored on the command and
reported through `on_complete`. The command does not change the project and
never occupies an undo slot: the Prediction panel adds a result it has shown
to the project with ApplyAnalysisDatasetResultCommand, which is undoable.
"""

from collections.abc import Callable, Hashable
from typing import Any, override

import pandas as pd

from pandaplot.analysis import PredictionConfig, PredictionEngine, PredictionResult
from pandaplot.commands.background_task_command import BackgroundTaskCommand
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.models.project.items import Dataset
from pandaplot.models.state import AppContext
from pandaplot.utils.error_messages import describe_error, describe_failure

STALE_PROJECT_MESSAGE = "The project changed while the forecast was running. The result was discarded."


class PredictionCommand(BackgroundTaskCommand):
    """Forecasts one column of a dataset against another on a background thread."""

    def __init__(
        self,
        app_context: AppContext,
        source_dataset_id: str,
        x_column: Hashable,
        y_column: Hashable,
        config: PredictionConfig,
        on_complete: Callable[[CommandResult], None] | None = None,
    ):
        """Create the command.

        Args:
            app_context: Application context.
            source_dataset_id: ID of the dataset holding both columns.
            x_column: Raw label of the X column (numbers or dates).
            y_column: Raw label of the Y column.
            config: The forecast settings.
            on_complete: Called with SUCCESS once `result` is set, or with FAILURE once `error` is set.
        """
        super().__init__(on_complete=on_complete)
        self.app_context = app_context
        self.task_scheduler = app_context.get_task_scheduler()
        self.source_dataset_id = source_dataset_id
        self.x_column = x_column
        self.y_column = y_column
        self.config = config

        self.result: PredictionResult | None = None
        self.error: str | None = None

    @override
    def display_name(self) -> str:
        return "Forecast"

    @override
    def execute(self) -> CommandResult:
        """Copy the two columns, import the model libraries and dispatch the forecast.

        Returns:
            SUCCESS once the work is dispatched (the forecast itself is reported through
            `on_complete`), or FAILURE with `error` set when it could not start.
        """
        self.result = None
        self.error = None
        try:
            if self._is_running:
                return self._fail("A forecast is already running.")
            columns = self._copy_columns()
            if columns is None:
                return CommandResult.FAILURE
            x, y = columns
            # Import the model libraries here, on the main thread: the worker should only compute.
            PredictionEngine.load_libraries(self.config.models)
            self._capture_dispatch_project(self.app_context)
            self._dispatch_task(
                self.task_scheduler,
                task=self._forecast_task,
                task_arguments={"x": x, "y": y},
                on_result=self._on_forecast_computed,
                on_error=self._on_forecast_error,
            )
            return CommandResult.SUCCESS
        except Exception as e:
            self.logger.exception("Could not start the forecast")
            self._is_running = False
            return self._fail(describe_error(e).inline_text)

    def _copy_columns(self) -> tuple[pd.Series, pd.Series] | None:
        """Return copies of the X and Y columns, or None with `error` set.

        The background task gets copies, never the live DataFrame: edits on the main
        thread mutate it in place, and pandas is not safe for a concurrent read and write.
        """
        project = get_current_project(self.app_context)
        if project is None:
            self._fail("No project is open.")
            return None
        dataset = project.find_item(self.source_dataset_id)
        if not isinstance(dataset, Dataset) or dataset.data is None:
            self._fail("The dataset is not available.")
            return None
        if self.x_column == self.y_column:
            self._fail("X and Y are the same column. Choose a different column for X or Y.")
            return None
        data = dataset.data
        copies: list[pd.Series] = []
        for label in (self.x_column, self.y_column):
            if label not in data.columns:
                self._fail(f"Column not found: {label}")
                return None
            column = data[label]
            if not isinstance(column, pd.Series):
                self._fail(f"More than one column is named {label}. Rename one of them first.")
                return None
            copies.append(column.copy())
        return copies[0], copies[1]

    def _forecast_task(self, progress_callback: Any, x: pd.Series, y: pd.Series) -> dict:
        """Runs on a background thread with copies of the columns; the Worker always passes
        `progress_callback`, which a forecast does not use. Never raises for an
        expected failure; returns the outcome dictionary of `_run_task_safely` instead."""
        return self._run_task_safely(PredictionEngine.forecast, x, y, self.config)

    def _on_forecast_computed(self, outcome: dict) -> None:
        """Runs on the main thread once the background task returns."""
        if not outcome["success"]:
            description = outcome.get("error_description") or describe_failure("The forecast returned no result.")
            self._fail(description.inline_text)
            self._notify_complete(CommandResult.FAILURE)
            return
        if self._is_project_stale(self.app_context):
            self.logger.warning(STALE_PROJECT_MESSAGE)
            self._fail(STALE_PROJECT_MESSAGE)
            self._notify_complete(CommandResult.FAILURE)
            return
        self.result = outcome["result"]
        self._notify_complete(CommandResult.SUCCESS)

    def _on_forecast_error(self, error_info: tuple) -> None:
        """Only reached for a bug in this command's own glue code: expected failures come back
        through `_on_forecast_computed`."""
        error_type, error_value, error_traceback = error_info
        self.logger.error("Forecast failed with %s: %s\n%s", error_type.__name__, error_value, error_traceback)
        self._fail(describe_error(error_value).inline_text)
        self._notify_complete(CommandResult.FAILURE)

    def _fail(self, message: str) -> CommandResult:
        self.result = None
        self.error = message
        return CommandResult.FAILURE

    @override
    def cleanup(self) -> None:
        """Release the forecast held by this command."""
        self.result = None
