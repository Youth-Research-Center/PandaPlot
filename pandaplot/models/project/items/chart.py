"""
Chart model for managing chart/visualization items in the project.
"""

import copy
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from enum import StrEnum
from typing import Any

import numpy as np
import pandas as pd

from pandaplot.models.chart.chart_config import ChartConfig
from pandaplot.models.chart.chart_style import ChartStyle
from pandaplot.models.chart.chart_type import ChartType
from pandaplot.models.chart.chart_type_spec import CHART_TYPE_SPECS
from pandaplot.models.chart.error_bar_config import ErrorBarConfig
from pandaplot.models.chart.error_direction import ErrorDirection  # noqa: F401 (re-exported; see tests/gui/test_chart_editor_series_resolution.py)
from pandaplot.models.chart.fit_style import FitStyle
from pandaplot.models.chart.marker_style import MarkerStyle
from pandaplot.models.chart.series_style import SeriesStyleBase
from pandaplot.models.chart.series_type import SeriesType
from pandaplot.models.chart.series_type_spec import SERIES_TYPE_SPECS
from pandaplot.models.events.event_data import ChartUpdatedData
from pandaplot.models.events.event_types import ChartEvents
from pandaplot.models.project.items.item import Item
from pandaplot.utils.errors import UserFacingError


class YAxis(StrEnum):
    """Y-axis selection for a data series."""
    PRIMARY = "primary"
    SECONDARY = "secondary"


# Chart and series types that plot a 2-D curve or points from an X and a Y,
# so swapping them is just exchanging the two references (#266). A vector
# series also swaps its U and V components, a fit swaps its stored curve.
SWAPPABLE_CHART_TYPES = frozenset({ChartType.LINE, ChartType.SCATTER, ChartType.VECTOR})
_SWAPPABLE_SERIES_TYPES = frozenset({SeriesType.LINE, SeriesType.SCATTER, SeriesType.VECTOR, SeriesType.FIT})

# AxisConfig fields that describe what is plotted on an axis (its title,
# scale, range and tick placement) and so move with the data on a swap.
# Fonts, colors, side and rotation describe the axis position and stay put.
_SWAPPED_AXIS_FIELDS = (
    "label", "scale", "log_base", "auto_limits", "min", "max",
    "tick_mode", "tick_count", "tick_step", "tick_format", "tick_format_custom",
    "show_grid", "minor_ticks", "show_minor_grid",
)
_SWAPPED_ERROR_BAR_FIELD_PAIRS = (
    ("x_error_column_id", "y_error_column_id"),
    ("x_error_minus_column_id", "y_error_minus_column_id"),
    ("x_error_column", "y_error_column"),
    ("x_error_minus_column", "y_error_minus_column"),
)
_FLIPPED_FILL_ORIENTATION = {"vertical": "horizontal", "horizontal": "vertical"}
_FLIPPED_VALUE_LABEL_MODE = {"x": "y", "y": "x"}


def _swap_attrs(first_obj: Any, first: str, second_obj: Any, second: str) -> None:
    """Exchange ``first_obj.first`` with ``second_obj.second``."""
    first_value = getattr(first_obj, first)
    setattr(first_obj, first, getattr(second_obj, second))
    setattr(second_obj, second, first_value)


