import dataclasses
import logging
import time
import warnings
from contextlib import contextmanager
from dataclasses import dataclass
from typing import override

import numpy as np
from matplotlib.collections import PolyCollection
from matplotlib.legend_handler import HandlerTuple
from matplotlib.ticker import (
    AutoLocator,
    AutoMinorLocator,
    FuncFormatter,
    MaxNLocator,
    MultipleLocator,
    NullLocator,
    ScalarFormatter,
)
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QImage, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from pandaplot.commands.project.chart import AddSeriesFromDialogCommand
from pandaplot.commands.project.chart.swap_chart_axes_command import SwapChartAxesCommand
from pandaplot.commands.project.dataset.import_data_command import ImportDataCommand
from pandaplot.gui.components.common.empty_state_panel import EmptyStatePanel
from pandaplot.gui.components.common.icon_label import IconLabel
from pandaplot.gui.components.tabs.chart.chart_canvas import (
    ChartCanvas,
    cm_to_inches,
    fit_size_cm,
    run_with_mathtext_fallback,
)
from pandaplot.gui.components.tabs.chart.chart_error_bars import build_error_array
from pandaplot.gui.components.tabs.chart.chart_heatmap import resolve_color_limits
from pandaplot.gui.components.tabs.chart.series_data import SeriesData
from pandaplot.gui.components.tabs.chart.series_renderers import (
    SERIES_RENDERERS,
    SERIES_RENDERERS_OMITTING_HIDDEN,
    SERIES_RENDERERS_REPORTING_NO_DATA,
)
from pandaplot.gui.components.tabs.chart.series_renderers.box import BOX_POSITIONS_KEY, apply_box_ticks, box_numeric_values
from pandaplot.gui.components.tabs.chart.series_renderers.density import compute_density_curve
from pandaplot.gui.components.tabs.chart.series_renderers.fit import CONFIDENCE_BAND_GID
from pandaplot.gui.components.tabs.chart.series_renderers.hist import finite_numeric_values
from pandaplot.gui.components.tabs.chart.series_renderers.stacked_bar import BarStack, place_on_stack
from pandaplot.gui.core.widget_extension import PWidget
from pandaplot.gui.resources.themed_icons import DEFAULT_ICON_SIZE, ActionIcons, IconRole
from pandaplot.models.chart.chart_type_spec import CHART_TYPE_SPECS
from pandaplot.models.chart.error_bar_config import ErrorBarConfig
from pandaplot.models.chart.fit_style import FitStyle
from pandaplot.models.chart.series_style import DensitySeriesStyle, LineSeriesStyle
from pandaplot.models.chart.series_type import SeriesType
from pandaplot.models.chart.series_type_spec import SERIES_TYPE_SPECS
from pandaplot.models.events.event_data import ChartUpdatedData, SeriesSelectedData
from pandaplot.models.events.event_types import ChartEvents, ConfigEvents, ProjectEvents
from pandaplot.models.project.items.chart import Chart
from pandaplot.models.state.app_context import AppContext
from pandaplot.models.state.config import (
    MAX_CHART_HEIGHT_CM,
    MAX_CHART_WIDTH_CM,
    MIN_CHART_HEIGHT_CM,
    MIN_CHART_WIDTH_CM,
)
from pandaplot.services.config.config_manager import ConfigManager
from pandaplot.services.theme.theme_manager import ThemeManager

logger = logging.getLogger(__name__)


def apply_chart_title(
    axes,
    title: str,
    subtitle: str,
    title_font_size: float,
    subtitle_font_size: float,
    title_padding: float = 6.0,
    main_title_padding: float = 10.0,
    fig_height_inches: float | None = None,
    *,
    title_bold: bool = True,
    title_italic: bool = False,
    subtitle_bold: bool = False,
    subtitle_italic: bool = False,
    title_color: str = "#000000",
    subtitle_color: str = "#000000",
    title_font_family: str = "DejaVu Sans",
    subtitle_font_family: str = "DejaVu Sans",
) -> None:
    """Render the title (figure-level) and subtitle (axes-level) as two
    independent Matplotlib Text artists so each can have its own font size
    -- a single set_title() call cannot mix font sizes within one string.

    `title_padding` mirrors Axes.set_title's `pad` (points, rcParam
    `axes.titlepad` default 6.0). `main_title_padding` is also in points,
    but Figure.suptitle() has no `pad` -- it is positioned via `y` (a 0-1
    fraction of figure height), so the value is converted using
    `fig_height_inches`, which should be the figure's TARGET height (the
    one about to be applied via ChartCanvas.set_size()), not its current
    height, since resizing afterward with a different height would make
    the conversion wrong. Defaults to the figure's current height.

    An empty `title`/`subtitle` clears that artist's text instead of
    repositioning it, avoiding a stale reserved-looking gap."""
    fig = axes.figure

    if title:
        height = fig_height_inches if fig_height_inches is not None else fig.get_figheight()
        y = 1.0 - (main_title_padding / 72.0) / height if height else 0.98
        fig.suptitle(
            title, fontsize=title_font_size, y=y,
            fontweight="bold" if title_bold else "normal",
            fontstyle="italic" if title_italic else "normal",
            color=title_color,
            fontfamily=title_font_family,
        )
    elif fig._suptitle is not None:
        fig._suptitle.set_text("")

    axes.set_title(
        subtitle, fontsize=subtitle_font_size, pad=title_padding,
        fontweight="bold" if subtitle_bold else "normal",
        fontstyle="italic" if subtitle_italic else "normal",
        color=subtitle_color,
        fontfamily=subtitle_font_family,
    )


def resolve_chart_size(
    chart_width_cm, chart_height_cm, chart_dpi,
    default_width_cm: float, default_height_cm: float, default_dpi: int,
) -> tuple[float, float, int]:
    """Resolve effective (width_cm, height_cm, dpi), preferring per-chart
    overrides and falling back to the app-wide Settings defaults for any
    value left as None."""
    width = chart_width_cm if chart_width_cm is not None else default_width_cm
    height = chart_height_cm if chart_height_cm is not None else default_height_cm
    dpi = chart_dpi if chart_dpi is not None else default_dpi
    return width, height, dpi


def apply_axis_ticks(
    axis, mode, count, step, fmt, custom_fmt,
    direction="out", *, minor_enabled=False, minor_direction=None,
    major_color="#000000", minor_color="#000000", labelcolor="#000000",
):
    """Apply tick placement, label formatting, direction, and minor ticks to
    a matplotlib Axis.

    mode/count/step control major tick placement ("auto"/"count"/"step");
    fmt/custom_fmt control the label format, with custom_fmt a Python
    format spec (e.g. "{:.2f}") used only when fmt == "custom".

    minor_direction independently controls which way minor ticks point;
    when not given it defaults to `direction` (the major-tick setting).
    """
    if mode == "count":
        axis.set_major_locator(MaxNLocator(nbins=count))
    elif mode == "step":
        axis.set_major_locator(MultipleLocator(step))
    else:
        axis.set_major_locator(AutoLocator())

    if fmt == "integer":
        axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}"))
    elif fmt == "1decimal":
        axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.1f}"))
    elif fmt == "2decimal":
        axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.2f}"))
    elif fmt == "scientific":
        axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.2e}"))
    elif fmt == "custom" and custom_fmt:
        def _safe_custom(v, _, _fmt=custom_fmt):
            try:
                return _fmt.format(v)
            except Exception:  # noqa: BLE001 -- GUI event-handler safety net -- an unexpected error here must not crash the UI
                return str(v)
        axis.set_major_formatter(FuncFormatter(_safe_custom))
    else:
        axis.set_major_formatter(ScalarFormatter())

    axis.set_minor_locator(AutoMinorLocator() if minor_enabled else NullLocator())
    axis.set_tick_params(which="major", direction=direction, color=major_color, labelcolor=labelcolor)
    axis.set_tick_params(
        which="minor",
        direction=minor_direction if minor_direction is not None else direction,
        color=minor_color, labelcolor=labelcolor,
    )


def apply_tick_label_font(axis, font_size, font_family, *, bold=False, italic=False, rotation=0):
    """Set font size/family/weight/style/rotation on every major and minor
    tick-value label of a matplotlib Axis. `Axis.set_tick_params` (used by
    `apply_axis_ticks` for color/direction) has no font-family/weight/style
    knobs of its own, so those three (plus rotation) must be set directly on
    each tick label's Text artist instead."""
    fontweight = "bold" if bold else "normal"
    fontstyle = "italic" if italic else "normal"
    for label in axis.get_ticklabels() + axis.get_ticklabels(minor=True):
        label.set_fontsize(font_size)
        label.set_fontfamily(font_family)
        label.set_fontweight(fontweight)
        label.set_fontstyle(fontstyle)
        label.set_rotation(rotation)


def resolve_axis_color(prefix, own_color, match_enabled, x_color):
    """Resolve the effective color for a Y/Y2 axis element (label, tick
    marks, tick values, or spine): X's color when this axis is matching X
    (`match_enabled` True, the default), otherwise the axis's own saved
    color. Mirrors the `{prefix}_match_x_label_color`/`{prefix}_match_x_colors`
    config flags read by AxesTab.

    `prefix` isn't used by the logic itself -- it's accepted purely so call
    sites (e.g. `resolve_axis_color("y2", ...)`) stay self-documenting about
    which axis is being resolved, since `own_color`/`x_color` alone don't
    make that obvious at a glance.
    """
    return x_color if match_enabled else own_color


def resolve_scale_kwargs(scale: str, log_base: float) -> dict:
    """Build the extra kwargs for Axes.set_xscale/set_yscale: a log axis
    needs an explicit `base` (matplotlib requires base > 0 and base != 1,
    which also covers custom bases between 0 and 1); a linear axis's scale
    class doesn't accept a `base` kwarg at all, so it must be omitted
    entirely rather than passed as None/default.

    Validated defensively here (not just in the GUI's write path) because
    `log_base` may come from a hand-edited or corrupted project file: an
    invalid value (<= 0 or exactly 1.0) would otherwise reach
    Axes.set_xscale/set_yscale unfiltered and raise an unhandled
    ValueError, crashing rendering. Falls back to base 10 instead."""
    if scale != "log":
        return {}
    if log_base <= 0 or log_base == 1.0:
        log_base = 10.0
    return {"base": log_base}


def apply_spine_colors(axes, axes2, x_color, y_color, y2_color):
    """Color the axis box lines ('spines'). Bottom/top belong to x, left
    belongs to y. Right belongs to y2 when a secondary y axis is active,
    otherwise to y. When axes2 exists (twinx()), it draws its own full
    spine box on top of axes, so its bottom/top/left must be kept in sync
    with axes's x/y colors or they'd visually override them with black.
    axes's own right spine is always kept on y_color too; when axes2 is
    present it is visually covered by axes2's right spine (set to
    y2_color), but keeping it in sync avoids a stray black edge showing
    through and keeps axes internally consistent."""
    axes.spines["bottom"].set_color(x_color)
    axes.spines["top"].set_color(x_color)
    axes.spines["left"].set_color(y_color)
    axes.spines["right"].set_color(y_color)
    if axes2 is not None:
        axes2.spines["bottom"].set_color(x_color)
        axes2.spines["top"].set_color(x_color)
        axes2.spines["left"].set_color(y_color)
        axes2.spines["right"].set_color(y2_color)


_OUTSIDE_LEGEND_PLACEMENTS = {
    "outside_right": ("center left", (1.02, 0.5)),
    "outside_top": ("lower center", (0.5, 1.02)),
    "outside_bottom": ("upper center", (0.5, -0.08)),
}


def resolve_legend_placement(position: str, custom_x: float, custom_y: float, custom_anchor: str) -> dict:
    """Map a `legend_position` config value to matplotlib Legend kwargs.
    Existing inside positions (matplotlib `loc` strings, e.g. "upper
    right") pass through as `loc` only, unchanged. The three outside
    presets use a fixed `loc`/`bbox_to_anchor` pair. "custom" uses the
    user-supplied anchor corner and x/y (both 0-1, relative to the axes)."""
    if position in _OUTSIDE_LEGEND_PLACEMENTS:
        loc, bbox_to_anchor = _OUTSIDE_LEGEND_PLACEMENTS[position]
        return {"loc": loc, "bbox_to_anchor": bbox_to_anchor}
    if position == "custom":
        return {"loc": custom_anchor, "bbox_to_anchor": (custom_x, custom_y)}
    return {"loc": position}


