from collections import OrderedDict
from dataclasses import dataclass
from typing import override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.dataset.live_dataset import rebind_live_dataset
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_data import ChartUpdatedData, DatasetColumnsAddedData, DatasetColumnsRemovedData
from pandaplot.models.events.event_types import ChartEvents, DatasetOperationEvents
from pandaplot.models.project.items import Chart
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.models.state.app_state import AppState


@dataclass
class ChartReferenceMatch:
    chart: Chart
    series_indices: list[int]
    # Real chart.data_series indices of matched FIT-type series (#304 folded
    # the old separate fit_data list into chart.data_series, so these
    # are no longer fit_data-relative positions -- same index space as
    # series_indices/error_only_indices/confidence_only_indices below).
    fit_indices: list[int]
    error_only_indices: list[int]
    confidence_only_indices: list[int]


# Column roles a series' style holds that its rendering can't do without
# (Z for the 3-D/color-scale types, U/V for Vector, U/V/W for Vector3D):
# deleting one of these removes the series, unlike the optional error/
# magnitude columns below, which are just cleared.
_REQUIRED_STYLE_COLUMN_ROLES = ("z", "u", "v", "w")


def _error_field_targets(series):
    """Return (container, id_field, name_field) triples for a series'
    optional error/magnitude/label column references -- these now live on
    ``series.style.error_bars`` (x/y error + minus pairs) and, for a
    VECTOR/VECTOR3D series, ``series.style.magnitude_column*`` directly, rather
    than flatly on ``series`` itself."""
    targets = []
    error_bars = getattr(series.style, "error_bars", None)
    if error_bars is not None:
        targets.extend([
            (error_bars, "x_error_column_id", "x_error_column"),
            (error_bars, "y_error_column_id", "y_error_column"),
            (error_bars, "x_error_minus_column_id", "x_error_minus_column"),
            (error_bars, "y_error_minus_column_id", "y_error_minus_column"),
        ])
    if hasattr(series.style, "magnitude_column_id"):
        targets.append((series.style, "magnitude_column_id", "magnitude_column"))
    # A pie's wedge labels are optional too: deleting that column just
    # leaves the wedges unlabeled rather than removing the pie.
    if hasattr(series.style, "label_column_id"):
        targets.append((series.style, "label_column_id", "label_column"))
    # A line/scatter series' twin Y column (#402) is optional as well:
    # deleting it drops the twin trace and keeps the series.
    if hasattr(series.style, "twin_y_column_id"):
        targets.append((series.style, "twin_y_column_id", "twin_y_column"))
    return targets


def _confidence_field_targets(fit):
    """Return (container, id_field) pairs for a manually-converted fit's
    optional confidence-band column references (#298 follow-up) -- these
    live on fit.style (FitStyle) since #304 folded FitData into DataSeries.
    Like a series' error-bar columns, these are optional metadata whose
    absence doesn't invalidate the fit, so a delete should clear them
    rather than remove the whole fit. Unlike the error-bar fields, these
    have no separate legacy name-fallback field (added after stable ids
    became the norm), so there's no name_field to pair with."""
    return [
        (fit.style, "confidence_lower_column_id"),
        (fit.style, "confidence_upper_column_id"),
    ]


