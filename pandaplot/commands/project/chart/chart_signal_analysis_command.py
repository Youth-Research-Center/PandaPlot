"""
Command for running a signal analysis (FFT/STFT/PSD/Autocorrelation/Peak
detection) on a chart series (a plotted data series, or a fitted curve),
on a background thread.

This mirrors SignalAnalysisCommand's async pattern (see
pandaplot/commands/project/dataset/signal_analysis_command.py), but sources
its input from a chart series/fit -- via ChartFinder/resolve_series_xy,
exactly like AnalyzeChartSeriesCommand -- instead of a dataset column, and
adds segment slicing (start_index/end_index), a capability
SignalEngine.run_analysis has no parameters of its own for.

`run_analysis_async` drives the non-undoable preview path; `execute` drives
the undo-tracked "Add to Project" path, dispatching the same computation and
then -- once the result is back -- running ApplySignalAnalysisResultCommand,
which is the command that actually occupies an undo slot.
"""

from collections.abc import Callable
from typing import Any, override

import pandas as pd

from pandaplot.analysis import (
    SignalAnalysisResult,
    SignalAnalysisType,
    SignalEngine,
)
from pandaplot.analysis.date_axis import is_date_axis
from pandaplot.commands.background_task_command import BackgroundTaskCommand
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.composite_command import CompositeCommand
from pandaplot.commands.project.chart.chart_finder import ChartFinder
from pandaplot.commands.project.chart.create_chart_with_analysis_series_command import (
    build_quick_plot_command,
)
from pandaplot.commands.project.chart.series_xy import quick_plot_y_axis, resolve_series_xy
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.dataset.apply_signal_analysis_result_command import (
    ApplySignalAnalysisResultCommand,
)
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.project.items.chart import Chart, YAxis
from pandaplot.models.state import AppContext, AppState
from pandaplot.utils.error_messages import describe_error, describe_failure