def build_legend(
    axes, handles, labels,
    font_family: str, font_size,
    bg_color: str, *, show_frame: bool, columns: int, bg_alpha: float,
    placement_kwargs: dict,
):
    """Add a legend to `axes`, merging `font_size` into `prop` alongside
    `font_family`. Matplotlib silently ignores a `fontsize=` kwarg whenever
    `prop=` is also passed -- the legend text falls back to
    rcParams["legend.fontsize"] regardless of what's configured, unless the
    size is merged into `prop` itself, as done here.

    `handler_map` maps `tuple` handles to `HandlerTuple` so a
    (fill_artist, line_handle) pair built for a filled/area series (#278)
    draws as one combined patch+line swatch instead of erroring."""
    return axes.legend(
        handles, labels,
        facecolor=bg_color,
        frameon=show_frame,
        ncol=columns,
        framealpha=bg_alpha,
        prop={"family": font_family, "size": font_size},
        handler_map={tuple: HandlerTuple(ndivide=None)},
        **placement_kwargs,
    )


def apply_layout_with_legend(fig, tight_layout_kwargs: dict, *, legend_placed_outside: bool,
                              is_3d: bool = False) -> None:
    """Run Figure.tight_layout(), re-running it once more when the legend was
    placed outside the axes (`bbox_to_anchor` set). The first pass runs
    before Matplotlib can account for an out-of-axes legend's extent, so
    without the second pass the legend gets clipped by the figure boundary.

    tight_layout() measures every text artist's extent, which is where
    Matplotlib's mathtext parser actually runs -- a title/label/tick-label
    containing invalid mathtext (e.g. `$\\theta_$`, unbalanced `$...$`) raises
    ValueError/RuntimeError here rather than when the text was set. Mathtext
    parsing is re-enabled for every text artist before each attempt (so a
    label the user has since fixed gets rendered as math again), and only
    disabled -- falling back to literal text -- if that attempt still fails,
    instead of leaving the layout (and the whole chart preview) stuck
    mid-update.

    `is_3d` silences tight_layout's "Tight layout not applied" UserWarning.
    An mplot3d axes reports a decoration extent that routinely can't be fit
    inside the requested padding (its axis labels sit outside the projected
    box), so that warning fires on essentially *every* 3-D render -- it is
    the normal case there, not a signal of anything the user did or could
    fix, and matplotlib itself documents tight_layout as unsupported for
    3-D axes. It's suppressed rather than skipped entirely because
    tight_layout still succeeds for many 3-D figures, and a 3-D axes
    already insets its own drawing, so the untightened fallback margins
    stay perfectly readable when it doesn't."""
    def _layout():
        with warnings.catch_warnings():
            if is_3d:
                warnings.filterwarnings("ignore", message="Tight layout not applied",
                                        category=UserWarning)
            fig.tight_layout(**tight_layout_kwargs)

    run_with_mathtext_fallback(fig, _layout)
    if legend_placed_outside:
        _layout()


def _resolve_error_column(df, column_name):
    """Best-effort lookup of an optional error column.

    Returns None (never an error) when the column isn't configured or no
    longer exists, so a stale error-column reference just silently drops
    the error bars instead of hiding the whole series.
    """
    if not column_name or column_name not in df.columns:
        return None
    return df[column_name].to_numpy()


def resolve_series_index_for_handle(artist_series_map, handle):
    """Resolve a legend handle to a series/fit index via `artist_series_map`
    (the artist-to-series mapping a render builds, see render_chart).

    Line/marker/collection series map their handle directly. Container
    handles (`BarContainer`, `ErrorbarContainer`, ...) aren't themselves
    tracked artists -- matplotlib's legend uses the container as the
    "handle", but the container is just a tuple wrapping the individual
    patches/lines that *are* tracked -- so recurse into it looking for a
    tracked part.
    """
    series_idx = artist_series_map.get(handle)
    if series_idx is not None:
        return series_idx
    if isinstance(handle, (tuple, list)):
        for part in handle:
            series_idx = resolve_series_index_for_handle(artist_series_map, part)
            if series_idx is not None:
                return series_idx
    return None


def resolve_fill_baseline(resolved_data, series_index, fill_base, fill_to_index, query, *, horizontal=False):
    """Resolve the second bound for a series' area fill: either the
    constant ``fill_base``, or -- when ``fill_to_index`` points at another
    series -- that series' curve interpolated onto this series' sampling
    grid, so the region *between* the two curves is filled.

    ``resolved_data`` is the SAME already-resolved list every series in the
    chart was resolved into up front (not a second live lookup -- this must
    stay safe to call from a background thread, see resolve_chart_series_data).

    ``query`` is this series' independent-axis samples (x for a vertical
    fill, y for a horizontal one). Interpolation makes ``fill_between``/
    ``fill_betweenx`` well-defined even when the two series do not share
    a sampling grid; falls back to ``fill_base`` if the referenced
    series is missing or fails to resolve.
    """
    if fill_to_index is None or fill_to_index < 0 or fill_to_index == series_index or fill_to_index >= len(resolved_data):
        return fill_base
    other_data = resolved_data[fill_to_index]
    if other_data.error or other_data.x_data is None or len(other_data.x_data) == 0:
        return fill_base
    # Interpolate the other curve over its own independent axis (x when
    # vertical, y when horizontal). np.interp needs that axis increasing.
    if horizontal:
        xp = np.asarray(other_data.y_data, dtype=float)
        fp = np.asarray(other_data.x_data, dtype=float)
    else:
        xp = np.asarray(other_data.x_data, dtype=float)
        fp = np.asarray(other_data.y_data, dtype=float)
    order = np.argsort(xp)
    return np.interp(np.asarray(query, dtype=float), xp[order], fp[order])


def line_style_for_data_series_index(chart, series_idx):
    """The line-with-optional-fill style (`LineSeriesStyle`, a Density
    curve's `DensitySeriesStyle`, or a fit's `FitStyle`) for
    `chart.data_series[series_idx]`, or None when `series_idx` is out
    of range (or no match) or the series isn't drawn as a fillable line."""
    if series_idx is None or not (0 <= series_idx < len(chart.data_series)):
        return None
    style = chart.data_series[series_idx].style
    return style if isinstance(style, (LineSeriesStyle, DensitySeriesStyle, FitStyle)) else None


def find_fill_artist_for_series(artist_series_map, series_idx):
    """The area-fill PolyCollection (render_area_fill's fill_between(x),
    or a Density curve's fill) for `series_idx`, found via
    `artist_series_map` (populated by render_chart's track_new_artists).
    A fit's confidence band is a PolyCollection too, but not the area
    fill, so it is skipped."""
    for artist, idx in artist_series_map.items():
        if idx == series_idx and isinstance(artist, PolyCollection) and artist.get_gid() != CONFIDENCE_BAND_GID:
            return artist
    return None


def add_fill_legend_swatches(chart, artist_series_map, handles: list, twin_y_artists=frozenset()) -> list:
    """For a filled/area line series (`style.fill_enabled`), pair its
    line handle with the actual `fill_between`/`fill_betweenx`
    PolyCollection artist tracked for it in `artist_series_map`, so the
    legend swatch shows the filled area's color/alpha instead of just
    the line (#278). `build_legend`'s `handler_map` draws such a tuple
    as one combined patch+line key. Series without an enabled fill, or
    whose fill artist can't be found, pass through unchanged. A twin Y
    trace (`twin_y_artists`, #402) is drawn without the series' fill, so
    its handle is never paired with one."""
    augmented = []
    for handle in handles:
        if handle in twin_y_artists:
            augmented.append(handle)
            continue
        series_idx = resolve_series_index_for_handle(artist_series_map, handle)
        style = line_style_for_data_series_index(chart, series_idx)
        fill_artist = find_fill_artist_for_series(artist_series_map, series_idx) if style is not None and style.fill_enabled else None
        # Line first, fill second -- same z-order render_line_series
        # draws them in (plot() then fill_between(x)), so the swatch
        # matches the actual chart appearance.
        augmented.append((handle, fill_artist) if fill_artist is not None else handle)
    return augmented


@dataclass
class ChartSizeDefaults:
    """The chart-display defaults from ConfigManager, resolved once on the
    GUI thread so render_chart() never needs live app_context access
    (required for it to be safely callable from a background thread)."""
    default_width_cm: float
    default_height_cm: float
    dpi: float


def resolve_chart_size_defaults(app_context) -> ChartSizeDefaults:
    """Read the chart-display defaults from ConfigManager. Must be called
    on the GUI thread before dispatching a background render."""
    cfg_manager = app_context.get_manager(ConfigManager)
    display_cfg = getattr(getattr(cfg_manager, "config", None), "chart_display", None)
    return ChartSizeDefaults(
        default_width_cm=getattr(display_cfg, "default_width_cm", 20.0) if display_cfg else 20.0,
        default_height_cm=getattr(display_cfg, "default_height_cm", 15.0) if display_cfg else 15.0,
        dpi=getattr(display_cfg, "dpi", 100) if display_cfg else 100,
    )


@dataclass
class ChartRenderResult:
    """What render_chart() reports back, for the caller to act on --
    ChartEditorWidget.update_chart() uses both fields; a headless
    background render discards them."""
    series_errors: list
    colorbar: object  # Optional[matplotlib.colorbar.Colorbar]