@dataclass
class DataSeries:
    """Represents a single data series in a chart.

    Columns are referenced by their stable id (``*_column_id``); the
    ``*_column`` name fields are a resolution fallback for legacy/externally
    edited data and a display hint, never the authoritative reference.
    Type-specific data (error-bar columns/styling, vector U/V/magnitude
    columns, marker styling) lives on ``style`` instead of here -- this
    class only holds fields every series type needs regardless of its
    own type. Resolve a live name with
    :func:`pandaplot.models.project.items.chart.resolve_series_column`.
    """
    dataset_id: str
    x_column_id: str = ""
    y_column_id: str = ""
    x_column: str = ""
    y_column: str = ""
    label: str = ""
    visible: bool = True
    y_axis: YAxis = YAxis.PRIMARY
    alpha: float = 1.0
    series_type: SeriesType = SeriesType.LINE
    style: SeriesStyleBase | None = None
    # Set only for SeriesType.FIT: a fit's curve is computed once (curve_fit
    # or manual entry) and stored as a snapshot rather than re-read from
    # dataset_id/y_column_id like every other series type. None for every
    # other type. compare=False: a numpy array's `==` returns an array, not
    # a bool, which would break dataclass equality (list.index()/`in`/
    # assert-equality all use __eq__) the instant any DataSeries carries one.
    precomputed_x_data: np.ndarray | None = field(default=None, compare=False)
    precomputed_y_data: np.ndarray | None = field(default=None, compare=False)

    def __deepcopy__(self, memo: dict) -> "DataSeries":
        """Deep copy that shares `precomputed_x_data`/`precomputed_y_data`.

        A fit's curve snapshot is only ever replaced wholesale, never mutated
        in place, and chart snapshots/undo deep-copy every series often --
        copying large arrays each time is pure overhead."""
        clone = copy.copy(self)
        for f in fields(self):
            value = getattr(self, f.name)
            if not isinstance(value, np.ndarray):
                setattr(clone, f.name, copy.deepcopy(value, memo))
        return clone

    def __post_init__(self):
        if isinstance(self.y_axis, str):
            try:
                self.y_axis = YAxis(self.y_axis)
            except ValueError:
                self.y_axis = YAxis.PRIMARY
        if isinstance(self.series_type, str):
            self.series_type = SeriesType(self.series_type)
        expected_style_cls = SERIES_TYPE_SPECS[self.series_type].style_cls
        if self.style is None:
            self.style = expected_style_cls()
        elif type(self.style) is not expected_style_cls:
            # An explicitly-passed style that doesn't match series_type's
            # own registered class is not just cosmetically wrong: the
            # renderer dispatches on series_type and will read fields the
            # mismatched style class doesn't declare, and a save/reload
            # round-trip is guaranteed to fail (_series_style_from_dict
            # rebuilds the class series_type says it should be, from
            # fields that belong to a different one). Catch it here,
            # at construction, rather than downstream as a render crash
            # or a corrupted save.
            raise ValueError(
                f"DataSeries.style must be a {expected_style_cls.__name__} "
                f"for series_type={self.series_type.value!r}, "
                f"got {type(self.style).__name__}"
            )

    @property
    def has_error_data(self) -> bool:
        """Whether this series' style carries a configured error-bar
        column -- only meaningful for style classes with an error_bars
        field (LineSeriesStyle/ScatterSeriesStyle/BarSeriesStyle); any
        other style class (HistSeriesStyle/VectorSeriesStyle) has none,
        so this is always False for those."""
        error_bars = getattr(self.style, "error_bars", None)
        return error_bars is not None and error_bars.has_error_data

    @property
    def has_twin_y_column(self) -> bool:
        """Whether this series' style carries a twin Y column (#402) -- a
        second value column drawn on the Y axis opposite `y_axis`. Only
        LineSeriesStyle/ScatterSeriesStyle declare one, so this is always
        False for every other style class."""
        return bool(getattr(self.style, "twin_y_column_id", "") or getattr(self.style, "twin_y_column", ""))

    @property
    def twin_y_axis(self) -> YAxis | None:
        """The axis the twin Y column plots on (always the one opposite
        `y_axis`), or None when the series has no twin Y column."""
        if not self.has_twin_y_column:
            return None
        return YAxis.PRIMARY if self.y_axis == YAxis.SECONDARY else YAxis.SECONDARY

    @property
    def uses_secondary_y_axis(self) -> bool:
        """Whether anything this series draws needs the secondary Y axis:
        its own values (`y_axis`) or its twin Y column. The single check
        behind every "does this chart need Y2?" decision."""
        return self.y_axis == YAxis.SECONDARY or self.twin_y_axis == YAxis.SECONDARY

    @property
    def is_fit(self) -> bool:
        """Whether this series is a SeriesType.FIT snapshot rather than a
        live-column series. Single source of truth for the `series_type ==
        SeriesType.FIT` check scattered across commands/GUI code."""
        return self.series_type == SeriesType.FIT


def _series_style_from_dict(series_type: SeriesType, style_dict: dict[str, Any]) -> SeriesStyleBase:
    """Reconstruct a series' ``style`` from its serialized dict.

    ``dataclasses.asdict()`` flattens nested dataclasses (``marker``,
    ``error_bars``) into plain nested dicts on the way out; reconstructing
    the style class from that dict via ``style_cls(**style_dict)`` does NOT
    reverse that automatically -- dataclasses don't auto-build nested
    dataclasses from plain dicts the way ``asdict()`` auto-flattens them.
    So any ``marker``/``error_bars`` key needs to be rebuilt into its own
    dataclass instance first.
    """
    style_dict = dict(style_dict)
    if "marker" in style_dict and isinstance(style_dict["marker"], dict):
        style_dict["marker"] = MarkerStyle(**style_dict["marker"])
    if "error_bars" in style_dict and isinstance(style_dict["error_bars"], dict):
        style_dict["error_bars"] = ErrorBarConfig(**style_dict["error_bars"])
    if style_dict.get("confidence_lower") is not None:
        style_dict["confidence_lower"] = np.array(style_dict["confidence_lower"])
    if style_dict.get("confidence_upper") is not None:
        style_dict["confidence_upper"] = np.array(style_dict["confidence_upper"])
    if "fill_sections" in style_dict:
        style_dict["fill_sections"] = [tuple(section) for section in style_dict["fill_sections"]]
    return SERIES_TYPE_SPECS[series_type].style_cls(**style_dict)


