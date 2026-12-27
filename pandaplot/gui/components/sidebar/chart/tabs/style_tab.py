"""Style tab: chart-style card (title/subtitle font, padding, size, dpi) plus
the Line/Marker cards for whichever series/fit entry is currently selected.
"""
import copy
import logging

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from pandaplot.gui.components.common.card import Card
from pandaplot.gui.components.common.color_swatch_row import ColorSwatchRow
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.font_family_options import list_available_font_families
from pandaplot.gui.components.common.line_style_icons import build_line_style_icon
from pandaplot.gui.components.common.number_input import DecimalInput, IntegerInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.section_header import SectionHeader
from pandaplot.gui.components.common.slider_with_spinbox import SliderWithSpinbox
from pandaplot.gui.components.common.toggle_switch import ToggleSwitch
from pandaplot.gui.components.common.value_combo_box import ValueComboBox
from pandaplot.gui.components.sidebar.chart.series_source_picker import (
    FIT_ICON_NAME,
    SERIES_ICON_NAME,
    add_icon_item,
    retint_combo_icons,
)
from pandaplot.gui.components.sidebar.chart.tabs.axes_tab import AXES_SWATCH_PALETTE
from pandaplot.gui.resources.icon_library import build_icon
from pandaplot.models.chart.chart_configuration import (
    LineStyleType,
    MarkerType,
)
from pandaplot.models.chart.chart_type import ChartType
from pandaplot.models.chart.chart_type_spec import CHART_TYPE_SPECS
from pandaplot.models.chart.error_direction import ErrorDirection
from pandaplot.models.chart.series_style import (
    BoxSeriesStyle,
    ColormapSeriesStyle,
    DensitySeriesStyle,
    HeatmapSeriesStyle,
    Line3DSeriesStyle,
    LineSeriesStyle,
    PieSeriesStyle,
    Scatter3DSeriesStyle,
    ScatterSeriesStyle,
    SurfaceSeriesStyle,
    TrisurfSeriesStyle,
    Vector3DSeriesStyle,
    VectorSeriesStyle,
    WireframeSeriesStyle,
)
from pandaplot.models.chart.series_style.density import MAX_BANDWIDTH
from pandaplot.models.chart.series_style.fill import FillStyleFields
from pandaplot.models.chart.series_type import SeriesType
from pandaplot.models.chart.series_type_spec import SERIES_TYPE_SPECS
from pandaplot.models.chart.value_label_arrow import (
    DEFAULT_VALUE_LABEL_ARROW_COLOR,
    DEFAULT_VALUE_LABEL_ARROW_WIDTH,
    ValueLabelArrowLineStyle,
    ValueLabelArrowStyle,
)
from pandaplot.models.chart.value_label_subset import ValueLabelSubset
from pandaplot.models.events.event_types import ConfigEvents
from pandaplot.models.project.items.chart import DataSeries
from pandaplot.models.state.config import (
    MAX_CHART_HEIGHT_CM,
    MAX_CHART_WIDTH_CM,
    MIN_CHART_HEIGHT_CM,
    MIN_CHART_WIDTH_CM,
    LengthUnit,
)
from pandaplot.services.config.config_manager import ConfigManager
from pandaplot.utils.length_units import (
    format_size,
    from_cm,
    to_cm,
    unit_bounds,
    unit_decimals,
    unit_step,
    unit_suffix,
)

# Text colour of the combo icons before the theme tokens are applied (the light theme's primary text colour).
DEFAULT_ICON_COLOR = "#1C1E26"
# Preset swatch palette offered by the Style tab's line/marker color pickers.
STYLE_SWATCH_PALETTE = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd"]

# Common matplotlib colormaps offered for vector-plot magnitude coloring.
# "" (Solid color) means: ignore magnitude, use vector_color for every arrow.
VECTOR_COLORMAPS = [
    ("Solid color", ""),
    ("Viridis", "viridis"),
    ("Plasma", "plasma"),
    ("Cool", "cool"),
    ("Autumn", "autumn"),
    ("Jet", "jet"),
]

# Heatmap-only: how scattered (x, y, z) points become a regular grid for
# pcolormesh/contour (see chart_heatmap.build_heatmap_grid). "Triangulated"
# instead skips gridding and renders straight from the scattered points via
# matplotlib's own Delaunay triangulation (tripcolor/tricontour/tricontourf)
# -- see series_renderers/heatmap.py. Colormap (a color-mapped scatter) has
# no gridding concept -- these controls are hidden for it entirely (see
# SeriesTypeSpec.supports_gridding).
HEATMAP_GRIDDING_OPTIONS = [
    ("Exact grid", "grid"),
    ("Binned (mean)", "binned"),
    ("Interpolated", "interpolated"),
    ("Triangulated (scattered)", "triangulated"),
]

# Heatmap-only: how the Z surface is drawn -- the original flat-shaded
# pcolormesh/tripcolor "mesh", or a contour surface (lines, a filled band
# per level, or both together). See series_renderers/heatmap.py.
HEATMAP_RENDER_MODE_OPTIONS = [
    ("Mesh", "mesh"),
    ("Contour lines", "contour_lines"),
    ("Filled contour", "contour_filled"),
    ("Filled contour + lines", "contour_filled_lines"),
]

# Which points the Value Labels card labels (#337): every point, or only the
# global minimum and/or maximum of the series.
VALUE_LABEL_SUBSET_OPTIONS = [
    ("All points", ValueLabelSubset.ALL),
    ("Min and max", ValueLabelSubset.EXTREMES),
    ("Only min", ValueLabelSubset.MIN),
    ("Only max", ValueLabelSubset.MAX),
    ("Local min and max", ValueLabelSubset.LOCAL_EXTREMES),
]

# How a value label's leader line is drawn (#504).
VALUE_LABEL_ARROW_STYLE_OPTIONS: list[tuple[str, object]] = [
    ("Line", ValueLabelArrowStyle.LINE),
    ("Arrow", ValueLabelArrowStyle.ARROW),
    ("Filled arrow", ValueLabelArrowStyle.FILLED_ARROW),
]
VALUE_LABEL_ARROW_LINE_STYLE_OPTIONS: list[tuple[str, object]] = [
    ("Solid", ValueLabelArrowLineStyle.SOLID),
    ("Dashed", ValueLabelArrowLineStyle.DASHED),
    ("Dotted", ValueLabelArrowLineStyle.DOTTED),
]

# Marker shapes offered by the Markers card: display name, stored value, bundled icon.
_MARKER_SHAPE_OPTIONS: list[tuple[str, MarkerType, str]] = [
    ("Circle", MarkerType.CIRCLE, "circle"),
    ("Square", MarkerType.SQUARE, "square"),
    ("Triangle", MarkerType.TRIANGLE, "triangle"),
    ("Diamond", MarkerType.DIAMOND, "diamond"),
    ("Star", MarkerType.STAR, "star"),
    ("Plus", MarkerType.PLUS, "plus"),
    ("Cross", MarkerType.CROSS, "x"),
]
_MARKER_ICON_SIZE = 16


def _make_bold_italic_checks_standalone() -> tuple[QCheckBox, QCheckBox]:
    """Same as the local closure `_make_bold_italic_checks` defined inside
    StyleTab.__init__ for the chart-level title/subtitle cards -- extracted
    as a module-level function so `_build_axis_style_form` (a regular
    method, outside that closure's scope) can reuse it without
    duplicating the two-line QCheckBox styling."""
    bold_check = QCheckBox("Bold")
    bold_check.setStyleSheet("QCheckBox { font-weight: bold; }")
    italic_check = QCheckBox("Italic")
    italic_check.setStyleSheet("QCheckBox { font-style: italic; }")
    return bold_check, italic_check