class ChartSignalAnalysisCommand(BackgroundTaskCommand):
    """
    Runs a signal analysis on a chart series/fit (optionally restricted to a
    segment), either as a non-undoable preview (run_analysis_async) or
    committed as a new project dataset (execute).
    """

    def __init__(
        self,
        app_context: AppContext,
        chart_id: str,
        source_index: int,
        analysis_type: SignalAnalysisType,
        sampling_rate: float | None = None,
        parameters: dict[str, Any] | None = None,
        result_name: str | None = None,
        folder_id: str | None = None,
        *,
        plot_result: bool = False,
        plot_target_chart_id: str | None = None,
        on_complete: Callable[[CommandResult], None] | None = None,
    ):
        super().__init__(on_complete=on_complete)

        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()
        self.task_scheduler = app_context.get_task_scheduler()

        self.chart_id = chart_id
        self.source_index = source_index
        self.analysis_type = analysis_type
        self.sampling_rate = sampling_rate
        self.parameters = parameters or {}

        self.result_name = result_name
        self.folder_id = folder_id
        self.plot_result = plot_result
        self.plot_target_chart_id = plot_target_chart_id
        self._plot_y_axis = YAxis.PRIMARY

        self.result_dataset_id: str | None = None
        self.result: SignalAnalysisResult | None = None

        # Cache for _resolve_xy_cached: the resolved series don't change over
        # the command's lifetime, and the UI calls it repeatedly (once per
        # segment bound, on every spinbox tick) to resolve/bound indices.
        self._resolved_xy_cache: tuple[pd.Series, pd.Series, str, str] | None = None
        self._chart_finder = ChartFinder(app_context)

    # -- source resolution ------------------------------------------------

    def _get_chart(self) -> Chart | None:
        return self._chart_finder.find(self.chart_id)

    def _resolve_xy(self, chart: Chart) -> tuple[pd.Series, pd.Series, str, str]:
        """Return (x, y, x_label, y_label) for the selected chart series."""
        return resolve_series_xy(self.app_state, chart, self.source_index)

    def _resolve_xy_cached(self, chart: Chart) -> tuple[pd.Series, pd.Series, str, str]:
        """``_resolve_xy``, memoized for the lifetime of this command.

        ``source_length``/``resolve_point`` are called repeatedly by the UI
        (once per segment bound, on every spinbox tick); re-running the
        NaN-dropping/``to_numeric`` work on every call is wasted since the
        resolved series can't change within a single command instance.
        """
        if self._resolved_xy_cache is None:
            self._resolved_xy_cache = self._resolve_xy(chart)
        return self._resolved_xy_cache

    def source_length(self) -> int:
        """Best-effort length of the resolved series, after NaN-dropping.

        Used by the UI to bound the segment start/end indices to what
        ``_resolve_xy`` will actually produce -- the raw dataset row count
        can be larger once rows with missing x/y are dropped.
        """
        try:
            chart = self._get_chart()
            if chart is None:
                return 0
            x, _y, _x_label, _y_label = self._resolve_xy_cached(chart)
            return len(x)
        except (ValueError, AttributeError):
            return 0

    def resolve_point(self, index: int) -> tuple[float | pd.Timestamp | pd.Timedelta, float] | None:
        """Return the resolved (x, y) at a source-series index, or None.

        Used by the UI to show the actual data point a segment start/end
        index refers to, on the same resolved series ``source_length`` uses.
        """
        try:
            chart = self._get_chart()
            if chart is None:
                return None
            x, y, _x_label, _y_label = self._resolve_xy_cached(chart)
            if not (0 <= index < len(x)):
                return None
            x_value = x.iloc[index]
            return x_value if is_date_axis(x) else float(x_value), float(y.iloc[index])
        except (ValueError, AttributeError):
            return None

    def resolve_segment_x(self, start: int = 0, end: int | None = None) -> pd.Series | None:
        """Return the resolved x values for the [start:end) segment (the
        same exclusive-end convention as parameters["end_index"]), or None
        if the chart/series is unavailable.

        Takes start/end explicitly rather than reading self.parameters, so
        the UI can reuse one cached command instance to inspect several
        candidate segments (e.g. while the user is still dragging a spinbox)
        without mutating it. Used to derive a sampling-rate default from
        the segment's x spacing in one vectorized pass, instead of looping
        resolve_point() once per index in the segment -- backed by the same
        _resolved_xy_cache source_length()/resolve_point() share.
        """
        try:
            chart = self._get_chart()
            if chart is None:
                return None
            x, _y, _x_label, _y_label = self._resolve_xy_cached(chart)
        except (ValueError, AttributeError):
            return None
        return x.iloc[start:end]

    # -- analysis -----------------------------------------------------------

    def _resolve_segment(self, chart: Chart) -> tuple[pd.Series, pd.Series]:
        """Resolve the chart series' (x, y) values and slice them to the
        configured segment (start_index/end_index), with .name set to the
        resolved labels so SignalAnalysisResult.source_columns reads
        correctly -- a chart series may have a custom label distinct from
        the underlying dataset column name."""
        x, y, x_label, y_label = self._resolve_xy(chart)
        start = self.parameters.get("start_index", 0)
        end = self.parameters.get("end_index")
        y_segment = y.iloc[start:end].reset_index(drop=True)
        y_segment.name = y_label
        x_segment = x.iloc[start:end].reset_index(drop=True)
        x_segment.name = x_label
        return x_segment, y_segment

    def _extra_kwargs(self) -> dict[str, Any]:
        """Signal-specific kwargs for SignalEngine.run_analysis: everything
        in `parameters` except the segment bounds, which are consumed here
        rather than passed through (SignalEngine has no such parameters)."""
        return {k: v for k, v in self.parameters.items() if k not in ("start_index", "end_index")}

    def _compute_signal_task(self, progress_callback, x: pd.Series, column: pd.Series) -> dict:
        """Runs on a background thread. Never raises for an expected
        computation failure; returns a plain dict instead."""
        return self._run_task_safely(self._run_engine, x, column)

    def _run_engine(self, x: pd.Series, column: pd.Series) -> SignalAnalysisResult:
        result = SignalEngine.run_analysis(
            analysis_type=self.analysis_type,
            column=column,
            sampling_rate=self.sampling_rate,
            **self._extra_kwargs(),
        )
        if self.analysis_type is SignalAnalysisType.PEAKS:
            result.data = self._with_peak_x(result.data, x)
        return result

    @staticmethod
    def _with_peak_x(peaks: pd.DataFrame, x: pd.Series) -> pd.DataFrame:
        """Return `peaks` led by the X and height of each peak, the pair a
        plot of the result uses, followed by its index in the segment."""
        x_label = str(x.name)
        while x_label in peaks.columns:
            x_label = f"{x_label} (X)"
        others = [name for name in peaks.columns if name not in ("Index", "Value")]
        data = peaks[["Value", "Index", *others]]
        data.insert(0, x_label, x.iloc[peaks["Index"].to_numpy()].reset_index(drop=True))
        return data

    def run_analysis_async(self, on_complete: Callable[[SignalAnalysisResult | None, str | None], None]) -> None:
        """Non-undoable preview path: computes a SignalAnalysisResult on a
        background thread and reports it (or an error message) via
        on_complete(result, error). Does not touch the project."""
        try:
            chart = self._get_chart()
            if chart is None:
                on_complete(None, "Chart is not available.")
                return
            x_segment, y_segment = self._resolve_segment(chart)
        except ValueError as e:
            self.logger.exception("Chart signal analysis preview could not resolve the series")
            on_complete(None, describe_error(e).inline_text)
            return

        def _on_result(outcome: dict) -> None:
            if outcome["success"]:
                self.result = outcome["result"]
                on_complete(self.result, None)
            else:
                self.result = None
                on_complete(None, (outcome.get("error_description") or describe_failure("The analysis could not be completed.")).inline_text)

        def _on_error(error_info) -> None:
            _, value, _ = error_info
            self.result = None
            on_complete(None, describe_error(value).inline_text)

        self.task_scheduler.run_task(
            task=self._compute_signal_task,
            task_arguments={"x": x_segment, "column": y_segment},
            on_result=_on_result,
            on_error=_on_error,
        )

    @override
    def execute(self) -> CommandResult:
        """Commit path ("Add to Project"): validate, dispatch the
        computation, and return SUCCESS once dispatched -- not once the
        dataset is actually created; use on_complete for that."""
        try:
            self.logger.info("Executing ChartSignalAnalysisCommand (%s)", self.analysis_type.value)

            if self._is_running:
                self.logger.warning("Chart signal analysis already in progress")
                return CommandResult.FAILURE

            if get_current_project(self.app_context) is None:
                message = "No project loaded; cannot run chart signal analysis."
                self.logger.warning(message)
                self.ui_controller.show_error_message("Chart Signal Analysis Error", message)
                return CommandResult.FAILURE

            chart = self._get_chart()
            if chart is None:
                message = "Chart is not available."
                self.logger.warning(message)
                self.ui_controller.show_error_message("Chart Signal Analysis Error", message)
                return CommandResult.FAILURE

            try:
                x_segment, y_segment = self._resolve_segment(chart)
            except ValueError as e:
                self.logger.exception("Chart signal analysis could not resolve the series")
                self.ui_controller.show_error_message(
                    "Chart Signal Analysis Error", "Couldn't run the signal analysis on this series.", error=e,
                )
                return CommandResult.FAILURE

            self._plot_y_axis = quick_plot_y_axis(chart, self.source_index, self.plot_target_chart_id, self.analysis_type)
            self._capture_dispatch_project(self.app_context)
            self._dispatch_task(
                self.task_scheduler,
                task=self._compute_signal_task,
                task_arguments={"x": x_segment, "column": y_segment},
                on_result=self._on_commit_computed,
                on_error=self._on_commit_error,
            )
            return CommandResult.SUCCESS

        except Exception as e:
            self.logger.exception("Chart signal analysis failed")
            self.ui_controller.show_error_message("Chart Signal Analysis Error", "Couldn't run the signal analysis.", error=e)
            self._is_running = False
            return CommandResult.FAILURE

    def _on_commit_computed(self, outcome: dict) -> None:
        if not outcome["success"]:
            self.ui_controller.show_error_message(
                "Chart Signal Analysis Error", "Couldn't run the signal analysis.", error=outcome.get("error_description"),
            )
            self._notify_complete(CommandResult.FAILURE)
            return

        if self._is_project_stale(self.app_context):
            # The project changed (or was closed) while this computation was
            # running in the background -- adding the result to whatever
            # project happens to be current now would silently attach it to
            # the wrong project.
            message = "The project changed while the chart signal analysis was running. The result was discarded."
            self.logger.warning(message)
            self.ui_controller.show_warning_message("Chart Signal Analysis Cancelled", message)
            self._notify_complete(CommandResult.FAILURE)
            return

        apply_command = ApplySignalAnalysisResultCommand(
            self.app_context, self.result_name, self.folder_id, outcome["result"],
        )
        executor = self.app_context.get_command_executor()

        if self.plot_result:
            plot_command = build_quick_plot_command(
                self.app_context,
                apply_command,
                target_chart_id=self.plot_target_chart_id,
                folder_id=self.folder_id,
                y_axis=self._plot_y_axis,
            )
            composite = CompositeCommand([apply_command, plot_command], display_name="Analyze chart signal")
            success = executor.execute_command(composite)
        else:
            success = executor.execute_command(apply_command)

        if success:
            self.result = outcome["result"]
            self.result_dataset_id = apply_command.result_dataset_id
            self._notify_complete(CommandResult.SUCCESS)
        else:
            self._notify_complete(CommandResult.FAILURE)

    def _on_commit_error(self, error_info) -> None:
        error_type, error_value, error_traceback = error_info
        # error_traceback is the worker's formatted text, not a traceback object, so it cannot go in exc_info.
        self.logger.error("Chart signal analysis failed with %s: %s\n%s", error_type.__name__, error_value, error_traceback)
        self.ui_controller.show_error_message("Chart Signal Analysis Error", "Couldn't run the signal analysis.", error=error_value)
        self._notify_complete(CommandResult.FAILURE)

    @override
    def cleanup(self) -> None:
        self._resolved_xy_cache = None
        self.result_dataset_id = None
        self.result = None
