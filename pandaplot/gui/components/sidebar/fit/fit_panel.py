"""Curve fitting panel for performing regression analysis on chart data."""
import logging
from typing import override

import pandas as pd
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from pandaplot.analysis.date_axis import is_date_axis
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.project.chart.apply_fit_command import ApplyFitCommand
from pandaplot.commands.project.fit.perform_fit_command import PerformFitCommand
from pandaplot.gui.components.common.busy_spinner import BusySpinner
from pandaplot.gui.components.common.category_value_select import CategoryValueSelect
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.icon_label import IconLabel
from pandaplot.gui.components.common.number_input import DecimalInput, IntegerInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusMessage
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.gui.resources.themed_icons import IconRole
from pandaplot.models.chart.chart_type_spec import CHART_TYPE_SPECS, get_chart_type_spec
from pandaplot.models.events import ChartEvents, DatasetEvents, ProjectEvents, UIEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.items.chart import Chart, DataSeries, resolve_series_column
from pandaplot.models.state import AppContext
from pandaplot.services.fit.fit_service import (
    CUSTOM_FUNCTION_FIT,
    CUSTOM_FUNCTION_NAMES,
    FIT_CATEGORIES,
    FIT_DEFINITIONS,
    MIN_FIT_POINTS,
    FitService,
)
from pandaplot.services.help.help_types import PANEL_TOPIC_FIT
from pandaplot.services.theme import ThemeManager
from pandaplot.utils.item_display_options import dataset_display_options

# Sentinel itemData for the series_combo's "Custom..." entry, distinguishing
# it from a real DataSeries (itemData) and from "nothing selected" (None).
CUSTOM_SERIES_SENTINEL = "__custom__"