def resolve_series_data(project, series, chart_type=None) -> SeriesData:
    """Resolve a DataSeries against the project's datasets.

    Returns a SeriesData whose `error` is None on success; when the dataset
    or a required column cannot be found, the data fields are None and
    `error` holds the message. An empty x_column means "plot against the
    DataFrame index" (SERIES_TYPE_SPECS[...].needs_x_column) -- keyed by
    `chart_type` when passed explicitly (wizard_preview.py's throwaway
    DataSeries lack a reliable series_type), otherwise by the series' own
    series_type. Histograms never use x_column, so x_data is always None
    for a hist series.

    Error columns are resolved leniently since optional (see
    _resolve_error_column); x_err_minus/y_err_minus only matter when
    error_bars.error_symmetric is False. Secondary columns (u_data/v_data
    required, w_data required only for Vector3D, magnitude_data optional
    and only for 2-D Vector) and the Z column (a color channel for
    Colormap/Heatmap, the third spatial axis for every 3-D type including
    Vector3D) are resolved the same way, but required ones error out the
    whole series when unresolvable. A pie's optional wedge-label column
    (label_data) and a line/scatter series' optional twin Y column
    (twin_y_data, #402) are resolved leniently, like magnitude.

    A series carrying precomputed_x_data/precomputed_y_data (SeriesType.FIT)
    short-circuits immediately to that snapshot, without touching `project`
    or `series.dataset_id`. A FIT series without that snapshot returns an
    error instead of resolving live data.
    """
    if series.precomputed_x_data is not None and series.precomputed_y_data is not None:
        return SeriesData(series.precomputed_x_data, series.precomputed_y_data,
                           None, None, None, None, None)

    if series.is_fit:
        # A fit only ever plots its stored curve; without one (e.g. a legacy
        # fit_data entry that had no x_data/y_data) it must not fall through
        # to the live-dataset path below, which would hand the renderer
        # x_data=None and fail the whole chart instead of just this entry.
        return SeriesData(None, None, None, None, None, None, "fit has no stored curve data")

    from pandaplot.models.project.items.chart import resolve_series_column
    from pandaplot.models.project.items.dataset import Dataset

    if project is None:
        return SeriesData(None, None, None, None, None, None, "no project loaded")

    dataset = project.find_item(series.dataset_id)
    if not isinstance(dataset, Dataset) or dataset.data is None:
        return SeriesData(None, None, None, None, None, None, f"dataset '{series.dataset_id}' not found")

    df = dataset.data
    # Resolve column references by stable id (name is only a fallback), so a
    # renamed column keeps binding without the series being touched.
    y_column = resolve_series_column(dataset, series.y_column_id, series.y_column)
    if not y_column:
        return SeriesData(None, None, None, None, None, None, "no Y column configured")

    needs_x_column = SERIES_TYPE_SPECS[SeriesType(chart_type) if chart_type else series.series_type].needs_x_column
    x_column = resolve_series_column(dataset, series.x_column_id, series.x_column) if needs_x_column else None

    missing = [c for c in (x_column, y_column)
               if c and c not in df.columns]
    if missing:
        cols = ", ".join(f"'{c}'" for c in missing)
        return SeriesData(None, None, None, None, None, None, f"column {cols} not found in '{dataset.name}'")

    x_data = (df[x_column] if x_column else df.index) if needs_x_column else None
    error_bars = getattr(series.style, "error_bars", None) or ErrorBarConfig()
    x_err = _resolve_error_column(df, resolve_series_column(dataset, error_bars.x_error_column_id, error_bars.x_error_column))
    y_err = _resolve_error_column(df, resolve_series_column(dataset, error_bars.y_error_column_id, error_bars.y_error_column))
    x_err_minus = _resolve_error_column(df, resolve_series_column(dataset, error_bars.x_error_minus_column_id, error_bars.x_error_minus_column))
    y_err_minus = _resolve_error_column(df, resolve_series_column(dataset, error_bars.y_error_minus_column_id, error_bars.y_error_minus_column))

    spec = SERIES_TYPE_SPECS[SeriesType(chart_type) if chart_type else series.series_type]
    u_data = v_data = w_data = magnitude_data = None
    if spec.needs_secondary_columns:
        u_column = resolve_series_column(dataset, series.style.u_column_id, series.style.u_column)
        v_column = resolve_series_column(dataset, series.style.v_column_id, series.style.v_column)
        if not u_column or not v_column:
            return SeriesData(None, None, None, None, None, None, "no U/V column configured")
        missing_uv = [c for c in (u_column, v_column) if c not in df.columns]
        if missing_uv:
            cols = ", ".join(f"'{c}'" for c in missing_uv)
            return SeriesData(None, None, None, None, None, None, f"column {cols} not found in '{dataset.name}'")
        u_data = df[u_column]
        v_data = df[v_column]
        # A 3-D vector's arrow has a third (W) component -- only
        # Vector3DSeriesStyle declares w_column_id, so this is a no-op for
        # the 2-D Vector type.
        if spec.needs_w_column:
            w_column = resolve_series_column(dataset, series.style.w_column_id, series.style.w_column)
            if not w_column:
                return SeriesData(None, None, None, None, None, None, "no W column configured")
            if w_column not in df.columns:
                return SeriesData(None, None, None, None, None, None, f"W column '{w_column}' not found")
            w_data = df[w_column]
        # Magnitude-driven coloring is a 2-D Vector-only feature (see
        # Vector3DSeriesStyle's docstring) -- guarded by hasattr rather than
        # a spec flag since needs_secondary_columns alone no longer implies
        # a magnitude field exists.
        if hasattr(series.style, "magnitude_column_id"):
            magnitude_column = resolve_series_column(dataset, series.style.magnitude_column_id, series.style.magnitude_column)
            if magnitude_column and magnitude_column in df.columns:
                magnitude_data = df[magnitude_column]

    z_data = None
    z_label = ""
    if spec.needs_z_column:
        z_column = resolve_series_column(dataset, series.style.z_column_id, series.style.z_column)
        if not z_column:
            return SeriesData(None, None, None, None, None, None, "no Z column configured")
        if z_column not in df.columns:
            return SeriesData(None, None, None, None, None, None, f"Z column '{z_column}' not found")
        z_data = df[z_column]
        z_label = z_column

    # A Vector/Vector3D series' colorbar shows its magnitude column, not Z.
    if hasattr(series.style, "magnitude_column_id"):
        z_label = resolve_series_column(dataset, series.style.magnitude_column_id, series.style.magnitude_column) or ""

    # Optional, like magnitude: a blank or stale label column just leaves
    # the pie's wedges unlabeled rather than failing the series.
    label_data = None
    if spec.needs_label_column:
        label_column = resolve_series_column(dataset, series.style.label_column_id, series.style.label_column)
        if label_column and label_column in df.columns:
            label_data = df[label_column]

    # Optional too: a blank or stale twin Y column just drops the twin trace.
    # getattr because wizard_preview.py's throwaway series may pass a
    # `chart_type` whose spec doesn't match the series' own style class.
    twin_y_data = None
    if spec.supports_twin_y_column:
        twin_y_column = resolve_series_column(
            dataset, getattr(series.style, "twin_y_column_id", ""), getattr(series.style, "twin_y_column", ""))
        if twin_y_column and twin_y_column in df.columns:
            twin_y_data = df[twin_y_column]

    return SeriesData(x_data, df[y_column], x_err, y_err, x_err_minus, y_err_minus, None,
                      u_data=u_data, v_data=v_data, w_data=w_data, magnitude_data=magnitude_data, z_data=z_data,
                      label_data=label_data, twin_y_data=twin_y_data, z_label=z_label)


def series_needs_secondary_axis(series, series_data: SeriesData) -> bool:
    """Whether `series` actually draws something on the secondary Y axis.

    Like `DataSeries.uses_secondary_y_axis`, except a twin Y column that
    sits on Y2 only counts when it still resolves: a stale binding draws
    nothing, so it must not leave an empty secondary axis behind.
    `series_data` is the series' already-resolved data.
    """
    from pandaplot.models.project.items.chart import YAxis

    if series.y_axis == YAxis.SECONDARY:
        return True
    return series.twin_y_axis == YAxis.SECONDARY and series_data.twin_y_data is not None


def render_twin_y_trace(canvas, renderer, series, series_data: SeriesData, target_axes, alpha: float, extra: dict) -> set:
    """Draw a series' twin Y column (#402) on the Y axis opposite
    `target_axes`, with the series' own style and X values. Returns the
    artists drawn.

    The twin trace skips the area fill (its baseline and fill-to-series
    target are defined against the series' own values and axis) and error
    bars (they describe the series' own Y). Its legend entry is the series
    label tagged with the twin's axis, and it is left out when the series
    has no label, matching the series' own entry.
    """
    axes2 = canvas.axes2
    twin_axes = canvas.axes if target_axes is axes2 else axes2
    if twin_axes is None or twin_axes is target_axes:
        return set()
    axis_tag = "Y₂" if twin_axes is axes2 else "Y₁"
    twin_label = f"{series.label} ({axis_tag})" if series.label else ""
    twin_style = twin_y_style(series.style)
    twin_data = SeriesData(series_data.x_data, series_data.twin_y_data, None, None, None, None, None)

    def children():
        found = set(canvas.axes.get_children())
        found.update(axes2.get_children())
        return found

    before = children()
    renderer(twin_axes, twin_data, twin_style, twin_label, alpha, visible=series.visible, extra=extra)
    return children() - before


def twin_y_style(style):
    """The series' style recolored for its twin Y trace: `twin_y_color`
    replaces the line color and any explicit marker colors (blank marker
    colors keep inheriting), and the area fill is dropped."""
    color = style.twin_y_color
    marker = style.marker
    twin_marker = dataclasses.replace(
        marker,
        marker_color=color if marker.marker_color else "",
        marker_edge_color=color if marker.marker_edge_color else "",
    )
    return dataclasses.replace(style, color=color, marker=twin_marker, fill_enabled=False)


def resolve_chart_series_data(project, chart) -> list:
    """Resolve every series in `chart` against `project`'s datasets, in
    order -- the same up-front resolution render_chart() needs (and, for a
    background render, the point at which live project/DataFrame access
    happens: on the GUI thread, before dispatching)."""
    return [resolve_series_data(project, series) for series in chart.data_series]