class Chart(Item):
    """
    Represents a chart item in the project.
    
    A chart contains visualization configuration and references to datasets.
    It's part of the hierarchical project structure.
    Supports multiple data series from different datasets.
    """

    def __init__(self, id: str | None = None, name: str = "",
                 chart_type: "str | ChartType" = ChartType.LINE):
        # Call parent constructor with CHART item type
        super().__init__(id, name)

        # Set chart-specific attributes
        self.chart_type: ChartType = ChartType(chart_type)
        self.data_series: list[DataSeries] = []
        self.config: ChartConfig = ChartConfig()
        self.style: ChartStyle = ChartStyle()

        # Initialize default configuration
        self._init_default_config()

    def _init_default_config(self) -> None:
        """Apply default chart-level config/style -- called once from
        __init__. from_dict() always constructs via __init__ first (so this
        always runs) and then overlays any persisted config/style on top via
        `chart.config.update(...)`/`chart.style.update(...)`, which -- for a
        saved chart carrying no config/style at all -- is a no-op, leaving
        these defaults in place; there is no separate "empty config" branch.

        Chart-level fields (title, legend, grid globals, colormap, figure
        size/dpi/background, ...) get real dataclass defaults on
        `ChartConfig`/`ChartStyle`; per-axis fields (label, min/max, ticks,
        colors, fonts, ...) get theirs from `AxisConfig`, nested on
        `ChartConfig.x`/`.y`/`.y2`/`.z` with the correct per-axis defaults
        already baked in (e.g. `y.side="left"`, `y2.side="right"`) -- see
        #146.
        """
        self.config = ChartConfig(title=self.name)
        self.style = ChartStyle()

    def retype_series(self, index: int, series_type: "str | SeriesType") -> None:
        """Retype a single series to `series_type`, rebuilding its `.style`
        for the new type while carrying over its base color and any
        `marker`/`error_bars` sub-objects the new style class also supports,
        so a retype doesn't silently discard already-configured marker
        styling or error bars. Shared by `set_chart_type`'s bulk retype of
        every series a chart-type change disallows, and by explicit
        single-series retypes from a per-series UI control.

        Deliberately does NOT add a line when retyping Scatter -> Line: Line
        -> Scatter drops the line out of necessity (ScatterSeriesStyle has
        no line concept), but adding one back on the reverse retype would be
        an unrequested rendering change -- left as an explicit follow-up
        style edit instead.

        A FIT series is never retyped, in either direction: its
        `precomputed_x_data`/`precomputed_y_data` snapshot has no equivalent
        in any other series type, so retyping it away would silently orphan
        that data (resolve_series_data would keep rendering the frozen fit
        curve under the new type's style, since it checks precomputed data
        before series_type). Retyping *to* FIT via this generic path would
        likewise produce a FIT series with no curve data at all. Both are
        explicitly out of scope (#304's non-goals) -- this is a no-op, not
        an error, so a caller that reaches this without itself excluding
        FIT (e.g. a stale/mis-populated UI control) fails safe instead of
        corrupting the series.
        """
        series = self.data_series[index]
        new_type = SeriesType(series_type)
        if series.series_type == new_type:
            return
        if series.is_fit or new_type == SeriesType.FIT:
            return
        old_style = series.style
        base_color = (
            getattr(old_style, "vector_color", None)
            or getattr(old_style, "color", None)
            or "#1f77b4"
        )
        style_cls = SERIES_TYPE_SPECS[new_type].style_cls
        series.series_type = new_type
        new_style = style_cls()
        if hasattr(new_style, "vector_color"):
            new_style.vector_color = base_color
        elif hasattr(new_style, "color"):
            # ColormapSeriesStyle/HeatmapSeriesStyle have no flat `color`
            # field (color comes from marker/z-data instead), so leave
            # them at their own default rather than crash on an unknown
            # constructor kwarg.
            new_style.color = base_color
        if hasattr(old_style, "marker") and hasattr(new_style, "marker"):
            new_style.marker = copy.deepcopy(old_style.marker)
        if hasattr(old_style, "error_bars") and hasattr(new_style, "error_bars"):
            new_style.error_bars = copy.deepcopy(old_style.error_bars)
        # Colormap <-> Heatmap both require a Z column, and Vector <-> Vector3D
        # share U/V (plus magnitude) -- retyping between them must not force
        # the user to re-pick the same columns.
        # Line <-> Scatter both take a twin Y column (#402).
        for role in ("z", "u", "v", "w", "magnitude", "twin_y"):
            if hasattr(old_style, f"{role}_column_id") and hasattr(new_style, f"{role}_column_id"):
                setattr(new_style, f"{role}_column_id", getattr(old_style, f"{role}_column_id"))
                setattr(new_style, f"{role}_column", getattr(old_style, f"{role}_column", ""))
        # Value labels (#125): carry over show_value_labels plus whichever
        # of the mode/arrow/offset/color/background fields the new style
        # class also declares -- Line/Scatter share the full set, Bar only
        # the color/background/alpha subset (see BarSeriesStyle), so this
        # loop naturally carries over exactly the overlap instead of
        # needing a per-pair-of-types list.
        for field_name in (
            "show_value_labels", "value_label_mode", "value_label_show_arrow",
            "value_label_offset_x", "value_label_offset_y", "value_label_text_color",
            "value_label_bg_color", "value_label_bg_alpha",
            "value_label_subset_mode",
            # Leader-line styling (#504), shared by Line and Scatter.
            "value_label_arrow_style", "value_label_arrow_color",
            "value_label_arrow_width", "value_label_arrow_line_style",
            # Area fill: Line/Scatter share the full FillStyleFields set.
            "fill_enabled", "fill_color", "fill_alpha", "fill_orientation", "fill_base",
            "fill_to_index", "fill_range_enabled", "fill_sections",
            # Density <-> Line share the curve's line style and width.
            "line_style", "line_width",
            # Line <-> Scatter share the twin Y trace's color (#402).
            "twin_y_color",
        ):
            if hasattr(old_style, field_name) and hasattr(new_style, field_name):
                value = getattr(old_style, field_name)
                if field_name == "fill_sections":
                    value = list(value)
                setattr(new_style, field_name, value)
        # Sibling boxes share one set of numbered X slots and named ticks on
        # the primary axes, so a Box series can never sit on Y2 -- and the
        # UI offers no way to move it back once retyped.
        if new_type == SeriesType.BOX:
            series.y_axis = YAxis.PRIMARY
        series.style = new_style
        self.update_modified_time()

    def set_chart_type(self, chart_type: "str | ChartType") -> None:
        """Set the chart type, retyping only series not allowed under it.

        The renderer dispatches and expects style fields based on each
        series' own `series_type`, so a series only needs retyping when its
        current type falls outside the new chart type's
        `allowed_series_types` (e.g. a HIST series can't stay once the chart
        becomes "line", whose spec only allows {LINE, SCATTER}). A series
        already allowed under the new type (e.g. LINE on a "vector" chart,
        which allows {VECTOR, LINE}) is left untouched -- mixed series types
        are legitimate. Retyped series become the new type's own
        `default_series_type`, via `retype_series`.

        FIT-type series are always skipped here. No chart type lists
        SeriesType.FIT in its `allowed_series_types` (see ChartTypeSpec), so
        without this skip every fit would be force-retyped away -- and a
        fit's `precomputed_x_data`/`precomputed_y_data` snapshot has no
        equivalent in any other series type, so that would silently destroy
        fit_type/fit_params/fit_stats/confidence bands. This matches pre-#304
        behavior, where `fit_data` was a separate list `set_chart_type`
        never touched. A fit can therefore stay on a chart type that can't
        create fits (allows_fit=False) -- that's the intended,
        minimally-destructive outcome, not a bug.
        """
        new_type = ChartType(chart_type)
        if new_type == self.chart_type:
            return
        self.chart_type = new_type
        spec = CHART_TYPE_SPECS[new_type]
        for index, series in enumerate(self.data_series):
            if series.is_fit:
                continue
            if series.series_type not in spec.allowed_series_types:
                self.retype_series(index, spec.default_series_type)
        self.update_modified_time()

    def add_data_series(self, dataset_id: str, x_column_id: str = "",
                       y_column_id: str = "", label: str = "", **kwargs) -> DataSeries:
        """Add a new data series to the chart.

        Columns are referenced by their stable ids (``x_column_id`` /
        ``y_column_id``); error/vector column ids arrive nested inside a
        ``style=`` argument, not as flat ``kwargs``. This model holds no
        :class:`Dataset` reference -- the caller resolves names to ids, and
        the renderer resolves ids back to live names via
        :func:`resolve_series_column`.

        ``series_type`` defaults to this chart's own type when not passed
        explicitly, so a series added to e.g. a vector chart doesn't
        silently land on SeriesType.LINE -- mixed series types are legitimate
        (see :class:`ChartTypeSpec`.allowed_series_types), but the default
        should still match the chart it's being added to.
        """
        kwargs.setdefault("series_type", SeriesType(self.chart_type))
        series = DataSeries(
            dataset_id=dataset_id,
            x_column_id=x_column_id,
            y_column_id=y_column_id,
            label=label,
            **kwargs
        )
        self.data_series.append(series)
        self.update_modified_time()
        return series

    def remove_data_series(self, index: int) -> bool:
        """Remove a data series by index, remapping every remaining series'
        `fill_to_index` so fills keep their target (a fill that pointed at
        the removed series falls back to the baseline)."""
        if 0 <= index < len(self.data_series):
            del self.data_series[index]
            self._remap_fill_targets(lambda target: -1 if target == index else (target - 1 if target > index else target))
            self.update_modified_time()
            return True
        return False

    def move_data_series(self, from_index: int, to_index: int) -> bool:
        """Move the data series at `from_index` to `to_index`, shifting the
        others to make room.

        Series later in `data_series` draw on top of earlier ones -- the
        chart editor's render loop plots them in list order, and matplotlib
        draws each artist over whatever it already added -- so this list
        order *is* the z-index, and moving an entry here is how a series is
        brought to front/back relative to the others (#189). Every series'
        `fill_to_index` is remapped by the same permutation, so fills follow
        their target series.
        """
        if not (0 <= from_index < len(self.data_series)) or not (0 <= to_index < len(self.data_series)):
            return False
        order = list(range(len(self.data_series)))
        order.insert(to_index, order.pop(from_index))
        new_position = {old: new for new, old in enumerate(order)}
        series = self.data_series.pop(from_index)
        self.data_series.insert(to_index, series)
        self._remap_fill_targets(lambda target: new_position.get(target, -1))
        self.update_modified_time()
        return True

    def _remap_fill_targets(self, new_index_of: Callable[[int], int]) -> None:
        """Rewrite every series' `fill_to_index` after `data_series` changed
        shape, so each fill keeps pointing at the same *series* rather than
        whichever one now sits at the old position. `new_index_of` maps an
        old position to its new one, or -1 (fill to the baseline) when that
        series is gone. Only styles with a fill target (LineSeriesStyle)
        carry the field; -1 already means "baseline" and stays as is."""
        for series in self.data_series:
            target = getattr(series.style, "fill_to_index", -1)
            if target >= 0:
                series.style.fill_to_index = new_index_of(target)

    def fill_targets(self) -> list[int | None]:
        """Each series' `fill_to_index` by position (None for a style with
        no fill target). Undo paths snapshot this before removing series and
        hand it back to `restore_fill_targets` once the list is restored to
        the same shape -- a forward removal clears references to the removed
        series, which remapping alone can't bring back."""
        return [getattr(series.style, "fill_to_index", None) for series in self.data_series]

    def restore_fill_targets(self, targets: list[int | None]) -> None:
        """Write back a `fill_targets()` snapshot by position. A no-op when
        the list has a different length than `data_series` (the snapshot
        doesn't describe this list)."""
        if len(targets) != len(self.data_series):
            return
        for series, target in zip(self.data_series, targets, strict=True):
            if target is not None and hasattr(series.style, "fill_to_index"):
                series.style.fill_to_index = target

    def update_data_series(self, index: int, **kwargs) -> bool:
        """Update a data series by index."""
        if 0 <= index < len(self.data_series):
            series = self.data_series[index]
            for key, value in kwargs.items():
                if hasattr(series, key):
                    setattr(series, key, value)
            self.update_modified_time()
            return True
        return False

    def get_data_series(self, index: int) -> DataSeries | None:
        """Get a data series by index."""
        if 0 <= index < len(self.data_series):
            return self.data_series[index]
        return None

    def get_all_datasets(self) -> list[str]:
        """Get all unique dataset IDs used in this chart."""
        return list({series.dataset_id for series in self.data_series})

    def referenced_item_ids(self) -> set | None:
        """Dataset ids referenced by any data series, including FIT-type
        ones (fit_data is a filtered view of data_series post-#304, so its
        dataset ids -- via DataSeries.dataset_id, holding each fit's
        source_dataset_id -- are already covered by data_series; see
        _strip_references for why FIT-type entries are never actually
        stripped despite counting toward this set)."""
        if not self.data_series:
            return None
        return {series.dataset_id for series in self.data_series}

    def _strip_references(self, removed_ids: set) -> Any:
        """Drop data series referencing a removed dataset. fit_data is
        deliberately left alone even though it counts toward
        referenced_item_ids(): a fit renders from its own stored
        x_data/y_data arrays, not a live dataset lookup, so it stays valid
        (just no longer re-fittable) after its source dataset is gone.

        Returns None (a real no-op, no snapshot/modified-time bump/event)
        when removed_ids only overlapped via fit_data -- referenced_item_ids()
        includes fit_data for relevance detection, but if no data_series
        actually gets dropped here, nothing about this chart changed."""
        kept = [
            index for index, series in enumerate(self.data_series)
            if series.is_fit or series.dataset_id not in removed_ids
        ]
        if len(kept) == len(self.data_series):
            return None
        snapshot = snapshot_chart_state(self)
        new_position = {old: new for new, old in enumerate(kept)}
        self.data_series = [self.data_series[index] for index in kept]
        self._remap_fill_targets(lambda target: new_position.get(target, -1))
        self.update_modified_time()
        return snapshot

    def restore_removed_items_snapshot(self, snapshot: Any) -> None:
        """Undo _strip_references via the chart-state snapshot it returned."""
        restore_chart_state(self, snapshot)

    def dependency_update_event(self) -> tuple | None:
        """Event DeleteItemCommand should emit after this chart's series
        are stripped or restored. Carrying the chart marks it as a command's
        change, so the panels reload their controls."""
        return ChartEvents.CHART_UPDATED, ChartUpdatedData(chart_id=self.id, chart=self).to_dict()

    def add_fit_series(self, source_dataset_id: str, x_data: np.ndarray, y_data: np.ndarray,
                        label: str, style: FitStyle, *, source_x_column_id: str = "",
                        source_y_column_id: str = "", source_x_column: str = "",
                        source_y_column: str = "", y_axis: "YAxis | str" = YAxis.PRIMARY,
                        visible: bool = True, alpha: float = 1.0) -> DataSeries:
        """Add a fit as a SeriesType.FIT data series (#304).

        `source_dataset_id`/`source_x_column_id`/`source_y_column_id` map onto
        DataSeries's generic dataset_id/x_column_id/y_column_id fields --
        for a FIT series these mean "source columns the fit was computed
        from" rather than a live column reference (resolve_series_data
        short-circuits to precomputed_x_data/precomputed_y_data instead of
        reading them), kept only for re-fit and column-rename tracking.

        Raises:
            ValueError: if this chart's type doesn't allow fits
                (``ChartTypeSpec.allows_fit`` is False).
        """
        if not self.allows_fit:
            # A fit's renderer draws a 2-D curve (and band) on a plain Axes;
            # a 3-D chart's mplot3d axes reject the band call outright, and
            # Colormap/Heatmap don't take fits by design. An existing fit may
            # still *stay* on such a chart after a chart-type switch (see
            # Chart.set_chart_type) -- it just can't be created there.
            display_name = CHART_TYPE_SPECS[self.chart_type].display_name
            raise UserFacingError(f"Fits aren't available on {display_name} charts.")
        return self.add_data_series(
            dataset_id=source_dataset_id,
            x_column_id=source_x_column_id, y_column_id=source_y_column_id,
            x_column=source_x_column, y_column=source_y_column,
            label=label, visible=visible, y_axis=y_axis, alpha=alpha,
            series_type=SeriesType.FIT, style=style,
            precomputed_x_data=x_data, precomputed_y_data=y_data,
        )

    @property
    def allows_fit(self) -> bool:
        """Whether this chart's current chart_type permits creating a new
        FIT series (``ChartTypeSpec.allows_fit``). An existing fit may
        still *stay* on a chart type for which this is False (see
        set_chart_type's docstring) -- this only governs creation."""
        return CHART_TYPE_SPECS[self.chart_type].allows_fit

    @property
    def supports_swap_axes(self) -> bool:
        """Whether this chart's type can ever be swapped (see
        :meth:`swap_axes_blocker` for the per-chart reasons it may not be
        right now). Used to hide the swap action on other chart types."""
        return self.chart_type in SWAPPABLE_CHART_TYPES

    def swap_axes_blocker(self) -> str | None:
        """Why :meth:`swap_axes` can't run on this chart, or None if it can.

        Only Line/Scatter/Vector charts whose every series is a Line,
        Scatter, Vector or Fit series on the primary Y axis (and without a twin
        Y column, which plots on the secondary one) qualify. Every
        non-fit series also needs explicit X and Y columns.
        """
        if not self.supports_swap_axes:
            display_name = CHART_TYPE_SPECS[self.chart_type].display_name
            return f"X and Y can't be swapped on {display_name} charts."
        if not self.data_series:
            return "Add a data series before swapping X and Y."
        for series in self.data_series:
            if series.series_type not in _SWAPPABLE_SERIES_TYPES:
                return "X and Y can only be swapped when every series is a Line, Scatter, Vector or Fit series."
            if series.uses_secondary_y_axis:
                return "X and Y can't be swapped while a series uses the secondary Y axis."
            if series.is_fit:
                continue
            if not (series.x_column_id or series.x_column):
                return "X and Y can't be swapped while a series plots against the row index."
            if not (series.y_column_id or series.y_column):
                return "X and Y can't be swapped while a series has no Y column."
        return None

    def swap_axes(self) -> None:
        """Swap the X and Y axes (#266): every series' X and Y columns,
        their error-bar columns, fill orientation and value-label settings,
        a vector series' U and V components, a fit's stored curve and
        confidence band, plus each axis's title, scale, range and ticks.

        A fit keeps its equation and parameters, which still describe the
        original y = f(x); only the plotted curve is mirrored. Partial-fill
        ranges (``fill_sections``) are data-point indices and are left as
        they are, so they still cover the same points.

        Applying it twice restores the original chart exactly.

        Raises:
            ValueError: if :meth:`swap_axes_blocker` reports a reason.
        """
        blocker = self.swap_axes_blocker()
        if blocker is not None:
            raise UserFacingError(blocker)
        for series in self.data_series:
            _swap_attrs(series, "x_column_id", series, "y_column_id")
            _swap_attrs(series, "x_column", series, "y_column")
            if series.is_fit:
                _swap_attrs(series, "precomputed_x_data", series, "precomputed_y_data")
            style = series.style
            if hasattr(style, "value_label_offset_x"):
                _swap_attrs(style, "value_label_offset_x", style, "value_label_offset_y")
                style.value_label_mode = _FLIPPED_VALUE_LABEL_MODE.get(style.value_label_mode, style.value_label_mode)
            if hasattr(style, "fill_orientation"):
                style.fill_orientation = _FLIPPED_FILL_ORIENTATION.get(style.fill_orientation, style.fill_orientation)
            if hasattr(style, "band_orientation"):
                style.band_orientation = _FLIPPED_FILL_ORIENTATION.get(style.band_orientation, style.band_orientation)
            if hasattr(style, "u_column_id"):
                _swap_attrs(style, "u_column_id", style, "v_column_id")
                _swap_attrs(style, "u_column", style, "v_column")
            error_bars = getattr(style, "error_bars", None)
            if error_bars is not None:
                for first, second in _SWAPPED_ERROR_BAR_FIELD_PAIRS:
                    _swap_attrs(error_bars, first, error_bars, second)
        for field_name in _SWAPPED_AXIS_FIELDS:
            _swap_attrs(self.config.x, field_name, self.config.y, field_name)
        self.update_modified_time()

    def update_config(self, config_updates: dict[str, Any]) -> None:
        """Update chart configuration."""
        self.config.update(config_updates)
        self.update_modified_time()

    def update_style(self, style_updates: dict[str, Any]) -> None:
        """Update chart style."""
        self.style.update(style_updates)
        self.update_modified_time()

    def set_labels(self, title: str | None = None, x_label: str | None = None,
                  y_label: str | None = None) -> None:
        """Set chart labels."""
        if title is not None:
            self.config.title = title
            # Also update the item name if different
            if title != self.name:
                self.name = title
        if x_label is not None:
            self.config.x.label = x_label
        if y_label is not None:
            self.config.y.label = y_label
        self.update_modified_time()

    def get_config_summary(self) -> dict[str, Any]:
        """Get a summary of the chart configuration."""
        return {
            "chart_type": self.chart_type,
            "data_series_count": len(self.data_series),
            "datasets": self.get_all_datasets(),
            "title": self.config.title,
            "has_legend": self.config.show_legend,
            "has_grid": self.config.x.show_grid or self.config.y.show_grid
        }

    def search_chart(self, query: str, project: Any = None) -> bool:
        """Search for a query string in the chart name or configuration.

        Series columns are referenced by id; pass ``project`` to resolve each
        series' column ids to their current names so the search matches on live
        column names (falls back to any stored legacy name when ``project`` is
        omitted or a column can't be resolved).
        """
        query_lower = query.lower()

        # Search in name and title
        if (query_lower in self.name.lower() or
            query_lower in self.config.title.lower()):
            return True

        # Search in chart type
        if query_lower in self.chart_type.lower():
            return True

        # Search in data series columns and labels
        for series in self.data_series:
            dataset = project.find_item(series.dataset_id) if project else None
            x_name = resolve_series_column(dataset, series.x_column_id, series.x_column) or ""
            y_name = resolve_series_column(dataset, series.y_column_id, series.y_column) or ""
            twin_y_name = resolve_series_column(
                dataset, getattr(series.style, "twin_y_column_id", ""), getattr(series.style, "twin_y_column", "")) or ""
            if (query_lower in x_name.lower() or
                query_lower in y_name.lower() or
                query_lower in twin_y_name.lower() or
                query_lower in series.label.lower() or
                query_lower in series.dataset_id.lower()):
                return True

        return False

    def to_dict(self) -> dict[str, Any]:
        """Convert chart to dictionary for serialization."""
        data = super().to_dict()
        series_dicts = []
        for series in self.data_series:
            style_dict = asdict(series.style) if series.style is not None else None
            if style_dict is not None:
                # asdict() doesn't know about JSON serializability -- any
                # ndarray-valued style field (e.g. FitStyle's
                # confidence_lower/confidence_upper) needs converting to a
                # plain list here, or json.dumps() (ChartDataManager.save)
                # raises TypeError. Generic over all style fields so any
                # future ndarray-valued field is covered too, not just
                # today's two.
                for key, value in style_dict.items():
                    if isinstance(value, np.ndarray):
                        style_dict[key] = value.tolist()
            series_dict = {
                "dataset_id": series.dataset_id,
                "x_column": series.x_column,
                "y_column": series.y_column,
                "x_column_id": series.x_column_id,
                "y_column_id": series.y_column_id,
                "label": series.label,
                "visible": series.visible,
                "y_axis": series.y_axis,
                "alpha": series.alpha,
                "series_type": series.series_type.value,
                "style": style_dict,
            }
            if series.precomputed_x_data is not None:
                series_dict["precomputed_x_data"] = series.precomputed_x_data.tolist()
            if series.precomputed_y_data is not None:
                series_dict["precomputed_y_data"] = series.precomputed_y_data.tolist()
            series_dicts.append(series_dict)
        data.update({
            "chart_type": self.chart_type,
            "data_series": series_dicts,
            "config": self.config.to_dict(),
            "style": self.style.to_dict()
        })
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Chart":
        """Create chart from dictionary."""
        chart = cls(
            id=data.get("id"),
            name=data.get("name", ""),
            chart_type=data.get("chart_type", "line")
        )

        # Set inherited attributes
        chart.parent_id = data.get("parent_id")
        chart.created_at = data.get("created_at", datetime.now().isoformat())  # noqa: DTZ005 -- local-time display bookkeeping, never compared across timezones
        chart.modified_at = data.get("modified_at", chart.created_at)
        chart.metadata = data.get("metadata", {})

        # Set chart-specific attributes, merging persisted values over the
        # defaults so older saved charts still get any newly added keys
        chart.config.update(data.get("config", {}))
        chart.style.update(data.get("style", {}))

        # Load data series (FIT-type entries included -- see #304)
        series_data = data.get("data_series", [])
        for index, series_dict in enumerate(series_data):
            if not series_dict.get("dataset_id"):
                logging.getLogger(cls.__name__).warning(
                    "Skipping series %d of chart '%s': saved data has no dataset_id", index, chart.name)
                continue
            series_type = SeriesType(series_dict.get("series_type", chart.chart_type))
            style_dict = series_dict.get("style")
            style = _series_style_from_dict(series_type, style_dict) if style_dict is not None else None
            precomputed_x = series_dict.get("precomputed_x_data")
            precomputed_y = series_dict.get("precomputed_y_data")
            series = DataSeries(
                dataset_id=series_dict["dataset_id"],
                x_column=series_dict.get("x_column", ""),
                y_column=series_dict.get("y_column", ""),
                x_column_id=series_dict.get("x_column_id", ""),
                y_column_id=series_dict.get("y_column_id", ""),
                label=series_dict.get("label", ""),
                visible=series_dict.get("visible", True),
                y_axis=series_dict.get("y_axis", "primary"),
                alpha=series_dict.get("alpha", 1.0),
                series_type=series_type,
                style=style,
                precomputed_x_data=np.array(precomputed_x) if precomputed_x is not None else None,
                precomputed_y_data=np.array(precomputed_y) if precomputed_y is not None else None,
            )
            chart.data_series.append(series)

        return chart


