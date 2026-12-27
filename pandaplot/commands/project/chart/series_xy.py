"""Shared (x, y) resolution for a chart's data/fit series, and the
materialize-a-result-as-a-new-dataset step both commands need afterward.

Used by any command that needs the live x/y values of whichever series or
fit the user picked -- AnalyzeChartSeriesCommand and (#268)
TransformChartSeriesCommand.
"""

import uuid

import numpy as np
import pandas as pd

from pandaplot.analysis import AnalysisType, SignalAnalysisType
from pandaplot.analysis.date_axis import is_date_axis
from pandaplot.models.chart.series_type_spec import SERIES_TYPE_SPECS
from pandaplot.models.events.event_types import ProjectEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.items.chart import Chart, YAxis, resolve_series_column
from pandaplot.models.state import AppState
from pandaplot.utils.errors import UserFacingError


def resolve_series_xy(
    app_state: AppState, chart: Chart, source_index: int, *, coerce_numeric: bool = True,
) -> tuple[pd.Series, pd.Series, str, str]:
    """Return (x, y, x_label, y_label) for chart.data_series[source_index].

    Raises ValueError when the series/fit no longer exists, its series type
    has no meaningful ordered (x, y) curve, or its dataset/columns are
    unavailable. Whether the entry is a fit is read directly from its own
    series_type -- source_index is always a real chart.data_series position
    for both a plain series and a fit (#304: fits live inline in that list),
    so there's no separate "kind" a caller could get out of sync with the
    index (#419).

    `coerce_numeric` (default True) converts both axes to numeric and drops
    every row where either value is not a finite number -- appropriate for
    AnalyzeChartSeriesCommand's inherently numeric operations (derivative,
    integral, ...). A date or duration X keeps its dtype, so the caller can
    pick the unit (see analysis/date_axis.py); a date Y is rejected. Pass
    False (TransformChartSeriesCommand does) to keep each axis's original
    dtype -- a transform may leave one axis untouched (categorical,
    datetime, zero-padded-string, ...) and must round-trip it unchanged,
    and a string-valued axis needs to stay a string for an expression like
    `x.str.upper()` to see actual text rather than NaN. Only rows with a
    missing value are dropped then.
    """
    if not (0 <= source_index < len(chart.data_series)):
        raise UserFacingError("Selected series no longer exists.")
    series = chart.data_series[source_index]

    if series.is_fit:
        if series.precomputed_x_data is None or series.precomputed_y_data is None:
            # Mirrors chart_editor.resolve_series_data's equivalent guard: a
            # legacy fit migrated from a malformed fit_data entry (missing
            # x_data/y_data) would otherwise silently pass None into
            # np.asarray/pd.Series below, producing a bogus 1-element NaN
            # series instead of a clear error.
            raise UserFacingError("Fit has no stored curve data.")
        dataset = app_state.current_project.find_item(series.dataset_id)
        if not isinstance(dataset, Dataset):
            dataset = None
        x_label = resolve_series_column(dataset, series.x_column_id, series.x_column) or "x"
        x = pd.Series(np.asarray(series.precomputed_x_data), dtype="float64")
        y = pd.Series(np.asarray(series.precomputed_y_data), dtype="float64")
        if coerce_numeric:
            x, y = _finite_rows(x, y)
        return x, y, x_label, series.label

    if not SERIES_TYPE_SPECS[series.series_type].supports_curve_analysis:
        # Operation-neutral wording: this resolver backs both analysis
        # (AnalyzeChartSeriesCommand) and transform (TransformChartSeriesCommand)
        # requests, so it can't say "analysis" without being wrong half the time.
        raise UserFacingError(
            f"'{series.series_type.value}' series aren't supported here "
            "(only line, scatter, and fitted curves have an ordered (x, y) curve)."
        )
    dataset = app_state.current_project.find_item(series.dataset_id)
    if not isinstance(dataset, Dataset) or dataset.data is None:
        raise UserFacingError("Series dataset is not available.")

    x_name = resolve_series_column(dataset, series.x_column_id, series.x_column)
    y_name = resolve_series_column(dataset, series.y_column_id, series.y_column)
    df = dataset.data
    if y_name is None or y_name not in df.columns:
        raise UserFacingError("Series y column not found.")

    if x_name and x_name in df.columns:
        x_full = df[x_name]
        x_label = x_name
    else:
        x_full = pd.Series(np.arange(len(df)), index=df.index)
        x_label = "index"
    y_full = df[y_name]

    mask = ~(pd.isna(x_full) | pd.isna(y_full))
    x = x_full[mask].reset_index(drop=True)
    y = y_full[mask].reset_index(drop=True)
    if coerce_numeric:
        if is_date_axis(y):
            raise UserFacingError(f"'{y_name}' contains dates. The Y values must be numbers.")
        if not is_date_axis(x):
            x = pd.to_numeric(x, errors="coerce")
        x, y = _finite_rows(x, pd.to_numeric(y, errors="coerce"))
    label = series.label or y_name
    return x, y, x_label, label