def render_chart(
    chart, canvas, resolved_series_data, size_defaults, *,
    existing_colorbar=None, interactive=True, artist_series_map=None, twin_y_artists=None,
):
    """Render `chart` onto `canvas` (a ChartCanvas or HeadlessChartCanvas --
    both expose the same interface). This is update_chart()'s plotting body,
    extracted so it can also run headlessly on a background thread.

    `resolved_series_data` must already be resolved (resolve_chart_series_data)
    and, for a background render, copied (SeriesData.copy()) -- this function
    never touches a live project/dataset itself.

    `existing_colorbar` is a previous render's colorbar to remove before this
    one starts (ChartEditorWidget reuses the same canvas across renders and
    passes its own last colorbar here; a fresh HeadlessChartCanvas has none,
    so headless callers leave this None).

    `interactive` gates the pickable-artist bookkeeping ChartEditorWidget's
    click-to-select needs -- a one-shot headless render has no interactivity
    to support, so pass False to skip that bookkeeping entirely.

    `artist_series_map`: pass the CALLER'S OWN dict here to have it cleared
    and repopulated in place -- required for ChartEditorWidget, whose
    _on_pick_event/_apply_hover_cursor read self._artist_series_map directly
    on a later mouse click/hover, well after this function has returned.
    Omit it (or pass None) for a one-shot headless render, which never needs
    the mapping to outlive this call -- a fresh dict is used internally and
    discarded.

    `twin_y_artists` works the same way for the artists drawn for a series'
    twin Y column (#402): also in `artist_series_map` (a click selects the
    owning series) but kept apart so the legend doesn't pair a twin trace
    with the series' own fill.

    Raises on error rather than catching/logging internally -- the
    interactive widget wraps this in its own try/except (reporting via its
    status label); a background render's exception is delivered through
    TaskScheduler's on_error instead.
    """
    if artist_series_map is None:
        artist_series_map = {}
    if twin_y_artists is None:
        twin_y_artists = set()

    def axes_children():
        """All child artists across the primary and (if present) secondary axes."""
        children = set(canvas.axes.get_children())
        if canvas.axes2 is not None:
            children.update(canvas.axes2.get_children())
        return children

    def make_pickable(artist):
        """Best-effort: give `artist` a pick tolerance appropriate to its
        type. Not every artist type supports `set_picker`/pick radius the
        same way -- a failure here just means that artist won't be
        clickable, not a broken render, so it's swallowed rather than
        surfaced to the user.
        """
        if not hasattr(artist, "set_picker"):
            return
        try:
            if hasattr(artist, "get_linewidth") and artist.get_linewidth() is not None:
                # Numeric picker: a pixel tolerance around thin lines/markers.
                artist.set_picker(5)
            else:
                artist.set_picker(True)
        except Exception:
            logger.debug("Could not set picker on artist %r", artist, exc_info=True)

    @contextmanager
    def track_new_artists(index):
        """Map every artist added to the axes inside this `with` block to
        `index` in `artist_series_map` and make it pick-able, so a later
        click on it resolves back to the series/fit at that index. A no-op
        for a non-interactive (headless) render, which only records the
        mapping (legend fill swatches need it) without making artists pickable."""
        before = axes_children()
        yield
        for artist in axes_children() - before:
            if interactive:
                make_pickable(artist)
            artist_series_map[artist] = index

    # Remove the previous colorbar (a colormap/heatmap render adds one on
    # its own figure axes, which axes.clear() below doesn't touch). This
    # must happen BEFORE axes.clear(): clearing the main axes detaches the
    # mappable the colorbar refers to, which makes Colorbar.remove() raise
    # (its mappable's axes becomes None) instead of cleanly removing the
    # colorbar axes.
    if existing_colorbar is not None:
        try:
            existing_colorbar.remove()
        except Exception:
            logger.debug("Failed to remove stale colorbar", exc_info=True)
    # Switch the axes' projection if this chart's type needs the
    # other one. Must come after the colorbar removal above (which
    # needs the mappable's axes to still exist) and before
    # axes.clear() below (a 2-D <-> 3-D switch replaces the axes
    # object outright, so clearing the outgoing one is pointless).
    is_3d = CHART_TYPE_SPECS[chart.chart_type].is_3d
    # False for a Pie chart: no axis scale/ticks/limits/grid at all
    # (see ChartTypeSpec.has_axes). Title, subtitle and legend are
    # figure-level and still apply.
    has_axes = CHART_TYPE_SPECS[chart.chart_type].has_axes
    canvas.set_projection(projection_3d=is_3d)

    # Clear the current plot and artist-to-series mapping
    canvas.axes.clear()
    artist_series_map.clear()
    twin_y_artists.clear()
    if not is_3d:
        # Axes.pie() turns the frame off and locks an equal aspect,
        # and clear() undoes neither -- without this, an emptied Pie
        # chart switched to an (x, y) type would keep a frameless,
        # square plot area.
        canvas.axes.set_frame_on(True)
        canvas.axes.set_aspect("auto")

    # Reset the main axes to a fresh full-figure 1x1 gridspec. A colorbar's
    # default use_gridspec=True *subdivides* the gridspec, and that
    # subdivision survives colorbar.remove() -- without this reset, each
    # re-render of a colormap/heatmap chart would shrink the axes further.
    #
    # axes2 (twinx(), sharing the same gridspec cell) must get the SAME
    # fresh spec unconditionally, even when no colorbar is drawn below --
    # otherwise it stays on its old subdivided spec while axes gets the
    # fresh one, and tight_layout() misaligns the two.
    from matplotlib.gridspec import GridSpec
    subplotspec = canvas.axes.get_subplotspec()
    if subplotspec is not None:
        fresh_subplotspec = GridSpec(1, 1, figure=canvas.fig)[0]
        canvas.axes.set_subplotspec(fresh_subplotspec)
        if canvas.axes2 is not None:
            canvas.axes2.set_subplotspec(fresh_subplotspec)

    fig_bg = chart.style.figure_background_color
    axes_bg = chart.style.axes_background_color
    canvas.fig.set_facecolor(fig_bg if fig_bg is not None else "none")
    canvas.axes.set_facecolor(axes_bg if axes_bg is not None else "none")

    # Set up (or tear down) the secondary Y axis depending on whether
    # any series is currently routed to it. Never on a 3-D chart:
    # twinx() has no mplot3d equivalent, and a series' y_axis
    # setting simply doesn't apply there (set_projection already
    # tore down any axes2 left over from a 2-D type).
    needs_secondary = not is_3d and has_axes and any(
        series_needs_secondary_axis(series, data)
        for series, data in zip(chart.data_series, resolved_series_data, strict=True))
    if needs_secondary:
        if canvas.axes2 is None:
            canvas.axes2 = canvas.axes.twinx()
        else:
            canvas.axes2.clear()
    elif canvas.axes2 is not None:
        canvas.axes2.remove()
        canvas.axes2 = None
        canvas.original_ylim2 = None

    series_errors = []
    colorbar_mappable = None
    colorbar_label = ""
    colorbar = None
    # Shared by every Box series in this render pass so each can
    # find its own X slot among its siblings (see series_renderers/
    # box.py). Rebuilt per render_chart() call, never kept across
    # renders: a stale list would push every re-render's boxes further right.
    box_positions: list[tuple[int, str]] = []
    if chart.data_series:
        # `resolved_series_data` holds every series' data, resolved once
        # up front (see resolve_chart_series_data): a shared color scale
        # for Colormap/Heatmap series must be computed from
        # ALL of their z-data before any of them render, not just
        # whichever one happens to render first (see
        # docs/superpowers/specs/2026-08-21-shared-chart-level-color-map-design.md).
        color_scale_auto = chart.config.color_scale_auto
        # Only gather z-data when the scale is auto-computed: a
        # manual scale never reads it (see resolve_color_limits),
        # so skip the work entirely in that case. Each array is
        # built individually inside its own try/except so a single
        # series with non-numeric (e.g. text) Z data can't blow up
        # this up-front pre-pass and blank the whole chart -- that
        # series is simply left out of the combined scale here and
        # still gets its own per-series error below, when its
        # renderer runs in the main loop.
        z_arrays: list[np.ndarray] = []
        if color_scale_auto:
            for series, data in zip(chart.data_series, resolved_series_data, strict=True):
                if not SERIES_TYPE_SPECS[series.series_type].uses_color_scale or data.error is not None:
                    continue
                try:
                    z_arrays.append(np.asarray(data.z_data, dtype=float))
                except (ValueError, TypeError):
                    continue
        combined_z = np.concatenate(z_arrays) if z_arrays else np.array([])
        color_limits = resolve_color_limits(
            combined_z,
            auto=color_scale_auto,
            vmin=chart.config.color_vmin,
            vmax=chart.config.color_vmax,
        )

        # Stacked Bar series build on each other, so the running stack
        # height has to outlive any one series' render -- but not this
        # render pass, or every refresh would stack on the last one.
        # One stack per axes: a series on the secondary Y axis has its
        # own scale, so it must not start where a primary one ended.
        bar_stacks: dict[object, BarStack] = {}

        for i, (series, series_data) in enumerate(zip(chart.data_series, resolved_series_data, strict=True)):
            # Route this series to its configured Y axis
            target_axes = (canvas.axes2
                           if series.y_axis == "secondary" and canvas.axes2 is not None
                           else canvas.axes)
            bar_stack = bar_stacks.setdefault(target_axes, {})

            x_data = series_data.x_data
            y_data = series_data.y_data
            x_err = series_data.x_err
            y_err = series_data.y_err
            x_err_minus = series_data.x_err_minus
            y_err_minus = series_data.y_err_minus
            error = series_data.error
            if error:
                series_errors.append(
                    f"{series.label or f'Series {i + 1}'}: {error}")
                continue

            # Hidden series (fits included) are drawn faded rather than
            # omitted. Whether to omit them instead, for every series type
            # and its secondary elements, is tracked in #471.
            alpha = series.alpha if series.visible else 0.3
            series_type = series.series_type
            style = series.style

            with track_new_artists(i):
                # Draw error bars BEFORE the series/marker renderer:
                # matplotlib draws artists in the order they're added
                # to the axes when zorder is tied (neither call here
                # sets one), so error bars drawn first land underneath
                # the markers/line/bars instead of obscuring them.
                error_bars = getattr(style, "error_bars", None)
                if error_bars is not None:
                    xerr = build_error_array(x_err, x_err_minus, error_bars.error_direction, error_bars.error_symmetric)
                    yerr = build_error_array(y_err, y_err_minus, error_bars.error_direction, error_bars.error_symmetric)
                    if xerr is not None or yerr is not None:
                        err_color = error_bars.error_color or getattr(style, "color", "#1f77b4")
                        err_y = y_data
                        if SERIES_TYPE_SPECS[series_type].is_stacked:
                            # Anchor each error bar at the top of its stacked
                            # segment, not at its raw height. Placed on a copy:
                            # the renderer below advances the real stack.
                            err_y = place_on_stack(x_data, y_data, dict(bar_stack)) + np.asarray(y_data, dtype=float)
                        target_axes.errorbar(
                            x_data, err_y,
                            xerr=xerr,
                            yerr=yerr,
                            fmt="none",
                            ecolor=err_color,
                            elinewidth=getattr(style, "line_width", 2.0),
                            capsize=error_bars.error_cap_size,
                            alpha=alpha)

                renderer = SERIES_RENDERERS[series_type]
                render_extra = {
                    "bins": chart.config.hist_bins,
                    "hist_density": CHART_TYPE_SPECS[chart.chart_type].hist_density,
                    "resolve_fill_baseline": (
                        lambda query, *, horizontal, _i=i, _style=style: resolve_fill_baseline(
                            resolved_series_data, _i, _style.fill_base, _style.fill_to_index, query,
                            horizontal=horizontal)
                    ),
                    "colormap": chart.config.colormap,
                    "color_limits": color_limits,
                    "stack_bottoms": bar_stack,
                    BOX_POSITIONS_KEY: box_positions,
                }
                mappable = renderer(
                    target_axes, series_data, style, series.label, alpha,
                    visible=series.visible,
                    extra=render_extra,
                )
                if series_data.twin_y_data is not None:
                    twin_y_artists.update(
                        render_twin_y_trace(canvas, renderer, series, series_data, target_axes, alpha, render_extra))

            if mappable is None and series_type in SERIES_RENDERERS_REPORTING_NO_DATA:
                # A hidden HIST series returns None by design; that isn't missing data.
                if not series.visible and series_type in SERIES_RENDERERS_OMITTING_HIDDEN:
                    continue
                series_errors.append(f"{series.label or f'Series {i + 1}'}: no plottable data")
                continue
            # A Vector/Vector3D renderer only returns a mappable when
            # its arrows are colored by magnitude; that gets a
            # colorbar too, though the type isn't on the shared scale.
            if (mappable is not None and colorbar_mappable is None
                    and (SERIES_TYPE_SPECS[series_type].uses_color_scale or hasattr(style, "magnitude_column_id"))
                    and chart.config.colorbar_show):
                colorbar_mappable = mappable
                # None means "not customized" -- fall back to the Z
                # column's name. Any other value (including "") is
                # the user's explicit choice and is used as-is, so a
                # deliberately cleared label renders with no label
                # rather than reverting to the column name.
                custom_label = chart.config.colorbar_label
                colorbar_label = (
                    custom_label if custom_label is not None
                    else series_data.z_label
                )

        if colorbar_mappable is not None:
            # A 3-D axes needs a wider gap than matplotlib's 0.05
            # default: its Z tick labels are drawn at the right edge
            # of the axes box (the projected cube is inset within
            # it), so a default-padded colorbar lands on top of
            # them.
            colorbar = canvas.fig.colorbar(
                colorbar_mappable, ax=canvas.axes,
                **({"pad": 0.12} if is_3d else {}))
            if canvas.axes2 is not None:
                # fig.colorbar(..., ax=axes) subdivides *only* the
                # primary axes' gridspec cell to make room -- axes2
                # (a twinx() sharing that same cell) keeps its old,
                # full-width subplotspec. Passing both axes to
                # colorbar() doesn't help either: with two axes
                # sharing a cell, tight_layout() flags the figure as
                # "not compatible" and re-expands both back to full
                # width, drawing the colorbar on top of the data.
                # Explicitly handing axes2 the *same*, now-subdivided
                # subplotspec keeps both axes shrunk together and
                # keeps tight_layout happy across repeated
                # resizes/re-renders.
                canvas.axes2.set_subplotspec(
                    canvas.axes.get_subplotspec())
            if colorbar_label:
                colorbar.set_label(colorbar_label)

    # Apply chart configuration
    config = chart.config

    # Resolve the target figure size *before* applying the title:
    # main_title_padding's points-to-fraction conversion needs the
    # height the figure is about to be set to, not whatever height
    # it happened to have from the previous render.
    default_width, default_height, default_dpi = (
        size_defaults.default_width_cm, size_defaults.default_height_cm, size_defaults.dpi)
    width_cm, height_cm, dpi = resolve_chart_size(
        config.width_cm, config.height_cm, config.dpi,
        default_width, default_height, default_dpi,
    )

    apply_chart_title(
        canvas.axes,
        title=config.title,
        subtitle=config.subtitle,
        title_font_size=config.title_font_size,
        subtitle_font_size=config.subtitle_font_size,
        title_padding=config.title_padding,
        main_title_padding=config.main_title_padding,
        fig_height_inches=cm_to_inches(height_cm),
        title_bold=config.title_bold,
        title_italic=config.title_italic,
        subtitle_bold=config.subtitle_bold,
        subtitle_italic=config.subtitle_italic,
        title_color=config.title_color,
        subtitle_color=(
            config.title_color
            if config.subtitle_match_title_color
            else config.subtitle_color
        ),
        title_font_family=config.title_font_family,
        subtitle_font_family=config.subtitle_font_family,
    )

    chart_padding = config.chart_padding
    chart_padding_w = config.chart_padding_w
    chart_padding_h = config.chart_padding_h
    top_margin = config.top_margin
    canvas.set_size(
        cm_to_inches(width_cm), cm_to_inches(height_cm),
        pad=chart_padding, w_pad=chart_padding_w, h_pad=chart_padding_h, top_margin=top_margin,
    )
    canvas.set_dpi(
        dpi, pad=chart_padding, w_pad=chart_padding_w, h_pad=chart_padding_h, top_margin=top_margin,
    )

    x_label_color = config.x.label_color
    y_match_label = config.y.match_x_label_color
    y_label_color = resolve_axis_color(
        "y", config.y.label_color, y_match_label, x_label_color)
    canvas.axes.set_xlabel(
        config.x.label, color=x_label_color,
        fontfamily=config.x.font_family,
        fontweight="bold" if config.x.title_bold else "normal",
        fontstyle="italic" if config.x.title_italic else "normal",
        rotation=config.x.label_rotation,
    )
    canvas.axes.set_ylabel(
        config.y.label, color=y_label_color,
        fontfamily=config.y.font_family,
        fontweight="bold" if config.y.title_bold else "normal",
        fontstyle="italic" if config.y.title_italic else "normal",
        rotation=config.y.label_rotation,
    )
    x_scale = config.x.scale if has_axes else "linear"
    y_scale = config.y.scale if has_axes else "linear"
    canvas.axes.set_xscale(x_scale, **resolve_scale_kwargs(x_scale, config.x.log_base))
    canvas.axes.set_yscale(y_scale, **resolve_scale_kwargs(y_scale, config.y.log_base))
    canvas.axes.xaxis.label.set_size(config.x.font_size)
    canvas.axes.yaxis.label.set_size(config.y.font_size)
    if not is_3d:
        # Which side the Y axis is drawn on is a 2-D concept:
        # mplot3d's own YAxis has no tick_left/tick_right at all
        # (calling them raises AttributeError), and the axis's
        # position on a 3-D chart follows the camera angle instead.
        if config.y.side == "right":
            canvas.axes.yaxis.tick_right()
            canvas.axes.yaxis.set_label_position("right")
        else:
            canvas.axes.yaxis.tick_left()
            canvas.axes.yaxis.set_label_position("left")

    if is_3d:
        canvas.axes.set_zlabel(
            config.z.label, color=x_label_color,
            fontfamily=config.z.font_family,
            fontweight="bold" if config.z.title_bold else "normal",
            fontstyle="italic" if config.z.title_italic else "normal",
        )
        z_scale = config.z.scale
        canvas.axes.set_zscale(
            z_scale, **resolve_scale_kwargs(z_scale, config.z.log_base))
        canvas.axes.zaxis.label.set_size(config.z.font_size)
        # The camera angle. Matplotlib's interactive drag-to-rotate
        # still moves it freely from here -- this is the view every
        # (re-)render starts from, not a lock.
        canvas.axes.view_init(
            elev=config.view_elev, azim=config.view_azim)

    if canvas.axes2 is not None:
        y2_match_label = config.y2.match_x_label_color
        y2_label_color = resolve_axis_color(
            "y2", config.y2.label_color, y2_match_label, x_label_color)
        canvas.axes2.set_ylabel(
            config.y2.label, color=y2_label_color,
            fontfamily=config.y2.font_family,
            fontweight="bold" if config.y2.title_bold else "normal",
            fontstyle="italic" if config.y2.title_italic else "normal",
            rotation=config.y2.label_rotation,
        )
        y2_scale = config.y2.scale
        canvas.axes2.set_yscale(
            y2_scale, **resolve_scale_kwargs(y2_scale, config.y2.log_base))
        canvas.axes2.yaxis.label.set_size(config.y2.font_size)
        if config.y2.side == "left":
            canvas.axes2.yaxis.tick_left()
            canvas.axes2.yaxis.set_label_position("left")
        else:
            canvas.axes2.yaxis.tick_right()
            canvas.axes2.yaxis.set_label_position("right")

        if not config.y2.auto_limits:
            canvas.axes2.set_ylim(
                config.y2.min, config.y2.max)

        apply_axis_ticks(
            canvas.axes2.yaxis,
            config.y2.tick_mode, config.y2.tick_count,
            config.y2.tick_step, config.y2.tick_format,
            config.y2.tick_format_custom,
            direction=config.y2.tick_direction,
            minor_enabled=config.y2.minor_ticks,
            minor_direction=config.y2.minor_tick_direction,
            major_color=resolve_axis_color(
                "y2", config.y2.major_tick_color,
                config.y2.match_x_colors,
                config.x.major_tick_color),
            minor_color=resolve_axis_color(
                "y2", config.y2.minor_tick_color,
                config.y2.match_x_colors,
                config.x.minor_tick_color),
            labelcolor=resolve_axis_color(
                "y2", config.y2.tick_label_color,
                config.y2.match_x_colors,
                config.x.tick_label_color))

        apply_tick_label_font(
            canvas.axes2.yaxis,
            config.y2.tick_label_font_size,
            config.y2.tick_label_font_family,
            bold=config.y2.tick_label_bold,
            italic=config.y2.tick_label_italic,
            rotation=config.y2.tick_label_rotation,
        )

        if config.y2.show_grid:
            canvas.axes2.grid(visible=True, axis="y", alpha=config.grid_alpha)
        else:
            canvas.axes2.grid(visible=False, axis="y")
        if config.y2.show_minor_grid:
            canvas.axes2.grid(
                visible=True, axis="y", which="minor", alpha=config.minor_grid_alpha)
        else:
            canvas.axes2.grid(visible=False, axis="y", which="minor")

    # A pie sizes its own limits to the circle; a stored manual range
    # (never editable for one -- the Axes tab hides itself) would
    # only crop or squash it.
    if has_axes and not config.x.auto_limits:
        canvas.axes.set_xlim(config.x.min, config.x.max)
    if has_axes and not config.y.auto_limits:
        canvas.axes.set_ylim(config.y.min, config.y.max)
    if is_3d and not config.z.auto_limits:
        canvas.axes.set_zlim(config.z.min, config.z.max)

    apply_axis_ticks(
        canvas.axes.xaxis,
        config.x.tick_mode, config.x.tick_count,
        config.x.tick_step, config.x.tick_format,
        config.x.tick_format_custom,
        direction=config.x.tick_direction,
        minor_enabled=config.x.minor_ticks,
        minor_direction=config.x.minor_tick_direction,
        major_color=config.x.major_tick_color,
        minor_color=config.x.minor_tick_color,
        labelcolor=config.x.tick_label_color)
    if box_positions:
        # apply_axis_ticks just swapped in a numeric locator/
        # formatter, which would replace each box's named tick with
        # bare 0.5-step numbers -- the boxes' X positions mean
        # nothing numerically. Restored before apply_tick_label_font
        # so the configured tick font still reaches these labels.
        apply_box_ticks(canvas.axes, box_positions)
    apply_tick_label_font(
        canvas.axes.xaxis,
        config.x.tick_label_font_size,
        config.x.tick_label_font_family,
        bold=config.x.tick_label_bold,
        italic=config.x.tick_label_italic,
        rotation=config.x.tick_label_rotation,
    )
    apply_axis_ticks(
        canvas.axes.yaxis,
        config.y.tick_mode, config.y.tick_count,
        config.y.tick_step, config.y.tick_format,
        config.y.tick_format_custom,
        direction=config.y.tick_direction,
        minor_enabled=config.y.minor_ticks,
        minor_direction=config.y.minor_tick_direction,
        major_color=resolve_axis_color(
            "y", config.y.major_tick_color,
            config.y.match_x_colors,
            config.x.major_tick_color),
        minor_color=resolve_axis_color(
            "y", config.y.minor_tick_color,
            config.y.match_x_colors,
            config.x.minor_tick_color),
        labelcolor=resolve_axis_color(
            "y", config.y.tick_label_color,
            config.y.match_x_colors,
            config.x.tick_label_color))
    apply_tick_label_font(
        canvas.axes.yaxis,
        config.y.tick_label_font_size,
        config.y.tick_label_font_family,
        bold=config.y.tick_label_bold,
        italic=config.y.tick_label_italic,
        rotation=config.y.tick_label_rotation,
    )

    if is_3d:
        # mplot3d's ZAxis is a plain matplotlib Axis subclass, so
        # the same locator/formatter/tick-params helpers the X and
        # Y axes go through apply unchanged. Z has no "match X"
        # color flags of its own (the Style tab's per-axis color
        # forms are X/Y/Y2 only), so it simply follows X's colors.
        apply_axis_ticks(
            canvas.axes.zaxis,
            config.z.tick_mode, config.z.tick_count,
            config.z.tick_step, config.z.tick_format,
            config.z.tick_format_custom,
            direction=config.z.tick_direction,
            minor_enabled=config.z.minor_ticks,
            minor_direction=config.z.minor_tick_direction,
            major_color=config.x.major_tick_color,
            minor_color=config.x.minor_tick_color,
            labelcolor=config.x.tick_label_color)
        apply_tick_label_font(
            canvas.axes.zaxis,
            config.x.tick_label_font_size,
            config.x.tick_label_font_family,
            bold=config.x.tick_label_bold,
            italic=config.x.tick_label_italic,
            rotation=config.x.tick_label_rotation,
        )

    apply_spine_colors(
        canvas.axes, canvas.axes2,
        config.x.spine_color,
        resolve_axis_color(
            "y", config.y.spine_color,
            config.y.match_x_colors,
            config.x.spine_color),
        resolve_axis_color(
            "y2", config.y2.spine_color,
            config.y2.match_x_colors,
            config.x.spine_color))

    grid_alpha = config.grid_alpha
    minor_grid_alpha = config.minor_grid_alpha
    if is_3d:
        # Axes3D.grid() takes no `axis`/`which`/`alpha` -- it draws
        # the three panes' gridlines as one unit (any kwarg passed
        # is silently ignored AND forces visible=True, so the 2-D
        # per-axis calls below would turn the grid permanently on).
        # Show it when any of the three axes wants a grid.
        canvas.axes.grid(
            visible=(
                config.x.show_grid
                or config.y.show_grid
                or config.z.show_grid
            ))
    else:
        if config.x.show_grid:
            canvas.axes.grid(visible=True, axis="x", alpha=grid_alpha)
        else:
            canvas.axes.grid(visible=False, axis="x")
        if config.x.show_minor_grid:
            canvas.axes.grid(visible=True, axis="x", which="minor", alpha=minor_grid_alpha)
        else:
            canvas.axes.grid(visible=False, axis="x", which="minor")
        if config.y.show_grid:
            canvas.axes.grid(visible=True, axis="y", alpha=grid_alpha)
        else:
            canvas.axes.grid(visible=False, axis="y")
        if config.y.show_minor_grid:
            canvas.axes.grid(visible=True, axis="y", which="minor", alpha=minor_grid_alpha)
        else:
            canvas.axes.grid(visible=False, axis="y", which="minor")

    if has_axes:
        canvas.axes.set_axis_on()
    else:
        # Rather than skipping the X/Y configuration above piece by
        # piece, let it run and then hide every axis artist at once:
        # set_axis_off() drops ticks, tick labels, axis labels,
        # spines and gridlines from the draw, but not the title or
        # the legend, which a pie still uses. axes.clear() resets
        # it, but set_axis_on() above keeps that explicit.
        canvas.axes.set_axis_off()

    legend = None
    placement_kwargs = {}
    if config.show_legend and chart.data_series:
        # Combine handles/labels from both axes since twinx() legends
        # are independent by default.
        handles, labels = canvas.axes.get_legend_handles_labels()
        if canvas.axes2 is not None:
            handles2, labels2 = canvas.axes2.get_legend_handles_labels()
            handles += handles2
            labels += labels2
        handles = add_fill_legend_swatches(chart, artist_series_map, handles, twin_y_artists)
        # Skip drawing the legend when there are no handles to show
        # (e.g. a chart with only an unlabeled Heatmap series, or any
        # chart where nothing has a label) -- matplotlib would
        # otherwise draw an empty framed legend box over the plot.
        if handles:
            placement_kwargs = resolve_legend_placement(
                config.legend_position,
                config.legend_custom_x,
                config.legend_custom_y,
                config.legend_custom_anchor,
            )
            legend = build_legend(
                canvas.axes, handles, labels,
                config.legend_font_family,
                config.legend_font_size,
                config.legend_bg_color,
                show_frame=config.legend_show_frame,
                columns=config.legend_columns,
                bg_alpha=config.legend_bg_alpha,
                placement_kwargs=placement_kwargs,
            )
            if legend is not None:
                # Map legend items (handles & labels) back to series/fit index
                for handle_art, text_art, orig_handle in zip(
                    legend.legend_handles, legend.get_texts(), handles, strict=False
                ):
                    series_idx = resolve_series_index_for_handle(artist_series_map, orig_handle)
                    if series_idx is not None and interactive:
                        handle_art.set_picker(True)
                        text_art.set_picker(True)
                        artist_series_map[handle_art] = series_idx
                        artist_series_map[text_art] = series_idx

    tight_layout_kwargs = {
        "pad": config.chart_padding,
        "w_pad": config.chart_padding_w,
        "h_pad": config.chart_padding_h,
        "rect": (0, 0, 1, config.top_margin),
    }
    # Reserve room for the secondary axis label/ticks so they aren't
    # clipped at the right edge of the figure.
    apply_layout_with_legend(
        canvas.fig, tight_layout_kwargs,
        legend_placed_outside=(
            legend is not None and placement_kwargs.get("bbox_to_anchor") is not None
        ),
        is_3d=is_3d,
    )

    # Store original limits for zoom reset functionality
    canvas.store_original_limits()

    # Refresh canvas
    canvas.draw()

    return ChartRenderResult(series_errors=series_errors, colorbar=colorbar)