def resolve_series_column(dataset: Any, column_id: str,
                          fallback_name: str) -> str | None:
    """Resolve a column reference to its current DataFrame name.

    Prefers the stable ``column_id`` (via the dataset's id->name registry) so a
    renamed column keeps resolving without any series update; falls back to the
    stored name for legacy files or data edited outside the app. Returns None
    when neither resolves (a genuinely missing column). An empty ``fallback_name``
    stays empty (e.g. "no x column" means plot against the index).
    """
    if dataset is not None and column_id:
        name = dataset.column_name(column_id)
        if name is not None:
            return name
    return fallback_name or None


def resolve_numeric_column(dataset: Any, column_id: str) -> np.ndarray | None:
    """Resolve a column id to a JSON-safe numeric numpy array snapshot.

    Used for fit data (a FIT-type DataSeries's precomputed_x_data/
    precomputed_y_data and its style's confidence_lower/confidence_upper),
    which is always treated as purely numeric -- unlike a live DataSeries
    reference. Non-numeric values coerce to NaN
    (pandas.to_numeric(errors="coerce")) rather than raising, and the
    dtype is always JSON-serializable, since Chart.to_dict() generically
    converts any ndarray-valued field of a series' style dict (including
    a fit's confidence_lower/confidence_upper) to a plain list via
    .tolist() before json.dumps() runs during project save, with no
    custom encoder (a non-numeric dtype like datetime64 would otherwise
    fail that save -- and since ProjectDataManager.save() truncates the
    project's zip before writing, a failed save can destroy the
    previously-saved project file). Returns None if the column can't be
    resolved at all (missing dataset, unknown id, or the id resolves to
    a name no longer present in the DataFrame) -- also None when every
    value coerces to NaN (e.g. a genuinely non-numeric string/categorical
    column): a column that resolves but has no usable numeric data at
    all is treated the same as an unresolvable one, so callers don't
    silently build/update a fit whose curve is entirely NaN with no
    feedback that anything went wrong. A column with only SOME
    unconvertible values still returns normally (NaN mixed with real
    data), only a wholly-unusable column is rejected.
    """
    if dataset is None or not column_id:
        return None
    name = resolve_series_column(dataset, column_id, "")
    if not name or dataset.data is None or name not in dataset.data.columns:
        return None
    array = pd.to_numeric(dataset.data[name], errors="coerce").to_numpy(copy=True)
    if array.size > 0 and np.issubdtype(array.dtype, np.floating) and np.all(np.isnan(array)):
        return None
    return array