class StyleTab(QWidget):
    """Chart-style settings plus per-entry Line/Marker style controls.

    There is deliberately no independent series selector here: the chip row
    mirrors the "currently selected entry" state the Data tab's
    expand/collapse cards drive -- the panel is the source of truth for that
    selection and calls `set_selected` directly; a non-"chart" chip click is
    relayed back to the panel (which still owns `_expand_series`) via
    `seriesChipSelected`.

    No rendered line/marker preview: this panel has no chart canvas of its
    own, and the live chart view already re-renders on every change.
    """

    configChanged = Signal()
    # Emitted when a non-"chart" chip (an int combined series/fit index) is
    # clicked. "chart" is handled internally since the Data tab has no
    # "chart" entry of its own.
    seriesChipSelected = Signal(object)

    def __init__(self, app_context, parent=None):
        super().__init__(parent)
        self.logger = logging.getLogger(self.__class__.__name__)
        self.app_context = app_context
        self._chart = None
        self._updating_controls = False
        # (kind, obj) where kind is "chart", "axes", or "series" -- a FIT-
        # type series (obj.is_fit) is a "series" too.
        self._current_target = ("chart", None)
        # Whether `set_series_list` has ever run a real population (i.e. the
        # Data tab has emitted `seriesListChanged` at least once for an
        # actual chart). `style_series_chips` starts life pre-seeded with
        # only a "Chart" placeholder item (see below) purely so the
        # ValueComboBox constructor has a non-empty initial item list --
        # that is NOT a genuine user selection of "Chart" and must not be
        # mistaken for one on the very first real population, or the
        # newly-loaded chart's first series would wrongly appear to have
        # "Chart" as the sticky previously-selected target.
        self._series_list_initialized: bool = False
        self._chart_type = None
        # Latest data_series list (kept in sync by set_series_list) so the
        # Fill card's "Fill to" selector can offer the other series to fill
        # between. Indices into this list are what fill_to_index stores.
        self._data_series: list = []
        # (x, y) arrays of the series shown in the Fill card, for the Limit
        # range point readouts; None when its data can't be resolved.
        self._fill_points: tuple | None = None
        # Whether the Custom size/DPI fields have already been pre-filled
        # for the currently loaded chart (reset on every load_chart_style/
        # clear_chart_style call). Prevents re-filling with defaults if the
        # user toggles back and forth between Custom and a preset.
        self._custom_size_prefilled: bool = False
        self._custom_dpi_prefilled: bool = False
        self._chart_size_unit: LengthUnit = self._measurement_unit()

        layout = QVBoxLayout(self)

        self.style_series_chips = ValueComboBox([("Chart", "chart"), ("Axes", "axes")])
        self.style_series_chips.currentValueChanged.connect(self._on_chip_selected)
        layout.addWidget(self.style_series_chips)

        # CHART-level rendering settings -- shown instead of the Line/Marker/
        # Error Bars cards when the "Chart" chip is selected. Split into
        # bordered sections (Font Size/Padding/Size/DPI), matching the
        # Line/Marker/Error Bars pattern below, rather than one big indented
        # card -- each section's own border does the visual grouping that
        # indentation used to, freeing up width for the input fields.
        self.chart_style_cards: list[Card] = []

        def _field_row(grid: QGridLayout, row: int, label_text: str, field: QWidget, tooltip: str | None = None):
            label = QLabel(label_text)
            if tooltip:
                label.setToolTip(tooltip)
            grid.addWidget(label, row, 0)
            grid.addWidget(field, row, 1)

        def _make_bold_italic_checks() -> tuple[QCheckBox, QCheckBox]:
            bold_check = QCheckBox("Bold")
            bold_check.setStyleSheet("QCheckBox { font-weight: bold; }")
            italic_check = QCheckBox("Italic")
            italic_check.setStyleSheet("QCheckBox { font-style: italic; }")
            return bold_check, italic_check

        def _bold_italic_widget(bold_check: QCheckBox, italic_check: QCheckBox) -> QWidget:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(bold_check)
            row.addWidget(italic_check)
            row.addStretch(1)
            widget = QWidget()
            widget.setLayout(row)
            return widget

        # -- Font Size card --
        self.font_size_card = Card()
        self.chart_style_cards.append(self.font_size_card)
        font_size_layout = QGridLayout(self.font_size_card)
        font_size_layout.addWidget(SectionHeader("Font Size"), 0, 0, 1, 2)

        self.title_font_size_spin = IntegerInput()
        self.title_font_size_spin.setRange(8, 32)
        self.title_font_size_spin.setValue(14)
        _field_row(font_size_layout, 1, "Title", self.title_font_size_spin)
        self.title_bold_check, self.title_italic_check = _make_bold_italic_checks()
        self.title_bold_check.setChecked(True)
        font_size_layout.addWidget(
            _bold_italic_widget(self.title_bold_check, self.title_italic_check), 2, 1,
        )

        self.title_font_family_combo = ValueComboBox(list_available_font_families())
        _field_row(font_size_layout, 3, "Title font", self.title_font_family_combo)

        self.subtitle_font_size_spin = IntegerInput()
        self.subtitle_font_size_spin.setRange(8, 32)
        self.subtitle_font_size_spin.setValue(12)
        _field_row(font_size_layout, 4, "Subtitle", self.subtitle_font_size_spin)
        self.subtitle_bold_check, self.subtitle_italic_check = _make_bold_italic_checks()
        font_size_layout.addWidget(
            _bold_italic_widget(self.subtitle_bold_check, self.subtitle_italic_check), 5, 1,
        )

        self.subtitle_font_family_combo = ValueComboBox(list_available_font_families())
        _field_row(font_size_layout, 6, "Subtitle font", self.subtitle_font_family_combo)

        # -- Title/subtitle color (rows 7-9, appended after the existing
        # title/subtitle font-size/bold/italic/font-family rows above to
        # avoid renumbering them) --
        self.title_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        font_size_layout.addWidget(QLabel("Title color:"), 7, 0)
        font_size_layout.addWidget(self.title_color_row, 7, 1)

        self.subtitle_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        self.subtitle_match_title_toggle = ToggleSwitch(checked=True)
        font_size_layout.addWidget(QLabel("Subtitle color:"), 8, 0)
        font_size_layout.addWidget(self.subtitle_color_row, 8, 1)
        font_size_layout.addWidget(QLabel("Match title:"), 9, 0)
        font_size_layout.addWidget(self.subtitle_match_title_toggle, 9, 1)
        # Hidden by default: subtitle_match_title_toggle starts checked, so
        # the subtitle color swatch (which would otherwise be redundant with
        # the title's) stays hidden until the user opts out of matching.
        self.subtitle_color_row.setVisible(False)

        layout.addWidget(self.font_size_card)

        # -- Padding card --
        self.padding_card = Card()
        self.chart_style_cards.append(self.padding_card)
        padding_layout = QGridLayout(self.padding_card)
        padding_layout.addWidget(SectionHeader("Padding"), 0, 0, 1, 2)

        self.chart_padding_spin = DecimalInput()
        self.chart_padding_spin.setRange(0.0, 10.0)
        self.chart_padding_spin.setSingleStep(0.5)
        self.chart_padding_spin.setValue(2.0)
        _field_row(padding_layout, 1, "Figure", self.chart_padding_spin)

        self.chart_padding_w_spin = DecimalInput()
        self.chart_padding_w_spin.setRange(0.0, 10.0)
        self.chart_padding_w_spin.setSingleStep(0.5)
        self.chart_padding_w_spin.setValue(2.0)
        _field_row(padding_layout, 2, "Width", self.chart_padding_w_spin)

        self.chart_padding_h_spin = DecimalInput()
        self.chart_padding_h_spin.setRange(0.0, 10.0)
        self.chart_padding_h_spin.setSingleStep(0.5)
        self.chart_padding_h_spin.setValue(2.0)
        _field_row(padding_layout, 3, "Height", self.chart_padding_h_spin)

        self.main_title_padding_spin = DecimalInput()
        self.main_title_padding_spin.setRange(0.0, 100.0)
        self.main_title_padding_spin.setSingleStep(1.0)
        self.main_title_padding_spin.setValue(10.0)
        _field_row(
            padding_layout, 4, "Title", self.main_title_padding_spin,
            tooltip="Gap between the top edge of the figure and the main title",
        )

        self.title_padding_spin = DecimalInput()
        self.title_padding_spin.setRange(0.0, 50.0)
        self.title_padding_spin.setSingleStep(1.0)
        self.title_padding_spin.setValue(6.0)
        _field_row(
            padding_layout, 5, "Subtitle", self.title_padding_spin,
            tooltip="Gap between the plot area and the subtitle text",
        )

        self.top_margin_spin = DecimalInput()
        self.top_margin_spin.setRange(0.5, 1.0)
        self.top_margin_spin.setSingleStep(0.01)
        self.top_margin_spin.setDecimals(2)
        self.top_margin_spin.setValue(1.0)
        _field_row(
            padding_layout, 6, "Top margin", self.top_margin_spin,
            tooltip=(
                "Fraction of the figure height reserved above the plot "
                "(1.0 = no reservation, let it auto-size). Unlike the "
                "Title/Subtitle padding above, this is a fixed reservation "
                "independent of whether a title/subtitle is present -- "
                "lower it manually to reclaim space when you remove one."
            ),
        )

        layout.addWidget(self.padding_card)

        # -- Size card --
        self.size_card = Card()
        self.chart_style_cards.append(self.size_card)
        size_layout = QGridLayout(self.size_card)
        size_layout.addWidget(SectionHeader("Size"), 0, 0, 1, 2)

        self.chart_size_combo = DropDownComboBox()
        self.chart_size_combo.addItem(format_size(15.0, 8.0, self._chart_size_unit), (15.0, 8.0))
        self.chart_size_combo.addItem(format_size(20.0, 15.0, self._chart_size_unit), (20.0, 15.0))
        self.chart_size_combo.addItem("Custom", "custom")
        self.chart_size_combo.addItem("Use app default", None)
        _field_row(size_layout, 1, "Size", self.chart_size_combo)

        self.custom_size_row = QWidget()
        custom_size_layout = QGridLayout(self.custom_size_row)
        custom_size_layout.setContentsMargins(0, 0, 0, 0)
        self.chart_width_spin = DecimalInput()
        self._configure_size_spin(self.chart_width_spin, MIN_CHART_WIDTH_CM, MAX_CHART_WIDTH_CM)
        _field_row(custom_size_layout, 0, "Width", self.chart_width_spin)
        self.chart_height_spin = DecimalInput()
        self._configure_size_spin(self.chart_height_spin, MIN_CHART_HEIGHT_CM, MAX_CHART_HEIGHT_CM)
        _field_row(custom_size_layout, 1, "Height", self.chart_height_spin)
        size_layout.addWidget(self.custom_size_row, 2, 0, 1, 2)
        self.custom_size_row.setVisible(False)

        hint = QLabel("Size affects export & default fonts")
        hint.setStyleSheet("font-size: 10.5px;")
        size_layout.addWidget(hint, 3, 0, 1, 2)

        layout.addWidget(self.size_card)

        # -- DPI card --
        self.dpi_card = Card()
        self.chart_style_cards.append(self.dpi_card)
        dpi_layout = QGridLayout(self.dpi_card)
        dpi_layout.addWidget(SectionHeader("DPI"), 0, 0, 1, 2)

        self.chart_dpi_combo = DropDownComboBox()
        self.chart_dpi_combo.addItem("100 dpi", 100)
        self.chart_dpi_combo.addItem("150 dpi", 150)
        self.chart_dpi_combo.addItem("300 dpi", 300)
        self.chart_dpi_combo.addItem("Custom", "custom")
        self.chart_dpi_combo.addItem("Use app default", None)
        _field_row(dpi_layout, 1, "DPI", self.chart_dpi_combo)

        self.custom_dpi_row = QWidget()
        custom_dpi_layout = QGridLayout(self.custom_dpi_row)
        custom_dpi_layout.setContentsMargins(0, 0, 0, 0)
        self.chart_dpi_spin = IntegerInput()
        self.chart_dpi_spin.setRange(50, 600)
        _field_row(custom_dpi_layout, 0, "DPI", self.chart_dpi_spin)
        dpi_layout.addWidget(self.custom_dpi_row, 2, 0, 1, 2)
        self.custom_dpi_row.setVisible(False)

        layout.addWidget(self.dpi_card)

        # -- Background card --
        self.background_card = Card()
        self.chart_style_cards.append(self.background_card)
        bg_layout = QGridLayout(self.background_card)
        bg_layout.addWidget(SectionHeader("Background"), 0, 0, 1, 4)

        bg_layout.addWidget(QLabel("Figure:"), 1, 0)
        self.figure_bg_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        bg_layout.addWidget(self.figure_bg_color_row, 1, 1)
        bg_layout.addWidget(QLabel("Transparent:"), 2, 1)
        self.figure_bg_transparent_toggle = ToggleSwitch()
        bg_layout.addWidget(self.figure_bg_transparent_toggle, 2, 2)

        bg_layout.addWidget(QLabel("Plot area:"), 3, 0)
        self.axes_bg_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        bg_layout.addWidget(self.axes_bg_color_row, 3, 1)
        bg_layout.addWidget(QLabel("Transparent:"), 4, 1)
        self.axes_bg_transparent_toggle = ToggleSwitch()
        bg_layout.addWidget(self.axes_bg_transparent_toggle, 4, 2)

        layout.addWidget(self.background_card)

        # LINE group
        self.line_card = Card()
        line_card = self.line_card
        line_layout = QGridLayout(line_card)
        line_layout.addWidget(SectionHeader("Line"), 0, 0, 1, 2)

        line_layout.addWidget(QLabel("Color:"), 1, 0)
        self.line_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        line_layout.addWidget(self.line_color_row, 1, 1)

        line_layout.addWidget(QLabel("Style:"), 2, 0)
        _line_style_items = [
            ("Solid", LineStyleType.SOLID),
            ("Dashed", LineStyleType.DASHED),
            ("Dotted", LineStyleType.DOTTED),
            ("Dash-Dot", LineStyleType.DASHDOT),
            ("None", LineStyleType.NONE),
        ]
        _default_tokens = {"text_primary": DEFAULT_ICON_COLOR}
        self.line_style_control = ValueComboBox(
            _line_style_items,
            icons=[build_line_style_icon(style, _default_tokens) for _, style in _line_style_items],
        )
        line_layout.addWidget(self.line_style_control, 2, 1)

        line_layout.addWidget(QLabel("Width:"), 3, 0)
        self.line_width_slider = SliderWithSpinbox(minimum=0.1, maximum=10.0, decimals=1)
        line_layout.addWidget(self.line_width_slider, 3, 1)

        line_layout.addWidget(QLabel("Opacity:"), 4, 0)
        self.line_opacity_slider = SliderWithSpinbox(minimum=0.0, maximum=1.0, decimals=2)
        line_layout.addWidget(self.line_opacity_slider, 4, 1)

        layout.addWidget(line_card)

        # CONFIDENCE BAND group -- shades the region between
        # FitStyle.confidence_lower/confidence_upper around a fit line.
        # Fit-only (a data series has no confidence interval concept).
        self.band_card = Card()
        band_card = self.band_card
        band_layout = QGridLayout(band_card)

        band_header_row = QHBoxLayout()
        self.band_header = SectionHeader("Confidence Band")
        band_header_row.addWidget(self.band_header)
        band_header_row.addStretch(1)
        self.band_enabled_toggle = ToggleSwitch()
        band_header_row.addWidget(self.band_enabled_toggle)
        band_layout.addLayout(band_header_row, 0, 0, 1, 2)

        self.band_color_label = QLabel("Color:")
        band_layout.addWidget(self.band_color_label, 1, 0)
        self.band_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        band_layout.addWidget(self.band_color_row, 1, 1)

        # "Match line" reuses the "" == inherit-style.color convention
        # (same pattern as fill_match_line_toggle below): a fresh FitStyle
        # has band_color="", meaning the band should track the fit line's
        # own color rather than freezing a stale/prefilled swatch value.
        self.band_match_line_label = QLabel("Match line:")
        band_layout.addWidget(self.band_match_line_label, 2, 0)
        self.band_match_line_toggle = ToggleSwitch(checked=True)
        band_layout.addWidget(self.band_match_line_toggle, 2, 1)

        self.band_opacity_label = QLabel("Opacity:")
        band_layout.addWidget(self.band_opacity_label, 3, 0)
        self.band_opacity_slider = SliderWithSpinbox(minimum=0.0, maximum=1.0, decimals=2)
        band_layout.addWidget(self.band_opacity_slider, 3, 1)

        layout.addWidget(band_card)

        # FILL group -- shade the area under the curve (down to a baseline) or
        # between this series and another series in the same chart.
        self.fill_card = Card()
        fill_card = self.fill_card
        fill_layout = QGridLayout(fill_card)

        fill_header_row = QHBoxLayout()
        self.fill_header = SectionHeader("Fill")
        fill_header_row.addWidget(self.fill_header)
        fill_header_row.addStretch(1)
        self.fill_enabled_toggle = ToggleSwitch()
        fill_header_row.addWidget(self.fill_enabled_toggle)
        fill_layout.addLayout(fill_header_row, 0, 0, 1, 2)

        # Orientation switch: off => vertical fill to a Y baseline
        # (fill_between); on => horizontal fill to an X baseline
        # (fill_betweenx). It also flips how the baseline field and "Fill to"
        # interpolation are interpreted (see _update_fill_controls_visibility).
        self.fill_horizontal_label = QLabel("Horizontal:")
        fill_layout.addWidget(self.fill_horizontal_label, 1, 0)
        self.fill_horizontal_toggle = ToggleSwitch()
        fill_layout.addWidget(self.fill_horizontal_toggle, 1, 1)

        # "Fill to" is repopulated per selected series (see load_series_style):
        # a "Baseline" entry (value -1) plus every *other* series in the chart
        # (value = its index in data_series). Seeded with just Baseline so the
        # ValueComboBox has a non-empty initial item list.
        self.fill_to_label = QLabel("Fill to:")
        fill_layout.addWidget(self.fill_to_label, 2, 0)
        self.fill_to_control = ValueComboBox([("Baseline", -1)])
        fill_layout.addWidget(self.fill_to_control, 2, 1)

        self.fill_base_label = QLabel("Baseline:")
        fill_layout.addWidget(self.fill_base_label, 3, 0)
        self.fill_base_spin = DecimalInput()
        self.fill_base_spin.setRange(-1e9, 1e9)
        self.fill_base_spin.setDecimals(3)
        fill_layout.addWidget(self.fill_base_spin, 3, 1)

        self.fill_color_label = QLabel("Color:")
        fill_layout.addWidget(self.fill_color_label, 4, 0)
        self.fill_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        fill_layout.addWidget(self.fill_color_row, 4, 1)

        self.fill_match_line_label = QLabel("Match line:")
        fill_layout.addWidget(self.fill_match_line_label, 5, 0)
        self.fill_match_line_toggle = ToggleSwitch(checked=True)
        fill_layout.addWidget(self.fill_match_line_toggle, 5, 1)

        self.fill_opacity_label = QLabel("Opacity:")
        fill_layout.addWidget(self.fill_opacity_label, 6, 0)
        self.fill_opacity_slider = SliderWithSpinbox(minimum=0.0, maximum=1.0, decimals=2)
        fill_layout.addWidget(self.fill_opacity_slider, 6, 1)

        # Restrict the fill to a sub-range of the series' independent
        # variable (x for vertical, y for horizontal) instead of its full
        # extent -- e.g. to shade/integrate over just one segment of a
        # curve (#280). Off by default: the min/max fields only matter, and
        # are only shown, while this is on.
        self.fill_range_label = QLabel("Limit range:")
        fill_layout.addWidget(self.fill_range_label, 7, 0)
        self.fill_range_enabled_toggle = ToggleSwitch()
        fill_layout.addWidget(self.fill_range_enabled_toggle, 7, 1)

        # Each section uses 1-based data-point rows with an adjacent x/y
        # readout. Sections share the series fill style.
        self.fill_sections_label = QLabel("Sections:")
        fill_layout.addWidget(self.fill_sections_label, 8, 0, Qt.AlignmentFlag.AlignTop)
        self.fill_sections_container = QWidget()
        self.fill_sections_layout = QVBoxLayout(self.fill_sections_container)
        self.fill_sections_layout.setContentsMargins(0, 0, 0, 0)
        self.fill_section_rows = []
        fill_layout.addWidget(self.fill_sections_container, 8, 1)
        self.fill_add_section_button = PButton("Add section", on_click=self._add_fill_section)
        fill_layout.addWidget(self.fill_add_section_button, 9, 1)
        self._add_fill_section()

        layout.addWidget(fill_card)

        # DENSITY group -- a Density (KDE) series' own settings. Its color/
        # line style/width/opacity come from the shared Line card above
        # (DensitySeriesStyle declares those fields under the same names),
        # but the generic Fill card can't serve it: that card writes the
        # whole FillStyleFields set (orientation, baseline, fill-to-series,
        # partial range), none of which a density curve -- always filled
        # down to y=0 under itself -- has. So its fill switch and opacity
        # live here instead, next to the bandwidth they're tuned alongside.
        self.density_card = Card()
        density_card = self.density_card
        density_layout = QGridLayout(density_card)
        density_layout.addWidget(SectionHeader("Density"), 0, 0, 1, 2)

        density_layout.addWidget(QLabel("Bandwidth:"), 1, 0)
        self.density_bandwidth_spin = DecimalInput()
        self.density_bandwidth_spin.setRange(0.0, MAX_BANDWIDTH)
        self.density_bandwidth_spin.setSingleStep(0.05)
        self.density_bandwidth_spin.setDecimals(2)
        # 0 is DensitySeriesStyle.bandwidth's "let scipy choose" sentinel.
        self.density_bandwidth_spin.setSpecialValueText("Auto")
        self.density_bandwidth_spin.setToolTip(
            "Kernel width as a multiple of the data's standard deviation. "
            "Smaller values follow the data more closely; larger values smooth it out. "
            "Auto uses Scott's rule."
        )
        density_layout.addWidget(self.density_bandwidth_spin, 1, 1)

        density_layout.addWidget(QLabel("Fill under curve:"), 2, 0)
        self.density_fill_toggle = ToggleSwitch()
        self.density_fill_toggle.setAccessibleName("Fill under curve")
        self.density_fill_toggle.setAccessibleDescription("Fill the area under the density curve")
        density_layout.addWidget(self.density_fill_toggle, 2, 1)

        self.density_fill_opacity_label = QLabel("Fill opacity:")
        density_layout.addWidget(self.density_fill_opacity_label, 3, 0)
        self.density_fill_opacity_slider = SliderWithSpinbox(minimum=0.0, maximum=1.0, decimals=2)
        density_layout.addWidget(self.density_fill_opacity_slider, 3, 1)

        layout.addWidget(density_card)

        # MARKERS group
        self.marker_card = Card()
        marker_card = self.marker_card
        marker_layout = QGridLayout(marker_card)

        marker_header_row = QHBoxLayout()
        self.marker_header = SectionHeader("Markers")
        marker_header_row.addWidget(self.marker_header)
        marker_header_row.addStretch(1)
        self.markers_enabled_toggle = ToggleSwitch()
        marker_header_row.addWidget(self.markers_enabled_toggle)
        marker_layout.addLayout(marker_header_row, 0, 0, 1, 2)

        self.marker_shape_label = QLabel("Shape:")
        marker_layout.addWidget(self.marker_shape_label, 1, 0)
        self.marker_shape_control = ValueComboBox(
            [(label, marker) for label, marker, _icon_name in _MARKER_SHAPE_OPTIONS],
            icons=[build_icon(icon_name, DEFAULT_ICON_COLOR, size=_MARKER_ICON_SIZE) for _label, _marker, icon_name in _MARKER_SHAPE_OPTIONS],
        )
        marker_layout.addWidget(self.marker_shape_control, 1, 1)

        self.marker_size_label = QLabel("Size:")
        marker_layout.addWidget(self.marker_size_label, 2, 0)
        self.marker_size_slider = SliderWithSpinbox(minimum=1.0, maximum=20.0, decimals=1)
        marker_layout.addWidget(self.marker_size_slider, 2, 1)

        # Edge width is independent of "Match line" (below) -- that only
        # controls fill/edge *color*, not the edge line's thickness -- so it
        # lives with the other always-visible marker fields, not the
        # color-picker group that Match line hides.
        self.marker_edge_width_label = QLabel("Edge width:")
        marker_layout.addWidget(self.marker_edge_width_label, 3, 0)
        self.marker_edge_width_slider = SliderWithSpinbox(minimum=0.0, maximum=5.0, decimals=1)
        marker_layout.addWidget(self.marker_edge_width_slider, 3, 1)

        self.marker_color_label = QLabel("Color:")
        marker_layout.addWidget(self.marker_color_label, 4, 0)
        self.marker_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        marker_layout.addWidget(self.marker_color_row, 4, 1)

        self.marker_match_line_label = QLabel("Match line:")
        marker_layout.addWidget(self.marker_match_line_label, 5, 0)
        self.marker_match_line_toggle = ToggleSwitch(checked=True)
        marker_layout.addWidget(self.marker_match_line_toggle, 5, 1)

        self.marker_edge_color_label = QLabel("Edge color:")
        marker_layout.addWidget(self.marker_edge_color_label, 6, 0)
        self.marker_edge_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        marker_layout.addWidget(self.marker_edge_color_row, 6, 1)

        layout.addWidget(marker_card)

        # ERROR BARS group -- which columns feed the error bars is configured
        # on the Data tab (including the Asymmetric Error Bars checkbox);
        # this group only controls how they render.
        self.error_bars_card = Card()
        error_bars_card = self.error_bars_card
        error_layout = QGridLayout(error_bars_card)
        error_layout.addWidget(SectionHeader("Error Bars"), 0, 0, 1, 2)

        error_layout.addWidget(QLabel("Direction:"), 1, 0)
        self.error_direction_control = ValueComboBox(
            [
                ("Both", ErrorDirection.BOTH),
                ("Above (+)", ErrorDirection.PLUS),
                ("Below (-)", ErrorDirection.MINUS),
            ]
        )
        error_layout.addWidget(self.error_direction_control, 1, 1)

        self.error_color_label = QLabel("Color:")
        error_layout.addWidget(self.error_color_label, 2, 0)
        self.error_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        error_layout.addWidget(self.error_color_row, 2, 1)

        error_layout.addWidget(QLabel("Match line:"), 3, 0)
        self.error_match_line_toggle = ToggleSwitch(checked=True)
        error_layout.addWidget(self.error_match_line_toggle, 3, 1)

        error_layout.addWidget(QLabel("Cap Size:"), 4, 0)
        self.error_cap_size_slider = SliderWithSpinbox(minimum=0.0, maximum=20.0, decimals=1)
        error_layout.addWidget(self.error_cap_size_slider, 4, 1)

        layout.addWidget(error_bars_card)

        # TWIN Y group -- the optional twin Y column (picked on the Data tab)
        # is drawn on the opposite Y axis with the series' style; this group
        # only recolors it so the two traces can be told apart.
        self.twin_y_card = Card()
        twin_y_layout = QGridLayout(self.twin_y_card)
        twin_y_layout.addWidget(SectionHeader("Twin Y Column"), 0, 0, 1, 2)

        twin_y_layout.addWidget(QLabel("Color:"), 1, 0)
        self.twin_y_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        twin_y_layout.addWidget(self.twin_y_color_row, 1, 1)

        layout.addWidget(self.twin_y_card)

        # VALUE LABELS group -- annotate each rendered point/bar with its
        # own numeric value (#125). Mode/arrow/offset apply to Line/Scatter
        # only (BarSeriesStyle has no such fields -- see
        # _update_value_labels_controls_visibility); color/background/alpha
        # apply to all three -- see SeriesTypeSpec.supports_value_labels for
        # which series types show this card at all.
        self.value_labels_card = Card()
        value_labels_card = self.value_labels_card
        value_labels_layout = QGridLayout(value_labels_card)

        value_labels_header_row = QHBoxLayout()
        value_labels_header_row.addWidget(SectionHeader("Value Labels"))
        value_labels_header_row.addStretch(1)
        self.value_labels_enabled_toggle = ToggleSwitch()
        value_labels_header_row.addWidget(self.value_labels_enabled_toggle)
        value_labels_layout.addLayout(value_labels_header_row, 0, 0, 1, 2)

        self.value_labels_mode_label = QLabel("Show:")
        value_labels_layout.addWidget(self.value_labels_mode_label, 1, 0)
        self.value_labels_mode_control = ValueComboBox([("X", "x"), ("Y", "y"), ("X, Y", "xy")])
        value_labels_layout.addWidget(self.value_labels_mode_control, 1, 1)

        self.value_labels_arrow_label = QLabel("Arrow:")
        value_labels_layout.addWidget(self.value_labels_arrow_label, 2, 0)
        self.value_labels_arrow_toggle = ToggleSwitch()
        value_labels_layout.addWidget(self.value_labels_arrow_toggle, 2, 1)

        self.value_labels_arrow_style_label = QLabel("Arrow style:")
        value_labels_layout.addWidget(self.value_labels_arrow_style_label, 3, 0)
        self.value_labels_arrow_style_control = ValueComboBox(VALUE_LABEL_ARROW_STYLE_OPTIONS)
        value_labels_layout.addWidget(self.value_labels_arrow_style_control, 3, 1)

        self.value_labels_arrow_match_color_label = QLabel("Match text color:")
        value_labels_layout.addWidget(self.value_labels_arrow_match_color_label, 4, 0)
        self.value_labels_arrow_match_color_toggle = ToggleSwitch()
        value_labels_layout.addWidget(self.value_labels_arrow_match_color_toggle, 4, 1)

        self.value_labels_arrow_color_label = QLabel("Arrow color:")
        value_labels_layout.addWidget(self.value_labels_arrow_color_label, 5, 0)
        self.value_labels_arrow_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        value_labels_layout.addWidget(self.value_labels_arrow_color_row, 5, 1)

        self.value_labels_arrow_width_label = QLabel("Arrow width:")
        value_labels_layout.addWidget(self.value_labels_arrow_width_label, 6, 0)
        self.value_labels_arrow_width_slider = SliderWithSpinbox(minimum=0.1, maximum=5.0, decimals=1)
        value_labels_layout.addWidget(self.value_labels_arrow_width_slider, 6, 1)

        self.value_labels_arrow_line_style_label = QLabel("Arrow line style:")
        value_labels_layout.addWidget(self.value_labels_arrow_line_style_label, 7, 0)
        self.value_labels_arrow_line_style_control = ValueComboBox(
            VALUE_LABEL_ARROW_LINE_STYLE_OPTIONS,
            icons=[build_line_style_icon(LineStyleType(line_style), _default_tokens) for _, line_style in VALUE_LABEL_ARROW_LINE_STYLE_OPTIONS],
        )
        value_labels_layout.addWidget(self.value_labels_arrow_line_style_control, 7, 1)

        self.value_labels_offset_x_label = QLabel("Offset X:")
        value_labels_layout.addWidget(self.value_labels_offset_x_label, 8, 0)
        self.value_labels_offset_x_spin = DecimalInput()
        self.value_labels_offset_x_spin.setRange(-100.0, 100.0)
        self.value_labels_offset_x_spin.setDecimals(1)
        value_labels_layout.addWidget(self.value_labels_offset_x_spin, 8, 1)

        self.value_labels_offset_y_label = QLabel("Offset Y:")
        value_labels_layout.addWidget(self.value_labels_offset_y_label, 9, 0)
        self.value_labels_offset_y_spin = DecimalInput()
        self.value_labels_offset_y_spin.setRange(-100.0, 100.0)
        self.value_labels_offset_y_spin.setDecimals(1)
        value_labels_layout.addWidget(self.value_labels_offset_y_spin, 9, 1)

        self.value_labels_match_color_label = QLabel("Match series color:")
        value_labels_layout.addWidget(self.value_labels_match_color_label, 10, 0)
        self.value_labels_match_color_toggle = ToggleSwitch(checked=True)
        value_labels_layout.addWidget(self.value_labels_match_color_toggle, 10, 1)

        self.value_labels_text_color_label = QLabel("Text color:")
        value_labels_layout.addWidget(self.value_labels_text_color_label, 11, 0)
        self.value_labels_text_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        value_labels_layout.addWidget(self.value_labels_text_color_row, 11, 1)

        self.value_labels_bg_enabled_label = QLabel("Background:")
        value_labels_layout.addWidget(self.value_labels_bg_enabled_label, 12, 0)
        self.value_labels_bg_enabled_toggle = ToggleSwitch()
        value_labels_layout.addWidget(self.value_labels_bg_enabled_toggle, 12, 1)

        self.value_labels_bg_color_label = QLabel("Background color:")
        value_labels_layout.addWidget(self.value_labels_bg_color_label, 13, 0)
        self.value_labels_bg_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        value_labels_layout.addWidget(self.value_labels_bg_color_row, 13, 1)

        self.value_labels_bg_alpha_label = QLabel("Background alpha:")
        value_labels_layout.addWidget(self.value_labels_bg_alpha_label, 14, 0)
        self.value_labels_bg_alpha_slider = SliderWithSpinbox(minimum=0.0, maximum=1.0, decimals=2)
        value_labels_layout.addWidget(self.value_labels_bg_alpha_slider, 14, 1)

        self.value_labels_subset_label = QLabel("Label points:")
        value_labels_layout.addWidget(self.value_labels_subset_label, 15, 0)
        self.value_labels_subset_control = ValueComboBox(VALUE_LABEL_SUBSET_OPTIONS)
        value_labels_layout.addWidget(self.value_labels_subset_control, 15, 1)
        subset_tooltip = (
            "Min and max are by Y value; if several points tie, the first one is used. "
            "With X labels, 'Only max' shows the X of the highest-Y point."
        )
        subset_tooltip += " 'Local min and max' labels every peak and valley, skipping the first and last point."
        self.value_labels_subset_label.setToolTip(subset_tooltip)
        self.value_labels_subset_control.setToolTip(subset_tooltip)
        layout.addWidget(value_labels_card)

        # VECTOR group -- shown instead of Line/Fill/Marker/Error Bars for a
        # series on a Vector (quiver) chart, which has no line/marker/fill/
        # error-bar concept of its own.
        self.vector_card = Card()
        vector_card = self.vector_card
        vector_layout = QGridLayout(vector_card)
        vector_layout.addWidget(SectionHeader("Vector"), 0, 0, 1, 2)

        vector_layout.addWidget(QLabel("Color:"), 1, 0)
        self.vector_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        vector_layout.addWidget(self.vector_color_row, 1, 1)

        vector_layout.addWidget(QLabel("Color by magnitude:"), 2, 0)
        self.vector_colormap_control = ValueComboBox(VECTOR_COLORMAPS)
        vector_layout.addWidget(self.vector_colormap_control, 2, 1)

        vector_layout.addWidget(QLabel("Scale:"), 3, 0)
        self.vector_scale_slider = SliderWithSpinbox(minimum=0.0, maximum=50.0, decimals=2)
        vector_layout.addWidget(self.vector_scale_slider, 3, 1)

        vector_layout.addWidget(QLabel("Width:"), 4, 0)
        self.vector_width_slider = SliderWithSpinbox(minimum=0.0005, maximum=0.05, decimals=4)
        vector_layout.addWidget(self.vector_width_slider, 4, 1)

        vector_layout.addWidget(QLabel("Head width:"), 5, 0)
        self.vector_head_width_slider = SliderWithSpinbox(minimum=0.0, maximum=20.0, decimals=1)
        vector_layout.addWidget(self.vector_head_width_slider, 5, 1)

        vector_layout.addWidget(QLabel("Head length:"), 6, 0)
        self.vector_head_length_slider = SliderWithSpinbox(minimum=0.0, maximum=20.0, decimals=1)
        vector_layout.addWidget(self.vector_head_length_slider, 6, 1)

        vector_layout.addWidget(QLabel("Head axis length:"), 7, 0)
        self.vector_head_axis_length_slider = SliderWithSpinbox(minimum=0.0, maximum=20.0, decimals=1)
        vector_layout.addWidget(self.vector_head_axis_length_slider, 7, 1)

        layout.addWidget(vector_card)

        # VECTOR3D group -- Vector3D's own card, not a reuse of Vector's:
        # Axes3D.quiver takes a completely different keyword set than 2-D
        # quiver (arrow_length_ratio/normalize instead of scale/width/
        # headwidth/headlength/headaxislength), so Vector's sliders would
        # silently do nothing for a Vector3D series. Only the color and
        # color-by-magnitude controls are shared in spirit.
        self.vector3d_card = Card()
        vector3d_card = self.vector3d_card
        vector3d_layout = QGridLayout(vector3d_card)
        vector3d_layout.addWidget(SectionHeader("Vector"), 0, 0, 1, 2)

        vector3d_layout.addWidget(QLabel("Color:"), 1, 0)
        self.vector3d_color_row = ColorSwatchRow(STYLE_SWATCH_PALETTE)
        vector3d_layout.addWidget(self.vector3d_color_row, 1, 1)

        vector3d_layout.addWidget(QLabel("Color by magnitude:"), 2, 0)
        self.vector3d_colormap_control = ValueComboBox(VECTOR_COLORMAPS)
        vector3d_layout.addWidget(self.vector3d_colormap_control, 2, 1)

        vector3d_layout.addWidget(QLabel("Arrowhead ratio:"), 3, 0)
        self.vector3d_arrow_ratio_slider = SliderWithSpinbox(minimum=0.0, maximum=1.0, decimals=2)
        vector3d_layout.addWidget(self.vector3d_arrow_ratio_slider, 3, 1)

        vector3d_layout.addWidget(QLabel("Normalize (uniform length):"), 4, 0)
        self.vector3d_normalize_toggle = ToggleSwitch()
        vector3d_layout.addWidget(self.vector3d_normalize_toggle, 4, 1)

        layout.addWidget(vector3d_card)

        # BOX group -- the box-and-whisker-specific settings. No color row
        # here: Box's spec sets supports_color, so the Line card's color/
        # opacity rows already show for it and write style.color/series.
        # alpha, exactly as they do for Bar/Hist. A second color row would
        # make two controls fight over the same field.
        self.box_card = Card()
        box_card = self.box_card
        box_layout = QGridLayout(box_card)
        box_layout.addWidget(SectionHeader("Box"), 0, 0, 1, 2)

        box_layout.addWidget(QLabel("Show outliers:"), 1, 0)
        self.box_show_outliers_toggle = ToggleSwitch(checked=True)
        box_layout.addWidget(self.box_show_outliers_toggle, 1, 1)

        box_layout.addWidget(QLabel("Notched:"), 2, 0)
        self.box_notch_toggle = ToggleSwitch()
        box_layout.addWidget(self.box_notch_toggle, 2, 1)

        # Sibling boxes sit 1.0 apart on X, so a width of 1.0 makes
        # neighbours touch; past that they'd overlap.
        box_layout.addWidget(QLabel("Width:"), 3, 0)
        self.box_width_slider = SliderWithSpinbox(minimum=0.05, maximum=1.0, decimals=2)
        box_layout.addWidget(self.box_width_slider, 3, 1)

        layout.addWidget(box_card)
        # PIE group -- a pie has no line/marker/fill/error bars and no single
        # series color (wedges cycle the default palette -- see
        # PieSeriesStyle), so this card is all a Pie series gets.
        self.pie_card = Card()
        pie_layout = QGridLayout(self.pie_card)
        pie_layout.addWidget(SectionHeader("Pie"), 0, 0, 1, 2)

        start_angle_label = QLabel("Start angle:")
        start_angle_label.setToolTip("Where the first wedge starts, in degrees counter-clockwise from 3 o'clock (90 = 12 o'clock)")
        pie_layout.addWidget(start_angle_label, 1, 0)
        self.pie_start_angle_slider = SliderWithSpinbox(minimum=0.0, maximum=360.0, decimals=0)
        pie_layout.addWidget(self.pie_start_angle_slider, 1, 1)

        pie_layout.addWidget(QLabel("Show percentages:"), 2, 0)
        self.pie_show_percentages_toggle = ToggleSwitch(checked=True)
        pie_layout.addWidget(self.pie_show_percentages_toggle, 2, 1)

        donut_label = QLabel("Donut hole:")
        donut_label.setToolTip("Size of the hole cut out of the middle, as a fraction of the radius (0 = solid pie)")
        pie_layout.addWidget(donut_label, 3, 0)
        # Capped below 1: a hole the full radius would leave a ring of zero
        # thickness, i.e. nothing drawn at all (see series_renderers/pie.py).
        self.pie_donut_width_slider = SliderWithSpinbox(minimum=0.0, maximum=0.9, decimals=2)
        pie_layout.addWidget(self.pie_donut_width_slider, 3, 1)

        layout.addWidget(self.pie_card)

        # HEATMAP GRIDDING group -- per-series (SeriesTypeSpec.supports_
        # gridding -- Heatmap only; Colormap, a plain color-mapped scatter,
        # needs no gridding at all). The colormap/colorbar/scale live on
        # the Axes tab's "Color" chip instead (#193) -- there's only ever
        # one physical colorbar for the whole chart, not one per series.
        self.heatmap_gridding_card = Card()
        heatmap_gridding_card = self.heatmap_gridding_card
        heatmap_gridding_layout = QGridLayout(heatmap_gridding_card)
        heatmap_gridding_layout.addWidget(SectionHeader("Heatmap Rendering"), 0, 0, 1, 2)

        self.heatmap_render_mode_label = QLabel("Render as:")
        heatmap_gridding_layout.addWidget(self.heatmap_render_mode_label, 1, 0)
        self.heatmap_render_mode_control = ValueComboBox(HEATMAP_RENDER_MODE_OPTIONS)
        heatmap_gridding_layout.addWidget(self.heatmap_render_mode_control, 1, 1)

        # "Exact grid" mode has no resolution to configure (it uses the
        # data's own lattice, see chart_heatmap.build_heatmap_grid), so the
        # resolution row is additionally hidden while that mode is selected
        # (see _on_heatmap_gridding_changed). "Triangulated" likewise has no
        # resolution -- matplotlib's own Delaunay triangulation uses the
        # points as-is.
        self.heatmap_gridding_label = QLabel("Gridding:")
        heatmap_gridding_layout.addWidget(self.heatmap_gridding_label, 2, 0)
        self.heatmap_gridding_control = ValueComboBox(HEATMAP_GRIDDING_OPTIONS)
        heatmap_gridding_layout.addWidget(self.heatmap_gridding_control, 2, 1)

        self.heatmap_resolution_label = QLabel("Resolution:")
        heatmap_gridding_layout.addWidget(self.heatmap_resolution_label, 3, 0)
        self.heatmap_resolution_spin = IntegerInput()
        self.heatmap_resolution_spin.setRange(2, 500)
        self.heatmap_resolution_spin.setValue(50)
        heatmap_gridding_layout.addWidget(self.heatmap_resolution_spin, 3, 1)

        # Contour-only (render_mode != "mesh"): level count and, only while
        # lines are actually drawn, inline value labels on them.
        self.heatmap_contour_levels_label = QLabel("Contour levels:")
        heatmap_gridding_layout.addWidget(self.heatmap_contour_levels_label, 4, 0)
        self.heatmap_contour_levels_spin = IntegerInput()
        self.heatmap_contour_levels_spin.setRange(2, 100)
        self.heatmap_contour_levels_spin.setValue(10)
        heatmap_gridding_layout.addWidget(self.heatmap_contour_levels_spin, 4, 1)

        self.heatmap_contour_line_labels_label = QLabel("Line labels:")
        heatmap_gridding_layout.addWidget(self.heatmap_contour_line_labels_label, 5, 0)
        self.heatmap_contour_line_labels_toggle = ToggleSwitch(checked=False)
        heatmap_gridding_layout.addWidget(self.heatmap_contour_line_labels_toggle, 5, 1)

        self.heatmap_contour_line_width_label = QLabel("Line width:")
        heatmap_gridding_layout.addWidget(self.heatmap_contour_line_width_label, 6, 0)
        self.heatmap_contour_line_width_slider = SliderWithSpinbox(minimum=0.5, maximum=10.0, decimals=1)
        heatmap_gridding_layout.addWidget(self.heatmap_contour_line_width_slider, 6, 1)

        layout.addWidget(heatmap_gridding_card)

        # -- Axes (appearance) section: its own top-level selection in
        # style_series_chips (sibling to "Chart"/series/fit), not nested
        # under "Chart" -- axis appearance is a chart-wide concern like the
        # Font Size/Padding/Size/DPI cards above, but gets its own entry in
        # the selector rather than being folded into "Chart"'s cards.
        self.axes_style_selector = ValueComboBox([("X", "x"), ("Y₁", "y")])
        self.axes_style_widgets: list[QWidget] = [self.axes_style_selector]
        layout.addWidget(self.axes_style_selector)

        # Shown in place of the axis-appearance forms when "Axes" is picked
        # on a chart type that draws none (ChartTypeSpec.has_axes -- Pie),
        # mirroring the Axes tab's own note.
        self.no_axes_style_label = QLabel("This chart type has no axes to style.")
        self.no_axes_style_label.setWordWrap(True)
        self.no_axes_style_label.setVisible(False)
        layout.addWidget(self.no_axes_style_label)

        self._axes_style_form_container = QWidget()
        self._axes_style_form_container_layout = QVBoxLayout(self._axes_style_form_container)
        self._axes_style_form_container_layout.setContentsMargins(0, 0, 0, 0)
        self.axes_style_widgets.append(self._axes_style_form_container)
        layout.addWidget(self._axes_style_form_container)

        self.axes_style_forms = {}
        for prefix in ("x", "y", "y2"):
            self._build_axis_style_form(prefix)
        self._show_axis_style_form("x")
        self.axes_style_selector.currentValueChanged.connect(self._show_axis_style_form)

        layout.addStretch()
        for card in self.chart_style_cards:
            card.setVisible(False)
        for widget in self.axes_style_widgets:
            widget.setVisible(False)

        # Series/fit style field connections.
        self.line_color_row.colorChanged.connect(self._on_field_changed)
        self.line_style_control.currentValueChanged.connect(self._on_field_changed)
        self.line_width_slider.valueChanged.connect(self._on_field_changed)
        self.line_opacity_slider.valueChanged.connect(self._on_field_changed)
        self.band_enabled_toggle.toggled.connect(self._on_band_enabled_toggled)
        self.band_enabled_toggle.toggled.connect(self._on_field_changed)
        self.band_color_row.colorChanged.connect(self._on_field_changed)
        self.band_match_line_toggle.toggled.connect(self._on_band_match_line_toggled)
        self.band_opacity_slider.valueChanged.connect(self._on_field_changed)
        self.fill_enabled_toggle.toggled.connect(self._on_fill_enabled_toggled)
        self.fill_horizontal_toggle.toggled.connect(self._on_fill_orientation_toggled)
        self.fill_to_control.currentValueChanged.connect(self._on_fill_to_changed)
        self.fill_base_spin.valueChanged.connect(self._on_field_changed)
        self.fill_color_row.colorChanged.connect(self._on_field_changed)
        self.fill_match_line_toggle.toggled.connect(self._on_fill_match_line_toggled)
        self.fill_opacity_slider.valueChanged.connect(self._on_field_changed)
        self.fill_range_enabled_toggle.toggled.connect(self._on_fill_range_enabled_toggled)
        self.density_bandwidth_spin.valueChanged.connect(self._on_field_changed)
        self.density_fill_toggle.toggled.connect(self._on_density_fill_toggled)
        self.density_fill_opacity_slider.valueChanged.connect(self._on_field_changed)
        self.markers_enabled_toggle.toggled.connect(self._on_markers_enabled_toggled)
        self.marker_shape_control.currentValueChanged.connect(self._on_field_changed)
        self.marker_size_slider.valueChanged.connect(self._on_field_changed)
        self.marker_color_row.colorChanged.connect(self._on_field_changed)
        self.marker_match_line_toggle.toggled.connect(self._on_marker_match_line_toggled)
        self.marker_edge_color_row.colorChanged.connect(self._on_field_changed)
        self.marker_edge_width_slider.valueChanged.connect(self._on_field_changed)
        self.error_direction_control.currentValueChanged.connect(self._on_field_changed)
        self.error_color_row.colorChanged.connect(self._on_field_changed)
        self.twin_y_color_row.colorChanged.connect(self._on_field_changed)
        self.error_match_line_toggle.toggled.connect(self._on_error_match_line_toggled)
        self.error_cap_size_slider.valueChanged.connect(self._on_field_changed)
        self.value_labels_enabled_toggle.toggled.connect(self._on_value_labels_enabled_toggled)
        self.value_labels_mode_control.currentValueChanged.connect(self._on_field_changed)
        self.value_labels_subset_control.currentValueChanged.connect(self._on_field_changed)
        self.value_labels_arrow_toggle.toggled.connect(self._on_value_labels_arrow_toggled)
        self.value_labels_arrow_style_control.currentValueChanged.connect(self._on_field_changed)
        self.value_labels_arrow_match_color_toggle.toggled.connect(self._on_value_labels_arrow_match_color_toggled)
        self.value_labels_arrow_color_row.colorChanged.connect(self._on_field_changed)
        self.value_labels_arrow_width_slider.valueChanged.connect(self._on_field_changed)
        self.value_labels_arrow_line_style_control.currentValueChanged.connect(self._on_field_changed)
        self.value_labels_offset_x_spin.valueChanged.connect(self._on_field_changed)
        self.value_labels_offset_y_spin.valueChanged.connect(self._on_field_changed)
        self.value_labels_match_color_toggle.toggled.connect(self._on_value_labels_match_color_toggled)
        self.value_labels_text_color_row.colorChanged.connect(self._on_field_changed)
        self.value_labels_bg_enabled_toggle.toggled.connect(self._on_value_labels_bg_enabled_toggled)
        self.value_labels_bg_color_row.colorChanged.connect(self._on_field_changed)
        self.value_labels_bg_alpha_slider.valueChanged.connect(self._on_field_changed)
        self.vector_color_row.colorChanged.connect(self._on_field_changed)
        self.vector_colormap_control.currentValueChanged.connect(self._on_field_changed)
        self.vector_scale_slider.valueChanged.connect(self._on_field_changed)
        self.vector_width_slider.valueChanged.connect(self._on_field_changed)
        self.vector_head_width_slider.valueChanged.connect(self._on_field_changed)
        self.vector_head_length_slider.valueChanged.connect(self._on_field_changed)
        self.vector_head_axis_length_slider.valueChanged.connect(self._on_field_changed)
        self.vector3d_color_row.colorChanged.connect(self._on_field_changed)
        self.vector3d_colormap_control.currentValueChanged.connect(self._on_field_changed)
        self.vector3d_arrow_ratio_slider.valueChanged.connect(self._on_field_changed)
        self.vector3d_normalize_toggle.toggled.connect(self._on_field_changed)
        self.box_show_outliers_toggle.toggled.connect(self._on_field_changed)
        self.box_notch_toggle.toggled.connect(self._on_field_changed)
        self.box_width_slider.valueChanged.connect(self._on_field_changed)
        self.pie_start_angle_slider.valueChanged.connect(self._on_field_changed)
        self.pie_show_percentages_toggle.toggled.connect(self._on_field_changed)
        self.pie_donut_width_slider.valueChanged.connect(self._on_field_changed)
        self.heatmap_gridding_control.currentValueChanged.connect(self._on_heatmap_gridding_changed)
        self.heatmap_resolution_spin.valueChanged.connect(self._on_field_changed)
        self.heatmap_render_mode_control.currentValueChanged.connect(self._on_heatmap_render_mode_changed)
        self.heatmap_contour_levels_spin.valueChanged.connect(self._on_field_changed)
        self.heatmap_contour_line_labels_toggle.toggled.connect(self._on_field_changed)
        self.heatmap_contour_line_width_slider.valueChanged.connect(self._on_field_changed)

        # chart_style_card field connections.
        self.title_font_size_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.subtitle_font_size_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.chart_padding_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.chart_padding_w_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.chart_padding_h_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.title_padding_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.main_title_padding_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.top_margin_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.title_bold_check.toggled.connect(self._on_chart_style_field_changed)
        self.title_italic_check.toggled.connect(self._on_chart_style_field_changed)
        self.subtitle_bold_check.toggled.connect(self._on_chart_style_field_changed)
        self.subtitle_italic_check.toggled.connect(self._on_chart_style_field_changed)
        self.title_color_row.colorChanged.connect(self._on_chart_style_field_changed)
        self.subtitle_color_row.colorChanged.connect(self._on_chart_style_field_changed)
        self.title_font_family_combo.currentValueChanged.connect(self._on_chart_style_field_changed)
        self.subtitle_font_family_combo.currentValueChanged.connect(self._on_chart_style_field_changed)
        self.subtitle_match_title_toggle.toggled.connect(self._on_subtitle_match_title_toggled)
        self.chart_size_combo.currentIndexChanged.connect(self._on_chart_size_combo_changed)
        self.chart_dpi_combo.currentIndexChanged.connect(self._on_chart_dpi_combo_changed)
        self.chart_width_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.chart_height_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.chart_dpi_spin.valueChanged.connect(self._on_chart_style_field_changed)
        self.figure_bg_color_row.colorChanged.connect(self._on_chart_style_field_changed)
        self.figure_bg_transparent_toggle.toggled.connect(self._on_bg_transparent_toggled)
        self.axes_bg_color_row.colorChanged.connect(self._on_chart_style_field_changed)
        self.axes_bg_transparent_toggle.toggled.connect(self._on_bg_transparent_toggled)

        # `StyleTab` is an app-lifetime singleton (built once by
        # ChartPropertiesPanel), so without this the Size card's displayed
        # measurement unit only refreshes on the next load_chart_style/
        # clear_chart_style call (e.g. switching charts) -- it would
        # otherwise stay stale if the user changes the unit in Settings
        # while this panel is already visible. Subscribed manually (rather
        # than via the PWidget/WidgetExtension mixin, which StyleTab does
        # not inherit) with the same defensive guard `_measurement_unit`
        # uses, since some existing tests construct StyleTab with
        # app_context=None or a stand-in lacking `event_bus`.
        self._config_event_subscribed = False
        try:
            event_bus = self.app_context.event_bus if self.app_context else None
        except AttributeError:
            event_bus = None
        if event_bus is not None:
            event_bus.subscribe(ConfigEvents.CONFIG_UPDATED, self._on_config_updated)
            self._config_event_subscribed = True
            self.destroyed.connect(self._unsubscribe_config_event)

    def _on_config_updated(self, _event_data: dict) -> None:
        # Guarded like load_chart_style/clear_chart_style: _refresh_size_unit_
        # display() now sets the custom width/height spin values (converted
        # to the new unit), which would otherwise fire _on_chart_style_field_
        # changed and rewrite every chart-style field from the currently
        # displayed widgets -- redundant at best while nothing else changed.
        previous_guard = self._updating_controls
        self._updating_controls = True
        try:
            self._refresh_size_unit_display()
        finally:
            self._updating_controls = previous_guard

    def _unsubscribe_config_event(self) -> None:
        if self._config_event_subscribed:
            try:
                self.app_context.event_bus.unsubscribe(ConfigEvents.CONFIG_UPDATED, self._on_config_updated)
            except Exception:  # best-effort cleanup on teardown
                self.logger.debug("Failed to unsubscribe from config updates", exc_info=True)
            self._config_event_subscribed = False

    # -- Chip selection / target routing -----------------------------------

    def _on_chip_selected(self, value):
        if value == "chart":
            self._current_target = ("chart", None)
            self._update_target_cards_visibility()
        elif value == "axes":
            self._current_target = ("axes", None)
            self._update_target_cards_visibility()
        elif value is not None:
            # The panel is the source of truth for series/fit selection --
            # this tab does not self-select a series; it only reacts to
            # set_selected(). `None` is the transient value QComboBox
            # reports mid-`clear()` (no current item yet) and isn't a real
            # selection to relay.
            self.seriesChipSelected.emit(value)

    def _update_target_cards_visibility(self):
        """Show the Chart card XOR the Line/Marker cards, matching whichever
        Style-tab chip is currently selected. Line/Fill/Marker/ErrorBars
        visibility for a selected series is driven by SERIES_TYPE_SPECS for
        the selected series' own type (falling back to the chart's type for
        the Chart/Axes chips, which have no specific series) -- the single
        source of truth for this, replacing per-type booleans this method
        used to compute locally.

        A selected *fit* is unaffected by the series' spec -- a fit is
        always rendered as a line regardless of chart type -- so the Line
        card stays visible for fit even on Scatter charts. The Marker card
        only applies to a series: fit data has no marker concept.
        """
        kind, obj = self._current_target
        is_chart = kind == "chart"
        is_fit = isinstance(obj, DataSeries) and obj.is_fit
        for card in self.chart_style_cards:
            card.setVisible(is_chart)
        is_axes = kind == "axes"
        has_axes = not self._chart_type or CHART_TYPE_SPECS[ChartType(self._chart_type)].has_axes
        for widget in self.axes_style_widgets:
            widget.setVisible(is_axes and has_axes)
        self.no_axes_style_label.setVisible(is_axes and not has_axes)
        if kind == "series" and isinstance(obj, DataSeries):
            spec = SERIES_TYPE_SPECS[obj.series_type]
        elif self._chart_type:
            spec = SERIES_TYPE_SPECS[SeriesType(self._chart_type)]
        else:
            spec = None
        marker_supported = spec is not None and spec.marker_mode != "unsupported"
        color_supported = spec is not None and spec.supports_color
        fill_supported = spec is not None and spec.supports_fill
        error_bars_supported = spec is not None and spec.supports_error_bars
        value_labels_supported = spec is not None and spec.supports_value_labels
        # The Line card holds both color/opacity controls (style.color/
        # style.alpha, rendered for line/bar/hist) and line_style/line_width
        # controls (rendered only for "line" -- see SeriesTypeSpec.supports_
        # line_style's docstring). Gating the whole card on supports_color
        # keeps color/opacity available for bar/hist even though their
        # line_style/line_width controls have no effect for those types,
        # matching pre-Phase-2 behavior exactly.
        self.line_card.setVisible(
            kind == "series" and (is_fit or color_supported)
        )
        self.band_card.setVisible(
            kind == "series"
            and is_fit
            and obj.style.confidence_lower is not None
        )
        # The generic Fill card reads/writes FillStyleFields (Line, Scatter, Fit);
        # a Density series' fill (supports_fill too) has its own two-control
        # version on the Density card instead -- see density_card.
        self.fill_card.setVisible(
            kind == "series" and fill_supported and issubclass(spec.style_cls, FillStyleFields)
        )
        self.density_card.setVisible(kind == "series" and spec is not None and spec.style_cls is DensitySeriesStyle)
        self.marker_card.setVisible(kind == "series" and marker_supported)
        # Fit data has no error-bar fields at all (DataSeries-only), and even
        # for a series there's nothing to style unless an error column is
        # actually configured (on the Data tab) -- otherwise the card's
        # controls (direction/color/cap size) have no error bars to apply to.
        self.error_bars_card.setVisible(
            kind == "series" and isinstance(obj, DataSeries) and obj.has_error_data and error_bars_supported
        )
        # Only a series that actually has a twin Y column has a twin trace to
        # recolor (fits never do).
        self.twin_y_card.setVisible(
            kind == "series" and isinstance(obj, DataSeries) and not is_fit
            and spec.supports_twin_y_column and obj.has_twin_y_column
        )
        # Fit data has no show_value_labels field (FitStyle) -- a fit is
        # always the analytic curve itself, not individually plotted points/
        # bars, so per-point annotation doesn't apply the way it does to a
        # data series.
        self.value_labels_card.setVisible(kind == "series" and value_labels_supported)
        # Gated on style_cls identity rather than needs_secondary_columns:
        # that flag is now also true for Vector3D, which has its own card
        # (Axes3D.quiver's keyword set has nothing in common with 2-D
        # quiver's -- see Vector3DSeriesStyle's docstring).
        self.vector_card.setVisible(kind == "series" and spec is not None and spec.style_cls is VectorSeriesStyle)
        self.vector3d_card.setVisible(kind == "series" and spec is not None and spec.style_cls is Vector3DSeriesStyle)
        self.box_card.setVisible(kind == "series" and spec is not None and spec.style_cls is BoxSeriesStyle)
        self.pie_card.setVisible(kind == "series" and spec is not None and spec.style_cls is PieSeriesStyle)
        self.heatmap_gridding_card.setVisible(kind == "series" and spec is not None and spec.supports_gridding)
        # Re-evaluate "Match line" visibility: it depends on both kind and
        # chart type (see _is_scatter_series_target), either of which may
        # have just changed.
        self._update_marker_controls_enabled()
        self._update_colormap_gridding_visibility()
        self._update_value_labels_controls_visibility()

    def _build_axis_style_form(self, prefix: str):
        """Build one axis's appearance form (title font/color, tick-value
        font/color [Task 6], spine/tick colors [Task 6]) and register it in
        `self.axes_style_forms[prefix]`."""
        form_widget = QWidget()
        form_layout = QVBoxLayout(form_widget)
        form_layout.setContentsMargins(0, 0, 0, 0)

        title_card = Card()
        title_layout = QGridLayout(title_card)
        title_layout.addWidget(SectionHeader("Axis title"), 0, 0, 1, 2)

        title_layout.addWidget(QLabel("Font size:"), 1, 0)
        font_size_spin = IntegerInput()
        font_size_spin.setRange(6, 32)
        font_size_spin.setValue(12)
        title_layout.addWidget(font_size_spin, 1, 1)

        title_layout.addWidget(QLabel("Font family:"), 2, 0)
        font_family_combo = ValueComboBox(list_available_font_families())
        title_layout.addWidget(font_family_combo, 2, 1)

        bold_check, italic_check = _make_bold_italic_checks_standalone()
        bold_italic_row = QHBoxLayout()
        bold_italic_row.setContentsMargins(0, 0, 0, 0)
        bold_italic_row.addWidget(bold_check)
        bold_italic_row.addWidget(italic_check)
        bold_italic_row.addStretch(1)
        bold_italic_widget = QWidget()
        bold_italic_widget.setLayout(bold_italic_row)
        title_layout.addWidget(bold_italic_widget, 3, 1)

        color_label = QLabel("Color:")
        title_layout.addWidget(color_label, 4, 0)
        color_row = ColorSwatchRow(AXES_SWATCH_PALETTE)
        title_layout.addWidget(color_row, 4, 1)
        match_x_toggle = None
        if prefix in ("y", "y2"):
            match_x_toggle = ToggleSwitch(checked=True)
            title_layout.addWidget(QLabel("Match X:"), 4, 2)
            title_layout.addWidget(match_x_toggle, 4, 3)
            color_label.setVisible(False)
            color_row.setVisible(False)

        title_layout.addWidget(QLabel("Rotation:"), 5, 0)
        rotation_spin = IntegerInput()
        rotation_spin.setRange(-90, 90)
        rotation_spin.setSuffix("°")
        rotation_spin.setValue(90 if prefix in ("y", "y2") else 0)
        title_layout.addWidget(rotation_spin, 5, 1)

        form_layout.addWidget(title_card)

        ticks_card = Card()
        ticks_layout = QGridLayout(ticks_card)
        ticks_layout.addWidget(SectionHeader("Tick values"), 0, 0, 1, 2)

        ticks_layout.addWidget(QLabel("Font size:"), 1, 0)
        tick_font_size_spin = IntegerInput()
        tick_font_size_spin.setRange(6, 32)
        tick_font_size_spin.setValue(10)
        ticks_layout.addWidget(tick_font_size_spin, 1, 1)

        ticks_layout.addWidget(QLabel("Font family:"), 2, 0)
        tick_font_family_combo = ValueComboBox(list_available_font_families())
        ticks_layout.addWidget(tick_font_family_combo, 2, 1)

        tick_bold_check, tick_italic_check = _make_bold_italic_checks_standalone()
        tick_bold_italic_row = QHBoxLayout()
        tick_bold_italic_row.setContentsMargins(0, 0, 0, 0)
        tick_bold_italic_row.addWidget(tick_bold_check)
        tick_bold_italic_row.addWidget(tick_italic_check)
        tick_bold_italic_row.addStretch(1)
        tick_bold_italic_widget = QWidget()
        tick_bold_italic_widget.setLayout(tick_bold_italic_row)
        ticks_layout.addWidget(tick_bold_italic_widget, 3, 1)

        ticks_layout.addWidget(QLabel("Color:"), 4, 0)
        tick_color_row = ColorSwatchRow(AXES_SWATCH_PALETTE)
        ticks_layout.addWidget(tick_color_row, 4, 1)

        ticks_layout.addWidget(QLabel("Rotation:"), 5, 0)
        tick_rotation_spin = IntegerInput()
        tick_rotation_spin.setRange(-90, 90)
        tick_rotation_spin.setSuffix("°")
        ticks_layout.addWidget(tick_rotation_spin, 5, 1)

        form_layout.addWidget(ticks_card)

        colors_card = Card()
        colors_layout = QGridLayout(colors_card)
        colors_layout.addWidget(SectionHeader("Colors"), 0, 0, 1, 2)

        colors_layout.addWidget(QLabel("Spine:"), 1, 0)
        spine_color_row = ColorSwatchRow(AXES_SWATCH_PALETTE)
        colors_layout.addWidget(spine_color_row, 1, 1)

        colors_layout.addWidget(QLabel("Major ticks:"), 2, 0)
        major_tick_color_row = ColorSwatchRow(AXES_SWATCH_PALETTE)
        colors_layout.addWidget(major_tick_color_row, 2, 1)

        minor_tick_color_label = QLabel("Minor ticks:")
        colors_layout.addWidget(minor_tick_color_label, 3, 0)
        minor_tick_color_row = ColorSwatchRow(AXES_SWATCH_PALETTE)
        colors_layout.addWidget(minor_tick_color_row, 3, 1)

        match_x_colors_toggle = None
        if prefix in ("y", "y2"):
            match_x_colors_toggle = ToggleSwitch(checked=True)
            colors_layout.addWidget(QLabel("Match X:"), 4, 0)
            colors_layout.addWidget(match_x_colors_toggle, 4, 1)

        form_layout.addWidget(colors_card)

        copy_button = None
        if prefix in ("y", "y2"):
            copy_button = PButton(
                "Copy style to Y axis", role="secondary",
                on_click=lambda _checked=False, p=prefix: self._on_copy_axis_style(p)
            )
            form_layout.addWidget(copy_button)

        self.axes_style_forms[prefix] = {
            "widget": form_widget, "title_card": title_card,
            "font_size_spin": font_size_spin, "font_family_combo": font_family_combo,
            "bold_check": bold_check, "italic_check": italic_check,
            "color_row": color_row, "color_label": color_label,
            "match_x_toggle": match_x_toggle,
            "rotation_spin": rotation_spin,
            "ticks_card": ticks_card,
            "tick_font_size_spin": tick_font_size_spin,
            "tick_font_family_combo": tick_font_family_combo,
            "tick_bold_check": tick_bold_check, "tick_italic_check": tick_italic_check,
            "tick_color_row": tick_color_row,
            "tick_rotation_spin": tick_rotation_spin,
            "colors_card": colors_card,
            "spine_color_row": spine_color_row,
            "major_tick_color_row": major_tick_color_row,
            "minor_tick_color_row": minor_tick_color_row,
            "minor_tick_color_label": minor_tick_color_label,
            "match_x_colors_toggle": match_x_colors_toggle,
            "copy_button": copy_button,
        }

        font_size_spin.valueChanged.connect(self._on_chart_style_field_changed)
        font_family_combo.currentValueChanged.connect(self._on_chart_style_field_changed)
        bold_check.toggled.connect(self._on_chart_style_field_changed)
        italic_check.toggled.connect(self._on_chart_style_field_changed)
        color_row.colorChanged.connect(self._on_chart_style_field_changed)
        rotation_spin.valueChanged.connect(self._on_chart_style_field_changed)
        if match_x_toggle is not None:
            match_x_toggle.toggled.connect(
                lambda checked, p=prefix: self._on_axis_style_match_x_toggled(p, checked=checked)
            )

        tick_font_size_spin.valueChanged.connect(self._on_chart_style_field_changed)
        tick_font_family_combo.currentValueChanged.connect(self._on_chart_style_field_changed)
        tick_bold_check.toggled.connect(self._on_chart_style_field_changed)
        tick_italic_check.toggled.connect(self._on_chart_style_field_changed)
        tick_color_row.colorChanged.connect(self._on_chart_style_field_changed)
        tick_rotation_spin.valueChanged.connect(self._on_chart_style_field_changed)
        spine_color_row.colorChanged.connect(self._on_chart_style_field_changed)
        major_tick_color_row.colorChanged.connect(self._on_chart_style_field_changed)
        minor_tick_color_row.colorChanged.connect(self._on_chart_style_field_changed)
        if match_x_colors_toggle is not None:
            match_x_colors_toggle.toggled.connect(
                lambda checked, p=prefix: self._on_axis_style_match_x_colors_toggled(p, checked=checked)
            )

        form_widget.setVisible(False)
        self._axes_style_form_container_layout.addWidget(form_widget)

    def _show_axis_style_form(self, prefix: str):
        for key, form in self.axes_style_forms.items():
            form["widget"].setVisible(key == prefix)

    def _on_axis_style_match_x_toggled(self, prefix: str, *, checked: bool):
        """Hide the axis-title color swatch while matching X; pre-fill from
        X's current color the first time it's revealed (mirrors
        AxesTab._on_match_x_label_toggled)."""
        form = self.axes_style_forms[prefix]
        if not checked and not self._updating_controls:
            form["color_row"].setCurrentColor(self.axes_style_forms["x"]["color_row"].currentColor())
        form["color_label"].setVisible(not checked)
        form["color_row"].setVisible(not checked)
        self._on_chart_style_field_changed()

    def _on_axis_style_match_x_colors_toggled(self, prefix: str, *, checked: bool):
        """Mirrors AxesTab._on_match_x_colors_toggled, for the Style tab's
        Colors card (spine/major/minor tick colors).

        Unlike AxesTab's equivalent, minor-tick-color visibility here is
        gated only by the Match-X toggle, not additionally by "are minor
        ticks enabled" -- that state lives in the Axes tab, not this form;
        showing the minor-tick-color picker here even when minor ticks
        happen to be off is harmless, since it just sets a color that has
        no effect until minor ticks are turned on elsewhere.
        """
        form = self.axes_style_forms[prefix]
        x_form = self.axes_style_forms["x"]
        if not checked and not self._updating_controls:
            form["spine_color_row"].setCurrentColor(x_form["spine_color_row"].currentColor())
            form["major_tick_color_row"].setCurrentColor(x_form["major_tick_color_row"].currentColor())
            form["minor_tick_color_row"].setCurrentColor(x_form["minor_tick_color_row"].currentColor())
            form["tick_color_row"].setCurrentColor(x_form["tick_color_row"].currentColor())
        for widget_key in ("spine_color_row", "major_tick_color_row", "tick_color_row"):
            form[widget_key].setVisible(not checked)
        form["minor_tick_color_row"].setVisible(not checked)
        form["minor_tick_color_label"].setVisible(not checked)
        self._on_chart_style_field_changed()

    def _on_copy_axis_style(self, prefix: str):
        """Copy the shown Y axis's appearance fields (font/color, tick
        font/color, spine/tick colors) to the other Y axis and publish the
        change once. Mirrors AxesTab._on_copy_axis_settings, scoped to this
        tab's own fields."""
        previous_guard = self._updating_controls
        self._updating_controls = True
        try:
            self._copy_axis_style_controls(prefix)
        finally:
            self._updating_controls = previous_guard
        self._publish_chart_style_if_changed()

    def _copy_axis_style_controls(self, prefix: str):
        """Set the other Y axis's appearance controls to the values of `prefix`'s."""
        other = "y2" if prefix == "y" else "y"
        source = self.axes_style_forms[prefix]
        target = self.axes_style_forms[other]

        target["font_size_spin"].setValue(source["font_size_spin"].value())
        target["font_family_combo"].setCurrentValue(source["font_family_combo"].currentValue())
        target["bold_check"].setChecked(source["bold_check"].isChecked())
        target["italic_check"].setChecked(source["italic_check"].isChecked())
        target["rotation_spin"].setValue(source["rotation_spin"].value())
        target["tick_font_size_spin"].setValue(source["tick_font_size_spin"].value())
        target["tick_font_family_combo"].setCurrentValue(source["tick_font_family_combo"].currentValue())
        target["tick_bold_check"].setChecked(source["tick_bold_check"].isChecked())
        target["tick_italic_check"].setChecked(source["tick_italic_check"].isChecked())
        target["tick_rotation_spin"].setValue(source["tick_rotation_spin"].value())

        # Match-X toggles go before the color swatches they gate: outside a
        # guarded update, their handlers pre-fill the swatches from X.
        if source["match_x_toggle"] is not None and target["match_x_toggle"] is not None:
            target["match_x_toggle"].setChecked(checked=source["match_x_toggle"].isChecked())
        if source["match_x_colors_toggle"] is not None and target["match_x_colors_toggle"] is not None:
            target["match_x_colors_toggle"].setChecked(checked=source["match_x_colors_toggle"].isChecked())

        target["color_row"].setCurrentColor(source["color_row"].currentColor())
        target["tick_color_row"].setCurrentColor(source["tick_color_row"].currentColor())
        target["spine_color_row"].setCurrentColor(source["spine_color_row"].currentColor())
        target["major_tick_color_row"].setCurrentColor(source["major_tick_color_row"].currentColor())
        target["minor_tick_color_row"].setCurrentColor(source["minor_tick_color_row"].currentColor())

        target["color_label"].setVisible(not target["match_x_toggle"].isChecked())
        target["color_row"].setVisible(not target["match_x_toggle"].isChecked())
        matching_colors = target["match_x_colors_toggle"].isChecked()
        for widget_key in ("spine_color_row", "major_tick_color_row", "tick_color_row", "minor_tick_color_row"):
            target[widget_key].setVisible(not matching_colors)
        target["minor_tick_color_label"].setVisible(not matching_colors)

    def refresh_axis_style_selector(self, chart):
        """Sync `axes_style_selector`'s Y₂ item with whether any series
        currently uses the secondary Y axis (mirrors
        AxesTab.refresh_axis_chips). Safe to call whenever the chart or its
        series may have changed."""
        has_secondary = bool(chart) and any(
            series.uses_secondary_y_axis for series in chart.data_series
        )
        current = self.axes_style_selector.currentValue()
        self.axes_style_selector.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.axes_style_selector.clear()
        self.axes_style_selector.addItem("X", "x")
        self.axes_style_selector.addItem("Y₁", "y")
        if has_secondary:
            self.axes_style_selector.addItem("Y₂", "y2")
        restore_index = self.axes_style_selector.findData(current) if current else -1
        self.axes_style_selector.setCurrentIndex(max(restore_index, 0))
        self.axes_style_selector.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
        # setCurrentIndex() above ran with signals blocked (so rebuilding the
        # combo's items doesn't spuriously emit currentValueChanged), which
        # means _show_axis_style_form never fires if the selection was just
        # forced back to "X" (e.g. the last Y2 series was removed while Y2
        # was selected) -- the Y2 form would stay visible while the combo now
        # reads "X". Drive it explicitly so the visible form always matches.
        self._show_axis_style_form(self.axes_style_selector.currentValue() or "x")

    def _is_scatter_series_target(self) -> bool:
        """Whether the current target is a data series with no drawn line at
        all (Line card hidden; see _update_target_cards_visibility), so
        "match line" has nothing to refer to and marker colors must always
        be set explicitly. Spec-driven off SERIES_TYPE_SPECS.supports_color
        (the same flag gating the Line card) rather than hardcoding
        SeriesType.SCATTER, so it also covers Colormap (supports_color=False,
        required marker).

        BAR/HIST/VECTOR/HEATMAP have marker_mode="unsupported", so their
        Marker card is never shown regardless of this value."""
        kind, obj = self._current_target
        if kind != "series" or not isinstance(obj, DataSeries):
            return False
        return not SERIES_TYPE_SPECS[obj.series_type].supports_color

    def _is_z_driven_series_target(self) -> bool:
        """Whether the current target is a data series whose fill color is
        driven by its Z column through a colormap (Colormap/Heatmap/
        Surface/Trisurf -- SeriesTypeSpec.uses_color_scale), rather than by
        a fixed marker color. For such a series, style.marker.marker_color
        is read by no renderer (see render_colormap_series/
        render_heatmap_series), so the Marker card's "Color:" swatch is
        hidden outright -- showing it would be a silently-ignored control,
        the exact bug class this feature is meant to eliminate. Edge
        color/width, marker shape and size still apply and stay visible.

        Keyed on uses_color_scale, NOT needs_z_column: a Scatter3D series
        also picks a Z column, but there Z is the third spatial axis and
        its points really do draw in marker_color -- hiding that swatch
        would take away the only color control the type has."""
        kind, obj = self._current_target
        if kind != "series" or not isinstance(obj, DataSeries):
            return False
        return SERIES_TYPE_SPECS[obj.series_type].uses_color_scale

    def _is_required_marker_target(self) -> bool:
        """Whether the current target's marker can never be turned off --
        SeriesTypeSpec.marker_mode == "required" (Scatter, Colormap): a
        marker is the ONLY thing either type draws, so the Markers
        section's on/off toggle (meaningful for Line, marker_mode ==
        "optional", which already has a line to fall back on) is hidden
        rather than offered and then ignored."""
        kind, obj = self._current_target
        if kind != "series" or not isinstance(obj, DataSeries):
            return False
        return SERIES_TYPE_SPECS[obj.series_type].marker_mode == "required"

    def set_chart_type(self, chart_type):
        self._chart_type = chart_type
        self._update_target_cards_visibility()

    def _series_y_name(self, series) -> str:
        """Resolve a series' Y column id to its current name for a fallback
        chip label (used only when the series has no explicit label)."""
        from pandaplot.models.project.items.chart import resolve_series_column
        app_state = self.app_context.get_app_state()
        project = app_state.current_project if app_state.has_project else None
        dataset = project.find_item(series.dataset_id) if project else None
        return resolve_series_column(dataset, series.y_column_id, series.y_column) or ""

    def set_series_list(self, data_series: list["DataSeries"], selected_index: int = 0) -> None:
        """Sync `style_series_chips` with the same combined series list
        (including FIT-type entries) the Data tab's cards are built from,
        keeping its selection in lockstep with `selected_index`
        (`DataTab.selected_index`) -- unless "Chart" is the currently
        selected target, which is independent of the series list and must
        survive a refresh.

        Values are the index (int) into `data_series`, or the "chart"
        sentinel, so selecting an entry can drive `set_selected` directly.

        The "was Chart explicitly selected" check is based on
        `style_series_chips.currentValue()`, not `self._current_target`:
        `_current_target` gets reflexively reassigned to the
        currently-expanded series on every Data-tab card rebuild (emitted
        regardless of whether the user changed anything, e.g. an accordion
        toggle or theme refresh), so it can't reliably answer "did the user
        deliberately choose Chart". The chip widget's own value only
        changes via a direct chip click or this method's own prior
        conclusion, so it survives those reflexive reassignments.
        """
        self._data_series = list(data_series)
        previous_value = self.style_series_chips.currentValue()
        chip_items = [("Chart", "chart"), ("Axes", "axes")]
        for index, series in enumerate(data_series):
            if series.is_fit:
                label = series.label
            else:
                label = series.label or f"{series.dataset_id}:{self._series_y_name(series)}"
            chip_items.append((label, index))

        self.style_series_chips.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.style_series_chips.clear()
        for label, value in chip_items:
            self.style_series_chips.addItem(label, value)
        self.style_series_chips.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only

        # Before any real population has happened, `previous_value` is just
        # the ValueComboBox constructor's placeholder ("chart") -- not a
        # genuine prior user selection -- so it must not be treated as one.
        # `_series_list_initialized` only latches True once this has run for
        # an actual chart with at least one series/fit entry (a call with
        # both empty -- e.g. a theme refresh before any chart is loaded, or a
        # chart with zero series -- has nothing real to remember a selection
        # from, so it must not count as "initialized" either, or it would
        # make the *next* call's placeholder "chart" look like a genuine
        # prior selection).
        chip_values = {value for _, value in chip_items}
        if (self._series_list_initialized
                and previous_value in ("chart", "axes")
                and previous_value in chip_values):
            self.style_series_chips.setCurrentValue(previous_value)
        else:
            self.style_series_chips.setCurrentValue(selected_index)
        if data_series:
            self._series_list_initialized = True

        final_value = self.style_series_chips.currentValue()
        if final_value == "chart":
            self._current_target = ("chart", None)
            self._update_target_cards_visibility()
        elif final_value == "axes":
            self._current_target = ("axes", None)
            self._update_target_cards_visibility()
        else:
            self.set_selected("series", data_series[final_value])

    def set_selected(self, kind: str, obj):
        self._current_target = (kind, obj)
        previous_guard = self._updating_controls
        self._updating_controls = True
        try:
            if kind == "series":
                if obj.is_fit:
                    self.load_fit_style(obj)
                else:
                    self.load_series_style(obj)
        finally:
            self._updating_controls = previous_guard
        self._update_target_cards_visibility()

    def _on_subtitle_match_title_toggled(self, checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the 'Match title' toggle for subtitle color: hides the
        subtitle color swatch while matching (mirrors
        _update_marker_controls_enabled's hide-not-disable convention), and
        seeds it with the title's current color on every uncheck."""
        if not checked:
            self.subtitle_color_row.setCurrentColor(self.title_color_row.currentColor())
        self.subtitle_color_row.setVisible(not checked)
        if self._chart is not None:
            self._on_chart_style_field_changed()

    # -- Marker enable/match-line toggles ------------------------------------

    def _on_markers_enabled_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Markers section's on/off toggle."""
        self._update_marker_controls_enabled()
        self._on_field_changed()

    def _on_marker_match_line_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the 'Match line' toggle for marker color."""
        self._update_marker_controls_enabled()
        self._on_field_changed()

    def _update_marker_controls_enabled(self):
        """Show the marker sub-controls only while markers are enabled;
        hide them (not just grey them out) when disabled, leaving only the
        greyed section title. Same "match line hides colors" sub-behavior
        once markers are on.

        For a scatter-chart series there is no drawn line at all (Line card
        hidden), so "Match line" is meaningless and that row is hidden
        outright whenever markers are on -- UNLESS the target is Z-driven
        (Colormap), whose fill varies per point through the colormap and so
        has its own thing to match (each point's own color via
        edgecolors="face") -- see the relabeling below.

        A required-marker series (Scatter, Colormap) can never turn its
        markers off -- they're the only thing it draws -- so the on/off
        toggle itself is hidden rather than offered and ignored.
        """
        is_scatter_series = self._is_scatter_series_target()
        is_z_driven = self._is_z_driven_series_target()
        required_marker = self._is_required_marker_target()
        markers_enabled = self.markers_enabled_toggle.isChecked() or required_marker
        self.marker_header.setEnabled(markers_enabled)
        self.markers_enabled_toggle.setVisible(not required_marker)

        for widget in (
            self.marker_shape_label, self.marker_shape_control,
            self.marker_size_label, self.marker_size_slider,
            self.marker_edge_width_label, self.marker_edge_width_slider,
        ):
            widget.setVisible(markers_enabled)

        # "Match line" (matching a drawn line's style.color) and "Match
        # point color" (Colormap: matching each point's own data-driven
        # fill) share this one toggle row, relabeled per target. A plain
        # Scatter has neither a line nor a per-point-varying fill to
        # match, so the row stays hidden for it -- its edge color is a
        # simple, always-visible, independently-set swatch.
        show_match_row = markers_enabled and (not is_scatter_series or is_z_driven)
        self.marker_match_line_label.setText("Match point color:" if is_z_driven else "Match line:")
        self.marker_match_line_label.setVisible(show_match_row)
        self.marker_match_line_toggle.setVisible(show_match_row)

        matching = show_match_row and self.marker_match_line_toggle.isChecked()
        show_edge_color = markers_enabled and not matching
        for widget in (self.marker_edge_color_label, self.marker_edge_color_row):
            widget.setVisible(show_edge_color)

        # A Colormap/Heatmap series' marker fill color is always driven by
        # its Z data through the colormap (see render_colormap_series) --
        # style.marker.marker_color is never read for such a series, so its
        # "Color:" row is hidden outright (regardless of the match toggle,
        # which for this target controls edge color instead) rather than
        # shown as a control that silently does nothing.
        show_fill_color = markers_enabled and not is_z_driven
        for widget in (self.marker_color_label, self.marker_color_row):
            widget.setVisible(show_fill_color)

    def _on_heatmap_gridding_changed(self, _value):
        """Handle the Heatmap 'Gridding' mode change."""
        self._update_colormap_gridding_visibility()
        self._on_field_changed()

    def _on_heatmap_render_mode_changed(self, _value):
        """Handle the Heatmap 'Render as' mode change."""
        self._update_colormap_gridding_visibility()
        self._on_field_changed()

    def _update_colormap_gridding_visibility(self):
        """Show the Render-as/Gridding/Resolution/Contour sub-controls only
        for a series whose type supports gridding (SeriesTypeSpec.
        supports_gridding -- Heatmap only; Colormap, a plain color-mapped
        scatter, needs no gridding at all). Resolution is further hidden
        while gridding mode is "grid" or "triangulated" (build_heatmap_grid
        ignores resolution for "grid" -- it pivots the data's own exact
        lattice instead of binning/interpolating -- and "triangulated"
        bypasses gridding entirely). Contour levels/line-labels only apply
        once render_mode actually draws a contour; line-labels and line
        width further only while lines are actually drawn (not for a
        lines-less "Filled contour")."""
        kind, obj = self._current_target
        if kind == "series" and isinstance(obj, DataSeries):
            spec = SERIES_TYPE_SPECS[obj.series_type]
        else:
            spec = None
        supports_gridding = spec is not None and spec.supports_gridding
        self.heatmap_render_mode_label.setVisible(supports_gridding)
        self.heatmap_render_mode_control.setVisible(supports_gridding)
        self.heatmap_gridding_label.setVisible(supports_gridding)
        self.heatmap_gridding_control.setVisible(supports_gridding)
        show_resolution = (
            supports_gridding
            and self.heatmap_gridding_control.currentValue() not in ("grid", "triangulated")
        )
        self.heatmap_resolution_label.setVisible(show_resolution)
        self.heatmap_resolution_spin.setVisible(show_resolution)

        render_mode = self.heatmap_render_mode_control.currentValue()
        show_contour = supports_gridding and render_mode != "mesh"
        show_line_labels = show_contour and render_mode in ("contour_lines", "contour_filled_lines")
        self.heatmap_contour_levels_label.setVisible(show_contour)
        self.heatmap_contour_levels_spin.setVisible(show_contour)
        self.heatmap_contour_line_labels_label.setVisible(show_line_labels)
        self.heatmap_contour_line_labels_toggle.setVisible(show_line_labels)
        self.heatmap_contour_line_width_label.setVisible(show_line_labels)
        self.heatmap_contour_line_width_slider.setVisible(show_line_labels)

    # -- Error-bar match-line toggle ------------------------------------

    def _on_error_match_line_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Error Bars 'Match line' toggle."""
        self._update_error_controls_visibility()
        self._on_field_changed()

    def _update_error_controls_visibility(self):
        """Hide the error-bar color picker while it matches the line color
        (see _update_marker_controls_enabled for the same convention)."""
        show_color = not self.error_match_line_toggle.isChecked()
        self.error_color_label.setVisible(show_color)
        self.error_color_row.setVisible(show_color)

    # -- Area fill controls ------------------------------------------------

    def _populate_fill_to_options(self, series):
        """Rebuild the 'Fill to' selector: a 'Baseline' entry (value -1) plus
        every other series in the chart (value = its index in data_series), so
        the user can fill the area between this curve and another one. Called
        while `_updating_controls` is set, so the resulting value change won't
        write back through `_on_field_changed`."""
        current_index = None
        for idx, other in enumerate(self._data_series):
            if other is series:
                current_index = idx
                break
        self.fill_to_control.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.fill_to_control.clear()
        self.fill_to_control.addItem("Baseline", -1)
        for idx, other in enumerate(self._data_series):
            if idx == current_index:
                continue
            label = other.label or f"Series {idx + 1}"
            if self.app_context is None:
                self.fill_to_control.addItem(label, idx)
            else:
                add_icon_item(self.fill_to_control, self.app_context, FIT_ICON_NAME if other.is_fit else SERIES_ICON_NAME, label, idx)
        self.fill_to_control.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only

    def _on_fill_enabled_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Fill section's on/off toggle."""
        self._update_fill_controls_visibility()
        self._on_field_changed()

    def _on_density_fill_toggled(self, _checked: bool) -> None:  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Density card's "Fill under curve" toggle."""
        self._update_density_controls_visibility()
        self._on_field_changed()

    def _update_density_controls_visibility(self) -> None:
        """Fill opacity only matters while the fill is on -- same rule as the
        generic Fill card (see _update_fill_controls_visibility)."""
        enabled = self.density_fill_toggle.isChecked()
        self.density_fill_opacity_label.setVisible(enabled)
        self.density_fill_opacity_slider.setVisible(enabled)

    def _on_fill_orientation_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the vertical/horizontal fill switch: only the baseline
        label's axis (X vs Y) changes in the UI."""
        self._update_fill_controls_visibility()
        self._on_field_changed()

    def _on_fill_to_changed(self, _value):
        """Handle a change of the 'Fill to' target (baseline vs. other series):
        the baseline value field only applies when filling to the baseline."""
        self._update_fill_controls_visibility()
        self._on_field_changed()

    def _update_band_controls_visibility(self):
        """Show the Confidence Band sub-controls only while the band is
        enabled; hidden, not just greyed, when off (same convention as
        _update_marker_controls_enabled / _update_fill_controls_visibility).
        The color swatch is additionally hidden whenever 'Match line' is
        checked, matching Marker's and Fill's show_color convention."""
        enabled = self.band_enabled_toggle.isChecked()
        self.band_header.setEnabled(enabled)
        show_color = enabled and not self.band_match_line_toggle.isChecked()
        self.band_color_label.setVisible(show_color)
        self.band_color_row.setVisible(show_color)
        self.band_opacity_label.setVisible(enabled)
        self.band_opacity_slider.setVisible(enabled)
        self.band_match_line_label.setVisible(enabled)
        self.band_match_line_toggle.setVisible(enabled)

    def _on_band_match_line_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Confidence Band 'Match line' toggle: hide the color
        swatch while it's checked (same convention as Marker/Fill)."""
        self._update_band_controls_visibility()
        self._on_field_changed()

    def _on_band_enabled_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Confidence Band section's on/off toggle."""
        self._update_band_controls_visibility()

    def _on_fill_match_line_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Fill 'Match line' toggle for fill color."""
        self._update_fill_controls_visibility()
        self._on_field_changed()

    def _on_fill_range_enabled_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Fill 'Limit range' toggle: show/hide the From/To fields."""
        self._update_fill_controls_visibility()
        self._on_field_changed()

    def _add_fill_section(self, start: int = 1, end: int | None = None) -> None:
        """Add one From/To row pair, defaulting to the full data range."""
        row_widget = QWidget(self.fill_sections_container)
        row = QVBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        point_count = max(len(self._fill_points[0]), 1) if self._fill_points is not None else 1
        start_spin = IntegerInput()
        start_spin.setAccessibleName("Fill section start point")
        end_spin = IntegerInput()
        end_spin.setAccessibleName("Fill section end point")
        for spin in (start_spin, end_spin):
            spin.setRange(1, point_count)
        start_spin.setValue(start)
        end_spin.setValue(point_count if end is None else end)
        start_label = QLabel("–")
        end_label = QLabel("–")
        header = QHBoxLayout()
        header.addWidget(QLabel(f"Section {len(self.fill_section_rows) + 1}"))
        header.addStretch(1)
        remove_button = PButton("Remove", role="destructive", on_click=lambda: self._remove_fill_section(row_widget))
        header.addWidget(remove_button)
        row.addLayout(header)
        for label_text, spin, value_label in (
            ("From point:", start_spin, start_label),
            ("To point:", end_spin, end_label),
        ):
            endpoint = QHBoxLayout()
            endpoint.addWidget(QLabel(label_text))
            endpoint.addWidget(spin)
            endpoint.addWidget(value_label, 1)
            row.addLayout(endpoint)
        self.fill_sections_layout.addWidget(row_widget)
        self.fill_section_rows.append((row_widget, start_spin, start_label, end_spin, end_label))
        start_spin.valueChanged.connect(self._on_fill_range_changed)
        end_spin.valueChanged.connect(self._on_fill_range_changed)
        self._update_fill_range_labels()
        self._update_fill_controls_visibility()
        if not self._updating_controls:
            self._on_field_changed()

    def _remove_fill_section(self, row_widget: QWidget) -> None:
        """Remove a section; no rows means an unrestricted whole-series fill."""
        self.fill_sections_layout.removeWidget(row_widget)
        row_widget.hide()
        row_widget.deleteLater()
        self.fill_section_rows = [row for row in self.fill_section_rows if row[0] is not row_widget]
        for index, row in enumerate(self.fill_section_rows, start=1):
            labels = row[0].findChildren(QLabel)
            if labels:
                labels[0].setText(f"Section {index}")
        self._update_fill_controls_visibility()
        self._on_field_changed()

    def _on_fill_range_changed(self, _value: int) -> None:
        """Refresh endpoint readouts and apply the edited section ranges.

        Args:
            _value: New spin-box value emitted by Qt.

        Returns:
            None.
        """
        self._update_fill_range_labels()
        self._on_field_changed()

    def _resolve_fill_points(self, series: DataSeries) -> tuple[np.ndarray, np.ndarray] | None:
        """Resolve a series' plotted coordinates for fill-section readouts.

        Args:
            series: Series whose x and y point coordinates should be read.

        Returns:
            A pair of NumPy arrays, or None if the project data is unavailable.
        """
        from pandaplot.gui.components.tabs.chart.chart_editor import resolve_series_data
        app_state = self.app_context.get_app_state() if self.app_context else None
        project = app_state.current_project if app_state is not None and app_state.has_project else None
        data = resolve_series_data(project, series)
        if data.error or data.x_data is None or data.y_data is None:
            return None
        return np.asarray(data.x_data), np.asarray(data.y_data)

    def _update_fill_range_labels(self):
        """Show x/y readouts for all section endpoints."""
        points = self._fill_points
        for _, start_spin, start_label, end_spin, end_label in self.fill_section_rows:
            for spin, label in ((start_spin, start_label), (end_spin, end_label)):
                index = spin.value() - 1
                if points is None or not 0 <= index < len(points[0]):
                    label.setText("–")
                else:
                    label.setText(f"x={points[0][index]:.4g}, y={points[1][index]:.4g}")

    def _update_fill_controls_visibility(self):
        """Show the fill sub-controls only while fill is on -- hidden, not
        just greyed, when off (same convention as
        _update_marker_controls_enabled). While on: hide the color picker
        if it matches the line color, and hide the constant-baseline field
        when filling between two curves instead of to a baseline."""
        enabled = self.fill_enabled_toggle.isChecked()
        self.fill_header.setEnabled(enabled)

        # A scatter has no line: its fill inherits the marker color instead.
        _, target = self._current_target
        is_scatter = isinstance(target, DataSeries) and target.series_type == SeriesType.SCATTER
        self.fill_match_line_label.setText("Match marker:" if is_scatter else "Match line:")

        for widget in (
            self.fill_horizontal_label, self.fill_horizontal_toggle,
            self.fill_to_label, self.fill_to_control,
            self.fill_match_line_label, self.fill_match_line_toggle,
        ):
            widget.setVisible(enabled)
        self.fill_opacity_label.setVisible(enabled)
        self.fill_opacity_slider.setVisible(enabled)

        # The baseline is a Y value for a vertical fill, an X value for a
        # horizontal one -- label it so the field's meaning is unambiguous.
        to_baseline = self.fill_to_control.currentValue() == -1
        horizontal = self.fill_horizontal_toggle.isChecked()
        self.fill_base_label.setText("X baseline:" if horizontal else "Y baseline:")
        show_baseline = enabled and to_baseline
        self.fill_base_label.setVisible(show_baseline)
        self.fill_base_spin.setVisible(show_baseline)

        show_color = enabled and not self.fill_match_line_toggle.isChecked()
        self.fill_color_label.setVisible(show_color)
        self.fill_color_row.setVisible(show_color)

        self.fill_range_label.setVisible(enabled)
        self.fill_range_enabled_toggle.setVisible(enabled)
        show_range_bounds = enabled and self.fill_range_enabled_toggle.isChecked()
        self.fill_sections_label.setVisible(show_range_bounds)
        self.fill_sections_container.setVisible(show_range_bounds)
        self.fill_add_section_button.setVisible(show_range_bounds)

    # -- Value-labels controls ----------------------------------------------

    def _on_value_labels_enabled_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Value Labels section's on/off toggle."""
        self._update_value_labels_controls_visibility()
        self._on_field_changed()

    def _on_value_labels_arrow_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Value Labels 'Arrow' toggle."""
        self._update_value_labels_controls_visibility()
        self._on_field_changed()

    def _on_value_labels_arrow_match_color_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Value Labels 'Match text color' toggle for the arrow."""
        self._update_value_labels_controls_visibility()
        self._on_field_changed()

    def _on_value_labels_match_color_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Value Labels 'Match series color' toggle."""
        self._update_value_labels_controls_visibility()
        self._on_field_changed()

    def _on_value_labels_bg_enabled_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Handle the Value Labels 'Background' toggle."""
        self._update_value_labels_controls_visibility()
        self._on_field_changed()

    def _update_value_labels_controls_visibility(self):
        """Show the Value Labels sub-controls only while the master toggle
        is on -- hidden, not just greyed, when off (same convention as
        _update_fill_controls_visibility/_update_band_controls_visibility).
        Mode/arrow/offset are further hidden for a target whose style class
        doesn't declare them (Bar -- see BarSeriesStyle). The arrow's own
        style/color/width/line-style controls show only while 'Arrow' is on,
        and its color swatch only while 'Match text color' is off. The text-color
        swatch is hidden while 'Match series color' is checked, and the
        background color/alpha are hidden until 'Background' is checked
        (same show_color convention as Marker/Fill/Confidence-Band)."""
        kind, obj = self._current_target
        enabled = self.value_labels_enabled_toggle.isChecked()
        supports_mode = (
            enabled and kind == "series" and isinstance(obj, DataSeries)
            and isinstance(obj.style, (LineSeriesStyle, ScatterSeriesStyle))
        )
        for widget in (
            self.value_labels_mode_label, self.value_labels_mode_control,
            self.value_labels_arrow_label, self.value_labels_arrow_toggle,
            self.value_labels_offset_x_label, self.value_labels_offset_x_spin,
            self.value_labels_offset_y_label, self.value_labels_offset_y_spin,
            self.value_labels_subset_label, self.value_labels_subset_control,
        ):
            widget.setVisible(supports_mode)

        show_arrow_options = supports_mode and self.value_labels_arrow_toggle.isChecked()
        for widget in (
            self.value_labels_arrow_style_label, self.value_labels_arrow_style_control,
            self.value_labels_arrow_match_color_label, self.value_labels_arrow_match_color_toggle,
            self.value_labels_arrow_width_label, self.value_labels_arrow_width_slider,
            self.value_labels_arrow_line_style_label, self.value_labels_arrow_line_style_control,
        ):
            widget.setVisible(show_arrow_options)
        show_arrow_color = show_arrow_options and not self.value_labels_arrow_match_color_toggle.isChecked()
        self.value_labels_arrow_color_label.setVisible(show_arrow_color)
        self.value_labels_arrow_color_row.setVisible(show_arrow_color)

        self.value_labels_match_color_label.setVisible(enabled)
        self.value_labels_match_color_toggle.setVisible(enabled)
        show_text_color = enabled and not self.value_labels_match_color_toggle.isChecked()
        self.value_labels_text_color_label.setVisible(show_text_color)
        self.value_labels_text_color_row.setVisible(show_text_color)

        self.value_labels_bg_enabled_label.setVisible(enabled)
        self.value_labels_bg_enabled_toggle.setVisible(enabled)
        show_bg = enabled and self.value_labels_bg_enabled_toggle.isChecked()
        self.value_labels_bg_color_label.setVisible(show_bg)
        self.value_labels_bg_color_row.setVisible(show_bg)
        self.value_labels_bg_alpha_label.setVisible(show_bg)
        self.value_labels_bg_alpha_slider.setVisible(show_bg)

    # -- Background transparent toggles ----------------------------------

    def _on_bg_transparent_toggled(self, _checked: bool):  # noqa: FBT001 - Qt signal-slot callback, called positionally
        """Grey out the paired color swatch while its 'Transparent' toggle
        is on; the swatch keeps its last color underneath so re-enabling
        restores it (mirrors _update_marker_controls_enabled's convention)."""
        self.figure_bg_color_row.setEnabled(not self.figure_bg_transparent_toggle.isChecked())
        self.axes_bg_color_row.setEnabled(not self.axes_bg_transparent_toggle.isChecked())
        self._on_chart_style_field_changed()

    # -- Series/fit style: load / apply --------------------------------------

    def _on_field_changed(self):
        if self._updating_controls:
            return
        kind, obj = self._current_target
        if kind == "series":
            if obj.is_fit:
                self.apply_fit_style_to(obj)
            else:
                self.apply_series_style_to(obj)
        else:
            return
        self.configChanged.emit()

    def apply_series_style_to(self, series):
        style = series.style
        if isinstance(style, VectorSeriesStyle):
            style.vector_color = self.vector_color_row.currentColor()
            style.vector_colormap = self.vector_colormap_control.currentValue()
            style.vector_scale = self.vector_scale_slider.value()
            style.vector_width = self.vector_width_slider.value()
            style.vector_head_width = self.vector_head_width_slider.value()
            style.vector_head_length = self.vector_head_length_slider.value()
            style.vector_head_axis_length = self.vector_head_axis_length_slider.value()
            return

        if isinstance(style, Vector3DSeriesStyle):
            style.vector_color = self.vector3d_color_row.currentColor()
            style.vector_colormap = self.vector3d_colormap_control.currentValue()
            style.vector_arrow_ratio = self.vector3d_arrow_ratio_slider.value()
            style.vector_normalize = self.vector3d_normalize_toggle.isChecked()
            return

        if isinstance(style, BoxSeriesStyle):
            # No return: color/opacity are written by the shared Line-card
            # branch below, the same as for Bar/Hist.
            style.show_outliers = self.box_show_outliers_toggle.isChecked()
            style.notch = self.box_notch_toggle.isChecked()
            style.box_width = self.box_width_slider.value()
        if isinstance(style, PieSeriesStyle):
            # Nothing else applies -- in particular not opacity: the Line
            # card owning that slider is hidden for a pie, so it holds
            # whatever the last visible target left in it (same reasoning
            # as the color-scaled types below).
            style.start_angle = self.pie_start_angle_slider.value()
            style.show_percentages = self.pie_show_percentages_toggle.isChecked()
            style.donut_width = self.pie_donut_width_slider.value()
            return

        # Gridding mode/resolution, for every style class that declares
        # them (Heatmap/Surface/Wireframe -- SeriesTypeSpec.supports_
        # gridding). Written here, before the color branches below, rather
        # than inside one of them: Heatmap has no other styling at all and
        # stops right after, but Wireframe additionally has a line color
        # and width to write, so gridding can't live in either branch.
        if hasattr(style, "heatmap_gridding"):
            style.heatmap_gridding = self.heatmap_gridding_control.currentValue()
            style.heatmap_resolution = self.heatmap_resolution_spin.value()

        if isinstance(style, HeatmapSeriesStyle):
            # Contour rendering options are Heatmap-only -- Surface/
            # Wireframe are always solid 3D surfaces with no contour_lines/
            # contour_filled render mode to configure.
            style.render_mode = self.heatmap_render_mode_control.currentValue()
            style.contour_levels = self.heatmap_contour_levels_spin.value()
            style.contour_line_labels = self.heatmap_contour_line_labels_toggle.isChecked()
            style.contour_line_width = self.heatmap_contour_line_width_slider.value()

        if isinstance(style, (HeatmapSeriesStyle, SurfaceSeriesStyle, TrisurfSeriesStyle)):
            # Nothing else on these applies: their color comes from the
            # chart-level Color Map card (AxesTab's Color chip -- #193) and
            # they have no marker, line, fill or error-bar fields at all.
            # Opacity is deliberately not written either -- the Line card
            # that owns the opacity slider is hidden for these types, so
            # the slider holds whatever the last *visible* target left in
            # it, and writing that would silently fade the series.
            return

        if isinstance(style, ColormapSeriesStyle):
            # ColormapSeriesStyle: no color/line/fill fields of its own
            # (fill color comes from z_data via colormap, not a fixed
            # style.color), but its marker shape/size/edge fields still
            # apply (marker_mode == "required") -- fall through (skipping
            # the style.color/line_style writes below, which this class
            # doesn't declare) to the shared marker-writing block instead
            # of returning.
            series.alpha = self.line_opacity_slider.value()
        else:
            style.color = self.line_color_row.currentColor()
            if isinstance(style, (LineSeriesStyle, Line3DSeriesStyle, WireframeSeriesStyle, DensitySeriesStyle)):
                style.line_style = self.line_style_control.currentValue().value
                style.line_width = self.line_width_slider.value()
            series.alpha = self.line_opacity_slider.value()

        if isinstance(style, DensitySeriesStyle):
            style.bandwidth = self.density_bandwidth_spin.value()
            style.fill_enabled = self.density_fill_toggle.isChecked()
            style.fill_alpha = self.density_fill_opacity_slider.value()

        # Value labels (#125): only LineSeriesStyle/ScatterSeriesStyle/
        # BarSeriesStyle declare this field (see SeriesTypeSpec.supports_
        # value_labels) -- the Value Labels card itself is only shown for
        # those types, but this direct write still needs its own guard, same
        # as the error_bars write below.
        if hasattr(style, "show_value_labels"):
            style.show_value_labels = self.value_labels_enabled_toggle.isChecked()
        # Mode/arrow/offset: Line/Scatter only (BarSeriesStyle has no such
        # fields -- see _update_value_labels_controls_visibility).
        if isinstance(style, (LineSeriesStyle, ScatterSeriesStyle)):
            style.value_label_mode = self.value_labels_mode_control.currentValue()
            style.value_label_show_arrow = self.value_labels_arrow_toggle.isChecked()
            style.value_label_offset_x = self.value_labels_offset_x_spin.value()
            style.value_label_offset_y = self.value_labels_offset_y_spin.value()
            style.value_label_subset_mode = self.value_labels_subset_control.currentValue()
            style.value_label_arrow_style = ValueLabelArrowStyle.coerce(self.value_labels_arrow_style_control.currentValue())
            # "" == the arrow takes the label's text color.
            style.value_label_arrow_color = (
                "" if self.value_labels_arrow_match_color_toggle.isChecked()
                else self.value_labels_arrow_color_row.currentColor()
            )
            style.value_label_arrow_width = self.value_labels_arrow_width_slider.value()
            style.value_label_arrow_line_style = ValueLabelArrowLineStyle.coerce(self.value_labels_arrow_line_style_control.currentValue())
        # Text/background color+alpha: all three value-label-capable types.
        # "" == match series color (text) / no background box (bg) -- same
        # "" -sentinel convention as marker_color/fill_color.
        if hasattr(style, "value_label_text_color"):
            style.value_label_text_color = (
                "" if self.value_labels_match_color_toggle.isChecked()
                else self.value_labels_text_color_row.currentColor()
            )
        if hasattr(style, "value_label_bg_color"):
            style.value_label_bg_color = (
                self.value_labels_bg_color_row.currentColor()
                if self.value_labels_bg_enabled_toggle.isChecked() else ""
            )
            style.value_label_bg_alpha = self.value_labels_bg_alpha_slider.value()

        # "Markers enabled" isn't a separate persisted flag: it maps onto
        # MarkerType.NONE -- except for a required-marker target (Scatter,
        # Colormap), which can never write NONE regardless of the (hidden)
        # toggle's stored state. "Match line"/"Match point color" reuses the
        # "" == inherit convention for marker_color/marker_edge_color
        # (rendering falls back to style.color when empty -- see
        # series_renderers/line.py and scatter.py; render_colormap_series
        # falls back to matplotlib's "face" sentinel for marker_edge_color
        # instead, and never reads marker_color at all, since fill color
        # always comes from z_data there). LineSeriesStyle/ScatterSeriesStyle/
        # ColormapSeriesStyle declare marker fields.
        if isinstance(style, (LineSeriesStyle, ScatterSeriesStyle, ColormapSeriesStyle,
                              Scatter3DSeriesStyle, Line3DSeriesStyle)):
            if self.markers_enabled_toggle.isChecked() or self._is_required_marker_target():
                style.marker.marker_style = self.marker_shape_control.currentValue().value
                style.marker.marker_size = self.marker_size_slider.value()
                style.marker.marker_edge_width = self.marker_edge_width_slider.value()
                if self._is_z_driven_series_target():
                    # Colormap: the toggle controls edge color only -- fill
                    # is never read from marker_color for this target, so
                    # leave it untouched rather than overwrite it with the
                    # (hidden) fill-color row's stale current value.
                    matching = self.marker_match_line_toggle.isChecked()
                    style.marker.marker_edge_color = "" if matching else self.marker_edge_color_row.currentColor()
                else:
                    match_line = self.marker_match_line_toggle.isChecked() and not self._is_scatter_series_target()
                    style.marker.marker_color = "" if match_line else self.marker_color_row.currentColor()
                    style.marker.marker_edge_color = "" if match_line else self.marker_edge_color_row.currentColor()
            else:
                style.marker.marker_style = MarkerType.NONE.value

        # Error-bar fields now live on style.error_bars, which only
        # LineSeriesStyle/ScatterSeriesStyle/BarSeriesStyle declare --
        # HistSeriesStyle/VectorSeriesStyle have no such field, so this must
        # be gated (the Error Bars card itself is only shown for a series
        # whose spec supports error bars, but that visibility rule doesn't
        # protect this direct write).
        error_bars = getattr(style, "error_bars", None)
        if error_bars is not None:
            error_bars.error_direction = self.error_direction_control.currentValue()
            error_bars.error_color = (
                "" if self.error_match_line_toggle.isChecked()
                else self.error_color_row.currentColor()
            )
            error_bars.error_cap_size = self.error_cap_size_slider.value()

        if hasattr(style, "twin_y_color"):
            style.twin_y_color = self.twin_y_color_row.currentColor()

        # Only styles with the shared FillStyleFields (Line, Scatter and Fit)
        # have fill fields. A fit never reaches this method: its fill is
        # applied in apply_fit_style_to.
        if isinstance(style, FillStyleFields):
            self._apply_fill_controls_to(style)

    def _apply_fill_controls_to(self, style: FillStyleFields) -> None:
        """Write the Fill card's controls into `style`'s shared area-fill fields.

        "Match line" reuses the "" == inherit-style.color convention.
        fill_to_index is -1 (fill down to the constant baseline) or the index
        of another series to fill between. Section rows are 1-based in the UI;
        an end on the last point is stored as -1 ("to the end").

        Args:
            style: A Line, Scatter or Fit style carrying FillStyleFields.
        """
        style.fill_enabled = self.fill_enabled_toggle.isChecked()
        style.fill_orientation = (
            "horizontal" if self.fill_horizontal_toggle.isChecked() else "vertical"
        )
        style.fill_to_index = self.fill_to_control.currentValue()
        style.fill_base = self.fill_base_spin.value()
        style.fill_color = (
            "" if self.fill_match_line_toggle.isChecked()
            else self.fill_color_row.currentColor()
        )
        style.fill_alpha = self.fill_opacity_slider.value()
        style.fill_range_enabled = self.fill_range_enabled_toggle.isChecked()
        point_count = max(len(self._fill_points[0]), 1) if self._fill_points is not None else 1
        style.fill_sections = [
            (
                start_spin.value() - 1,
                -1 if end_spin.value() == point_count else end_spin.value() - 1,
            )
            for _, start_spin, _, end_spin, _ in self.fill_section_rows
        ]

    def apply_fit_style_to(self, fit):
        style = fit.style
        style.color = self.line_color_row.currentColor()
        style.line_style = self.line_style_control.currentValue().value
        style.line_width = self.line_width_slider.value()
        fit.alpha = self.line_opacity_slider.value()
        style.band_fill_enabled = self.band_enabled_toggle.isChecked()
        style.band_color = (
            "" if self.band_match_line_toggle.isChecked()
            else self.band_color_row.currentColor()
        )
        style.band_fill_alpha = self.band_opacity_slider.value()
        # The area fill is independent of the confidence band (#431).
        self._apply_fill_controls_to(style)
        # Note: fit data doesn't use marker_size or marker colors.

    def load_series_style(self, series):
        """Populate the Line/Marker/Fill/Vector cards from a data series'
        typed style object. Reads use getattr(..., default) throughout --
        safe regardless of which of the 5 typed style classes `series.style`
        actually is, since a hidden card's controls still get *some* value
        (never shown, never applied back unless that card becomes visible
        for a different series/chart-type selection)."""
        previous_guard = self._updating_controls
        self._updating_controls = True
        try:
            style = series.style

            self.vector_color_row.setCurrentColor(getattr(style, "vector_color", "#1f77b4"))
            self.vector_colormap_control.setCurrentValue(getattr(style, "vector_colormap", ""))
            self.vector_scale_slider.setValue(getattr(style, "vector_scale", 0.0))
            self.vector_width_slider.setValue(getattr(style, "vector_width", 0.005))
            self.vector_head_width_slider.setValue(getattr(style, "vector_head_width", 3.0))
            self.vector_head_length_slider.setValue(getattr(style, "vector_head_length", 5.0))
            self.vector_head_axis_length_slider.setValue(getattr(style, "vector_head_axis_length", 4.5))

            self.vector3d_color_row.setCurrentColor(getattr(style, "vector_color", "#1f77b4"))
            self.vector3d_colormap_control.setCurrentValue(getattr(style, "vector_colormap", ""))
            self.vector3d_arrow_ratio_slider.setValue(getattr(style, "vector_arrow_ratio", 0.3))
            self.vector3d_normalize_toggle.setChecked(checked=getattr(style, "vector_normalize", False))

            self.box_show_outliers_toggle.setChecked(checked=getattr(style, "show_outliers", True))
            self.box_notch_toggle.setChecked(checked=getattr(style, "notch", False))
            self.box_width_slider.setValue(getattr(style, "box_width", 0.5))
            self.pie_start_angle_slider.setValue(getattr(style, "start_angle", 90.0))
            self.pie_show_percentages_toggle.setChecked(checked=getattr(style, "show_percentages", True))
            self.pie_donut_width_slider.setValue(getattr(style, "donut_width", 0.0))

            # Heatmap-only gridding/render fields (colormap/colorbar/scale
            # live on the Axes tab's "Color" chip instead -- see
            # AxesTab._read_color_axis_config).
            self.heatmap_gridding_control.setCurrentValue(getattr(style, "heatmap_gridding", "grid"))
            self.heatmap_resolution_spin.setValue(getattr(style, "heatmap_resolution", 50))
            self.heatmap_render_mode_control.setCurrentValue(getattr(style, "render_mode", "mesh"))
            self.heatmap_contour_levels_spin.setValue(getattr(style, "contour_levels", 10))
            self.heatmap_contour_line_labels_toggle.setChecked(checked=getattr(style, "contour_line_labels", False))
            self.heatmap_contour_line_width_slider.setValue(getattr(style, "contour_line_width", 1.5))
            self._update_colormap_gridding_visibility()

            color = getattr(style, "color", "#1f77b4")
            self.line_color_row.setCurrentColor(color)
            self.line_width_slider.setValue(getattr(style, "line_width", 2.0))
            self.line_opacity_slider.setValue(series.alpha)
            try:
                self.line_style_control.setCurrentValue(LineStyleType(getattr(style, "line_style", "solid")))
            except ValueError:
                self.line_style_control.setCurrentValue(LineStyleType.SOLID)

            # "Markers enabled" isn't a separate persisted flag: it's implied
            # by marker_style != MarkerType.NONE. If markers are off, the
            # shape control keeps showing the last remembered shape
            # (defaulting to circle) rather than "none", since "none" isn't
            # offered as a selectable shape here.
            marker = getattr(style, "marker", None)
            marker_style_value = getattr(marker, "marker_style", MarkerType.NONE.value)
            markers_enabled = marker_style_value != MarkerType.NONE.value
            self.markers_enabled_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.markers_enabled_toggle.setChecked(checked=markers_enabled)
            self.markers_enabled_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only

            shape_value = marker_style_value if markers_enabled else MarkerType.CIRCLE.value
            try:
                self.marker_shape_control.setCurrentValue(MarkerType(shape_value))
            except ValueError:
                self.marker_shape_control.setCurrentValue(MarkerType.CIRCLE)

            self.marker_size_slider.setValue(getattr(marker, "marker_size", 2.0))

            # marker_color == "" is the existing "match line color"
            # convention, now shared by marker_edge_color too. For a
            # Z-driven (Colormap) target the toggle instead reflects
            # marker_edge_color -- that's the only field it controls there
            # (marker_color is unused, hidden outright; see
            # _update_marker_controls_enabled) -- computed from
            # series.series_type directly (not self._is_z_driven_series_
            # target(), which reads self._current_target and so would be
            # stale if this method is ever called without going through
            # set_selected first, e.g. a direct load in a test).
            is_z_driven = SERIES_TYPE_SPECS[series.series_type].uses_color_scale
            marker_color = getattr(marker, "marker_color", "")
            marker_edge_color = getattr(marker, "marker_edge_color", "")
            self.marker_color_row.setCurrentColor(marker_color or color)
            self.marker_edge_color_row.setCurrentColor(marker_edge_color or color)
            self.marker_match_line_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.marker_match_line_toggle.setChecked(checked=
                marker_edge_color == "" if is_z_driven else marker_color == ""
            )
            self.marker_match_line_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self.marker_edge_width_slider.setValue(getattr(marker, "marker_edge_width", 1.0))

            self._update_marker_controls_enabled()

            self.value_labels_enabled_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.value_labels_enabled_toggle.setChecked(checked=getattr(style, "show_value_labels", False))
            self.value_labels_enabled_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only

            self.value_labels_mode_control.setCurrentValue(getattr(style, "value_label_mode", "y"))
            self.value_labels_subset_control.setCurrentValue(
                ValueLabelSubset.coerce(getattr(style, "value_label_subset_mode", ValueLabelSubset.ALL))
            )
            self.value_labels_arrow_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.value_labels_arrow_toggle.setChecked(checked=getattr(style, "value_label_show_arrow", False))
            self.value_labels_arrow_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self.value_labels_offset_x_spin.setValue(getattr(style, "value_label_offset_x", 0.0))
            self.value_labels_offset_y_spin.setValue(getattr(style, "value_label_offset_y", 6.0))

            value_label_text_color = getattr(style, "value_label_text_color", "")
            self.value_labels_text_color_row.setCurrentColor(value_label_text_color or color)
            self.value_labels_match_color_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.value_labels_match_color_toggle.setChecked(checked=value_label_text_color == "")
            self.value_labels_match_color_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only

            value_label_bg_color = getattr(style, "value_label_bg_color", "")
            self.value_labels_bg_color_row.setCurrentColor(value_label_bg_color or color)
            self.value_labels_bg_enabled_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.value_labels_bg_enabled_toggle.setChecked(checked=value_label_bg_color != "")
            self.value_labels_bg_enabled_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self.value_labels_bg_alpha_slider.setValue(getattr(style, "value_label_bg_alpha", 1.0))

            self.value_labels_arrow_style_control.setCurrentValue(
                ValueLabelArrowStyle.coerce(getattr(style, "value_label_arrow_style", ValueLabelArrowStyle.LINE))
            )
            # A label with no text color of its own is drawn in the marker color for Scatter and the line
            # color otherwise (see render_scatter_series / render_line_series); the arrow follows the label.
            inherited_label_color = (marker_color or color) if series.series_type == SeriesType.SCATTER else color
            value_label_arrow_color = getattr(style, "value_label_arrow_color", DEFAULT_VALUE_LABEL_ARROW_COLOR)
            self.value_labels_arrow_color_row.setCurrentColor(
                value_label_arrow_color or value_label_text_color or inherited_label_color
            )
            self.value_labels_arrow_match_color_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.value_labels_arrow_match_color_toggle.setChecked(checked=value_label_arrow_color == "")
            self.value_labels_arrow_match_color_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self.value_labels_arrow_width_slider.setValue(
                getattr(style, "value_label_arrow_width", DEFAULT_VALUE_LABEL_ARROW_WIDTH)
            )
            self.value_labels_arrow_line_style_control.setCurrentValue(
                ValueLabelArrowLineStyle.coerce(getattr(style, "value_label_arrow_line_style", ValueLabelArrowLineStyle.SOLID))
            )

            self._update_value_labels_controls_visibility()

            # Error-bar fields now live on style.error_bars; not every style
            # class declares one (Hist/Vector don't), so read defensively.
            error_bars = getattr(style, "error_bars", None)
            try:
                self.error_direction_control.setCurrentValue(
                    ErrorDirection(getattr(error_bars, "error_direction", ErrorDirection.BOTH))
                )
            except ValueError:
                self.error_direction_control.setCurrentValue(ErrorDirection.BOTH)
            error_color = getattr(error_bars, "error_color", "")
            self.error_color_row.setCurrentColor(error_color or color)
            self.error_match_line_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.error_match_line_toggle.setChecked(checked=error_color == "")
            self.error_match_line_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self._update_error_controls_visibility()
            self.error_cap_size_slider.setValue(getattr(error_bars, "error_cap_size", 3.0))

            if hasattr(style, "twin_y_color"):
                self.twin_y_color_row.setCurrentColor(style.twin_y_color)

            self._load_fill_controls(series, line_color=color)

            self.density_bandwidth_spin.setValue(getattr(style, "bandwidth", 0.0))
            self.density_fill_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.density_fill_toggle.setChecked(checked=getattr(style, "fill_enabled", False))
            self.density_fill_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self.density_fill_opacity_slider.setValue(getattr(style, "fill_alpha", 0.3))
            self._update_density_controls_visibility()
        finally:
            self._updating_controls = previous_guard

    def _load_fill_controls(self, series: DataSeries, *, line_color: str) -> None:
        """Populate the Fill card from a series' or fit's area-fill fields.

        Reads with getattr defaults, so a style without FillStyleFields still
        leaves the (then hidden) card in a consistent state. Section ranges
        address the points the series actually plots: a fit's precomputed
        curve points, not its source dataset's rows. Call while
        `_updating_controls` is set.

        Args:
            series: The selected series or fit.
            line_color: Color shown in the swatch while "Match line" is on.
        """
        style = series.style
        self._populate_fill_to_options(series)
        self.fill_enabled_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.fill_enabled_toggle.setChecked(checked=getattr(style, "fill_enabled", False))
        self.fill_enabled_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
        self.fill_horizontal_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.fill_horizontal_toggle.setChecked(checked=getattr(style, "fill_orientation", "vertical") == "horizontal")
        self.fill_horizontal_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
        self.fill_to_control.setCurrentValue(getattr(style, "fill_to_index", -1))
        self.fill_base_spin.setValue(getattr(style, "fill_base", 0.0))
        fill_color = getattr(style, "fill_color", "")
        self.fill_color_row.setCurrentColor(fill_color or line_color)
        self.fill_match_line_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.fill_match_line_toggle.setChecked(checked=fill_color == "")
        self.fill_match_line_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
        self.fill_opacity_slider.setValue(getattr(style, "fill_alpha", 0.3))
        self.fill_range_enabled_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.fill_range_enabled_toggle.setChecked(checked=getattr(style, "fill_range_enabled", False))
        self.fill_range_enabled_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
        self._fill_points = self._resolve_fill_points(series)
        point_count = max(len(self._fill_points[0]), 1) if self._fill_points is not None else 1
        for row_widget, *_ in self.fill_section_rows:
            self.fill_sections_layout.removeWidget(row_widget)
            row_widget.hide()
            row_widget.deleteLater()
        self.fill_section_rows.clear()
        sections = getattr(style, "fill_sections", [])
        for start, end in sections:
            self._add_fill_section(start + 1, point_count if end < 0 else end + 1)
        self._update_fill_range_labels()
        self._update_fill_controls_visibility()

    def load_fit_style(self, fit):
        """Populate the Line/Band/Fill/Marker cards from a fit-data entry's
        typed style object. Fit data has no marker concept, so markers are
        forced off and locked; opacity applies to the fit line itself,
        band_fill_alpha to the confidence band and fill_alpha to the area
        fill, each separately."""
        previous_guard = self._updating_controls
        self._updating_controls = True
        try:
            style = fit.style
            self.line_color_row.setCurrentColor(style.color)
            self.line_width_slider.setValue(style.line_width)
            self.line_opacity_slider.setValue(fit.alpha)
            try:
                self.line_style_control.setCurrentValue(LineStyleType(style.line_style))
            except ValueError:
                self.line_style_control.setCurrentValue(LineStyleType.SOLID)

            self.band_enabled_toggle.setChecked(checked=style.band_fill_enabled)
            self.band_color_row.setCurrentColor(style.band_color or style.color)
            self.band_match_line_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.band_match_line_toggle.setChecked(checked=style.band_color == "")
            self.band_match_line_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self.band_opacity_slider.setValue(style.band_fill_alpha)
            self._update_band_controls_visibility()

            self._load_fill_controls(fit, line_color=style.color)

            self.markers_enabled_toggle.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.markers_enabled_toggle.setChecked(checked=False)
            self.markers_enabled_toggle.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self.marker_size_slider.setValue(0.0)  # Fit lines typically don't have markers
            self._update_marker_controls_enabled()
        finally:
            self._updating_controls = previous_guard

    # -- Chart-style card: load / apply / clear ------------------------------

    def load_chart_style(self, chart):
        self._chart = chart
        previous_guard = self._updating_controls
        self._updating_controls = True
        try:
            self._refresh_size_unit_display()
            self.title_font_size_spin.setValue(chart.config.title_font_size)
            self.subtitle_font_size_spin.setValue(chart.config.subtitle_font_size)
            self.title_font_family_combo.setCurrentValue(chart.config.title_font_family)
            self.subtitle_font_family_combo.setCurrentValue(chart.config.subtitle_font_family)
            self.chart_padding_spin.setValue(chart.config.chart_padding)
            self.chart_padding_w_spin.setValue(chart.config.chart_padding_w)
            self.chart_padding_h_spin.setValue(chart.config.chart_padding_h)
            self.title_padding_spin.setValue(chart.config.title_padding)
            self.main_title_padding_spin.setValue(chart.config.main_title_padding)
            self.top_margin_spin.setValue(chart.config.top_margin)
            self.title_bold_check.setChecked(chart.config.title_bold)
            self.title_italic_check.setChecked(chart.config.title_italic)
            self.subtitle_bold_check.setChecked(chart.config.subtitle_bold)
            self.subtitle_italic_check.setChecked(chart.config.subtitle_italic)
            self.title_color_row.setCurrentColor(chart.config.title_color)
            match_title = chart.config.subtitle_match_title_color
            self.subtitle_match_title_toggle.setChecked(checked=match_title)
            self.subtitle_color_row.setCurrentColor(
                chart.config.title_color if match_title
                else chart.config.subtitle_color
            )
            self.subtitle_color_row.setVisible(not match_title)

            fig_bg = chart.style.figure_background_color
            self.figure_bg_transparent_toggle.setChecked(checked=fig_bg is None)
            self.figure_bg_color_row.setCurrentColor(fig_bg or "#ffffff")
            self.figure_bg_color_row.setEnabled(fig_bg is not None)

            axes_bg = chart.style.axes_background_color
            self.axes_bg_transparent_toggle.setChecked(checked=axes_bg is None)
            self.axes_bg_color_row.setCurrentColor(axes_bg or "#ffffff")
            self.axes_bg_color_row.setEnabled(axes_bg is not None)

            self.load_chart_size(chart)

            self._custom_dpi_prefilled = False
            dpi_value = chart.config.dpi
            dpi_index = self.chart_dpi_combo.findData(dpi_value)
            if dpi_index >= 0:
                self.chart_dpi_combo.setCurrentIndex(dpi_index)
            elif dpi_value is not None:
                self.chart_dpi_combo.setCurrentIndex(self.chart_dpi_combo.findData("custom"))
                self.chart_dpi_spin.setValue(dpi_value)
                self._custom_dpi_prefilled = True
            else:
                self.chart_dpi_combo.setCurrentIndex(self.chart_dpi_combo.count() - 1)

            for prefix in ("x", "y", "y2"):
                axis_form = self.axes_style_forms[prefix]
                axis = getattr(chart.config, prefix)
                axis_form["font_size_spin"].setValue(axis.font_size)
                axis_form["font_family_combo"].setCurrentValue(axis.font_family)
                axis_form["bold_check"].setChecked(axis.title_bold)
                axis_form["italic_check"].setChecked(axis.title_italic)
                match = True
                if axis_form["match_x_toggle"] is not None:
                    match = axis.match_x_label_color
                    axis_form["match_x_toggle"].setChecked(checked=match)
                axis_form["color_row"].setCurrentColor(axis.label_color)
                if axis_form["match_x_toggle"] is not None:
                    axis_form["color_label"].setVisible(not match)
                    axis_form["color_row"].setVisible(not match)
                axis_form["rotation_spin"].setValue(axis.label_rotation)

                axis_form["tick_font_size_spin"].setValue(axis.tick_label_font_size)
                axis_form["tick_font_family_combo"].setCurrentValue(axis.tick_label_font_family)
                axis_form["tick_bold_check"].setChecked(axis.tick_label_bold)
                axis_form["tick_italic_check"].setChecked(axis.tick_label_italic)
                axis_form["tick_color_row"].setCurrentColor(axis.tick_label_color)
                axis_form["tick_rotation_spin"].setValue(axis.tick_label_rotation)
                match_colors = True
                if axis_form["match_x_colors_toggle"] is not None:
                    match_colors = axis.match_x_colors
                    axis_form["match_x_colors_toggle"].setChecked(checked=match_colors)
                axis_form["spine_color_row"].setCurrentColor(axis.spine_color)
                axis_form["major_tick_color_row"].setCurrentColor(axis.major_tick_color)
                axis_form["minor_tick_color_row"].setCurrentColor(axis.minor_tick_color)
                if axis_form["match_x_colors_toggle"] is not None:
                    for widget_key in ("spine_color_row", "major_tick_color_row", "tick_color_row",
                                       "minor_tick_color_row"):
                        axis_form[widget_key].setVisible(not match_colors)
                    axis_form["minor_tick_color_label"].setVisible(not match_colors)
            self.refresh_axis_style_selector(chart)
            self._show_axis_style_form(self.axes_style_selector.currentValue() or "x")
        finally:
            self._updating_controls = previous_guard

    def load_chart_size(self, chart):
        """Show the chart's saved size in the Size card without writing anything back to a chart."""
        previous_guard = self._updating_controls
        self._updating_controls = True
        try:
            # QComboBox.findData() is unreliable for tuple-valued itemData
            # (Qt's QVariant comparison doesn't match Python tuple equality
            # here), so look up the matching index manually.
            target_size = (chart.config.width_cm, chart.config.height_cm)
            size_index = -1
            for i in range(self.chart_size_combo.count()):
                if self.chart_size_combo.itemData(i) == target_size:
                    size_index = i
                    break

            self._custom_size_prefilled = False
            if size_index >= 0:
                self.chart_size_combo.setCurrentIndex(size_index)
            elif target_size[0] is not None and target_size[1] is not None:
                self.chart_size_combo.setCurrentIndex(self.chart_size_combo.findData("custom"))
                self.chart_width_spin.setValue(from_cm(target_size[0], self._chart_size_unit))
                self.chart_height_spin.setValue(from_cm(target_size[1], self._chart_size_unit))
                self._custom_size_prefilled = True
            else:
                self.chart_size_combo.setCurrentIndex(self.chart_size_combo.count() - 1)
        finally:
            self._updating_controls = previous_guard

    def apply_chart_style_to(self, chart):
        chart.config.title_font_size = self.title_font_size_spin.value()
        chart.config.subtitle_font_size = self.subtitle_font_size_spin.value()
        chart.config.title_font_family = self.title_font_family_combo.currentValue()
        chart.config.subtitle_font_family = self.subtitle_font_family_combo.currentValue()
        chart.config.chart_padding = self.chart_padding_spin.value()
        chart.config.chart_padding_w = self.chart_padding_w_spin.value()
        chart.config.chart_padding_h = self.chart_padding_h_spin.value()
        chart.config.title_padding = self.title_padding_spin.value()
        chart.config.main_title_padding = self.main_title_padding_spin.value()
        chart.config.top_margin = self.top_margin_spin.value()
        chart.config.title_bold = self.title_bold_check.isChecked()
        chart.config.title_italic = self.title_italic_check.isChecked()
        chart.config.subtitle_bold = self.subtitle_bold_check.isChecked()
        chart.config.subtitle_italic = self.subtitle_italic_check.isChecked()
        chart.config.title_color = self.title_color_row.currentColor()
        chart.config.subtitle_match_title_color = self.subtitle_match_title_toggle.isChecked()
        chart.config.subtitle_color = self.subtitle_color_row.currentColor()
        chart.style.figure_background_color = (
            None if self.figure_bg_transparent_toggle.isChecked()
            else self.figure_bg_color_row.currentColor()
        )
        chart.style.axes_background_color = (
            None if self.axes_bg_transparent_toggle.isChecked()
            else self.axes_bg_color_row.currentColor()
        )
        chart.config.width_cm, chart.config.height_cm = self._size_from_controls()
        chart.config.dpi = self._dpi_from_controls()

        for prefix in ("x", "y", "y2"):
            axis_form = self.axes_style_forms[prefix]
            axis = getattr(chart.config, prefix)
            axis.font_size = axis_form["font_size_spin"].value()
            axis.font_family = axis_form["font_family_combo"].currentValue()
            axis.title_bold = axis_form["bold_check"].isChecked()
            axis.title_italic = axis_form["italic_check"].isChecked()
            axis.label_color = axis_form["color_row"].currentColor()
            if axis_form["match_x_toggle"] is not None:
                axis.match_x_label_color = axis_form["match_x_toggle"].isChecked()
            axis.label_rotation = axis_form["rotation_spin"].value()
            axis.tick_label_font_size = axis_form["tick_font_size_spin"].value()
            axis.tick_label_font_family = axis_form["tick_font_family_combo"].currentValue()
            axis.tick_label_bold = axis_form["tick_bold_check"].isChecked()
            axis.tick_label_italic = axis_form["tick_italic_check"].isChecked()
            axis.tick_label_color = axis_form["tick_color_row"].currentColor()
            axis.tick_label_rotation = axis_form["tick_rotation_spin"].value()
            axis.spine_color = axis_form["spine_color_row"].currentColor()
            axis.major_tick_color = axis_form["major_tick_color_row"].currentColor()
            axis.minor_tick_color = axis_form["minor_tick_color_row"].currentColor()
            if axis_form["match_x_colors_toggle"] is not None:
                axis.match_x_colors = axis_form["match_x_colors_toggle"].isChecked()

    def clear_chart_style(self):
        self._chart = None
        previous_guard = self._updating_controls
        self._updating_controls = True
        try:
            self._refresh_size_unit_display()
            self.title_font_size_spin.setValue(14)
            self.subtitle_font_size_spin.setValue(12)
            self.title_font_family_combo.setCurrentValue("DejaVu Sans")
            self.subtitle_font_family_combo.setCurrentValue("DejaVu Sans")
            self.chart_padding_spin.setValue(2.0)
            self.chart_padding_w_spin.setValue(2.0)
            self.chart_padding_h_spin.setValue(2.0)
            self.title_padding_spin.setValue(6.0)
            self.main_title_padding_spin.setValue(10.0)
            self.top_margin_spin.setValue(1.0)
            self.title_bold_check.setChecked(True)
            self.title_italic_check.setChecked(False)
            self.subtitle_bold_check.setChecked(False)
            self.subtitle_italic_check.setChecked(False)
            self.title_color_row.setCurrentColor("#000000")
            self.subtitle_match_title_toggle.setChecked(checked=True)
            self.subtitle_color_row.setCurrentColor("#000000")
            self.subtitle_color_row.setVisible(False)
            self.figure_bg_transparent_toggle.setChecked(checked=False)
            self.figure_bg_color_row.setCurrentColor("#ffffff")
            self.figure_bg_color_row.setEnabled(True)
            self.axes_bg_transparent_toggle.setChecked(checked=False)
            self.axes_bg_color_row.setCurrentColor("#ffffff")
            self.axes_bg_color_row.setEnabled(True)
            self.chart_size_combo.setCurrentIndex(self.chart_size_combo.count() - 1)
            self.chart_width_spin.setValue(from_cm(20.0, self._chart_size_unit))
            self.chart_height_spin.setValue(from_cm(15.0, self._chart_size_unit))
            self._custom_size_prefilled = False
            self.chart_dpi_combo.setCurrentIndex(self.chart_dpi_combo.count() - 1)
            self.chart_dpi_spin.setValue(100)
            self._custom_dpi_prefilled = False

            for prefix in ("x", "y", "y2"):
                axis_form = self.axes_style_forms[prefix]
                axis_form["font_size_spin"].setValue(12)
                axis_form["font_family_combo"].setCurrentValue("DejaVu Sans")
                axis_form["bold_check"].setChecked(False)
                axis_form["italic_check"].setChecked(False)
                axis_form["color_row"].setCurrentColor("#000000")
                if axis_form["match_x_toggle"] is not None:
                    axis_form["match_x_toggle"].setChecked(checked=True)
                axis_form["rotation_spin"].setValue(90 if prefix in ("y", "y2") else 0)
                axis_form["tick_font_size_spin"].setValue(10)
                axis_form["tick_font_family_combo"].setCurrentValue("DejaVu Sans")
                axis_form["tick_bold_check"].setChecked(False)
                axis_form["tick_italic_check"].setChecked(False)
                axis_form["tick_color_row"].setCurrentColor("#000000")
                axis_form["tick_rotation_spin"].setValue(0)
                axis_form["spine_color_row"].setCurrentColor("#000000")
                axis_form["major_tick_color_row"].setCurrentColor("#000000")
                axis_form["minor_tick_color_row"].setCurrentColor("#000000")
                if axis_form["match_x_colors_toggle"] is not None:
                    axis_form["match_x_colors_toggle"].setChecked(checked=True)
            self.refresh_axis_style_selector(None)
        finally:
            self._updating_controls = previous_guard

    # -- Chart size/dpi combo helpers -----------------------------------------

    def _measurement_unit(self) -> LengthUnit:
        """Read the app-wide chart-size display unit from Settings."""
        try:
            cfg_manager = self.app_context.get_manager(ConfigManager) if self.app_context else None
        except AttributeError:
            cfg_manager = None
        display_cfg = getattr(getattr(cfg_manager, "config", None), "chart_display", None)
        unit = getattr(display_cfg, "measurement_unit", LengthUnit.CM) if display_cfg else LengthUnit.CM
        return unit if isinstance(unit, LengthUnit) else LengthUnit.CM

    def _configure_size_spin(self, spin, min_cm: float, max_cm: float) -> None:
        lo, hi = unit_bounds(min_cm, max_cm, self._chart_size_unit)
        spin.setDecimals(unit_decimals(self._chart_size_unit))
        spin.setRange(lo, hi)
        spin.setSingleStep(unit_step(self._chart_size_unit))
        spin.setSuffix(unit_suffix(self._chart_size_unit))

    def _refresh_size_unit_display(self) -> None:
        """Re-resolve the configured measurement unit and re-apply it to the
        Size card widgets. `StyleTab` is an app-lifetime singleton, so the
        unit resolved in `__init__` can go stale if the user changes it in
        Settings later -- this must be called whenever a chart is loaded or
        cleared so the Size card always reflects the current setting.

        Converts the custom width/height spin boxes' currently displayed
        value from the outgoing unit to the new one, so a live unit change
        (via `_on_config_updated`, with no chart (re)load in between)
        updates the shown number, not just the suffix/decimals/range --
        `load_chart_style`/`clear_chart_style` immediately overwrite these
        values from the chart/default afterward regardless, so this is a
        no-op in those call sites."""
        old_unit = self._chart_size_unit
        self._chart_size_unit = self._measurement_unit()
        width_cm = to_cm(self.chart_width_spin.value(), old_unit)
        height_cm = to_cm(self.chart_height_spin.value(), old_unit)
        self._configure_size_spin(self.chart_width_spin, MIN_CHART_WIDTH_CM, MAX_CHART_WIDTH_CM)
        self._configure_size_spin(self.chart_height_spin, MIN_CHART_HEIGHT_CM, MAX_CHART_HEIGHT_CM)
        self.chart_width_spin.setValue(from_cm(width_cm, self._chart_size_unit))
        self.chart_height_spin.setValue(from_cm(height_cm, self._chart_size_unit))
        for i in range(self.chart_size_combo.count()):
            data = self.chart_size_combo.itemData(i)
            if isinstance(data, tuple) and len(data) == 2:
                width_cm, height_cm = data
                self.chart_size_combo.setItemText(i, format_size(width_cm, height_cm, self._chart_size_unit))

    def _app_chart_display_defaults(self):
        """Read the app-wide default chart width/height/dpi from Settings."""
        cfg_manager = self.app_context.get_manager(ConfigManager)
        display_cfg = getattr(getattr(cfg_manager, "config", None), "chart_display", None)
        default_width = getattr(display_cfg, "default_width_cm", 20.0) if display_cfg else 20.0
        default_height = getattr(display_cfg, "default_height_cm", 15.0) if display_cfg else 15.0
        default_dpi = getattr(display_cfg, "dpi", 100) if display_cfg else 100
        return default_width, default_height, default_dpi

    def _effective_chart_size_dpi(self):
        """Resolve the chart's current effective (width_cm, height_cm, dpi),
        preferring the chart's own saved values and falling back to the
        app-wide Settings defaults. Used to pre-fill the Custom fields the
        first time the user selects Custom for Size or DPI."""
        default_width, default_height, default_dpi = self._app_chart_display_defaults()
        if not self._chart:
            return default_width, default_height, default_dpi
        # Deferred import: chart_editor.py pulls in matplotlib, which must
        # stay lazy at app startup (see tests/test_startup_imports.py).
        from pandaplot.gui.components.tabs.chart.chart_editor import resolve_chart_size

        return resolve_chart_size(
            self._chart.config.width_cm,
            self._chart.config.height_cm,
            self._chart.config.dpi,
            default_width, default_height, default_dpi,
        )

    def _size_from_controls(self):
        """Resolve (width_cm, height_cm) from chart_size_combo, reading the
        dedicated Custom spin boxes (in the configured display unit) when
        that sentinel is selected."""
        data = self.chart_size_combo.currentData()
        if data == "custom":
            return (
                to_cm(self.chart_width_spin.value(), self._chart_size_unit),
                to_cm(self.chart_height_spin.value(), self._chart_size_unit),
            )
        if data is None:
            return None, None
        return data

    def _dpi_from_controls(self):
        """Resolve dpi from chart_dpi_combo, reading the dedicated Custom
        spin box when that sentinel is selected."""
        data = self.chart_dpi_combo.currentData()
        if data == "custom":
            return self.chart_dpi_spin.value()
        return data

    def _on_chart_size_combo_changed(self):
        """Show/hide the Custom width/height row and pre-fill it the first
        time the user manually selects Custom for this loaded chart."""
        is_custom = self.chart_size_combo.currentData() == "custom"
        self.custom_size_row.setVisible(is_custom)
        if is_custom and not self._updating_controls and not self._custom_size_prefilled:
            width, height, _ = self._effective_chart_size_dpi()
            self._updating_controls = True
            try:
                self.chart_width_spin.setValue(from_cm(width, self._chart_size_unit))
                self.chart_height_spin.setValue(from_cm(height, self._chart_size_unit))
            finally:
                self._updating_controls = False
            self._custom_size_prefilled = True
        self._publish_chart_style_if_changed()

    def _on_chart_dpi_combo_changed(self):
        """Show/hide the Custom DPI row and pre-fill it the first time the
        user manually selects Custom for this loaded chart."""
        is_custom = self.chart_dpi_combo.currentData() == "custom"
        self.custom_dpi_row.setVisible(is_custom)
        if is_custom and not self._updating_controls and not self._custom_dpi_prefilled:
            _, _, dpi = self._effective_chart_size_dpi()
            self._updating_controls = True
            try:
                self.chart_dpi_spin.setValue(dpi)
            finally:
                self._updating_controls = False
            self._custom_dpi_prefilled = True
        self._publish_chart_style_if_changed()

    def _publish_chart_style_if_changed(self):
        """Write the controls to the chart like `_on_chart_style_field_changed`, but publish only if that changed the chart."""
        if self._chart is None or self._updating_controls:
            return
        before = copy.deepcopy((self._chart.config, self._chart.style))
        self.apply_chart_style_to(self._chart)
        if (self._chart.config, self._chart.style) != before:
            self.configChanged.emit()

    def _on_chart_style_field_changed(self):
        if self._chart is None or self._updating_controls:
            return
        config = self._chart.config
        config.title_font_size = self.title_font_size_spin.value()
        config.subtitle_font_size = self.subtitle_font_size_spin.value()
        config.title_font_family = self.title_font_family_combo.currentValue()
        config.subtitle_font_family = self.subtitle_font_family_combo.currentValue()
        config.chart_padding = self.chart_padding_spin.value()
        config.chart_padding_w = self.chart_padding_w_spin.value()
        config.chart_padding_h = self.chart_padding_h_spin.value()
        config.title_padding = self.title_padding_spin.value()
        config.main_title_padding = self.main_title_padding_spin.value()
        config.top_margin = self.top_margin_spin.value()
        config.title_bold = self.title_bold_check.isChecked()
        config.title_italic = self.title_italic_check.isChecked()
        config.subtitle_bold = self.subtitle_bold_check.isChecked()
        config.subtitle_italic = self.subtitle_italic_check.isChecked()
        config.title_color = self.title_color_row.currentColor()
        config.subtitle_match_title_color = self.subtitle_match_title_toggle.isChecked()
        config.subtitle_color = self.subtitle_color_row.currentColor()
        self._chart.style.figure_background_color = (
            None if self.figure_bg_transparent_toggle.isChecked()
            else self.figure_bg_color_row.currentColor()
        )
        self._chart.style.axes_background_color = (
            None if self.axes_bg_transparent_toggle.isChecked()
            else self.axes_bg_color_row.currentColor()
        )
        config.width_cm, config.height_cm = self._size_from_controls()
        config.dpi = self._dpi_from_controls()

        for prefix in ("x", "y", "y2"):
            axis_form = self.axes_style_forms[prefix]
            axis = getattr(config, prefix)
            axis.font_size = axis_form["font_size_spin"].value()
            axis.font_family = axis_form["font_family_combo"].currentValue()
            axis.title_bold = axis_form["bold_check"].isChecked()
            axis.title_italic = axis_form["italic_check"].isChecked()
            axis.label_color = axis_form["color_row"].currentColor()
            if axis_form["match_x_toggle"] is not None:
                axis.match_x_label_color = axis_form["match_x_toggle"].isChecked()
            axis.label_rotation = axis_form["rotation_spin"].value()
            axis.tick_label_font_size = axis_form["tick_font_size_spin"].value()
            axis.tick_label_font_family = axis_form["tick_font_family_combo"].currentValue()
            axis.tick_label_bold = axis_form["tick_bold_check"].isChecked()
            axis.tick_label_italic = axis_form["tick_italic_check"].isChecked()
            axis.tick_label_color = axis_form["tick_color_row"].currentColor()
            axis.tick_label_rotation = axis_form["tick_rotation_spin"].value()
            axis.spine_color = axis_form["spine_color_row"].currentColor()
            axis.major_tick_color = axis_form["major_tick_color_row"].currentColor()
            axis.minor_tick_color = axis_form["minor_tick_color_row"].currentColor()
            if axis_form["match_x_colors_toggle"] is not None:
                axis.match_x_colors = axis_form["match_x_colors_toggle"].isChecked()
        self.configChanged.emit()

    # -- Theme ----------------------------------------------------------------

    def apply_theme(self, tokens: dict):
        if self.app_context is not None:
            retint_combo_icons(self.fill_to_control, self.app_context)
        self.title_color_row.set_tokens(tokens)
        self.subtitle_color_row.set_tokens(tokens)
        self.subtitle_match_title_toggle.set_tokens(tokens)
        self.style_series_chips.set_tokens(tokens)
        self.line_color_row.set_tokens(tokens)
        self.line_style_control.set_tokens(tokens)
        for _index, (_label, _marker, _icon_name) in enumerate(_MARKER_SHAPE_OPTIONS):
            self.marker_shape_control.setItemIcon(_index, build_icon(_icon_name, tokens.get("text_primary", DEFAULT_ICON_COLOR), size=_MARKER_ICON_SIZE))
        for _index in range(self.line_style_control.count()):
            _style = self.line_style_control.itemData(_index)
            self.line_style_control.setItemIcon(_index, build_line_style_icon(_style, tokens))
        self.line_width_slider.set_tokens(tokens)
        self.line_opacity_slider.set_tokens(tokens)
        self.markers_enabled_toggle.set_tokens(tokens)
        self.marker_shape_control.set_tokens(tokens)
        self.marker_size_slider.set_tokens(tokens)
        self.marker_color_row.set_tokens(tokens)
        self.marker_match_line_toggle.set_tokens(tokens)
        self.marker_edge_color_row.set_tokens(tokens)
        self.marker_edge_width_slider.set_tokens(tokens)
        self.error_direction_control.set_tokens(tokens)
        self.error_color_row.set_tokens(tokens)
        self.twin_y_color_row.set_tokens(tokens)
        self.value_labels_arrow_match_color_toggle.set_tokens(tokens)
        self.value_labels_arrow_color_row.set_tokens(tokens)
        self.value_labels_arrow_width_slider.set_tokens(tokens)
        for _index in range(self.value_labels_arrow_line_style_control.count()):
            _style = self.value_labels_arrow_line_style_control.itemData(_index)
            self.value_labels_arrow_line_style_control.setItemIcon(_index, build_line_style_icon(LineStyleType(_style), tokens))
        self.error_match_line_toggle.set_tokens(tokens)
        self.error_cap_size_slider.set_tokens(tokens)
        self.vector_card.set_tokens(tokens)
        self.vector_color_row.set_tokens(tokens)
        self.vector_colormap_control.set_tokens(tokens)
        self.vector_scale_slider.set_tokens(tokens)
        self.vector_width_slider.set_tokens(tokens)
        self.vector_head_width_slider.set_tokens(tokens)
        self.vector_head_length_slider.set_tokens(tokens)
        self.vector_head_axis_length_slider.set_tokens(tokens)
        self.vector3d_card.set_tokens(tokens)
        self.vector3d_color_row.set_tokens(tokens)
        self.vector3d_colormap_control.set_tokens(tokens)
        self.vector3d_arrow_ratio_slider.set_tokens(tokens)
        self.vector3d_normalize_toggle.set_tokens(tokens)
        self.box_card.set_tokens(tokens)
        self.box_show_outliers_toggle.set_tokens(tokens)
        self.box_notch_toggle.set_tokens(tokens)
        self.box_width_slider.set_tokens(tokens)
        self.pie_card.set_tokens(tokens)
        self.pie_start_angle_slider.set_tokens(tokens)
        self.pie_show_percentages_toggle.set_tokens(tokens)
        self.pie_donut_width_slider.set_tokens(tokens)
        self.heatmap_gridding_card.set_tokens(tokens)
        self.heatmap_gridding_control.set_tokens(tokens)
        self.heatmap_render_mode_control.set_tokens(tokens)
        self.heatmap_contour_line_labels_toggle.set_tokens(tokens)
        self.heatmap_contour_line_width_slider.set_tokens(tokens)
        self.figure_bg_color_row.set_tokens(tokens)
        self.figure_bg_transparent_toggle.set_tokens(tokens)
        self.axes_bg_color_row.set_tokens(tokens)
        self.axes_bg_transparent_toggle.set_tokens(tokens)
        self.axes_style_selector.set_tokens(tokens)
        for form in self.axes_style_forms.values():
            form["title_card"].set_tokens(tokens)
            form["color_row"].set_tokens(tokens)
            if form["match_x_toggle"] is not None:
                form["match_x_toggle"].set_tokens(tokens)
            form["ticks_card"].set_tokens(tokens)
            form["tick_color_row"].set_tokens(tokens)
            form["colors_card"].set_tokens(tokens)
            form["spine_color_row"].set_tokens(tokens)
            form["major_tick_color_row"].set_tokens(tokens)
            form["minor_tick_color_row"].set_tokens(tokens)
            if form["match_x_colors_toggle"] is not None:
                form["match_x_colors_toggle"].set_tokens(tokens)