def render_chart_to_png(chart, resolved_series_data, size_defaults, *, max_size_px: tuple[int, int] | None = None) -> bytes | None:
    """Render `chart` to PNG bytes using a headless canvas -- no Qt widget
    involved, safe to call from any thread (see HeadlessChartCanvas).

    `max_size_px` (width, height), when given, lowers the saved image's DPI so
    the picture fits that box (never raises it above the chart's own DPI): a
    small thumbnail does not need the full-size render. The figure's size in
    inches is unchanged, so the layout is the same as at full resolution.

    Returns None on any render failure (logged at debug level) rather than
    raising, so a background-task caller can treat it the same as today's
    synchronous "couldn't render" case: leave the cache entry as a miss.
    """
    import io

    from pandaplot.gui.components.tabs.chart.headless_chart_canvas import HeadlessChartCanvas

    try:
        canvas = HeadlessChartCanvas(
            width=cm_to_inches(size_defaults.default_width_cm),
            height=cm_to_inches(size_defaults.default_height_cm),
            dpi=size_defaults.dpi,
        )
        render_chart(chart, canvas, resolved_series_data, size_defaults, interactive=False)
        buf = io.BytesIO()
        # render_chart() has applied the chart's own DPI (or the default) to the figure.
        # A snapshot is a static image: without an explicit figure background it
        # would stay transparent and dark text would vanish on a dark preview.
        facecolor = chart.style.figure_background_color or "white"
        save_dpi = canvas.fig.dpi
        if max_size_px is not None:
            width_in, height_in = canvas.fig.get_size_inches()
            save_dpi = min(save_dpi, max_size_px[0] / width_in, max_size_px[1] / height_in)
        canvas.fig.savefig(buf, format="png", dpi=save_dpi, bbox_inches="tight", facecolor=facecolor)
        return buf.getvalue()
    except Exception as e:  # noqa: BLE001 -- background-render boundary -- any failure must become a cache miss, not crash the task
        logger.debug("Failed to render chart %s headlessly: %s", chart.id, e)
    return None