def resolve_manual_fit_source_data(
    dataset: Any,
    x_column_id: str,
    y_column_id: str,
    confidence_lower_column_id: str = "",
    confidence_upper_column_id: str = "",
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None] | None:
    """Resolve X, Y, and optional confidence-lower/confidence-upper columns for a manual fit.

    Returns a 4-tuple of numpy arrays (x_data, y_data, confidence_lower, confidence_upper)
    if all required (and any specified non-empty confidence) columns resolve to numeric data,
    or None if any resolution fails (all-or-nothing validation). An empty confidence column ID
    is valid and resolves to None for that array.
    """
    x_data = resolve_numeric_column(dataset, x_column_id)
    y_data = resolve_numeric_column(dataset, y_column_id)
    if dataset is None or x_data is None or y_data is None:
        return None

    confidence_lower = None
    if confidence_lower_column_id:
        confidence_lower = resolve_numeric_column(dataset, confidence_lower_column_id)
        if confidence_lower is None:
            return None

    confidence_upper = None
    if confidence_upper_column_id:
        confidence_upper = resolve_numeric_column(dataset, confidence_upper_column_id)
        if confidence_upper is None:
            return None

    return x_data, y_data, confidence_lower, confidence_upper


def assign_series_column_ids(series: "DataSeries", dataset: Any) -> None:
    """Fill a series' ``*_column_id`` fields from its name fields via ``dataset``.

    Called at series write sites and by ``cross_item/column_ids.py``'s
    post-load backfill (once items are constructed objects) -- the per-item
    chart migration itself never calls this, since it's a pure dict
    transform. A name that resolves to a column gets that column's id; an
    unresolved name leaves the existing id untouched.

    Error and vector column pairs live nested on ``series.style``
    (``error_bars`` / a ``VectorSeriesStyle`` instance) rather than directly
    on ``series``, so each nested target is resolved separately.
    """
    if dataset is None:
        return
    pairs = [
        ("x_column", "x_column_id"),
        ("y_column", "y_column_id"),
    ]
    for name_field, id_field in pairs:
        name = getattr(series, name_field, "")
        if name:
            cid = dataset.column_id(name)
            if cid is not None:
                setattr(series, id_field, cid)

    error_bars = getattr(series.style, "error_bars", None)
    if error_bars is not None:
        for name_field, id_field in (
            ("x_error_column", "x_error_column_id"),
            ("y_error_column", "y_error_column_id"),
            ("x_error_minus_column", "x_error_minus_column_id"),
            ("y_error_minus_column", "y_error_minus_column_id"),
        ):
            name = getattr(error_bars, name_field, "")
            if name:
                cid = dataset.column_id(name)
                if cid is not None:
                    setattr(error_bars, id_field, cid)

    for role in ("u", "v", "w", "magnitude", "label", "twin_y"):
        id_field = f"{role}_column_id"
        name = getattr(series.style, f"{role}_column", "")
        if hasattr(series.style, id_field) and name:
            cid = dataset.column_id(name)
            if cid is not None:
                setattr(series.style, id_field, cid)

    if hasattr(series.style, "z_column_id") and not series.style.z_column_id and series.style.z_column:
        cid = dataset.column_id(series.style.z_column)
        if cid is not None:
            series.style.z_column_id = cid