class DeleteColumnsCommand(Command):
    """
    Command to delete multiple columns from an existing dataset.
    Supports both column positions and column names for backward compatibility.
    """

    def __init__(self, app_context: AppContext, dataset_id: str,
                 column_specs: list[int] | list[str]):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.dataset_id = dataset_id
        self.column_specs = column_specs

        # These will be populated in execute() after we have access to the dataset
        self.column_names = []
        self.column_positions = []

        # Store state for undo
        self.original_data = None
        self.original_column_ids = None
        self.original_column_roles = None
        self.original_column_measurement_groups = None
        self.original_formula_columns = None
        self.deleted_columns_data = None
        self.project = None
        self.dataset = None

        # chart_id -> {"series": [(index, DataSeries)], "fits": [(index, DataSeries)], "fill_targets": [int | None]}
        # populated when columns being deleted are referenced by chart series/fits.
        # Both "series" and "fits" indices are real chart.data_series positions
        # (#304 folded the old separate fit_data list into data_series),
        # so restoring them on undo requires merging both groups into a single
        # ascending-by-index pass -- see _restore_chart_references.
        # "fill_targets" is chart.fill_targets() taken before removal, restored on undo.
        self.removed_chart_refs = {}

        # chart_id -> [(series_index, old_x_error_column, old_y_error_column)]
        # populated when a deleted column is only referenced as an (optional)
        # error-bar column, so the series survives with error bars cleared
        # instead of being removed entirely
        self.cleared_error_refs = {}

        # chart_id -> [(fit_index, [(field, old_value), ...])]
        # populated when a deleted column is only referenced as a manually-
        # converted fit's (optional) confidence-band column (#298 follow-up),
        # so the fit survives with its confidence band cleared instead of
        # being removed entirely -- mirrors cleared_error_refs above.
        self.cleared_confidence_refs = {}

    @override
    def execute(self) -> CommandResult:
        """Execute the delete columns command."""
        try:
            self.logger.info(f"Executing DeleteColumnsCommand for {len(self.column_specs)} column specifications")

            # Validate input
            if not self.column_specs:
                self.logger.warning(
                    "DeleteColumnsCommand.execute: no column specs provided"
                )
                self.ui_controller.show_warning_message(
                    "Delete Columns",
                    "No columns specified for deletion."
                )
                return CommandResult.FAILURE

            # Check if we have a project loaded
            if not self.app_state.has_project:
                self.logger.warning(
                    "DeleteColumnsCommand.execute: no project open; cannot delete columns"
                )
                self.ui_controller.show_warning_message(
                    "Delete Columns",
                    "Please open or create a project first."
                )
                return CommandResult.FAILURE

            self.project = get_current_project(self.app_context)
            if not self.project:
                self.logger.warning(
                    "DeleteColumnsCommand.execute: has_project is True but current_project is None"
                )
                return CommandResult.FAILURE

            # Find the dataset
            found_item = self.project.find_item(self.dataset_id)
            if not found_item:
                self.logger.warning(
                    "DeleteColumnsCommand.execute: dataset '%s' not found", self.dataset_id
                )
                self.ui_controller.show_error_message(
                    "Delete Columns",
                    f"Dataset with ID '{self.dataset_id}' not found."
                )
                return CommandResult.FAILURE

            if not isinstance(found_item, Dataset):
                self.logger.warning(
                    "DeleteColumnsCommand.execute: item '%s' is not a Dataset (got %s)",
                    self.dataset_id, type(found_item).__name__,
                )
                self.ui_controller.show_error_message(
                    "Delete Columns",
                    "Selected item is not a dataset."
                )
                return CommandResult.FAILURE

            self.dataset = found_item

            # Get current data
            if self.dataset.data is None or self.dataset.data.empty:
                self.logger.warning(
                    "DeleteColumnsCommand.execute: dataset '%s' has no data to delete columns from",
                    self.dataset_id,
                )
                self.ui_controller.show_warning_message(
                    "Delete Columns",
                    "Cannot delete columns from empty dataset."
                )
                return CommandResult.FAILURE

            # Resolve column names and positions based on input type
            self._resolve_columns()

            # Validate resolved columns
            if not self.column_names:
                self.logger.warning(
                    "DeleteColumnsCommand.execute: no valid columns resolved from specs %s for dataset '%s'",
                    self.column_specs, self.dataset_id,
                )
                self.ui_controller.show_warning_message(
                    "Delete Columns",
                    "No valid columns found for deletion."
                )
                return CommandResult.FAILURE

            # Check if all resolved columns exist
            existing_columns = set(self.dataset.data.columns)
            missing_columns = [col for col in self.column_names if col not in existing_columns]
            if missing_columns:
                self.logger.warning(
                    "DeleteColumnsCommand.execute: columns %s not found in dataset '%s'",
                    missing_columns, self.dataset_id,
                )
                self.ui_controller.show_error_message(
                    "Delete Columns",
                    f"The following columns do not exist: {', '.join(missing_columns)}"
                )
                return CommandResult.FAILURE

            # Check for duplicate column names
            if len(set(self.column_names)) != len(self.column_names):
                self.logger.warning(
                    "DeleteColumnsCommand.execute: duplicate column names in deletion list %s for dataset '%s'",
                    self.column_names, self.dataset_id,
                )
                self.ui_controller.show_warning_message(
                    "Delete Columns",
                    "Duplicate column names found in the deletion list."
                )
                return CommandResult.FAILURE

            # Check if we're trying to delete all columns
            remaining_columns = len(self.dataset.data.columns) - len(self.column_names)
            if remaining_columns <= 0:
                self.logger.warning(
                    "DeleteColumnsCommand.execute: refusing to delete all %d columns from dataset '%s'",
                    len(self.dataset.data.columns), self.dataset_id,
                )
                self.ui_controller.show_error_message(
                    "Delete Columns",
                    "Cannot delete all columns from dataset. Dataset must have at least one column."
                )
                return CommandResult.FAILURE

            # Warn if any chart depends on the columns being deleted, since those
            # series/fit curves will be removed from the chart as part of this action
            references = self._find_chart_references(self.column_names)
            warnings: list[str] = []
            details = ""
            if references:
                details = "\n".join(
                    f"{match.chart.name}: " + ", ".join(
                        ([f"{len(match.series_indices)} series"] if match.series_indices else [])
                        + ([f"{len(match.fit_indices)} fit curve(s)"] if match.fit_indices else [])
                        + ([f"{len(match.error_only_indices)} series losing optional columns"] if match.error_only_indices else [])
                        + ([f"{len(match.confidence_only_indices)} fit(s) losing confidence bands"]
                           if match.confidence_only_indices else [])
                    )
                    for match in references
                )
                warnings.append(
                    f"{len(self.column_names)} column(s) are used by {len(references)} "
                    "chart(s). Deleting them will remove the dependent series/fit "
                    "curves from those charts (series only using the column for "
                    "error bars or another optional role, or fits only using it "
                    "for a confidence band, will "
                    "keep plotting with that optional data cleared)."
                )
            dependent_formulas = [self.dataset.column_name(cid) for cid in self._formulas_losing_a_source()]
            if dependent_formulas:
                names = ", ".join(f"'{name}'" for name in dependent_formulas)
                warnings.append(
                    f"The formulas of these columns read a column you are deleting: {names}. "
                    "They will keep their current values and become ordinary columns."
                )
            if warnings and not self.ui_controller.show_confirmation(
                "Delete Columns", "\n\n".join(warnings) + " Continue?", details=details,
            ):
                return CommandResult.FAILURE

            # Store original data and per-column metadata for undo. Restoring
            # the registries keeps deleted columns' ids and roles stable.
            self.original_data = self.dataset.data.copy()
            self.original_column_ids = OrderedDict(self.dataset.column_ids)
            self.original_column_roles = OrderedDict(self.dataset.column_roles)
            self.original_column_measurement_groups = OrderedDict(self.dataset.column_measurement_groups)
            self.original_formula_columns = dict(self.dataset.formula_columns)

            # Store the deleted columns data for potential restoration
            self.deleted_columns_data = {}
            for col_name in self.column_names:
                self.deleted_columns_data[col_name] = self.dataset.data[col_name].copy()

            self._perform_deletion(references)

            self.logger.info(f"Deleted {len(self.column_names)} columns from dataset '{self.dataset.name}' (ID: {self.dataset_id})")
            return CommandResult.SUCCESS

        except Exception as e:
            self.logger.exception("Failed to delete %d columns", len(self.column_specs) if self.column_specs else 0)
            self.ui_controller.show_error_message("Delete Columns Error", "Couldn't delete the selected columns.", error=e)
            return CommandResult.FAILURE

    def _find_chart_references(
        self, column_names: list[str]
    ) -> list[ChartReferenceMatch]:
        """Find charts whose series/fits reference this dataset's columns.

        Returns a list of (chart, data_series indices, FIT-type data_series
        indices, error-only data_series indices, confidence-only FIT-type
        data_series indices) for every chart with at least one matching
        reference. All four index lists share the same index space: real
        positions in chart.data_series (#304 folded the old separate
        fit_data list into data_series, so "fit" indices are no
        longer fit_data-relative). A series lands in error-only indices
        (instead of the plain data_series indices) when the only matching
        reference is one of its optional columns (x_error_column/
        y_error_column/magnitude_column), since that series still renders
        fine without error bars and shouldn't be removed. Likewise, a
        manually-converted fit lands in confidence-only indices (instead
        of the fit indices) when the only matching reference is one of its
        optional confidence-band columns (#298 follow-up) -- the fit's
        curve is still valid without a confidence band.
        """
        if not self.project:
            return []
        column_set = set(column_names)
        # Series/fits reference columns by stable id; resolve the names being
        # deleted to ids (the dataset still has them — deletion runs later) and
        # match by id, with a name fallback for legacy references.
        id_set = {
            cid for name in column_names
            if self.dataset and (cid := self.dataset.column_id(name))
        }

        def refs(id_value, name_value) -> bool:
            return (id_value in id_set and id_value) or name_value in column_set

        matches: list[ChartReferenceMatch] = []
        for item in self.project.get_all_items():
            if not isinstance(item, Chart):
                continue
            # Non-FIT series only here: a FIT-type DataSeries reuses the same
            # generic dataset_id/x_column_id/y_column_id fields to mean "source
            # columns the fit was computed from" (see Chart.add_fit_series), so
            # without this exclusion a fit would double-match here AND in
            # fit_idx below.
            series_idx = [
                i for i, series in enumerate(item.data_series)
                if not series.is_fit
                and series.dataset_id == self.dataset_id
                and (refs(series.x_column_id, series.x_column)
                     or refs(series.y_column_id, series.y_column)
                     or any(refs(getattr(series.style, f"{role}_column_id"), getattr(series.style, f"{role}_column"))
                            for role in _REQUIRED_STYLE_COLUMN_ROLES if hasattr(series.style, f"{role}_column_id")))
            ]
            error_only_idx = [
                i for i, series in enumerate(item.data_series)
                if not series.is_fit
                and i not in series_idx and series.dataset_id == self.dataset_id
                and any(refs(getattr(container, id_field), getattr(container, name_field))
                        for container, id_field, name_field in _error_field_targets(series))
            ]
            fit_idx = [
                i for i, fit in enumerate(item.data_series)
                if fit.is_fit
                and fit.dataset_id == self.dataset_id
                and (refs(fit.x_column_id, fit.x_column)
                     or refs(fit.y_column_id, fit.y_column))
            ]
            confidence_only_idx = [
                i for i, fit in enumerate(item.data_series)
                if fit.is_fit
                and i not in fit_idx and fit.dataset_id == self.dataset_id
                and any(refs(getattr(container, id_field), "")
                        for container, id_field in _confidence_field_targets(fit))
            ]
            if series_idx or fit_idx or error_only_idx or confidence_only_idx:
                matches.append(
                    ChartReferenceMatch(item, series_idx, fit_idx, error_only_idx, confidence_only_idx)
                )
        return matches

    def _formulas_losing_a_source(self) -> list[str]:
        """Ids of the formula columns that stay but read a column being deleted."""
        assert self.dataset is not None
        deleted_ids = {self.dataset.column_id(name) for name in self.column_names}
        return [
            column_id for column_id, spec in self.dataset.formula_columns.items()
            if column_id not in deleted_ids and deleted_ids.intersection(spec.source_column_ids)
        ]

    def _perform_deletion(
        self, references: list[ChartReferenceMatch]
    ) -> None:
        """Drop the columns from the dataset and remove dependent chart references."""
        # Resolve the deleted columns' stable ids *before* dropping (set_data
        # would drop them from the registry), so error-column references can be
        # cleared by id below.
        deleted_ids = {
            cid for name in self.column_names
            if (cid := self.dataset.column_id(name))
        }

        # Create new DataFrame with the columns removed
        new_data = self.dataset.data.drop(columns=self.column_names)

        # A formula that lost a source can never be computed again. Kept as a live
        # formula it would only leave its column out of date and locked.
        assert self.dataset is not None
        for column_id in self._formulas_losing_a_source():
            self.dataset.remove_formula_column(column_id)

        # Update dataset
        self.dataset.set_data(new_data)

        # Emit event
        self.app_state.event_bus.emit(DatasetOperationEvents.DATASET_COLUMN_REMOVED,
                                      DatasetColumnsRemovedData(dataset_id=self.dataset_id, column_positions=self.column_positions).to_dict()
        )

        column_set = set(self.column_names)
        self.removed_chart_refs = {}
        self.cleared_error_refs = {}
        self.cleared_confidence_refs = {}
        for match in references:
            chart = match.chart
            series_idx = match.series_indices
            fit_idx = match.fit_indices
            error_only_idx = match.error_only_indices
            confidence_only_idx = match.confidence_only_indices
            removed_series = [(i, chart.data_series[i]) for i in series_idx]
            removed_fits = [(i, chart.data_series[i]) for i in fit_idx]

            # Clear error-only references using original indices before any
            # deletion shifts the list, so `i` still points at the right series.
            # Match by stable id (deleted_ids) with a name fallback for legacy
            # references; clear both the id and the name field together.
            cleared_series = []
            for i in error_only_idx:
                series = chart.data_series[i]
                targets = _error_field_targets(series)
                old_values = [
                    (container, field, getattr(container, field))
                    for container, id_field, name_field in targets
                    for field in (id_field, name_field)
                ]
                for container, id_field, name_field in targets:
                    cid = getattr(container, id_field)
                    name = getattr(container, name_field)
                    if (cid and cid in deleted_ids) or name in column_set:
                        setattr(container, id_field, "")
                        setattr(container, name_field, "")
                cleared_series.append((i, old_values))

            # Clear confidence-only references the same way, before fit_idx
            # deletion shifts the list -- clears the stale id AND the cached
            # confidence_lower/confidence_upper array together, since a
            # dangling id with no matching column would otherwise make the
            # NEXT manual-fit edit reject outright (an unresolvable non-empty
            # confidence id blocks the whole edit, see
            # DataTab._apply_manual_fit_edits) instead of the fit simply
            # having no confidence band, which is what actually happened here.
            cleared_fits = []
            for i in confidence_only_idx:
                fit = chart.data_series[i]
                old_values = [
                    (fit.style, "confidence_lower_column_id", fit.style.confidence_lower_column_id),
                    (fit.style, "confidence_upper_column_id", fit.style.confidence_upper_column_id),
                    (fit.style, "confidence_lower", fit.style.confidence_lower),
                    (fit.style, "confidence_upper", fit.style.confidence_upper),
                ]
                if fit.style.confidence_lower_column_id and fit.style.confidence_lower_column_id in deleted_ids:
                    fit.style.confidence_lower_column_id = ""
                    fit.style.confidence_lower = None
                if fit.style.confidence_upper_column_id and fit.style.confidence_upper_column_id in deleted_ids:
                    fit.style.confidence_upper_column_id = ""
                    fit.style.confidence_upper = None
                cleared_fits.append((i, old_values))

            # series_idx and fit_idx are disjoint real chart.data_series indices
            # (series_idx explicitly excludes FIT-type series above) into the
            # SAME list post-#304, so they must be deleted together in one
            # descending pass -- deleting from two independently-sorted passes
            # over the same list would shift the second pass's indices out from
            # under it.
            fill_targets_before = chart.fill_targets()
            for i in sorted(set(series_idx) | set(fit_idx), reverse=True):
                chart.remove_data_series(i)

            if removed_series or removed_fits or cleared_series or cleared_fits:
                chart.update_modified_time()
                if removed_series or removed_fits:
                    self.removed_chart_refs[chart.id] = {
                        "series": removed_series,
                        "fits": removed_fits,
                        "fill_targets": fill_targets_before,
                    }
                if cleared_series:
                    self.cleared_error_refs[chart.id] = cleared_series
                if cleared_fits:
                    self.cleared_confidence_refs[chart.id] = cleared_fits
                self.app_state.event_bus.emit(ChartEvents.CHART_UPDATED, ChartUpdatedData(
                    chart_id=chart.id,
                    chart=chart,
                ).to_dict())

    def _restore_chart_references(self) -> None:
        """Re-insert chart series/fits removed by _perform_deletion, for undo."""
        if not self.project or not (
            self.removed_chart_refs or self.cleared_error_refs or self.cleared_confidence_refs
        ):
            return
        chart_ids = (
            set(self.removed_chart_refs)
            | set(self.cleared_error_refs)
            | set(self.cleared_confidence_refs)
        )
        for chart_id in chart_ids:
            chart = self.project.find_item(chart_id)
            if not isinstance(chart, Chart):
                continue
            removed = self.removed_chart_refs.get(chart_id, {"series": [], "fits": []})
            # "series" and "fits" entries are both real chart.data_series
            # indices into the SAME list post-#304 (a FIT-type series is no
            # longer a separate fit_data list), so they must be merged
            # into one ascending-by-index pass before inserting -- reinserting
            # all "series" entries first and only then all "fits" entries
            # (each group internally ascending) silently misplaces items
            # whenever a removed fit's original index falls between two
            # removed series' original indices (or vice versa).
            for i, series in sorted(removed["series"] + removed["fits"], key=lambda pair: pair[0]):
                chart.data_series.insert(i, series)

            # Removal remapped the surviving series' fill targets and dropped
            # those that pointed at a removed series; the list is back to its
            # pre-deletion shape here, so restore every target by position.
            if removed.get("fill_targets") is not None:
                chart.restore_fill_targets(removed["fill_targets"])

            for i, old_values in self.cleared_error_refs.get(chart_id, []):
                if 0 <= i < len(chart.data_series):
                    for container, field, value in old_values:
                        setattr(container, field, value)

            # Restore confidence-only clears -- reached only after fit
            # reinsertion above, so `i` (an original, pre-deletion real
            # data_series index) once again points at the right fit in the
            # fully-reconstructed list, same as the error-refs restore just
            # above.
            for i, old_values in self.cleared_confidence_refs.get(chart_id, []):
                if 0 <= i < len(chart.data_series):
                    for container, field, value in old_values:
                        setattr(container, field, value)

            if (
                removed["series"] or removed["fits"]
                or chart_id in self.cleared_error_refs
                or chart_id in self.cleared_confidence_refs
            ):
                chart.update_modified_time()
                self.app_state.event_bus.emit(ChartEvents.CHART_UPDATED, ChartUpdatedData(
                    chart_id=chart.id,
                    chart=chart,
                ).to_dict())
        self.removed_chart_refs = {}
        self.cleared_error_refs = {}
        self.cleared_confidence_refs = {}

    def _resolve_columns(self):
        """
        Resolve column names and positions based on the input specification.
        Supports both column positions (integers) and column names (strings).
        """
        if not self.column_specs or not self.dataset or self.dataset.data is None:
            return

        all_columns = list(self.dataset.data.columns)
        self.column_names = []
        self.column_positions = []

        for spec in self.column_specs:
            if isinstance(spec, int):
                # Position-based specification
                if 0 <= spec < len(all_columns):
                    column_name = all_columns[spec]
                    self.column_names.append(column_name)
                    self.column_positions.append(spec)
                else:
                    self.logger.warning(f"Column position {spec} is out of range (0-{len(all_columns)-1})")
            elif isinstance(spec, str):
                # Name-based specification (backward compatibility)
                if spec in all_columns:
                    position = all_columns.index(spec)
                    self.column_names.append(spec)
                    self.column_positions.append(position)
                else:
                    self.logger.warning(f"Column '{spec}' not found in dataset")
            else:
                self.logger.warning(f"Invalid column specification: {spec}")

    def undo(self) -> CommandResult:
        """Undo the delete columns command by restoring the original data and chart refs."""
        if not rebind_live_dataset(self, "DeleteColumnsCommand.undo"):
            return CommandResult.ABORTED
        try:
            if self.dataset and self.original_data is not None and self.column_positions:
                # Restore original data, then the saved id registry so restored
                # columns keep their original ids (see execute()).
                self.dataset.set_data(self.original_data)
                if self.original_column_ids is not None:
                    self.dataset.column_ids = OrderedDict(self.original_column_ids)
                if self.original_column_roles is not None:
                    self.dataset.set_column_roles(self.original_column_roles)
                if self.original_column_measurement_groups is not None:
                    self.dataset.set_column_measurement_groups(self.original_column_measurement_groups)
                if self.original_formula_columns is not None:
                    # set_data() above pruned the specs of the deleted formula
                    # columns along with the columns; bring their expressions
                    # back before the column-added event wakes the live
                    # recompute listener.
                    self.dataset.formula_columns = dict(self.original_formula_columns)
                self._restore_chart_references()

                # Emit event
                self.app_state.event_bus.emit(
                    DatasetOperationEvents.DATASET_COLUMN_ADDED,
                    DatasetColumnsAddedData(dataset_id=self.dataset_id, column_positions=self.column_positions).to_dict())

                self.logger.info(f"Undid deleting {len(self.column_names)} columns from dataset '{self.dataset.name}'")
                return CommandResult.SUCCESS
            self.logger.warning(
                "DeleteColumnsCommand.undo: cannot undo for dataset '%s' (dataset found=%s, original_data set=%s, column_positions set=%s)",
                self.dataset_id, self.dataset is not None, self.original_data is not None, bool(self.column_positions),
            )
            return CommandResult.FAILURE
        except Exception:
            self.logger.exception("DeleteColumnsCommand Undo Error")
            return CommandResult.FAILURE

    def redo(self) -> CommandResult:
        """Redo the delete columns command using the already-confirmed parameters."""
        if not rebind_live_dataset(self, "DeleteColumnsCommand.redo"):
            return CommandResult.ABORTED
        try:
            if not (self.dataset and self.original_data is not None and self.column_names):
                return CommandResult.FAILURE
            references = self._find_chart_references(self.column_names)
            self._perform_deletion(references)
            self.logger.info(f"Redid deleting {len(self.column_names)} columns from dataset '{self.dataset.name}'")
            return CommandResult.SUCCESS
        except Exception as e:
            self.logger.exception("DeleteColumnsCommand Redo Error")
            self.ui_controller.show_error_message("Delete Columns Error", "Couldn't redo deleting the columns.", error=e)
            return CommandResult.FAILURE

    @override
    def cleanup(self) -> None:
        """Release the undo snapshots held for undo once this command is
        dropped from the stacks for good (see Command.cleanup)."""
        self.original_data = None
        self.original_column_ids = None
        self.original_column_roles = None
        self.original_column_measurement_groups = None
        self.original_formula_columns = None
        self.deleted_columns_data = None
        self.removed_chart_refs = {}
        self.cleared_error_refs = {}
        self.cleared_confidence_refs = {}
