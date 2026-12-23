"""Command that looks up an analysis result dataset by ID and adds its result as a series to a chart."""

from typing import override

from pandaplot.analysis import SignalAnalysisType
from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.chart.add_series_command import AddSeriesCommand
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.models.chart.chart_type_spec import get_chart_type_spec, quick_plot_compatible
from pandaplot.models.chart.series_type import SeriesType
from pandaplot.models.project.items.chart import Chart, DataSeries, YAxis
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.state import AppContext


class AddAnalysisSeriesCommand(Command):
    """Command that extracts a result dataset ID from a completed analysis command
    and adds the dataset's result as a new data series on a specified chart.
    """

    def __init__(self, app_context: AppContext, chart_id: str, dataset_command: Command, *, y_axis: YAxis = YAxis.PRIMARY):
        super().__init__()
        self.app_context = app_context
        self.chart_id = chart_id
        self.dataset_command = dataset_command
        self.y_axis = y_axis
        self._delegate: AddSeriesCommand | None = None

    @override
    def execute(self) -> CommandResult:
        dataset_id = getattr(self.dataset_command, "result_dataset_id", None)
        if not dataset_id:
            self.logger.warning("AddAnalysisSeriesCommand: no result_dataset_id on dataset_command")
            return CommandResult.FAILURE

        project = get_current_project(self.app_context)
        if project is None:
            self.logger.warning("AddAnalysisSeriesCommand: no project loaded")
            return CommandResult.FAILURE

        dataset = project.find_item(dataset_id)
        if not isinstance(dataset, Dataset) or dataset.data is None:
            self.logger.warning("AddAnalysisSeriesCommand: dataset '%s' not found or invalid", dataset_id)
            return CommandResult.FAILURE

        chart = project.find_item(self.chart_id)
        if not isinstance(chart, Chart):
            self.logger.warning("AddAnalysisSeriesCommand: chart '%s' not found or invalid", self.chart_id)
            return CommandResult.FAILURE

        spec = get_chart_type_spec(chart.chart_type)
        if not quick_plot_compatible(spec):
            # The UI only offers this command's caller (the "Plot result"
            # checkbox, with this chart selected as its destination) when
            # the chart was compatible at the time the analysis was
            # dispatched -- but for the async signal path, the chart's type
            # can still change before this command actually runs.
            # Re-checking here (rather than trusting that
            # snapshot) matters because there's no series type that would be
            # semantically correct to fall back to: a chart with neither
            # LINE nor SCATTER allowed can't sensibly host a 2-column (x, y)
            # analysis result at all (e.g. a histogram would plot the
            # result's y values as a distribution, not the curve itself).
            # Failing lets the composite roll back the dataset it just
            # created too, rather than leave an orphaned, unplotted dataset
            # sitting in the project with no way back to "nothing happened".
            self.logger.warning(
                "AddAnalysisSeriesCommand: chart '%s' (%s) has no LINE/SCATTER series type to plot the "
                "analysis result as", self.chart_id, chart.chart_type,
            )
            return CommandResult.FAILURE

        # Result datasets follow "first two columns are the (x, y) curve,
        # any further columns are optional per-point metadata" -- e.g. Peak
        # Detection always leads with X/Value and only conditionally
        # appends Height/Prominence/threshold columns depending on which
        # scipy properties were requested, so a >2-column result is normal
        # there and the trailing columns should just be ignored. STFT is the
        # one exception: its 3 columns (Frequency, Time, Magnitude) are
        # jointly meaningful and don't decompose into a first-two-columns
        # (x, y) pair at all -- reject it specifically, rather than
        # rejecting every result with more than 2 columns.
        signal_result = getattr(self.dataset_command, "result", None)
        is_stft = getattr(signal_result, "analysis_type", None) == SignalAnalysisType.STFT

        cols = list(dataset.data.columns)
        if is_stft:
            # The UI already disables the "Plot result" checkbox for STFT
            # (see ChartSignalAnalysisPanel's STFT check), but this command
            # can also be reached by constructing
            # ChartSignalAnalysisCommand(..., plot_result=True) directly,
            # bypassing that checkbox -- fail here too rather than relying
            # solely on UI state.
            self.logger.warning(
                "AddAnalysisSeriesCommand: dataset '%s' is an STFT result, not a single (x, y) curve",
                dataset_id,
            )
            return CommandResult.FAILURE
        elif len(cols) >= 2:
            x_name, y_name = cols[0], cols[1]
        elif len(cols) == 1:
            x_name, y_name = "", cols[0]
        else:
            self.logger.warning("AddAnalysisSeriesCommand: dataset '%s' has no columns", dataset_id)
            return CommandResult.FAILURE

        x_id = dataset.column_id(x_name) if x_name else ""
        y_id = dataset.column_id(y_name) if y_name else ""

        # quick_plot_compatible() above guarantees at least one of these is
        # allowed; LINE is preferred as the more common curve rendering.
        series_type = (
            SeriesType.LINE if SeriesType.LINE in spec.allowed_series_types else SeriesType.SCATTER
        )

        series = DataSeries(
            dataset_id=dataset.id,
            x_column_id=x_id or "",
            y_column_id=y_id or "",
            x_column=x_name,
            y_column=y_name,
            label=y_name,
            series_type=series_type,
            y_axis=self.y_axis,
        )

        self._delegate = AddSeriesCommand(
            app_context=self.app_context,
            chart_id=self.chart_id,
            series=series,
        )
        return self._delegate.execute()

    @override
    def undo(self) -> CommandResult:
        if self._delegate:
            return self._delegate.undo()
        return CommandResult.FAILURE

    @override
    def redo(self) -> CommandResult:
        if self._delegate:
            return self._delegate.redo()
        return CommandResult.FAILURE

    @override
    def cleanup(self) -> None:
        if self._delegate:
            self._delegate.cleanup()
            self._delegate = None