def render_chart_to_qimage(
    chart, resolved_series_data, size_defaults, *, max_size_px: tuple[int, int] | None = None,
) -> QImage | None:
    """render_chart_to_png(), decoded into a QImage; None on any render failure."""
    png_bytes = render_chart_to_png(chart, resolved_series_data, size_defaults, max_size_px=max_size_px)
    if png_bytes is None:
        return None
    qimg = QImage()
    return qimg if qimg.loadFromData(png_bytes) else None


# Series types whose renderers convert X/Y/Z with np.asarray(dtype=float): text
# such as "10" is drawn at 10 (and text that is not a number draws nothing),
# never as a category, so their range must not use matplotlib's categorical
# index (see compute_axis_data_range).
NUMERIC_COORDINATE_SERIES_TYPES = frozenset({
    SeriesType.HEATMAP, SeriesType.SURFACE, SeriesType.WIREFRAME, SeriesType.TRISURF, SeriesType.BAR3D,
})


def axis_positions(values, categories: dict) -> np.ndarray:
    """Positions `values` take on an axis: themselves when numeric, otherwise
    (text labels such as "Q1 2024") the index matplotlib's categorical axis
    gives each distinct label, in order of first appearance. Text that looks
    like a number ("1") is still a label, as it is for matplotlib.

    Args:
        values: One series' values for the axis.
        categories: Label -> index, shared by every series on the axis and
            extended in place with labels not seen yet.

    Returns:
        A float array with one position per value.
    """
    labels = np.asarray(values)
    has_text = labels.dtype.kind in "USO" and any(isinstance(label, (str, bytes)) for label in labels)
    if not has_text:
        try:
            return np.asarray(labels, dtype=float)
        except (TypeError, ValueError):
            pass
    return np.array([categories.setdefault(label, len(categories)) for label in labels], dtype=float)


def compute_axis_data_range(project, data_series, prefix: str, *, positive_only: bool = False,
                            hist_density_bins: int | None = None) -> tuple[float, float] | None:
    """Compute (min, max) across every series plotted against the given
    axis (`prefix` in "x", "y", "y2", "z"). All series contribute to "x"
    and to "z" (a 3-D chart has no secondary anything to filter by);
    "y"/"y2" are filtered by `series.y_axis`, and a series' twin Y column
    (#402) contributes to the opposite one. Returns None if no series
    have resolvable data for this axis (no series yet, every reference is
    broken, or -- for "z" -- no series on the chart carries a Z column at
    all) -- callers fall back to a fixed default range in that case.

    Each series' own `series_type` (not a chart-wide type) governs whether
    it needs an x-column, so mixed-type charts do not apply one series'
    column requirements to another. A stacked series (SeriesTypeSpec.
    is_stacked) contributes the tops of its stacked bars to "y"/"y2", not
    its raw values. Text values (a categorical axis) count as their category
    index, 0..n-1 in order of first appearance across the series (see
    axis_positions), except for series types in
    NUMERIC_COORDINATE_SERIES_TYPES, whose renderers read text as numbers.

    `positive_only` should be True for a Log-scaled axis: matplotlib's
    autoscale silently ignores non-positive values on a log axis, and this
    matches that behavior instead of letting them leak into the Range card
    or set_xlim/set_ylim.

    A Density series spans its KDE grid on X and the estimated density on Y
    (the renderer's own coordinates, not the raw column). `hist_density_bins`
    is the chart's bin count when Hist series are drawn normalized (a Density
    chart): they then span their values on X and 0..peak bar height on Y."""
    from pandaplot.models.project.items.chart import YAxis

    ranges: list[tuple[float, float]] = []
    # Only ever one axis' series reach the stacking below ("y" and "y2" are
    # filtered apart above), so one stack covers them all.
    bar_stack: BarStack = {}
    categories: dict = {}
    box_count = 0
    for series in data_series:
        on_twin_axis = False
        if prefix in ("y", "y2"):
            wanted_axis = YAxis.SECONDARY if prefix == "y2" else YAxis.PRIMARY
            on_twin_axis = series.y_axis != wanted_axis
            if on_twin_axis and series.twin_y_axis != wanted_axis:
                continue
        data = resolve_series_data(project, series)
        if data.error:
            continue
        if on_twin_axis:
            # Only the twin values sit on this axis; line/scatter (the only
            # types with a twin column) take the plain-array branch below.
            if data.twin_y_data is None:
                continue
            data = SeriesData(data.x_data, data.twin_y_data, None, None, None, None, None)
        if series.series_type == SeriesType.BOX:
            # Boxes have no x_data: they sit on numbered slots (see
            # render_box_series), so X spans the slots and y is the numeric
            # values the renderer itself would plot.
            if prefix == "x":
                box_count += 1 if box_numeric_values(data.y_data).size else 0
                continue
            values = box_numeric_values(data.y_data)
        elif series.series_type == SeriesType.DENSITY:
            curve = compute_density_curve(data.y_data, series.style.bandwidth)
            if curve is None:
                continue
            values = curve[0] if prefix == "x" else curve[1]
            if prefix != "x" and series.style.fill_enabled:
                # The fill is drawn down to y=0, so the range must reach it
                # (a log axis drops it again via `positive_only` below).
                values = np.append(values, 0.0)
        elif series.series_type == SeriesType.HIST and hist_density_bins is not None:
            sample = finite_numeric_values(data.y_data)
            if sample.size == 0:
                continue
            # np.histogram widens the bin range of a constant sample, so the
            # edges (not the raw values) are what the bars actually span.
            heights, edges = np.histogram(sample, bins=hist_density_bins, density=True)
            values = edges if prefix == "x" else np.array([0.0, heights.max()])
        else:
            arr = {"x": data.x_data, "z": data.z_data}.get(prefix, data.y_data)
            if arr is None:
                continue
            if prefix in ("y", "y2") and SERIES_TYPE_SPECS[series.series_type].is_stacked:
                # A stacked series reaches up to the top of its stack, not just
                # its own values -- stacked in the same order update_chart draws
                # them, so the range matches what's actually on screen.
                arr = place_on_stack(data.x_data, data.y_data, bar_stack) + np.asarray(data.y_data, dtype=float)
            if series.series_type in NUMERIC_COORDINATE_SERIES_TYPES:
                try:
                    values = np.asarray(arr, dtype=float)
                except (TypeError, ValueError):
                    continue
            else:
                values = axis_positions(arr, categories)
            values = values[np.isfinite(values)]
        if positive_only:
            values = values[values > 0]
        if values.size:
            ranges.append((float(values.min()), float(values.max())))

    if box_count:
        # Slots 1..box_count, half a slot of margin either side (matplotlib's
        # own boxplot default), which also fits any box_width up to 1.
        ranges.append((0.5, box_count + 0.5))
    if not ranges:
        return None
    return (min(r[0] for r in ranges), max(r[1] for r in ranges))


# A chart that was last drawn at least this fast is redrawn with every change of an edit that goes on, such as typing.
# A small chart takes 70 to 90 ms on a slow machine and must still follow the edit.
IMMEDIATE_REDRAW_SECONDS = 0.1
# A slower chart is redrawn once, this long after the last change.
REDRAW_DELAY_MS = 200