def snapshot_chart_state(chart: "Chart") -> dict[str, Any]:
    """Capture the mutable chart state that the properties panel can change.

    FIT-type series are deep-copied as part of data_series like any other
    series (#304) -- a manually-converted fit's source dataset/columns and
    precomputed_x_data/precomputed_y_data are genuinely editable from the
    Data tab (#298 follow-up), not just its style/label, so undo
    needs to be able to revert those too.

    The chart's name is left out: only a rename command changes it, so
    restoring a snapshot must not bring an old name back.
    """
    return {
        "config": copy.deepcopy(chart.config),
        "style": copy.deepcopy(chart.style),
        "chart_type": chart.chart_type,
        "data_series": [copy.deepcopy(s) for s in chart.data_series],
    }


def chart_states_equal(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """Whether two `snapshot_chart_state()` results describe the same chart.

    Unlike `==`, this also compares the stored curve and confidence band of
    fits, which the dataclasses leave out of their equality: a fit can be read
    again from the same columns after their data changed.
    """
    return first == second and all(
        _same_array(getattr(owner_a, name), getattr(owner_b, name))
        for a, b in zip(first["data_series"], second["data_series"], strict=True)
        for owner_a, owner_b in ((a, b), (a.style, b.style))
        for name in ("precomputed_x_data", "precomputed_y_data", "confidence_lower", "confidence_upper")
        if hasattr(owner_a, name)
    )


def _same_array(first: np.ndarray | None, second: np.ndarray | None) -> bool:
    if first is second:
        return True
    if first is None or second is None:
        return False
    # equal_nan is not defined for every type an array can have.
    return np.array_equal(first, second) or (first.dtype.kind in "fc" and second.dtype.kind in "fc" and np.array_equal(first, second, equal_nan=True))


def set_unset_size(snapshot: dict[str, Any], *, width_cm: float | None, height_cm: float | None) -> None:
    """Put a size into a `snapshot_chart_state()` result that has none."""
    config: ChartConfig = snapshot["config"]
    if config.width_cm is None and config.height_cm is None:
        config.width_cm = width_cm
        config.height_cm = height_cm


def restore_chart_state(chart: "Chart", snapshot: dict[str, Any]) -> None:
    """Restore chart state captured by snapshot_chart_state."""
    chart.config = copy.deepcopy(snapshot["config"])
    chart.style = copy.deepcopy(snapshot["style"])
    chart.chart_type = snapshot["chart_type"]
    chart.data_series = [copy.deepcopy(s) for s in snapshot["data_series"]]
    chart.update_modified_time()