def _finite_rows(x: pd.Series, y: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Return x and y without the rows where either is missing or infinite."""
    usable = np.isfinite(y.to_numpy(dtype=float, na_value=np.nan))
    if is_date_axis(x):
        usable &= x.notna().to_numpy()
    else:
        usable &= np.isfinite(x.to_numpy(dtype=float, na_value=np.nan))
    return x[usable].reset_index(drop=True), y[usable].reset_index(drop=True)


# Operations whose result is in the same unit as the source series' Y values.
_SAME_Y_SCALE = frozenset({AnalysisType.SMOOTHING, AnalysisType.INTERPOLATION, SignalAnalysisType.PEAKS})


def quick_plot_y_axis(
    chart: Chart | None, source_index: int, target_chart_id: str | None, analysis_type: AnalysisType | SignalAnalysisType,
) -> YAxis:
    """Return the axis for plotting an analysis result on `target_chart_id`.

    A result on the source series' scale belongs on that series' axis of the
    same chart. Everything else goes on the primary axis.
    """
    if (
        chart is None
        or chart.id != target_chart_id
        or analysis_type not in _SAME_Y_SCALE
        or not 0 <= source_index < len(chart.data_series)
    ):
        return YAxis.PRIMARY
    return chart.data_series[source_index].y_axis


def unique_sibling_name(project, folder_id: str | None, name: str) -> str:
    """Return `name`, or `name (N)` for the smallest N >= 2 not already used
    by a sibling in `folder_id` (or the project root when None).

    Used by both AnalyzeChartSeriesCommand and TransformChartSeriesCommand
    so re-running the same analysis/transform (or two that land on the
    same default name) doesn't produce two indistinguishable datasets
    sitting side by side in the project explorer.
    """
    parent = project.find_item(folder_id) if folder_id else None
    siblings = parent.get_items() if parent is not None else project.get_root_items()
    existing_names = {item.name for item in siblings}
    if name not in existing_names:
        return name
    counter = 2
    candidate = f"{name} ({counter})"
    while candidate in existing_names:
        counter += 1
        candidate = f"{name} ({counter})"
    return candidate


def create_result_dataset(
    app_state: AppState, folder_id: str | None, name: str, results_df: pd.DataFrame,
) -> Dataset:
    """Materialize `results_df` as a new, uniquely-named Dataset in the
    project, under `folder_id`, and announce it via the generic
    ProjectEvents.PROJECT_ITEM_ADDED (not the narrower, legacy
    DatasetEvents.DATASET_CREATED -- see import_data_command.py's
    TODO(#219)) -- what the project explorer tree and other
    item-type-agnostic listeners actually refresh on.

    Shared by AnalyzeChartSeriesCommand.execute() and
    TransformChartSeriesCommand.execute(): both compute a result
    DataFrame from a chart series, then need this exact same
    materialize-and-announce step.
    """
    project = app_state.current_project
    unique_name = unique_sibling_name(project, folder_id, name)
    dataset = Dataset(id=str(uuid.uuid4()), name=unique_name, data=results_df, source_file=None)
    add_result_dataset(app_state, folder_id, dataset)
    return dataset


def add_result_dataset(app_state: AppState, folder_id: str | None, dataset: Dataset) -> None:
    """Add an already-built `dataset` to the project under `folder_id` and
    announce it via ProjectEvents.PROJECT_ITEM_ADDED.

    This is the add-and-announce half of create_result_dataset(), kept
    separate so a command's redo() can put the *original* Dataset (same id,
    same name) back instead of minting a new one.
    """
    project = app_state.current_project
    project.add_item(dataset, parent_id=folder_id)
    # Report folder_id as None (the existing "no folder" convention) unless
    # it still resolves to a real folder: project.add_item() silently
    # places the dataset at the project root if folder_id no longer
    # resolves (e.g. the folder was deleted between an undo and a redo) --
    # note the root itself has a real internal id (dataset.parent_id, not
    # folder_id, would report *that* id even when no folder was asked for
    # at all), so re-checking the originally-requested folder_id is what
    # correctly collapses both "no folder requested" and "folder now gone"
    # to the same None the caller asked for.
    reported_folder_id = folder_id if folder_id is not None and project.find_item(folder_id) is not None else None
    app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_ADDED, {
        "project": project,
        "item_id": dataset.id,
        "item_type": "dataset",
        "item_name": dataset.name,
        "item": dataset,
        "folder_id": reported_folder_id,
    })


def remove_result_dataset(app_state: AppState, dataset_id: str) -> None:
    """Undo half of create_result_dataset(): remove `dataset_id` from the
    project (a no-op if it's already gone) and announce the removal via
    the generic ProjectEvents.PROJECT_ITEM_REMOVED.
    """
    project = app_state.current_project
    dataset = project.find_item(dataset_id)
    if dataset is None:
        return
    dataset_name = dataset.name
    project.remove_item(dataset)
    app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_REMOVED, {
        "project": project,
        "item_id": dataset_id,
        "item_type": "dataset",
        "item_name": dataset_name,
    })