class ChartEditorWidget(PWidget):
    """
    A chart editor widget with configuration options and live preview.
    """

    # Minimum interval between hover pick-tests in _on_canvas_motion. Mouse
    # moves fire far more often than this; without a floor, retesting every
    # mapped artist's `contains()` on each one scales with chart size and
    # can make large charts feel unresponsive while panning the mouse.
    _HOVER_THROTTLE_SECONDS = 0.05

    def __init__(self, app_context: AppContext, chart: Chart, parent: QWidget):
        super().__init__(app_context=app_context, parent=parent)
        self.chart = chart

        # Colorbar drawn for the current colormap/heatmap render, if any. It
        # lives on its own figure axes (not the main axes cleared each
        # render), so update_chart must explicitly remove the previous one
        # before drawing again, or stale colorbars would accumulate.
        self._colorbar = None
        # Maps a rendered artist (or a legend handle/text standing in for
        # one) to the data-series/fit index that produced it, so a
        # `pick_event` on either can be traced back to a series. Rebuilt
        # from scratch on every update_chart() (see axes.clear() below).
        self._artist_series_map: dict = {}
        # Artists drawn for a series' twin Y column (#402); see render_chart.
        self._twin_y_artists: set = set()
        self._last_hover_check_time: float = 0.0
        # Trailing-edge state for the hover throttle: the most recent
        # motion event skipped by it, and whether a timer is already
        # queued to re-check it (see _schedule_hover_flush).
        self._pending_hover_event = None
        self._hover_flush_scheduled: bool = False
        # See request_redraw(). The timer is a child, so a pending redraw goes away with the widget.
        self._last_redraw_seconds: float = 0.0
        self._redraw_timer = QTimer(self)
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.setInterval(REDRAW_DELAY_MS)
        self._redraw_timer.timeout.connect(self.refresh_chart)
        # True while the preview stack shows the empty-state page; used to detect the empty -> canvas switch.
        self._showing_empty_state: bool = False

        # Must exist before _initialize() builds the toolbar, which binds its actions.
        self._toolbar_icons = ActionIcons(app_context)

        self._initialize()
        self.load_chart_config()
        self.update_chart()

        # Apply theme after UI is fully constructed
        QTimer.singleShot(100, self._apply_theme)

        # Fit the chart to the preview panel once the layout has settled and
        # the panel's real viewport size is known (a new chart has no saved
        # size yet, so start it filling the visible preview area).
        QTimer.singleShot(100, self._apply_initial_fit_size)

    @override
    def _apply_theme(self):
        """Apply theme-specific styling to all components."""
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()

        # Get theme-appropriate colors
        card_bg = palette.get("card_bg", "#f8f9fa")
        card_border = palette.get("card_border", "#dee2e6")
        base_fg = palette.get("base_fg", "#000000")
        secondary_fg = palette.get("secondary_fg", "#555555")

        # Apply styling to preview frame
        self.preview_frame.setStyleSheet(f"""
            QFrame {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: 6px;
            }}
        """)

        # Apply styling to status frame
        self.status_frame.setStyleSheet(f"""
            QFrame {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: 6px;
                padding: 1px;
            }}
        """)

        # Apply styling to dataset label
        self.dataset_label.setStyleSheet(f"color: {secondary_fg}; font-size: 12px;")

        # Apply styling to status label (preserve color logic based on current text)
        self._update_status_label_style()
        self.status_icon.retint()

        # Apply theme to toolbar if it exists
        self._apply_toolbar_theme()
        self._toolbar_icons.retint()

        # Apply theme to chart canvas navigation if it exists
        self.chart_canvas.apply_navigation_theme(base_fg, card_bg, card_border)

        self.empty_state_panel.set_tokens(theme_manager.get_design_tokens())

    def _apply_toolbar_theme(self):
        """Apply theme-aware styling to the preview toolbar."""
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        base_fg = palette.get("base_fg", "#000000")
        card_bg = palette.get("card_bg", "#f8f9fa")
        card_border = palette.get("card_border", "#dee2e6")

        self.preview_toolbar.setStyleSheet(f"""
            QToolBar {{
                background-color: {card_bg};
                border-bottom: 1px solid {card_border};
                padding: 4px;
                color: {base_fg};
            }}
            QToolBar QToolButton {{
                color: {base_fg};
                background-color: transparent;
                border: none;
                padding: 6px 10px;
                margin: 1px;
                border-radius: 3px;
                font-weight: 500;
            }}
            QToolBar QToolButton:hover {{
                background-color: {card_border};
                color: {base_fg};
            }}
            QToolBar QToolButton:pressed {{
                background-color: {card_border};
                color: {base_fg};
            }}
        """)

    def _update_status_label_style(self):
        """Update status label styling based on current status and theme."""
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        secondary_fg = palette.get("secondary_fg", "#555555")

        status_text = self.status_label.text()

        # Determine color based on status
        if "Modified" in status_text:
            color = "#ffc107"  # Warning yellow
        elif "Saved" in status_text:
            color = "#28a745"  # Success green
        elif "Error" in status_text:
            color = "#dc3545"  # Error red
        else:
            color = secondary_fg  # Default theme color

        self.status_label.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: bold;")

    @override
    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(4)

        # Main content area with splitter
        self.create_content_section(layout)

        # Status bar
        self.create_status_section(layout)

    def setup_event_subscriptions(self):
        """Set up event subscriptions for the chart editor."""
        # Subscribe to config updates to adjust display settings like DPI
        self.subscribe_to_event(ConfigEvents.CONFIG_UPDATED, self._on_config_updated)
        # The status line names the chart's datasets, so a rename, removal or restore must refresh it.
        self.subscribe_to_event(ProjectEvents.PROJECT_ITEM_RENAMED, self._on_project_item_changed)
        self.subscribe_to_event(ProjectEvents.PROJECT_ITEM_REMOVED, self._on_project_item_changed)
        self.subscribe_to_event(ProjectEvents.PROJECT_ITEM_ADDED, self._on_project_item_added)

    def _on_project_item_changed(self, event_data: dict) -> None:
        """Refresh the status line when one of the chart's datasets is renamed or removed."""
        if event_data.get("item_id") in {series.dataset_id for series in self.chart.data_series}:
            self._update_dataset_label()

    def _on_project_item_added(self, event_data: dict) -> None:
        """Refresh the status line when one of the chart's datasets is added back.

        Undoing a delete emits PROJECT_ITEM_ADDED only for the restored item, so a dataset
        restored inside a folder is found by checking the folder's subtree. A fit keeps its
        source dataset's id when that dataset is deleted, and its chart gets no CHART_UPDATED
        on undo, so without this the line would keep showing the id instead of the name.
        """
        item_id = event_data.get("item_id")
        dataset_ids = {series.dataset_id for series in self.chart.data_series}
        if not item_id or not dataset_ids:
            return
        if item_id in dataset_ids:
            self._update_dataset_label()
            return
        project = self.app_context.get_app_state().current_project
        if project is None:
            return
        item = project.find_item(item_id)
        if item is not None and any(project.is_item_or_descendant(item, dataset_id) for dataset_id in dataset_ids):
            self._update_dataset_label()

    def _on_config_updated(self, data):
        """Handle config.updated events to apply display changes (e.g., DPI)."""
        try:
            cfg = data.get("config") if isinstance(data, dict) else None
            if not cfg:
                return
            dpi = getattr(getattr(cfg, "chart_display", None), "dpi", None)
            if dpi and isValid(self.chart_canvas):
                self.chart_canvas.set_dpi(
                    dpi,
                    pad=self.chart.config.chart_padding,
                    w_pad=self.chart.config.chart_padding_w,
                    h_pad=self.chart.config.chart_padding_h,
                    top_margin=self.chart.config.top_margin,
                )
        except Exception:
            self.logger.exception("Failed applying updated DPI setting")

    def create_content_section(self, layout):
        """Create the main content section with chart preview only."""
        # Chart preview section (full width, no configuration panel)
        self.create_chart_preview_section(layout)

    def create_chart_preview_section(self, layout):
        """Create the chart preview section."""
        self.preview_frame = QFrame()
        # Set size policy to expand and take all available space
        self.preview_frame.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        preview_layout = QVBoxLayout(self.preview_frame)
        preview_layout.setContentsMargins(10, 10, 10, 10)

        # Preview toolbar with chart actions and size controls
        self.preview_toolbar = QToolBar()
        self.preview_toolbar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.preview_toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.preview_toolbar.setIconSize(QSize(DEFAULT_ICON_SIZE, DEFAULT_ICON_SIZE))

        # Add chart actions
        self.create_chart_toolbar_actions(self.preview_toolbar)

        # Fetch preferred DPI and default chart size from config manager
        dpi = 100
        default_width_cm = 20
        default_height_cm = 15
        try:
            cfg_manager = self.app_context.get_manager(ConfigManager)
            cfg = getattr(cfg_manager, "config", None)
            chart_display = getattr(cfg, "chart_display", None) if cfg else None
            if chart_display:
                dpi = getattr(chart_display, "dpi", dpi) or dpi
                default_width_cm = getattr(chart_display, "default_width_cm", default_width_cm) or default_width_cm
                default_height_cm = getattr(chart_display, "default_height_cm", default_height_cm) or default_height_cm
        except Exception:
            self.logger.debug("Could not read chart-display defaults from config; using hardcoded fallback", exc_info=True)

        # Resolve the initial canvas size/DPI, preferring per-chart overrides
        # (chart.config) over the app-wide Settings defaults fetched above.
        width_cm, height_cm, dpi = resolve_chart_size(
            self.chart.config.width_cm, self.chart.config.height_cm,
            self.chart.config.dpi, default_width_cm, default_height_cm, dpi,
        )

        # Chart canvas
        self.chart_canvas = ChartCanvas(
            width=cm_to_inches(width_cm), height=cm_to_inches(height_cm), dpi=dpi)
        self.chart_canvas.mpl_connect("pick_event", self._on_pick_event)
        self.chart_canvas.mpl_connect("motion_notify_event", self._on_canvas_motion)
        self.chart_canvas.mpl_connect("figure_leave_event", self._on_canvas_leave)
        self.chart_canvas.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        # Combine our chart-action toolbar and matplotlib's pan/zoom/save
        # toolbar into a single row instead of stacking them, to save space.
        toolbar_row = QHBoxLayout()
        toolbar_row.setContentsMargins(0, 0, 0, 0)
        toolbar_row.setSpacing(4)
        toolbar_row.addWidget(self.preview_toolbar)
        if hasattr(self.chart_canvas, "navigation_toolbar"):
            nav_toolbar = self.chart_canvas.navigation_toolbar
            nav_toolbar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            toolbar_row.addWidget(nav_toolbar)
            nav_toolbar.aboutToReadFigure.connect(self.flush_pending_redraw)
            nav_toolbar.show()  # the canvas keeps it hidden until a layout adopts it
        toolbar_row.addStretch()
        preview_layout.addLayout(toolbar_row)

        # Wrap chart canvas in scroll area for large charts
        canvas_scroll = QScrollArea()
        canvas_scroll.setWidgetResizable(False)
        canvas_scroll.setWidget(self.chart_canvas)
        canvas_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        canvas_scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )
        canvas_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        canvas_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self.canvas_scroll = canvas_scroll

        self.empty_state_panel = EmptyStatePanel(
            self.app_context,
            heading="This chart has no data yet",
            description="Add a series to plot columns from one of your datasets.",
            icon_name="chart-line",
            actions=[("Add Series", self._on_empty_add_series), ("Import Data", self._on_empty_import_data)],
        )

        # The canvas page is shown once the chart has a series; the empty-state page until then.
        self.preview_stack = QStackedWidget()
        self.preview_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.preview_stack.addWidget(canvas_scroll)
        self.preview_stack.addWidget(self.empty_state_panel)
        preview_layout.addWidget(self.preview_stack)

        layout.addWidget(self.preview_frame)

    def create_status_section(self, layout):
        """Create the status section."""
        self.status_frame = QFrame()
        # Set fixed height to prevent expansion
        self.status_frame.setFixedHeight(30)
        self.status_frame.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        status_layout = QHBoxLayout(self.status_frame)
        status_layout.setContentsMargins(8, 1, 8, 1)
        status_layout.setSpacing(4)

        self.dataset_label = QLabel()
        status_layout.addWidget(self.dataset_label)
        self._update_dataset_label()

        status_layout.addStretch()

        self.status_icon = IconLabel(self.app_context, "check", role=IconRole.SUCCESS)
        # The status frame's QFrame rule would otherwise draw its border and padding around the icon.
        self.status_icon.setStyleSheet("border: none; padding: 0; background: transparent;")
        self.status_icon.hide()
        status_layout.addWidget(self.status_icon)

        self.status_label = QLabel("Ready")
        status_layout.addWidget(self.status_label)

        layout.addWidget(self.status_frame)

    def create_chart_toolbar_actions(self, toolbar):
        """Create toolbar actions for chart operations."""
        # Refresh action: re-read the current dataset values and redraw. The
        # chart already refreshes automatically on dataset changes, but this
        # lets the user force a redraw on demand.
        refresh_action = QAction("Refresh", self)
        self._toolbar_icons.bind(refresh_action, "arrows-clockwise")
        refresh_action.setToolTip("Reload data from the datasets and redraw the chart")
        refresh_action.triggered.connect(self._on_refresh)
        toolbar.addAction(refresh_action)

        # Reset action
        reset_action = QAction("Reset", self)
        self._toolbar_icons.bind(reset_action, "arrow-counter-clockwise")
        reset_action.triggered.connect(self.reset_chart)
        toolbar.addAction(reset_action)

        # Reset zoom button (the nav toolbar's own Home/Back/Forward are
        # removed since they rely on a view stack that goes stale whenever
        # the chart re-renders; this uses the chart's own tracked limits)
        reset_zoom_action = QAction("Reset Zoom", self)
        self._toolbar_icons.bind(reset_zoom_action, "magnifying-glass-minus")
        reset_zoom_action.setToolTip("Reset chart zoom to fit all data")
        reset_zoom_action.triggered.connect(self._on_reset_zoom)
        toolbar.addAction(reset_zoom_action)

        self._swap_axes_action = QAction("Swap X/Y", toolbar)
        self._toolbar_icons.bind(self._swap_axes_action, "arrows-left-right")
        self._swap_axes_action.setToolTip("Swap the X and Y axes, including their titles, scales and ranges")
        self._swap_axes_action.triggered.connect(self._on_swap_axes)
        toolbar.addAction(self._swap_axes_action)
        self._update_swap_axes_visibility()

    def load_chart_config(self):
        """Load chart configuration into UI controls."""
        # No configuration UI to load since it's now in the side panel

    def update_chart(self):
        """Update the chart preview now, which also covers a redraw that was still pending."""
        self._redraw_timer.stop()
        # Guard: Check if widget still exists
        if not isValid(self.chart_canvas):
            self.logger.debug("Chart canvas already deleted, skipping update")
            return

        started = time.perf_counter()
        self._update_swap_axes_visibility()
        self._update_empty_state()
        self._update_dataset_label()

        try:
            project = self.app_context.get_app_state().current_project
            resolved_series_data = resolve_chart_series_data(project, self.chart)
            size_defaults = resolve_chart_size_defaults(self.app_context)
            # render_chart removes the previous colorbar; drop the reference
            # first so a render that then fails can't leave it dangling.
            previous_colorbar, self._colorbar = self._colorbar, None
            result = render_chart(
                self.chart, self.chart_canvas, resolved_series_data, size_defaults,
                existing_colorbar=previous_colorbar, interactive=True,
                artist_series_map=self._artist_series_map,
                twin_y_artists=self._twin_y_artists,
            )
            self._colorbar = result.colorbar
            if result.series_errors:
                self.update_status("Skipped: " + "; ".join(result.series_errors))
            else:
                self.update_status("Ready")
        except Exception as e:
            self.logger.exception("Error updating chart")
            self.update_status(f"Chart error: {e!s}")
        self._last_redraw_seconds = time.perf_counter() - started

    def _update_empty_state(self) -> None:
        """Show the empty-state page while the chart has no series, and the canvas page otherwise.

        The navigation toolbar is disabled while the empty-state page is shown. When the first series appears on a
        chart without a saved size, the canvas is fitted to the preview panel once the page switch has been laid out.
        """
        empty = not self.chart.data_series
        was_empty = self._showing_empty_state
        self._showing_empty_state = empty
        self.preview_stack.setCurrentWidget(self.empty_state_panel if empty else self.canvas_scroll)

        nav_toolbar = getattr(self.chart_canvas, "navigation_toolbar", None)
        if nav_toolbar is not None and isValid(nav_toolbar):
            nav_toolbar.setEnabled(not empty)

        if was_empty and not empty and self.chart.config.width_cm is None and self.chart.config.height_cm is None:
            QTimer.singleShot(0, self._apply_initial_fit_size)

    def _update_dataset_label(self) -> None:
        """Show "No series" or the names of the datasets the chart's series draw from."""
        if not isValid(self.dataset_label):
            return
        if not self.chart.data_series:
            self.dataset_label.setText("No series")
            return
        project = self.app_context.get_app_state().current_project
        names = []
        for dataset_id in dict.fromkeys(series.dataset_id for series in self.chart.data_series):
            item = project.find_item(dataset_id) if project is not None else None
            names.append(item.name if item is not None else str(dataset_id))
        self.dataset_label.setText(f"Datasets: {', '.join(names)}")

    def _on_empty_add_series(self) -> None:
        """Open the Add Series dialog for this chart from the empty-state panel."""
        command = AddSeriesFromDialogCommand(self.app_context, self.chart.id, parent=self.window())
        self.app_context.get_command_executor().execute_command(command)

    def _on_empty_import_data(self) -> None:
        """Open the data import flow from the empty-state panel."""
        self.app_context.get_command_executor().execute_command(ImportDataCommand(self.app_context))

    def _resolve_series_index_for_handle(self, handle):
        """Resolve a legend handle to a series/fit index via this widget's
        artist-to-series map, as rebuilt by the last render (see the
        module-level resolve_series_index_for_handle)."""
        return resolve_series_index_for_handle(self._artist_series_map, handle)

    def _add_fill_legend_swatches(self, handles: list) -> list:
        """Widget-level entry point to the module-level add_fill_legend_swatches,
        using this widget's artist-to-series map as rebuilt by the last render."""
        return add_fill_legend_swatches(self.chart, self._artist_series_map, handles, self._twin_y_artists)

    def _find_fill_artist_for_series(self, series_idx):
        """The fill PolyCollection tracked for `series_idx` by the last render."""
        return find_fill_artist_for_series(self._artist_series_map, series_idx)

    def _on_pick_event(self, event):
        """Handle click/pick events on chart artists (lines, scatter points, legend, etc.).

        Matplotlib still emits `pick_event` mid pan/zoom gesture (the
        toolbar's drag handling doesn't suppress it), so a click that's
        actually panning/zooming the view must not also steal the sidebar
        selection.
        """
        toolbar = getattr(self.chart_canvas, "toolbar", None)
        if toolbar is not None and getattr(toolbar, "mode", None):
            return
        artist = getattr(event, "artist", None)
        if artist in self._artist_series_map:
            series_index = self._artist_series_map[artist]
            kind = "fit" if self.chart.data_series[series_index].is_fit else "series"
            self.publish_event(
                ChartEvents.SERIES_SELECTED,
                SeriesSelectedData(
                    chart_id=self.chart.id,
                    series_index=series_index,
                    kind=kind,
                ).to_dict(),
            )

    def _on_canvas_motion(self, event):
        """Show a pointing-hand cursor while hovering a clickable series/fit
        artist, so the click-to-select feature is discoverable rather than
        relying on the user to guess it's there.

        Throttled: `contains()` scans each mapped artist's plotted points,
        and a chart can have one mapped artist per bar/data point, so
        testing all of them on every raw mouse-move (which fire far faster
        than the eye can perceive) would scale with chart size and could
        make large charts feel unresponsive while panning the mouse. A
        throttled-away event isn't just dropped, though: it's kept as
        `_pending_hover_event` and re-evaluated by a trailing timer, so the
        cursor still settles on the pointer's *final* position instead of
        possibly freezing on a stale hit-test from mid-gesture.
        """
        if not isValid(self.chart_canvas):
            return
        # The pick handler suppresses picks during a pan/zoom drag for the
        # same reason (see _on_pick_event) -- also leave the toolbar's own
        # pan/zoom cursor alone here rather than fighting it every move.
        toolbar = getattr(self.chart_canvas, "toolbar", None)
        if toolbar is not None and getattr(toolbar, "mode", None):
            return

        now = time.monotonic()
        if now - self._last_hover_check_time < self._HOVER_THROTTLE_SECONDS:
            self._schedule_hover_flush(event)
            return
        self._last_hover_check_time = now
        self._pending_hover_event = None
        self._apply_hover_cursor(event)

    def _schedule_hover_flush(self, event):
        """Remember `event` as the position to re-check once the throttle
        window clears, coalescing any events already waiting -- at most one
        trailing timer is ever in flight."""
        self._pending_hover_event = event
        if self._hover_flush_scheduled:
            return
        self._hover_flush_scheduled = True
        remaining = self._HOVER_THROTTLE_SECONDS - (time.monotonic() - self._last_hover_check_time)
        QTimer.singleShot(max(0, int(remaining * 1000)), self._flush_pending_hover)

    def _flush_pending_hover(self):
        self._hover_flush_scheduled = False
        event = self._pending_hover_event
        self._pending_hover_event = None
        if event is None or not isValid(self.chart_canvas):
            return
        toolbar = getattr(self.chart_canvas, "toolbar", None)
        if toolbar is not None and getattr(toolbar, "mode", None):
            return
        self._last_hover_check_time = time.monotonic()
        self._apply_hover_cursor(event)

    def _apply_hover_cursor(self, event):
        # No `inaxes` gate: an outside-positioned legend (outside_right/top/
        # bottom, or a custom anchor beyond the axes) reports `inaxes is
        # None` there even though its handles/texts are still pickable --
        # `contains()` itself works off screen pixel coordinates, not axes
        # membership, so it doesn't need one either.
        hovering_pickable = any(
            artist.contains(event)[0] for artist in self._artist_series_map
        )
        cursor = Qt.CursorShape.PointingHandCursor if hovering_pickable else Qt.CursorShape.ArrowCursor
        self.chart_canvas.setCursor(cursor)

    def _on_canvas_leave(self, event):
        """Reset the cursor when the mouse leaves the canvas entirely --
        otherwise it can be left stuck as a pointing hand, since no further
        `motion_notify_event`s fire outside the canvas to reset it. Also
        drops any pending trailing hover check -- it would otherwise fire
        moments later using a stale (now off-canvas) position and stomp on
        the arrow cursor this just set."""
        self._pending_hover_event = None
        if isValid(self.chart_canvas):
            self.chart_canvas.setCursor(Qt.CursorShape.ArrowCursor)

    def reset_chart(self):
        """Reset chart to default configuration."""
        self.chart._init_default_config()
        self.update_chart()
        self.update_status("Reset to defaults", success=True)

        # Reset status after 2 seconds
        QTimer.singleShot(2000, lambda: self.update_status("Ready"))

    def update_status(self, status: str, *, success: bool = False) -> None:
        """Update the status label.

        Args:
            status: The plain status text.
            success: Show the check icon beside the text; any other status hides it again.
        """
        # Guard: Check if widget still exists
        if not isValid(self.status_label):
            return

        self.status_label.setText(status)
        self.status_icon.setVisible(success)
        self._update_status_label_style()

    def _apply_initial_fit_size(self):
        """Size a freshly opened chart to fill the visible preview panel.

        Runs once, shortly after construction, once the scroll area has a
        real viewport size to measure. Has no effect if the widget was
        already closed or the panel hasn't been laid out yet, or if this
        chart already has a per-chart width/height saved in its config
        (in which case that saved size takes precedence and must not be
        overwritten by the fit-to-panel heuristic).
        Does nothing while the empty-state page is shown, because the canvas
        page has no meaningful viewport size then.

        The size is not an edit, so it is announced with CHART_UPDATED instead
        of a command: the chart tab redraws this editor, and the properties
        panel takes the size over without a reload (#837).
        """
        if not isValid(self.canvas_scroll) or not isValid(self.chart_canvas):
            return

        if self._showing_empty_state:
            return

        if self.chart.config.width_cm is not None or self.chart.config.height_cm is not None:
            return

        viewport = self.canvas_scroll.viewport()
        width_px = viewport.width()
        height_px = viewport.height()
        if width_px <= 0 or height_px <= 0:
            return

        width_cm, height_cm = fit_size_cm(
            width_px, height_px, self.chart_canvas.fig.dpi,
            min_width_cm=MIN_CHART_WIDTH_CM, max_width_cm=MAX_CHART_WIDTH_CM,
            min_height_cm=MIN_CHART_HEIGHT_CM, max_height_cm=MAX_CHART_HEIGHT_CM)

        self.chart.config.width_cm = width_cm
        self.chart.config.height_cm = height_cm
        self.publish_event(ChartEvents.CHART_UPDATED, ChartUpdatedData(
            chart_id=self.chart.id,
            update_type="initial_size_set",
        ).to_dict())

    def _on_refresh(self):
        """Reload data from the datasets and redraw the chart on demand."""
        self.refresh_chart()
        self.update_status("Refreshed", success=True)

        # Reset status after 2 seconds
        QTimer.singleShot(2000, lambda: self.update_status("Ready"))

    def _on_reset_zoom(self):
        """Handle reset zoom action."""
        if hasattr(self, "chart_canvas"):
            try:
                self.chart_canvas.reset_zoom()
                self.update_status("Zoom reset")
            except Exception as e:  # noqa: BLE001 -- GUI event-handler safety net -- an unexpected error here must not crash the UI
                self.update_status(f"Zoom reset error: {e!s}")

            # Reset status after 2 seconds
            QTimer.singleShot(2000, lambda: self.update_status("Ready"))

    def _update_swap_axes_visibility(self) -> None:
        """Show the swap action only on chart types that can be swapped."""
        action = getattr(self, "_swap_axes_action", None)
        if action is not None and isValid(action):
            action.setVisible(self.chart.supports_swap_axes)

    def _on_swap_axes(self):
        """Swap the chart's X and Y axes as an undoable command (#266)."""
        blocker = self.chart.swap_axes_blocker()
        if blocker is not None:
            self.update_status(blocker)
        else:
            command = SwapChartAxesCommand(self.app_context, chart_id=self.chart.id)
            if self.app_context.command_executor.execute_command(command):
                self.update_status("Swapped X and Y", success=True)
            else:
                self.update_status("Couldn't swap X and Y")
        QTimer.singleShot(2000, lambda: self.update_status("Ready"))

    def get_chart(self) -> Chart:
        """Get the current chart object."""
        return self.chart

    def request_redraw(self) -> None:
        """Redraw the chart for a change that may be one of many, such as a keystroke.

        A chart that draws fast is redrawn at once. For a slow one, which would
        make each keystroke wait, the changes of a burst share one redraw a
        moment after the last of them.
        """
        if self._redraw_timer.isActive() or self._last_redraw_seconds > IMMEDIATE_REDRAW_SECONDS:
            self._redraw_timer.start()
        else:
            self.refresh_chart()

    def flush_pending_redraw(self) -> None:
        """Do a pending redraw now, before something shows or reads the canvas."""
        if self._redraw_timer.isActive():
            self.refresh_chart()

    @override
    def showEvent(self, event: QShowEvent) -> None:
        self.flush_pending_redraw()
        super().showEvent(event)

    def refresh_chart(self):
        """Refresh the chart preview when configuration changes from external sources."""
        # Guard: Check if widget still exists
        if not isValid(self.chart_canvas):
            return

        self.update_chart()