class FitPanel(SidebarPanel):
    """Side panel for performing curve fitting on chart data."""

    ICON_NAME = "function"

    fit_completed = Signal(dict)  # Emitted when fit is completed with results
    fit_applied = Signal(dict)   # Emitted when fit should be applied to chart

    def __init__(self, app_context: AppContext, parent: QWidget | None=None):
        super().__init__(app_context=app_context, parent=parent)
        self.fit_service = FitService()
        self.logger = logging.getLogger(self.__class__.__name__)

        self.app_context = app_context
        self.current_chart = None
        self.fit_results = None
        self.fit_fixed_parameters: str | None = None
        self._pending_fit_command = None
        self.datasets = []
        self._pending_tab_event_data: dict | None = None
        self._needs_chart_refresh: bool = False
        self._tab_inputs: dict[tuple[str, str], dict] = {}
        self._active_tab_key: tuple[str, str] | None = None
        # Valid (x, y) points of the selected source, or None without one: kept from the last data
        # readout so checking the inputs on every keystroke does not go through the columns again.
        self._data_point_count: int | None = None
        self._needs_data_refresh: bool = False

        # Check scipy availability lazily (only when FitPanel is instantiated)
        self.scipy_available = self._check_scipy_available()

        self._initialize()
        self._connect_signals()
        self._default_inputs = self._capture_inputs()
        self._update_apply_enabled()
        self._update_readiness()

    def _check_scipy_available(self) -> bool:
        """Check if scipy is installed without importing it (import is deferred to fit time)."""
        import importlib.util
        return importlib.util.find_spec("scipy") is not None

    @override
    def _init_ui(self):
        """Set up the user interface."""
        self._init_panel_layout()

        # Title
        self._set_title("Curve Fitting", help_topic=PANEL_TOPIC_FIT)

        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(4, 4, 4, 4)
        content_layout.setSpacing(6)

        # Data source section
        self._create_data_source_section(content_layout)

        # Fit configuration section
        self._create_fit_config_section(content_layout)

        # Results section
        self._create_results_section(content_layout)

        # Action buttons
        self._create_action_buttons(content_layout)

        self._set_content(content_widget, scrollable=True)

    @override
    def _apply_theme(self):
        """Apply theme styling to all components."""
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        tokens = theme_manager.get_design_tokens()

        # Get theme colors with fallbacks
        card_bg = palette.get("card_bg", "#ffffff")
        card_border = palette.get("card_border", "#dee2e6")
        base_fg = palette.get("base_fg", "#333333")

        # Apply theme to main widget
        self.setStyleSheet(f"""
            FitPanel {{
                background-color: {card_bg};
                color: {base_fg};
            }}
            QGroupBox {{
                font-weight: bold;
                font-size: {tokens['font_size_group_title']}pt;
                color: {base_fg};
                margin-top: 5px;
                padding-top: 10px;
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: 4px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
                background-color: {card_bg};
            }}
        """)

        # Title label with shared styling
        self._apply_title_theme(base_fg, card_border)
        self.data_points_warning_icon.retint()

        self.equation_label.setStyleSheet(
            f"font-family: monospace; background-color: {card_bg}; "
            f"color: {base_fg}; padding: 5px; border: 1px solid {card_border};"
        )
        self.results_text.setStyleSheet(
            f"QPlainTextEdit {{ color: {base_fg}; background-color: transparent; border: none; }}"
        )
        self.status_message.retint()

        warning_fg = tokens.get("status_modified_text", "#B06A00")
        self.fit_availability_label.setStyleSheet(f"color: {warning_fg};")
        self.range_warning_label.setStyleSheet(f"color: {warning_fg};")

        self._refresh_data_readouts()

    def _apply_menu_styling(self):
            """Apply theme styling to the function menu"""
            theme_manager = self.app_context.get_manager(ThemeManager)
            palette = theme_manager.get_surface_palette()

            # Get theme colors with fallbacks
            card_bg = palette.get("card_bg", "#ffffff")
            card_border = palette.get("card_border", "#dee2e6")
            base_fg = palette.get("base_fg", "#333333")
            card_hover = palette.get("card_hover", "#e5f3ff")

            # Menu styling
            menu_style = f"""
                QMenu {{
                    background-color: {card_bg};
                    color: {base_fg};
                    border: 1px solid {card_border};
                    border-radius: 4px;
                }}
                QMenu::item {{
                    padding: 5px 20px;
                    background-color: transparent;
                }}
                QMenu::item:selected {{
                    background-color: {card_hover};
                    color: {base_fg};
                }}
                QMenu::item:pressed {{
                    background-color: {card_border};
                    color: {base_fg};
                }}
            """
            self.menu.setStyleSheet(menu_style)

    def _create_data_source_section(self, layout):
        """Create the data source selection section."""
        data_group = QGroupBox("Data Source")
        self.data_source_layout = QGridLayout(data_group)

        self.data_source_layout.addWidget(QLabel("Chart Series:"), 0, 0)

        self.series_combo = DropDownComboBox()
        self.data_source_layout.addWidget(self.series_combo, 0, 1, alignment=Qt.AlignmentFlag.AlignLeft)
        self.data_source_layout.setColumnStretch(2, 1)

        # Dataset/X/Y column pickers for the "Custom..." data source, only
        # shown when that sentinel entry is selected in series_combo (see
        # _on_series_changed). Populated from every dataset in the project,
        # not just ones already on the chart.
        self.custom_source_widget = QWidget()
        custom_source_layout = QGridLayout(self.custom_source_widget)
        custom_source_layout.setContentsMargins(0, 0, 0, 0)

        custom_source_layout.addWidget(QLabel("Dataset:"), 0, 0)
        self.custom_dataset_combo = DropDownComboBox()
        custom_source_layout.addWidget(self.custom_dataset_combo, 0, 1)

        custom_source_layout.addWidget(QLabel("X Column:"), 1, 0)
        self.custom_x_column_combo = DropDownComboBox()
        custom_source_layout.addWidget(self.custom_x_column_combo, 1, 1)

        custom_source_layout.addWidget(QLabel("Y Column:"), 2, 0)
        self.custom_y_column_combo = DropDownComboBox()
        custom_source_layout.addWidget(self.custom_y_column_combo, 2, 1)

        self.custom_source_widget.setVisible(False)
        self.data_source_layout.addWidget(self.custom_source_widget, 1, 0, 1, 3)

        self.data_source_layout.addWidget(QLabel("Data Points:"), 2, 0)

        points_layout = QHBoxLayout()
        self.data_points_label = QLabel("No data selected")
        points_layout.addWidget(self.data_points_label)

        self.data_points_warning_icon = IconLabel(self.app_context, "warning", role=IconRole.WARNING)
        self.data_points_warning_icon.setVisible(False)
        points_layout.addWidget(self.data_points_warning_icon)
        points_layout.addStretch()

        self.data_source_layout.addLayout(points_layout, 2, 1)
        self.fit_availability_label = QLabel()
        self.fit_availability_label.setWordWrap(True)
        self.fit_availability_label.setVisible(False)
        self.data_source_layout.addWidget(self.fit_availability_label, 3, 0, 1, 3)

        layout.addWidget(data_group)

    def _create_fit_config_section(self, layout):
        """Create the fit configuration section."""
        self.fit_configuration_group = QGroupBox("Fit Configuration")
        fit_layout = QVBoxLayout(self.fit_configuration_group)

        # Fit type selection
        self.fit_type_layout = QGridLayout()
        self.fit_type_layout.addWidget(QLabel("Category:"), 0, 0)
        self.fit_model_select = CategoryValueSelect(
            [(category, [(self._fit_label(name), name) for name in fit_names]) for category, fit_names in FIT_CATEGORIES.items()],
            parent=self,
            remember_values=True,
            value_accessible_name="Model",
        )
        self.fit_category_combo = self.fit_model_select.category_combo
        self.fit_type_combo = self.fit_model_select.value_combo
        self.fit_type_layout.addWidget(self.fit_category_combo, 0, 1, alignment=Qt.AlignmentFlag.AlignLeft)

        self.fit_type_layout.addWidget(QLabel("Model:"), 1, 0)
        self.fit_type_layout.addWidget(self.fit_type_combo, 1, 1, alignment=Qt.AlignmentFlag.AlignLeft)
        self.fit_type_layout.setColumnStretch(2, 1)
        fit_layout.addLayout(self.fit_type_layout)
        combo_min_width = max(
            combo.sizeHint().width()
            for combo in (self.series_combo, self.fit_category_combo, self.fit_type_combo)
        )
        for combo in (self.series_combo, self.fit_category_combo, self.fit_type_combo):
            combo.setMinimumWidth(combo_min_width)

        # Custom function input (initially hidden)
        self.custom_group = QGroupBox("Custom Function")
        custom_layout = QGridLayout(self.custom_group)

        custom_layout.addWidget(QLabel("Function:"), 0, 0)
        self.custom_function_edit = QLineEdit()
        self.custom_function_edit.setPlaceholderText("e.g., a*x**2 + b*x + c")
        custom_layout.addWidget(self.custom_function_edit, 0, 1)
        #show menu
        self.function_button = PButton(
            "Functions", role="secondary",
            on_click=lambda: self.menu.exec_(self.function_button.mapToGlobal(self.function_button.rect().bottomLeft()))
        )
        custom_layout.addWidget(self.function_button, 0, 2)
        self.menu = QMenu(self)
        self.function_names = list(CUSTOM_FUNCTION_NAMES)
        self._apply_menu_styling()

        for name in self.function_names:
            action = self.menu.addAction(name)
            action.triggered.connect(lambda checked, f=name: self._insert_function(f + "("))

        custom_layout.addWidget(QLabel("Parameters:"), 1, 0)
        self.custom_params_edit = QLineEdit()
        self.custom_params_edit.setPlaceholderText("e.g., a, b, c")
        custom_layout.addWidget(self.custom_params_edit, 1, 1)

        custom_layout.addWidget(QLabel("Define parameters values:"), 2, 0)
        self.initial_guess_edit = QLineEdit()
        self.initial_guess_edit.setPlaceholderText("e.g. b=2.1, c=1")
        custom_layout.addWidget(self.initial_guess_edit, 2, 1)
        # display that some parameters are free

        self.custom_group.setVisible(False)
        fit_layout.addWidget(self.custom_group)

        # Fit options
        self.fit_options_layout = QGridLayout()

        # Number of fit points
        self.fit_options_layout.addWidget(QLabel("Fit Points:"), 0, 0)
        self.fit_points_spin = IntegerInput()
        self.fit_points_spin.setRange(50, 5000)
        self.fit_points_spin.setValue(500)
        self.fit_options_layout.addWidget(self.fit_points_spin, 0, 1, alignment=Qt.AlignmentFlag.AlignLeft)
        self.fit_options_layout.setColumnStretch(2, 1)

        # Show confidence bands
        self.confidence_check = QCheckBox("Show Confidence Bands")
        self.confidence_check.setChecked(False)
        self.fit_options_layout.addWidget(self.confidence_check, 1, 0, 1, 2)

        # R-squared calculation
        self.r_squared_check = QCheckBox("Calculate R²")
        self.r_squared_check.setChecked(True)
        self.fit_options_layout.addWidget(self.r_squared_check, 2, 0, 1, 2)

        fit_layout.addLayout(self.fit_options_layout)

        # Fit range (plot the fitted curve outside the source data's own range)
        range_layout = QGridLayout()
        self.range_auto_check = QCheckBox("Auto")
        self.range_auto_check.setChecked(True)
        range_layout.addWidget(QLabel("Fit Range:"), 0, 0)
        range_layout.addWidget(self.range_auto_check, 0, 1)

        # In Auto mode the actual min/max are shown as read-only labels (kept
        # live via update_data_points_display()) rather than disabled
        # spinboxes, so switching series/tabs or applying a fit never leaves
        # a stale manually-typed number on screen.
        self.range_min_spin = DecimalInput()
        self.range_min_spin.setRange(-1e9, 1e9)
        self.range_min_spin.setDecimals(6)
        self.range_min_spin.setVisible(False)
        self.range_min_value_label = QLabel("—")
        range_layout.addWidget(QLabel("Min:"), 1, 0)
        range_layout.addWidget(self.range_min_spin, 1, 1)
        range_layout.addWidget(self.range_min_value_label, 1, 1)

        self.range_max_spin = DecimalInput()
        self.range_max_spin.setRange(-1e9, 1e9)
        self.range_max_spin.setDecimals(6)
        self.range_max_spin.setValue(1.0)
        self.range_max_spin.setVisible(False)
        self.range_max_value_label = QLabel("—")
        range_layout.addWidget(QLabel("Max:"), 2, 0)
        range_layout.addWidget(self.range_max_spin, 2, 1)
        range_layout.addWidget(self.range_max_value_label, 2, 1)

        self.range_warning_label = QLabel("Max must be greater than Min.")
        self.range_warning_label.setVisible(False)
        range_layout.addWidget(self.range_warning_label, 3, 0, 1, 2)

        fit_layout.addLayout(range_layout)
        layout.addWidget(self.fit_configuration_group)

    def _create_results_section(self, layout):
        """Create the results display section."""
        results_group = QGroupBox("Fit Results")
        results_layout = QVBoxLayout(results_group)

        self.status_message = StatusMessage(self.app_context)
        results_layout.addWidget(self.status_message)

        # Results text area
        self.results_text = QPlainTextEdit()
        self.results_text.setReadOnly(True)
        self.results_text.setPlaceholderText("Fit results will appear here...")
        self.results_text.setFrameShape(QFrame.Shape.NoFrame)
        results_layout.addWidget(self.results_text, stretch=1)

        # Equation display
        equation_layout = QHBoxLayout()
        equation_layout.addWidget(QLabel("Equation:"))
        self.equation_label = QLabel("No fit performed")
        self.equation_label.setMaximumHeight(60)
        equation_layout.addWidget(self.equation_label)
        results_layout.addLayout(equation_layout)

        layout.addWidget(results_group)

    def _create_action_buttons(self, layout):
        """Create action buttons."""
        button_layout = QHBoxLayout()

        self.fit_button = PButton(
            "Perform Fit", role="primary", on_click=self._perform_fit, enabled=False
        )
        button_layout.addWidget(self.fit_button)

        self.apply_button = PButton("Apply", role="secondary", on_click=self._apply_fit, enabled=False)
        button_layout.addWidget(self.apply_button)

        self.clear_button = PButton("Clear Results", role="secondary", on_click=self._clear_results)
        button_layout.addWidget(self.clear_button)

        self.busy_spinner = BusySpinner()
        button_layout.addWidget(self.busy_spinner)

        layout.addLayout(button_layout)

    def _connect_signals(self):
        """Connect widget signals."""
        self.fit_model_select.currentValueChanged.connect(self._on_fit_type_changed)
        self.series_combo.currentIndexChanged.connect(self._on_series_changed)
        self.custom_dataset_combo.currentIndexChanged.connect(self._on_custom_dataset_changed)
        self.custom_x_column_combo.currentIndexChanged.connect(self._on_custom_column_changed)
        self.custom_y_column_combo.currentIndexChanged.connect(self._on_custom_column_changed)
        self.range_auto_check.toggled.connect(self._on_range_auto_toggled)
        self.range_min_spin.valueChanged.connect(self.update_data_points_display)
        self.range_max_spin.valueChanged.connect(self.update_data_points_display)
        self.custom_function_edit.textChanged.connect(self._update_readiness)
        self.custom_params_edit.textChanged.connect(self._update_readiness)
        self.initial_guess_edit.textChanged.connect(self._update_readiness)
        # These are always valid, but an error of the previous fit no longer applies.
        self.fit_points_spin.valueChanged.connect(self._update_readiness)
        self.confidence_check.toggled.connect(self._update_readiness)
        self.r_squared_check.toggled.connect(self._update_readiness)

    @staticmethod
    def _fit_label(fit_name: str) -> str:
        """Return the Model entry of a fit: its name and, for a predefined model, its description."""
        definition = FIT_DEFINITIONS.get(fit_name)
        return f"{fit_name} ({definition['description']})" if definition else fit_name

    def _selected_fit_name(self) -> str:
        """Return the name of the selected model, without its description."""
        fit_name = self.fit_model_select.currentValue()
        if not isinstance(fit_name, str):
            raise TypeError(f"Expected a fit name, got {fit_name!r}")
        return fit_name

    @staticmethod
    def _fit_failure_text(command: PerformFitCommand) -> str:
        """Return the plain-language reason (and next step) a fit failed, for the status message."""
        description = command.error_description
        if description is None:
            return "The fit could not be calculated."
        return description.inline_text

    def setup_event_subscriptions(self):
        """Set up event subscriptions for tab changes."""
        self.subscribe_to_event(UIEvents.TAB_CHANGED, self._on_tab_changed)
        self.subscribe_to_event(UIEvents.TAB_CLOSED, self._on_tab_closed)
        self.subscribe_to_event(ProjectEvents.PROJECT_CLOSED, self._on_project_changed)
        self.subscribe_to_event(ProjectEvents.PROJECT_LOADED, self._on_project_changed)
        self.subscribe_to_event(ChartEvents.CHART_UPDATED, self._on_chart_updated)
        self.subscribe_to_event(ChartEvents.SERIES_SELECTED, self._on_series_selected_event)
        self.subscribe_to_event(DatasetEvents.DATASET_CHANGED, self._on_dataset_changed)

    def _on_series_selected_event(self, event_data):
        """Clicking a data series on the chart canvas or its legend also
        selects it here as the source to fit -- a fitted-curve click is
        ignored, since a fit isn't itself a valid source for a new fit.
        """
        if not self.isVisible() or self.current_chart is None:
            return
        chart_id = event_data.get("chart_id")
        if chart_id != self.current_chart.id or event_data.get("kind") != "series":
            return
        index = event_data.get("index")
        if index is None or not (0 <= index < len(self.current_chart.data_series)):
            return
        series = self.current_chart.data_series[index]
        # series_combo excludes FIT-type entries (see load_chart_object),
        # so it no longer mirrors chart.data_series 1:1 by index -- find
        # the clicked series' own row by identity instead of the chart
        # index directly. Not `findData()`/`==`: DataSeries is a plain
        # dataclass whose precomputed_x_data/precomputed_y_data compare
        # as equal-when-both-None, so two distinct series can be
        # `==`-equal (see chart.py's `compare=False` fields) -- `is`
        # avoids matching the wrong row. A fit click can't reach here at
        # all (kind == "fit" for those, filtered above), so this is
        # always a plain series and always present in the combo.
        for row in range(self.series_combo.count()):
            if self.series_combo.itemData(row) is series:
                self.series_combo.setCurrentIndex(row)
                break

    @property
    def current_project(self):
        """The active project, read live from app state.

        Not cached: every real call site was re-deriving this same value
        from app_state moments later anyway (via load_chart_object), so a
        separate manually-synced field only risked going stale (see #246
        follow-up).
        """
        app_state = getattr(self.app_context, "app_state", None)
        if app_state is None:
            return None
        return app_state.current_project

    def _resolve_selected_series(self) -> DataSeries | None:
        """Resolve series_combo's current selection to a DataSeries.

        A real chart series is returned unchanged. The "Custom..." sentinel
        instead builds a transient DataSeries from the dataset/X/Y column
        combos below it -- never added to the chart, it only exists to
        satisfy the `series.dataset_id`/`x_column_id`/`y_column_id` reads
        that PerformFitCommand/ApplyFitCommand and get_current_data() rely
        on. Returns None if dataset/X/Y aren't all chosen yet, matching the
        "no selection" gating already in place for a real series.
        """
        selected = self.series_combo.currentData()

        if isinstance(selected, DataSeries):
            return selected

        if selected != CUSTOM_SERIES_SENTINEL:
            return None

        dataset_id = self.custom_dataset_combo.currentData()
        x_column_id = self.custom_x_column_combo.currentData()
        y_column_id = self.custom_y_column_combo.currentData()

        if not dataset_id or not x_column_id or not y_column_id:
            return None

        return DataSeries(
            dataset_id=dataset_id,
            x_column_id=x_column_id,
            y_column_id=y_column_id,
        )

    def _series_combo_is_stale(self) -> bool:
        """Whether series_combo no longer holds the current chart's own
        (non-FIT) DataSeries objects -- e.g. after restore_chart_state (the
        properties panel's Reset, or undo of a dataset delete) swapped
        deep copies into chart.data_series."""
        if self.current_chart is None:
            return False
        combo_series = [
            self.series_combo.itemData(row) for row in range(self.series_combo.count())
            if isinstance(self.series_combo.itemData(row), DataSeries)
        ]
        chart_series = [s for s in self.current_chart.data_series if not s.is_fit]
        return len(combo_series) != len(chart_series) or any(
            combo is not current for combo, current in zip(combo_series, chart_series, strict=True)
        )

    def get_current_data(self):
        """Get data from selected chart series."""
        if not self.current_project:
            self.logger.warning("No current project in FitPanel")
            return None

        series = self._resolve_selected_series()

        self.logger.info("get_current_data: current_project=%r, series=%r, combo_count=%d",
            self.current_project, series, self.series_combo.count())

        if series is None:
            self.logger.warning("No series selected in series_combo")
            return None

        self.logger.info("Selected series: dataset_id=%r, x=%r, y=%r",
            series.dataset_id, series.x_column, series.y_column)

        dataset = self.current_project.find_item(series.dataset_id)

        if not isinstance(dataset, Dataset):
            self.logger.warning("Dataset not found: id=%r, result=%r",
                series.dataset_id, dataset)
            return None

        df = dataset.data

        if df is None:
            self.logger.warning("Dataset contains no data: id=%r", series.dataset_id)
            return None

        self.logger.info("Dataset found: %r, dataframe shape=%s, columns=%s",
            dataset, df.shape, list(df.columns))

        x_column = resolve_series_column(dataset, series.x_column_id, series.x_column)
        y_column = resolve_series_column(dataset, series.y_column_id, series.y_column)

        if not x_column or not y_column or x_column not in df.columns or y_column not in df.columns:
            self.logger.warning(
                "Columns not found: x=%r y=%r columns=%s",
                x_column,
                y_column,
                list(df.columns),
            )
            return None

        if is_date_axis(df[x_column]) or is_date_axis(df[y_column]):
            return None  # _fit_unavailable_reason() tells the user why

        mask = ~(pd.isna(df[x_column]) | pd.isna(df[y_column]))
        x_data = df[x_column][mask].values
        y_data = df[y_column][mask].values

        self.logger.info("Extracted %d data points", len(x_data))

        return df, mask, x_data, y_data, series

    def _on_tab_changed(self, event_data):
        """Handle tab change events to update context.

        The Fit panel does real work here (loading chart/dataset context,
        which triggers get_current_data()), so skip it entirely while the
        panel isn't the visible sidebar panel. Only an event that was
        actually skipped is remembered, and it's replayed from showEvent()
        once the panel becomes visible again -- otherwise re-showing the
        panel (e.g. after switching to another sidebar panel and back)
        would needlessly reload the chart and wipe any completed fit
        results, even though nothing changed while it was hidden.
        """
        if not self.isVisible():
            self._pending_tab_event_data = event_data
            return
        self._pending_tab_event_data = None
        self._apply_tab_change(event_data)

    def _apply_tab_change(self, event_data):
        target_key = self._tab_key(event_data)
        if target_key == self._active_tab_key:
            return
        if self._active_tab_key is not None:
            self._tab_inputs[self._active_tab_key] = self._capture_inputs()
        self._active_tab_key = target_key
        self.fit_model_select.clear_remembered_values()

        current_tab_type = event_data.get("tab_type")
        tab_id = event_data.get("tab_id")
        chart_id = tab_id if current_tab_type == "chart" else None
        dataset_id = tab_id if current_tab_type == "dataset" else None

        # Resolve the target from the live project, so a removed item cannot
        # revive an old selection from the in-memory cache.
        chart = None
        project = self.current_project
        if current_tab_type == "chart" and chart_id:
            candidate = project.find_item(chart_id) if project else None
            if isinstance(candidate, Chart):
                chart = candidate
            else:
                self._tab_inputs.pop(target_key, None)
        elif current_tab_type == "dataset" and dataset_id:
            candidate = project.find_item(dataset_id) if project else None
            if not isinstance(candidate, Dataset):
                self._tab_inputs.pop(target_key, None)

        for combo in (self.custom_dataset_combo, self.custom_x_column_combo, self.custom_y_column_combo):
            combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            combo.clear()
            combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
        self.load_chart_object(chart)
        saved = self._tab_inputs.get(target_key)
        self._restore_inputs(saved if saved is not None else self._default_inputs, restore_series=saved is not None)

    @staticmethod
    def _tab_key(event_data):
        tab_type = event_data.get("tab_type")
        tab_id = event_data.get("tab_id")
        return (tab_type, tab_id) if tab_type in ("chart", "dataset") and tab_id else None

    @staticmethod
    def _series_key(series):
        return (series.dataset_id, series.x_column_id or series.x_column,
                series.y_column_id or series.y_column)

    def _capture_inputs(self):
        selected = self.series_combo.currentData()
        return {
            "series_index": self.series_combo.currentIndex(),
            "series_object": selected if isinstance(selected, DataSeries) else None,
            "series_key": self._series_key(selected) if isinstance(selected, DataSeries) else None,
            "custom_series": selected == CUSTOM_SERIES_SENTINEL if isinstance(selected, str) else False,
            "dataset_id": self.custom_dataset_combo.currentData(),
            "x_column_id": self.custom_x_column_combo.currentData(),
            "y_column_id": self.custom_y_column_combo.currentData(),
            "fit_type": self._selected_fit_name(),
            "function": self.custom_function_edit.text(),
            "parameters": self.custom_params_edit.text(),
            "initial_guess": self.initial_guess_edit.text(),
            "fit_points": self.fit_points_spin.value(),
            "confidence": self.confidence_check.isChecked(),
            "r_squared": self.r_squared_check.isChecked(),
            "range_auto": self.range_auto_check.isChecked(),
            "range_min": self.range_min_spin.value(),
            "range_max": self.range_max_spin.value(),
        }

    def _restore_inputs(self, state: dict, *, restore_series: bool = True) -> None:
        if state["custom_series"] and self.series_combo.count():
            series_index = self.series_combo.findData(CUSTOM_SERIES_SENTINEL)
        elif state["series_key"] is not None:
            series_index = next((index for index in range(self.series_combo.count())
                                 if self.series_combo.itemData(index) is state["series_object"]), -1)
            matches = [index for index in range(self.series_combo.count())
                       if isinstance(self.series_combo.itemData(index), DataSeries)
                       and self._series_key(self.series_combo.itemData(index)) == state["series_key"]]
            if series_index < 0:
                series_index = state["series_index"] if state["series_index"] in matches else (matches[0] if matches else 0)
        else:
            series_index = -1
        if restore_series and series_index != self.series_combo.currentIndex():
            self.series_combo.setCurrentIndex(series_index)

        if self.series_combo.currentData() == CUSTOM_SERIES_SENTINEL:
            dataset_index = self.custom_dataset_combo.findData(state["dataset_id"])
            if dataset_index >= 0:
                self.custom_dataset_combo.setCurrentIndex(dataset_index)
            self._populate_custom_column_combos(self.custom_dataset_combo.currentData())
            for combo, column_id in ((self.custom_x_column_combo, state["x_column_id"]),
                                     (self.custom_y_column_combo, state["y_column_id"])):
                index = combo.findData(column_id)
                if index >= 0:
                    combo.setCurrentIndex(index)

        self.fit_model_select.setCurrentValue(state["fit_type"])
        self.custom_function_edit.setText(state["function"])
        self.custom_params_edit.setText(state["parameters"])
        self.initial_guess_edit.setText(state["initial_guess"])
        self.fit_points_spin.setValue(state["fit_points"])
        self.confidence_check.setChecked(state["confidence"])
        self.r_squared_check.setChecked(state["r_squared"])
        self.range_auto_check.setChecked(state["range_auto"])
        self.range_min_spin.setValue(state["range_min"])
        self.range_max_spin.setValue(state["range_max"])
        self._on_fit_type_changed()
        self.update_data_points_display()

    def _on_tab_closed(self, event_data):
        tab_id = event_data.get("tab_id")
        if not tab_id:
            return
        for key in list(self._tab_inputs):
            if key[1] == tab_id:
                del self._tab_inputs[key]
        if (self._pending_tab_event_data or {}).get("tab_id") == tab_id:
            self._pending_tab_event_data = None
        if self._active_tab_key is not None and self._active_tab_key[1] == tab_id:
            self._active_tab_key = None
            self.load_chart_object(None)

    def _on_project_changed(self, _event_data):
        self._tab_inputs.clear()
        self.fit_model_select.clear_remembered_values()
        self._active_tab_key = None
        self._pending_tab_event_data = None
        self.load_chart_object(None)
        self._restore_inputs(self._default_inputs)

    def _chart_disallows_fit(self) -> bool:
        """Whether the active chart type has no meaningful 2-D curve to fit."""
        return self.current_chart is not None and not get_chart_type_spec(self.current_chart.chart_type).allows_fit

    def _fit_unavailable_reason(self) -> str | None:
        """Explain chart- or series-level reasons a curve fit cannot run."""
        if self.current_chart is None:
            return None
        chart_spec = get_chart_type_spec(self.current_chart.chart_type)
        if not chart_spec.allows_fit:
            return f"Curve fits aren't available for {chart_spec.display_name} charts. Use an XY chart instead."

        series = self._resolve_selected_series()
        if series is None:
            # Custom... with incomplete picks is a user-in-progress state, not a series without X.
            if self.series_combo.currentData() == CUSTOM_SERIES_SENTINEL:
                return None
            # A fit isn't a valid source (see load_chart_object), so only
            # look at the series that are actually offered.
            fittable = [s for s in self.current_chart.data_series if not s.is_fit]
            if fittable and not fittable[0].x_column_id and not fittable[0].x_column:
                return "This series has no X column for curve fitting. Select an XY series or choose Custom... with X and Y columns."
            return None
        dataset = self.current_project.find_item(series.dataset_id) if self.current_project else None
        if not isinstance(dataset, Dataset) or dataset.data is None:
            return None
        x_column = resolve_series_column(dataset, series.x_column_id, series.x_column)
        if not x_column or x_column not in dataset.data.columns:
            return "This series has no X column for curve fitting. Select an XY series or choose Custom... with X and Y columns."
        y_column = resolve_series_column(dataset, series.y_column_id, series.y_column)
        for column in (x_column, y_column):
            if column in dataset.data.columns and is_date_axis(dataset.data[column]):
                return f"Curve fits need numbers, but '{column}' contains dates. Use a numeric column, such as elapsed days."
        return None

    def _minimum_fit_points(self) -> int:
        """Fewest data points the selected fit works with. A custom function must have passed its check before."""
        fit_definition = FIT_DEFINITIONS.get(self._selected_fit_name())
        if fit_definition is None:
            free_parameters = self.fit_service.custom_free_parameters(self.custom_params_edit.text(), self.initial_guess_edit.text())
            return max(MIN_FIT_POINTS, len(free_parameters))
        return max(MIN_FIT_POINTS, len(fit_definition["parameters"]))

    def _custom_function_problem(self) -> str | None:
        """What is wrong with the text of the custom function, or `None` for a valid one or a predefined model."""
        if self._selected_fit_name() != CUSTOM_FUNCTION_FIT:
            return None
        return self.fit_service.custom_function_problem(
            self.custom_function_edit.text(), self.custom_params_edit.text(), self.initial_guess_edit.text()
        )

    def _too_few_points_reason(self) -> str | None:
        """Why the selected source has too few points for the selected fit, or `None` when it has enough."""
        if self._data_point_count is None or self._custom_function_problem() is not None:
            return None
        minimum_points = self._minimum_fit_points()
        if self._data_point_count >= minimum_points:
            return None
        return f"At least {minimum_points} valid (x, y) data points are required for this fit."

    def _not_ready_reason(self) -> str | None:
        """Why the fit cannot run yet, or `None` when it can.

        Checks the inputs and the number of points of the last data readout. A custom function is parsed, never evaluated.
        """
        if not self.scipy_available:
            return "SciPy is not installed. To enable curve fitting, install it with: pip install scipy"
        reason = self._fit_unavailable_reason()
        if reason is not None:
            return reason
        if self._data_point_count is None:
            return "No chart selected." if self.current_chart is None else "Select a chart series with valid data to perform a fit."
        reason = self._custom_function_problem() or self._too_few_points_reason()
        if reason is not None:
            return reason
        return None if self._is_range_valid() else self._range_invalid_reason()

    def _update_readiness(self) -> None:
        """Enable Perform Fit only while the inputs are valid and no fit is running, and show what is missing.

        The reason is left out of the results section when the source or range section already shows it.
        """
        reason = self._not_ready_reason()
        self._show_readiness(reason, self.fit_button)
        if self._pending_fit_command is not None:
            self.fit_button.setEnabled(False)
        shown_reasons = [label.text() for label in (self.fit_availability_label, self.range_warning_label) if not label.isHidden()]
        if reason in shown_reasons:
            self.status_message.clear()
        if self._data_point_count is not None:
            self._refresh_too_few_points_warning()

    @override
    def _status_output(self) -> QPlainTextEdit:
        """The text area a status message replaces."""
        return self.results_text

    def update_data_points_display(self):
        """Update the data readouts and enable or disable the Fit button accordingly."""
        self._refresh_data_readouts()
        self._update_readiness()

    def _refresh_data_readouts(self) -> None:
        """Update the number of points, the data range and the messages next to the source and range inputs."""
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        secondary_fg = palette.get("secondary_fg", "#555555")

        unavailable_reason = self._fit_unavailable_reason()
        self.fit_availability_label.setText(unavailable_reason or "")
        self.fit_availability_label.setVisible(bool(unavailable_reason))
        self.fit_configuration_group.setEnabled(not self._chart_disallows_fit())
        self.series_combo.setEnabled(self.current_chart is not None and not self._chart_disallows_fit())
        self.custom_source_widget.setEnabled(not self._chart_disallows_fit())
        if self._chart_disallows_fit():
            # Clear data readouts left over from the previously loaded chart.
            self._data_point_count = None
            self.range_warning_label.setVisible(False)
            self.range_min_value_label.setText("—")
            self.range_max_value_label.setText("—")
            self.data_points_label.setText("No data selected")
            self.data_points_label.setStyleSheet(f"color: {secondary_fg}; font-style: italic;")
            self.data_points_label.setToolTip("")
            self.data_points_warning_icon.setVisible(False)
            return

        range_valid = self._is_range_valid()
        self.range_warning_label.setVisible(not range_valid)
        if not range_valid:
            self.range_warning_label.setText(self._range_invalid_reason())

        current_data = self.get_current_data()
        if current_data is None:
            self._data_point_count = None
            tooltip = "Select a chart series with valid data to perform a fit."
            self.range_min_value_label.setText("—")
            self.range_max_value_label.setText("—")
            self.data_points_label.setText("No data selected")
            self.data_points_label.setStyleSheet(f"color: {secondary_fg}; font-style: italic;")
            self.data_points_label.setToolTip(tooltip)
            self.data_points_warning_icon.setToolTip(tooltip)
            self.data_points_warning_icon.setVisible(True)
            return

        _df, _mask, x_data, _y_data, _series = current_data
        self._data_point_count = len(x_data)
        if len(x_data) > 0:
            self.range_min_value_label.setText(f"{x_data.min():.6g}")
            self.range_max_value_label.setText(f"{x_data.max():.6g}")
        else:
            self.range_min_value_label.setText("—")
            self.range_max_value_label.setText("—")
        self.data_points_label.setText(f"{len(x_data)} points")

        self._refresh_too_few_points_warning()

    def _refresh_too_few_points_warning(self) -> None:
        """Mark the number of points when the selected fit needs more; the parameters of a custom function decide how many."""
        theme_manager = self.app_context.get_manager(ThemeManager)
        base_fg = theme_manager.get_surface_palette().get("base_fg", "#333333")
        warning_fg = theme_manager.get_design_tokens().get("status_modified_text", "#B06A00")
        too_few_reason = self._too_few_points_reason()
        self.data_points_label.setStyleSheet(f"color: {base_fg if too_few_reason is None else warning_fg};")
        self.data_points_label.setToolTip(too_few_reason or "")
        self.data_points_warning_icon.setToolTip(too_few_reason or "")
        self.data_points_warning_icon.setVisible(too_few_reason is not None)

    def _on_fit_type_changed(self):
        """Handle fit type selection change."""
        self.custom_group.setVisible(self._selected_fit_name() == CUSTOM_FUNCTION_FIT)
        self.update_data_points_display()

    def display_results(self):
        """Display the fitting results."""
        if self.fit_results is None:
            return

        results = self.fit_results
        fit_type = results.fit_type
        perr = results.errors
        param_names = results.param_names
        r_squared = results.r_squared
        params = results.params

        self.equation_label.setText(
            results.equation or "No equation"
        )

        results_text = f"Fit Type: {fit_type}\n\n"
        results_text += "Parameters:\n"
        results_text += self.fit_service.format_parameters(
            param_names,
            params,
            perr,
            fixed_parameters=self.fit_fixed_parameters,
        )

        if r_squared is not None:
            results_text += f"\nR² = {r_squared:.6f}\n"

        results_text += f"\nData points: {len(results.x_data)}\n"
        results_text += f"Fit points: {len(results.x_fit)}"

        self.results_text.setPlainText(results_text)

    def _apply_fit(self):
        """Apply the current fit result to the current chart."""
        if self.fit_results is None:
            self.logger.warning("No fit results available to apply")
            return

        series = self._resolve_selected_series()

        if series is None:
            self.logger.warning("No selected series for applying fit")
            return

        if self.current_chart is None:
            self.logger.warning("No current chart available")
            return

        dataset = self.current_project.find_item(series.dataset_id)

        if not isinstance(dataset, Dataset):
            self.logger.warning("Dataset not found: %s", series.dataset_id)
            return

        command = ApplyFitCommand(
            app_context=self.app_context,
            chart_id=self.current_chart.id,
            fit_results=self.fit_results,
            source_dataset_id=series.dataset_id,
            source_x_column_id=series.x_column_id,
            source_y_column_id=series.y_column_id,
            source_x_column=resolve_series_column(
                dataset,
                series.x_column_id,
                series.x_column) or "",
            source_y_column=resolve_series_column(
                dataset,
                series.y_column_id,
                series.y_column) or "",
            fixed_parameters=self.fit_fixed_parameters,
            y_axis=series.y_axis,
        )

        executor = self.app_context.get_command_executor()

        if not executor.execute_command(command):
            self.logger.error("ApplyFitCommand failed")
            return

        self.logger.info("Fit applied to chart %s", self.current_chart.id)

    def _clear_results(self):
        """Clear the fit results."""
        self.fit_results = None
        self.fit_fixed_parameters = None
        self.results_text.clear()
        self.equation_label.setText("No fit performed")
        self._update_apply_enabled()
        self._update_readiness()
        # A fit that is still running keeps its spinner; its completion callback stops it.
        if self._pending_fit_command is None:
            self.busy_spinner.stop()

    def _chart_allows_fit(self) -> bool:
        """Whether the current chart's type lets a fit be applied to it
        (ChartTypeSpec.allows_fit -- False for 3-D, Colormap and Heatmap)."""
        return self.current_chart is not None and self.current_chart.allows_fit

    def _update_apply_enabled(self) -> None:
        """Enable Apply only when there's a fit result to apply, the current
        chart's type allows fits, and no fit is currently computing; keeps
        the tooltip in sync with the same conditions so the two never
        disagree (PR #416 round-2 review: a live chart-type switch used to
        leave this stale, since it only recomputed from load_chart_object
        and _on_complete, not from a chart_id-only CHART_UPDATED)."""
        allowed = self._chart_allows_fit()
        spec = CHART_TYPE_SPECS[self.current_chart.chart_type] if self.current_chart is not None else None
        if spec is not None and not allowed:
            tooltip = f"Fits aren't available on {spec.display_name} charts."
        else:
            tooltip = "Perform a fit first." if self.fit_results is None else ""
        self.apply_button.setToolTip(tooltip)
        self.apply_button.setEnabled(self.fit_results is not None and allowed and self._pending_fit_command is None)

    def load_chart_object(self, chart):
        """Load a Chart object for fitting analysis.

        A chart whose type has ``allows_fit=False`` (Stacked Bar, Density, ...)
        stays the panel's current chart, so deferred refreshes and event
        filtering keep working when its type changes back, but none of its
        series are offered to fit.
        """
        self._clear_results()
        self.current_chart = chart
        self._update_apply_enabled()

        # Clearing/populating a combo box fires currentIndexChanged as items
        # come and go, which would call _on_series_changed() (and thus
        # get_current_data()) repeatedly mid-update. Block it and trigger
        # the update once, explicitly, once the combo reflects the new chart.
        self.series_combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.series_combo.clear()

        if chart is None or not get_chart_type_spec(chart.chart_type).allows_fit:
            self.series_combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self.custom_source_widget.setVisible(False)
            self.update_data_points_display()
            return

        for series in chart.data_series:
            if series.is_fit:
                # A fit isn't a valid source for a new fit (#304): its
                # dataset_id/x_column/y_column mean "source columns the
                # fit was computed from", not a live column to re-read --
                # get_current_data() would silently re-fit the ORIGINAL
                # source data instead of the fit's own curve, and fail
                # outright once that source dataset is gone (which a fit
                # is specifically designed to survive).
                continue
            if series.label:
                label = series.label
            else:
                dataset = (
                    self.current_project.find_item(series.dataset_id)
                    if self.current_project else None
                )
                x_name = resolve_series_column(dataset, series.x_column_id, series.x_column) or "?"
                y_name = resolve_series_column(dataset, series.y_column_id, series.y_column) or "?"
                label = f"{y_name} vs {x_name}"
            self.series_combo.addItem(label, series)

        self.series_combo.addItem("Custom...", CUSTOM_SERIES_SENTINEL)

        if self.series_combo.count() > 0:
            self.series_combo.setCurrentIndex(0)
        self.series_combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only

        self._on_series_changed()

    def _on_series_changed(self):
        self._clear_results()
        self.range_auto_check.setChecked(True)
        is_custom = self.series_combo.currentData() == CUSTOM_SERIES_SENTINEL
        self.custom_source_widget.setVisible(is_custom)
        if is_custom:
            self._populate_custom_dataset_combo()
        self.update_data_points_display()

    def _populate_custom_dataset_combo(self):
        """Fill custom_dataset_combo with every dataset in the project,
        mirroring data_tab.py's own dataset combo population pattern."""
        previously_selected_id = (
            self.custom_dataset_combo.currentData() if self.custom_dataset_combo.count() > 0 else None
        )
        self.custom_dataset_combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        try:
            self.custom_dataset_combo.clear()
            if self.current_project:
                display_names = dict(dataset_display_options(self.current_project))
                for item in self.current_project.get_all_items():
                    if isinstance(item, Dataset):
                        self.custom_dataset_combo.addItem(display_names[item.id], item.id)

            if previously_selected_id is not None:
                restored_index = self.custom_dataset_combo.findData(previously_selected_id)
                if restored_index >= 0:
                    self.custom_dataset_combo.setCurrentIndex(restored_index)
        finally:
            self.custom_dataset_combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only

        self._populate_custom_column_combos(self.custom_dataset_combo.currentData())

    def _populate_custom_column_combos(self, dataset_id):
        """Fill custom_x_column_combo/custom_y_column_combo with the columns
        of `dataset_id`, mirroring data_tab.py's _populate_column_combos."""
        self.custom_x_column_combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.custom_y_column_combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        try:
            self.custom_x_column_combo.clear()
            self.custom_y_column_combo.clear()

            dataset = self.current_project.find_item(dataset_id) if dataset_id and self.current_project else None
            if isinstance(dataset, Dataset) and dataset.data is not None:
                for column in dataset.data.columns:
                    column_id = dataset.column_id(column) or ""
                    self.custom_x_column_combo.addItem(column, column_id)
                    self.custom_y_column_combo.addItem(column, column_id)
                if self.custom_y_column_combo.count() >= 2:
                    self.custom_y_column_combo.setCurrentIndex(1)
        finally:
            self.custom_x_column_combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self.custom_y_column_combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only

    def _on_custom_dataset_changed(self):
        self._populate_custom_column_combos(self.custom_dataset_combo.currentData())
        self._clear_results()
        self.range_auto_check.setChecked(True)
        self.update_data_points_display()

    def _on_custom_column_changed(self):
        self._clear_results()
        self.range_auto_check.setChecked(True)
        self.update_data_points_display()

    def _on_range_auto_toggled(self, checked: bool):  # noqa: FBT001 - Qt `toggled` callback, invoked positionally
        """Show the live data-range labels in Auto mode, or manual range
        entry (seeded from the current series' actual data range as a
        starting point) once Auto is unchecked."""
        self.range_min_spin.setVisible(not checked)
        self.range_max_spin.setVisible(not checked)
        self.range_min_value_label.setVisible(checked)
        self.range_max_value_label.setVisible(checked)

        if not checked:
            current_data = self.get_current_data()
            if current_data is not None:
                _, _, x_data, _, _ = current_data
                if len(x_data) > 0:
                    self.range_min_spin.setValue(float(x_data.min()))
                    self.range_max_spin.setValue(float(x_data.max()))

        self.update_data_points_display()

    def _is_range_valid(self) -> bool:
        if self.range_auto_check.isChecked():
            return True
        if self.range_max_spin.value() <= self.range_min_spin.value():
            return False
        fit_name = self._selected_fit_name()
        return not (fit_name in ("Logarithmic", "Power") and self.range_min_spin.value() <= 0)

    def _range_invalid_reason(self) -> str:
        if self.range_max_spin.value() <= self.range_min_spin.value():
            return "Max must be greater than Min."
        return "Min must be greater than 0 for this fit type."

    def _on_chart_updated(self, event_data):
        chart = event_data.get("chart")

        if self.current_chart is None:
            return

        if not chart:
            # Some emitters send only chart_id: the properties panel's live
            # edits and Reset, and a dataset delete's undo (via
            # Chart.dependency_update_event). Reset/undo go through
            # restore_chart_state, which swaps deep-copied DataSeries into
            # the same Chart object -- reload for those so series_combo
            # doesn't keep the old objects, but not for a plain style edit,
            # which replaced nothing (reloading clears the fit results).
            if self.current_chart is None or event_data.get("chart_id") != self.current_chart.id:
                return
            if not self._series_combo_is_stale():
                # Nothing to reload, but the chart type may have changed
                # live (e.g. the Chart tab's type combo) without replacing
                # any series objects -- refresh Apply's enabled/tooltip
                # state and the Fit button/availability state for that case.
                # No reload here, so fit_results must not be cleared.
                self._update_apply_enabled()
                self.update_data_points_display()
                return
            chart = self.current_chart
        elif chart.id != self.current_chart.id:
            return

        # Skip doing the reload now while the panel isn't visible, but
        # remember that a refresh is owed: showEvent reloads the current
        # chart fresh from the project on reactivation (unless a pending
        # tab change already takes care of it), so this update is picked
        # up either way. The relevance check above must run first -- an
        # update for some other chart shouldn't mark this one as needing
        # a refresh.
        if not self.isVisible():
            self._needs_chart_refresh = True
            return

        saved = self._capture_inputs()
        self.load_chart_object(chart)
        self._restore_inputs(saved)

    def _on_dataset_changed(self, event_data: dict) -> None:
        """Check the number of points and the columns again when the data of the selected source changed."""
        series = self._resolve_selected_series()
        if series is None or event_data.get("dataset_id") != series.dataset_id:
            return
        if self.isVisible():
            self.update_data_points_display()
        else:
            self._needs_data_refresh = True

    @override
    def showEvent(self, event):
        """Apply context that was skipped while the panel was hidden: replay
        a pending tab-change event, or -- if only a chart update was
        skipped -- reload the current chart fresh from the project. When only
        the data changed, refresh the readouts."""
        super().showEvent(event)

        pending_tab_event = self._pending_tab_event_data
        self._pending_tab_event_data = None
        needs_chart_refresh = self._needs_chart_refresh
        self._needs_chart_refresh = False
        needs_data_refresh = self._needs_data_refresh
        self._needs_data_refresh = False

        if pending_tab_event is not None:
            self._apply_tab_change(pending_tab_event)
        elif needs_chart_refresh and self.current_chart is not None:
            project = self.app_context.app_state.current_project
            chart = project.find_item(self.current_chart.id) if project else None
            saved = self._capture_inputs()
            self.load_chart_object(chart)
            self._restore_inputs(saved)
        elif needs_data_refresh:
            self.update_data_points_display()

    def _insert_function(self, function_str):
        cursor_pos = self.custom_function_edit.cursorPosition()
        current_text = self.custom_function_edit.text()

        new_text = (
                current_text[:cursor_pos]
                + function_str
                + current_text[cursor_pos:]
        )

        self.custom_function_edit.setText(new_text)
        self.custom_function_edit.setCursorPosition(cursor_pos + len(function_str))

    def _perform_fit(self):
        """Create and execute a curve fitting command."""
        if self._pending_fit_command is not None:
            return
        self.update_data_points_display()
        reason = self._not_ready_reason()
        if reason is not None:
            self._show_error(reason)
            return

        current_data = self.get_current_data()

        if current_data is None:
            self.logger.warning("No data available for fitting")
            return

        df, mask, x_data, y_data, series = current_data

        fit_type = self._selected_fit_name()
        is_custom = fit_type == CUSTOM_FUNCTION_FIT

        # Chart/series navigation stays enabled while a fit computes in the
        # background, so capture what the fit was actually requested for and
        # compare against the panel's context once the result is back --
        # applying a stale fit to whatever chart/series happens to be
        # selected when the background thread finishes would silently
        # attach the wrong data. Real series also need an identity check:
        # duplicates can share columns but use different error bars.
        # Custom sources use column identity because their DataSeries is transient.
        dispatch_context = (
            self.current_chart.id if self.current_chart else None,
            series.dataset_id, series.x_column_id, series.y_column_id,
        )
        dispatch_tab_key = self._active_tab_key
        dispatch_revision = self.app_context.app_state.modification_revision
        dispatch_selection = self.series_combo.currentData()

        def _on_complete(result):
            self.busy_spinner.stop()
            self._pending_fit_command = None
            # Recompute from the current chart/selection: the chart may have
            # switched to an unsupported one while the fit was in flight.
            self.update_data_points_display()
            self._update_apply_enabled()

            # Drop the result if the user is on a different tab, or the project was
            # edited, since the fit started. Returning to the same tab keeps it,
            # because that tab's inputs were restored. A tab closed and reopened
            # mid-fit is not tracked: the worst case is a fit the user can clear.
            if self._active_tab_key != dispatch_tab_key:
                self.logger.info("Discarding stale fit result: active tab changed while fitting.")
                return
            if self.app_context.app_state.modification_revision != dispatch_revision:
                self.logger.info("Discarding stale fit result: project was modified while fitting.")
                return

            current_series = self._resolve_selected_series()
            current_context = (
                self.current_chart.id if self.current_chart else None,
                current_series.dataset_id if current_series else None,
                current_series.x_column_id if current_series else None,
                current_series.y_column_id if current_series else None,
            )
            if current_context != dispatch_context or (
                isinstance(dispatch_selection, DataSeries) and self.series_combo.currentData() is not dispatch_selection
            ):
                self.logger.info(
                    "Discarding stale fit result: chart/series changed while fitting."
                )
                return

            if result is not CommandResult.SUCCESS:
                self.logger.error("PerformFitCommand failed: %s", command.error_message)
                self._clear_results()
                self._show_error(self._fit_failure_text(command))
                return

            self.fit_results = command.result
            self.fit_fixed_parameters = command.fixed_parameters
            self.display_results()
            self._update_apply_enabled()

        command = PerformFitCommand(
            fit_service=self.fit_service,
            fit_type=fit_type,
            x_data=x_data,
            y_data=y_data,
            fit_points=self.fit_points_spin.value(),
            calculate_r_squared=self.r_squared_check.isChecked(),
            confidence_bands=self.confidence_check.isChecked(),
            sigma_y=self.fit_service._extract_sigma_y(
                df,
                mask,
                series,
                dataset=self.current_project.find_item(series.dataset_id),
            ),
            custom_function=self.custom_function_edit.text() if is_custom else None,
            custom_parameters=self.custom_params_edit.text() if is_custom else None,
            fixed_parameters=self.initial_guess_edit.text() if is_custom else None,
            x_min=None if self.range_auto_check.isChecked() else self.range_min_spin.value(),
            x_max=None if self.range_auto_check.isChecked() else self.range_max_spin.value(),
            task_scheduler=self.app_context.get_task_scheduler(),
            on_complete=_on_complete,
        )
        self._pending_fit_command = command  # keep alive until on_complete fires

        # Disable Apply too: it's bound to the *previous* self.fit_results,
        # which must not be committable while a new fit is still computing.
        apply_was_enabled = self.apply_button.isEnabled()
        self._update_readiness()
        self.apply_button.setEnabled(False)
        self.busy_spinner.start()

        executor = self.app_context.get_command_executor()
        if not executor.execute_command(command):
            # Synchronous dispatch failure (e.g. a fit already in progress) --
            # on_complete never fires, so the previous result is still valid
            # and Apply's enabled state must be restored, not left disabled.
            self.busy_spinner.stop()
            self.apply_button.setEnabled(apply_was_enabled)
            self._pending_fit_command = None
            self.update_data_points_display()
