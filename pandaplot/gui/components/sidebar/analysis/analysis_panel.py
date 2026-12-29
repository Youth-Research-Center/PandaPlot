"""
Analysis panel for mathematical operations on dataset columns.
"""

from dataclasses import dataclass
from typing import Any, override

from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from pandaplot.analysis import AnalysisEngine
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.project.dataset.analysis_command import AnalysisCommand
from pandaplot.gui.components.common.busy_spinner import BusySpinner
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.number_input import IntegerInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind, StatusMessage
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.models.events import AnalysisEvents, DatasetEvents, DatasetOperationEvents, UIEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.help.help_types import PANEL_TOPIC_ANALYSIS
from pandaplot.services.theme.theme_manager import ThemeManager


@dataclass(frozen=True)
class AnalysisContext:
    """The inputs of the Analysis panel for one dataset tab (inputs only, no preview).

    Parameter fields are None when the analysis type has no such widget.

    Attributes:
        analysis_type: Text of the selected analysis type.
        x_column_id: Stable id of the X column, so a rename is followed and a removed column dropped.
        y_column_id: Stable id of the Y column.
        derivative_method: Text of the derivative method.
        smoothing_method: Text of the smoothing method.
        window_length: Savitzky-Golay window length.
        polynomial_order: Savitzky-Golay polynomial order.
        window_size: Rolling-mean window size.
        interpolation_method: Text of the interpolation method.
        num_points: Number of interpolation points.
        start_row: 1-based start row.
        end_row: 1-based end row.
        result_name: Text of the result column or dataset name.
        replace_existing: Whether an existing result column is replaced.
        ends_at_last_row: Whether the range reached the last row, so it follows rows added later.
        auto_named: Whether the result name was the generated one, so it follows the restored Y column.
    """

    analysis_type: str
    x_column_id: str | None
    y_column_id: str | None
    start_row: int
    end_row: int
    result_name: str
    replace_existing: bool
    ends_at_last_row: bool
    auto_named: bool
    derivative_method: str | None = None
    smoothing_method: str | None = None
    window_length: int | None = None
    polynomial_order: int | None = None
    window_size: int | None = None
    interpolation_method: str | None = None
    num_points: int | None = None


class AnalysisPanel(SidebarPanel):
    """
    Side panel for mathematical analysis operations on dataset columns.
    """

    ICON_NAME = "chart-bar"

    def __init__(self, app_context: AppContext, parent: QWidget | None = None):
        super().__init__(app_context=app_context, parent=parent)
        self.current_dataset = None
        self.current_dataset_id = None
        self._pending_analysis_command = None

        self._initialize()
        self.setup_connections()

    @override
    def _init_ui(self):
        """Setup the user interface."""
        # Main layout with scroll area
        self._init_panel_layout()

        # Panel title
        self._set_title("Analysis Operations", help_topic=PANEL_TOPIC_ANALYSIS)

        # Content widget
        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(4, 4, 4, 4)
        content_layout.setSpacing(6)

        # Analysis type selection
        self.create_analysis_type_section(content_layout)

        # Column selection
        self.create_column_selection_section(content_layout)

        # Parameters section
        self.create_parameters_section(content_layout)

        # Data range section
        self.create_range_section(content_layout)

        # Result configuration
        self.create_result_section(content_layout)

        # Preview section
        self.create_preview_section(content_layout)

        # Action buttons
        self.create_action_buttons(content_layout)

        # Add stretch to push everything to top
        content_layout.addStretch()

        self._set_content(content_widget, scrollable=True)

    @override
    def _apply_theme(self):
        """Apply current theme to analysis panel components."""
        # Get theme colors
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        tokens = theme_manager.get_design_tokens()

        card_bg = palette.get("card_bg", "#ffffff")
        card_border = palette.get("card_border", "#dee2e6")
        base_fg = palette.get("base_fg", "#333333")

        # Apply theme to main widget
        self.setStyleSheet(f"""
            AnalysisPanel {{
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

        # Style title label
        self._apply_title_theme(base_fg, card_border)

        self.apply_info_label_theme(self.start_value_label)
        self.apply_info_label_theme(self.end_value_label)
        self.status_message.retint()

    def apply_info_label_theme(self, label):
        """Apply theme styling to info labels."""
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        secondary_fg = palette.get("secondary_fg", "#666666")

        label.setStyleSheet(f"""
            QLabel {{
                color: {secondary_fg};
                font-style: italic;
                background-color: transparent;
            }}
        """)

    def create_analysis_type_section(self, layout):
        """Create analysis type selection section."""
        group = QGroupBox("Analysis Type")
        group_layout = QFormLayout()

        self.analysis_type_combo = DropDownComboBox()
        self.analysis_type_combo.addItems([
            "Derivative",
            "Integral",
            "Arc Length",
            "Smoothing",
            "Interpolation"
        ])
        self.analysis_type_combo.currentTextChanged.connect(self.on_analysis_type_changed)

        group_layout.addRow("Type:", self.analysis_type_combo)
        group.setLayout(group_layout)
        layout.addWidget(group)

    def create_column_selection_section(self, layout):
        """Create column selection section."""
        group = QGroupBox("Column Selection")
        group_layout = QFormLayout()

        self.x_column_combo = DropDownComboBox()
        self.y_column_combo = DropDownComboBox()

        group_layout.addRow("X Column:", self.x_column_combo)
        group_layout.addRow("Y Column:", self.y_column_combo)

        group.setLayout(group_layout)
        layout.addWidget(group)

    def create_parameters_section(self, layout):
        """Create dynamic parameters section."""
        self.parameters_group = QGroupBox("Parameters")
        self.parameters_layout = QFormLayout()
        self.parameters_group.setLayout(self.parameters_layout)
        layout.addWidget(self.parameters_group)

        # This will be populated dynamically based on analysis type
        self.update_parameters_ui()

    def create_range_section(self, layout):
        """Create data range selection section."""
        group = QGroupBox("Data Range")
        group_layout = QFormLayout()

        # Both spinboxes show 1-based row numbers, matching the row numbers
        # in the dataset table (pandas_table_model.py shows "row + 1").
        self.start_index = IntegerInput()
        self.start_index.setMinimum(0)
        self.start_index.setValue(0)
        self.start_value_label = QLabel("–")
        start_row = QHBoxLayout()
        start_row.addWidget(self.start_index)
        start_row.addWidget(self.start_value_label)
        group_layout.addRow("Start Row:", start_row)

        self.end_index = IntegerInput()
        self.end_index.setMinimum(0)
        self.end_index.setValue(0)
        self.end_value_label = QLabel("–")
        end_row = QHBoxLayout()
        end_row.addWidget(self.end_index)
        end_row.addWidget(self.end_value_label)
        group_layout.addRow("End Row:", end_row)

        self.start_index.valueChanged.connect(self._update_range_labels)
        self.end_index.valueChanged.connect(self._update_range_labels)
        self.x_column_combo.currentIndexChanged.connect(self._update_range_labels)
        self.y_column_combo.currentIndexChanged.connect(self._update_range_labels)

        group.setLayout(group_layout)
        layout.addWidget(group)

    def _resolve_point(self, row_number: int) -> tuple | None:
        """Return the resolved (x, y) at a 1-based row number, or None."""
        if self.current_dataset is None or self.current_dataset.data is None:
            return None
        x_col = self.x_column_combo.currentText()
        y_col = self.y_column_combo.currentText()
        df = self.current_dataset.data
        if not x_col or not y_col or x_col not in df.columns or y_col not in df.columns:
            return None
        index = row_number - 1
        if not (0 <= index < len(df)):
            return None
        try:
            return float(df[x_col].iloc[index]), float(df[y_col].iloc[index])
        except (TypeError, ValueError):
            return None

    def _format_point(self, point: tuple | None) -> str:
        if point is None:
            return "–"
        x, y = point
        return f"x={x:.4g}, y={y:.4g}"

    def _update_range_labels(self):
        self.start_value_label.setText(self._format_point(self._resolve_point(self.start_index.value())))
        self.end_value_label.setText(self._format_point(self._resolve_point(self.end_index.value())))

    def create_result_section(self, layout):
        """Create result configuration section."""
        group = QGroupBox("Result Configuration")
        group_layout = QFormLayout()

        self.result_column_name = QLineEdit()

        self.replace_existing = QCheckBox("Replace if exists")

        group_layout.addRow("Result Column:", self.result_column_name)
        group_layout.addRow("", self.replace_existing)
        self.result_layout = group_layout
        self._update_result_section()

        group.setLayout(group_layout)
        layout.addWidget(group)

    def _update_result_section(self):
        """Match the Result field to where the analysis stores its result.

        Interpolation creates a new dataset, so its field names a dataset and
        there is no existing column to replace; every other analysis adds a
        column to the dataset.
        """
        stores_dataset = self.analysis_type_combo.currentText() == "Interpolation"
        label = self.result_layout.labelForField(self.result_column_name)
        if isinstance(label, QLabel):
            label.setText("Result Dataset:" if stores_dataset else "Result Column:")
        self.result_column_name.setPlaceholderText("Enter dataset name..." if stores_dataset else "Enter column name...")
        self.result_layout.setRowVisible(self.replace_existing, not stores_dataset)

    def create_preview_section(self, layout):
        """Create preview section."""
        group = QGroupBox("Preview")
        group_layout = QVBoxLayout()

        self.preview_btn = PButton("Preview", role="secondary", on_click=self.preview_analysis)

        self.preview_text = QTextEdit()
        self.preview_text.setMaximumHeight(120)
        self.preview_text.setReadOnly(True)
        self.preview_text.setPlaceholderText("Preview results will appear here...")

        self.status_message = StatusMessage(self.app_context)

        group_layout.addWidget(self.preview_btn)
        group_layout.addWidget(self.status_message)
        group_layout.addWidget(self.preview_text)

        group.setLayout(group_layout)
        layout.addWidget(group)

    def create_action_buttons(self, layout):
        """Create action buttons section."""
        button_layout = QHBoxLayout()

        self.apply_btn = PButton("Apply", role="primary", on_click=self.apply_analysis)

        self.clear_btn = PButton("Clear", role="secondary", on_click=self.clear_inputs)

        self.busy_spinner = BusySpinner()

        button_layout.addWidget(self.apply_btn)
        button_layout.addWidget(self.clear_btn)
        button_layout.addWidget(self.busy_spinner)

        layout.addLayout(button_layout)

    def setup_connections(self):
        """Setup signal connections."""
        # Connect column selection changes to auto-generate result names
        self.y_column_combo.currentTextChanged.connect(self.auto_generate_result_name)
        self.analysis_type_combo.currentTextChanged.connect(self.auto_generate_result_name)

    def update_context(self, tab_widget):
        """Update the panel context based on the current tab."""
        if not tab_widget:
            self.current_dataset = None
            self.current_dataset_id = None
            self.setEnabled(False)
            return

        # Check if this is a dataset tab
        if hasattr(tab_widget, "dataset") and tab_widget.dataset:
            self.current_dataset = tab_widget.dataset
            self.current_dataset_id = tab_widget.dataset.id
            self.setEnabled(True)
            self.update_column_choices()
        else:
            self.current_dataset = None
            self.current_dataset_id = None
            self.setEnabled(False)

    def update_column_choices(self):
        """Update column choices based on current dataset."""
        if self.current_dataset is None:
            return

        df = self.current_dataset.data
        if df is None:
            return

        # Clear existing items
        self.x_column_combo.clear()
        self.y_column_combo.clear()

        # Add column names
        columns = list(df.columns)
        self.x_column_combo.addItems(columns)
        self.y_column_combo.addItems(columns)

        self._select_default_columns()

        # Both spinboxes show 1-based row numbers (row 1..row_count),
        # matching the dataset table. end_index defaults to the last row so
        # decreasing it shrinks the segment.
        row_count = len(df)
        lo = 1 if row_count > 0 else 0
        self.start_index.setMinimum(lo)
        self.start_index.setMaximum(row_count)
        self.end_index.setMinimum(lo)
        self.end_index.setMaximum(row_count)
        self.end_index.setValue(row_count)
        self._update_range_labels()

    def _select_default_columns(self) -> None:
        """Select the first column as X and the second (or only) column as Y."""
        column_count = self.x_column_combo.count()
        if column_count >= 2:
            self.x_column_combo.setCurrentIndex(0)
            self.y_column_combo.setCurrentIndex(1)
        elif column_count == 1:
            self.x_column_combo.setCurrentIndex(0)
            self.y_column_combo.setCurrentIndex(0)

    def on_analysis_type_changed(self):
        """Handle analysis type change."""
        self.update_parameters_ui()
        self._update_result_section()
        self.auto_generate_result_name()

    def update_parameters_ui(self):
        """Update parameters UI based on selected analysis type."""
        # Clear existing parameters
        while self.parameters_layout.rowCount():
            self.parameters_layout.removeRow(0)

        analysis_type = self.analysis_type_combo.currentText()

        if analysis_type == "Derivative":
            self.method_combo = DropDownComboBox()
            self.method_combo.addItems(["Central Difference", "Forward Difference", "Backward Difference"])
            self.parameters_layout.addRow("Method:", self.method_combo)

        elif analysis_type == "Integral":
            info_label = QLabel("Method: Trapezoidal Rule")
            self.apply_info_label_theme(info_label)
            self.parameters_layout.addRow("", info_label)

        elif analysis_type == "Arc Length":
            info_label = QLabel("Method: Euclidean Distance")
            self.apply_info_label_theme(info_label)
            self.parameters_layout.addRow("", info_label)

        elif analysis_type == "Smoothing":
            self.smooth_method_combo = DropDownComboBox()
            self.smooth_method_combo.addItems(["Savitzky-Golay", "Rolling Mean", "LOWESS"])
            self.smooth_method_combo.currentTextChanged.connect(self.update_smoothing_params)
            self.parameters_layout.addRow("Method:", self.smooth_method_combo)

            # Additional parameters will be added by update_smoothing_params
            self.update_smoothing_params()

        elif analysis_type == "Interpolation":
            self.interp_method_combo = DropDownComboBox()
            self.interp_method_combo.addItems(["Linear", "Cubic", "Quadratic", "Nearest"])
            self.parameters_layout.addRow("Method:", self.interp_method_combo)

            self.num_points_spin = IntegerInput()
            self.num_points_spin.setRange(10, 10000)
            self.num_points_spin.setValue(100)
            self.parameters_layout.addRow("Points:", self.num_points_spin)

            info_label = QLabel("The result is added as a new dataset with the new X values and the interpolated Y values.")
            info_label.setWordWrap(True)
            self.apply_info_label_theme(info_label)
            self.parameters_layout.addRow("", info_label)

        self._restore_form_tab_order(self.parameters_group, self.parameters_layout)

    def update_smoothing_params(self):
        """Update smoothing parameters based on method."""
        method = self.smooth_method_combo.currentText()

        # Remove existing additional parameters
        while self.parameters_layout.rowCount() > 1:
            self.parameters_layout.removeRow(1)

        if method == "Savitzky-Golay":
            self.window_length_spin = IntegerInput()
            self.window_length_spin.setRange(3, 101)
            self.window_length_spin.setValue(11)
            self.parameters_layout.addRow("Window Length:", self.window_length_spin)

            self.poly_order_spin = IntegerInput()
            self.poly_order_spin.setRange(1, 10)
            self.poly_order_spin.setValue(3)
            self.parameters_layout.addRow("Polynomial Order:", self.poly_order_spin)

        elif method == "Rolling Mean":
            self.window_spin = IntegerInput()
            self.window_spin.setRange(2, 50)
            self.window_spin.setValue(5)
            self.parameters_layout.addRow("Window Size:", self.window_spin)

        # LOWESS doesn't need additional parameters in the UI
        self._restore_form_tab_order(self.parameters_group, self.parameters_layout)

    def _generated_result_name(self) -> str:
        """The automatic result name for the selected Y column and analysis type, or "" without a column."""
        y_column = self.y_column_combo.currentText()
        analysis_type = self.analysis_type_combo.currentText().lower()
        if not y_column or not analysis_type:
            return ""
        return f"{y_column}_{analysis_type.replace(' ', '_')}"

    def auto_generate_result_name(self):
        """Auto-generate the result column name, clearing it when there is no Y column to name it after."""
        self.result_column_name.setText(self._generated_result_name())

    def preview_analysis(self):
        """Preview the analysis operation."""
        self.status_message.clear()
        try:
            if not self.validate_inputs():
                return

            config = self.get_analysis_config()

            if self.current_dataset is None:
                return

            # Get data
            df = self.current_dataset.data
            if df is None:
                return
            x_data = df[config["x_column"]]
            y_data = df[config["y_column"]]

            # Execute analysis preview
            result = self.execute_analysis_preview(x_data, y_data, config)

            if result is not None:
                # Display preview
                preview_text = f"Analysis Preview: {config['analysis_type'].title()}\n"
                preview_text += f"Columns: {config['x_column']} → {config['y_column']}\n"
                preview_text += f"Data Range: {self.start_index.value()} to "
                preview_text += f"{self.end_index.value()}\n"
                preview_text += f"Result Points: {len(result.result_data)}\n\n"
                preview_text += "Statistics:\n"
                for key, value in result.statistics.items():
                    preview_text += f"  {key.replace('_', ' ').title()}: {value:.6f}\n"

                self.preview_text.setPlainText(preview_text)
            else:
                self._show_status(StatusKind.ERROR, "Preview failed. Please check your parameters.")

        except Exception as e:  # noqa: BLE001 -- GUI event-handler safety net -- an unexpected error here must not crash the UI
            self._show_status(StatusKind.ERROR, f"Preview error: {e!s}")

    @override
    def _status_output(self) -> QTextEdit:
        """The text area a status message replaces."""
        return self.preview_text

    def execute_analysis_preview(self, x_data, y_data, config):
        """Execute analysis for preview purposes."""
        analysis_type = config["analysis_type"]
        params = config["parameters"]

        if analysis_type == "derivative":
            return AnalysisEngine.calculate_derivative(
                x_data, y_data, params.get("method", "central"),
                params["start_index"], params["end_index"]
            )
        elif analysis_type == "integral":
            return AnalysisEngine.calculate_integral(
                x_data, y_data, params["start_index"], params["end_index"]
            )
        elif analysis_type == "arc_length":
            return AnalysisEngine.calculate_arc_length(
                x_data, y_data, params["start_index"], params["end_index"]
            )
        elif analysis_type == "smoothing":
            additional_params = {k: v for k, v in params.items()
                               if k not in ["start_index", "end_index", "method"]}
            return AnalysisEngine.smooth_data(
                x_data, y_data, params.get("method", "savgol"),
                params["start_index"], params["end_index"], **additional_params
            )
        elif analysis_type == "interpolation":
            return AnalysisEngine.interpolate_data(
                x_data, y_data, params.get("method", "cubic"),
                params.get("num_points"), params["start_index"], params["end_index"]
            )

        return None

    def apply_analysis(self):
        """Apply the analysis operation."""
        try:
            if not self.validate_inputs():
                return

            config = self.get_analysis_config()

            if not self.current_dataset_id:
                self._show_status(StatusKind.ERROR, "Failed to apply analysis. Please check your inputs.")
                return

            dataset_id = self.current_dataset_id

            def _on_complete(result):
                self.busy_spinner.stop()
                self.apply_btn.setEnabled(True)
                self._pending_analysis_command = None

                try:
                    if result is CommandResult.SUCCESS:
                        # The command itself emits the structured column-added /
                        # data-changed events that refresh the data tab and
                        # column-source selectors.
                        self.publish_event(AnalysisEvents.ANALYSIS_COMPLETED, {
                            "dataset_id": dataset_id,
                            "new_column_name": config["new_column_name"],
                            "analysis_type": config["analysis_type"],
                            "analysis_config": config
                        })
                        if config["analysis_type"] == "interpolation":
                            success_message = "Analysis applied successfully!\nThe interpolated values were added to the project as a new dataset."
                        else:
                            success_message = f"Analysis applied successfully!\nColumn '{config['new_column_name']}' added to dataset."
                        self._show_result_status(dataset_id, StatusKind.SUCCESS, success_message)
                    else:
                        self.logger.error("Command execution failed for dataset %s", dataset_id)
                        self._show_result_status(dataset_id, StatusKind.ERROR, "Command execution failed. Please check your inputs.")
                except Exception as e:  # GUI event-handler safety net -- an unexpected error here must not crash the UI
                    self.logger.exception("Applying the analysis failed for dataset %s", dataset_id)
                    self._show_result_status(dataset_id, StatusKind.ERROR, f"Error applying analysis: {e!s}")

            command = AnalysisCommand(self.app_context, dataset_id, config, on_complete=_on_complete)
            # Keep a strong reference so the command (and its on_complete
            # closure) isn't garbage-collected before the background task's
            # signals fire.
            self._pending_analysis_command = command

            self.apply_btn.setEnabled(False)
            self.busy_spinner.start()

            if not self.app_context.get_command_executor().execute_command(command):
                # Synchronous validation failure -- on_complete was never
                # wired to fire, so reset the busy state here.
                self.busy_spinner.stop()
                self.apply_btn.setEnabled(True)
                self._pending_analysis_command = None
                self._show_status(StatusKind.ERROR, "Command execution failed. Please check your inputs.")

        except Exception as e:  # noqa: BLE001 -- GUI event-handler safety net -- an unexpected error here must not crash the UI
            self.busy_spinner.stop()
            self.apply_btn.setEnabled(True)
            self._pending_analysis_command = None
            self._show_status(StatusKind.ERROR, f"Error applying analysis: {e!s}")

    def _show_result_status(self, dataset_id: str, kind: StatusKind, text: str) -> None:
        """Show an apply result only while its dataset's tab is still the one shown.

        A background apply can finish after the user switched tabs; its message would then describe another tab.
        """
        if dataset_id == self.current_dataset_id:
            self._show_status(kind, text)

    def validate_inputs(self) -> bool:
        """Validate all inputs."""
        if self.current_dataset is None:
            self._show_status(StatusKind.ERROR, "No dataset selected.")
            return False

        if self.current_dataset.data is None:
            self._show_status(StatusKind.ERROR, "Dataset data is not available.")
            return False

        if not self.x_column_combo.currentText() or not self.y_column_combo.currentText():
            self._show_status(StatusKind.ERROR, "Please select both X and Y columns.")
            return False

        if not self.result_column_name.text().strip():
            self._show_status(StatusKind.ERROR, "Please enter a result column name.")
            return False

        return True

    def get_analysis_config(self) -> dict[str, Any]:
        """Get current analysis configuration."""
        analysis_type_map = {
            "Derivative": "derivative",
            "Integral": "integral",
            "Arc Length": "arc_length",
            "Smoothing": "smoothing",
            "Interpolation": "interpolation"
        }

        config = {
            "analysis_type": analysis_type_map[self.analysis_type_combo.currentText()],
            "x_column": self.x_column_combo.currentText(),
            "y_column": self.y_column_combo.currentText(),
            "new_column_name": self.result_column_name.text().strip(),
            "replace_existing": self.replace_existing.isChecked(),
            "parameters": {
                # The spinboxes show 1-based row numbers; the engine wants a
                # 0-based start and an exclusive end boundary, which is the
                # displayed end row number unchanged (row N inclusive == an
                # exclusive boundary of N in 0-based terms).
                "start_index": self.start_index.value() - 1,
                "end_index": self.end_index.value(),
            }
        }

        # Add analysis-specific parameters
        analysis_type = self.analysis_type_combo.currentText()

        if analysis_type == "Derivative":
            method_map = {
                "Central Difference": "central",
                "Forward Difference": "forward",
                "Backward Difference": "backward"
            }
            config["parameters"]["method"] = method_map[self.method_combo.currentText()]

        elif analysis_type == "Smoothing":
            method_map = {
                "Savitzky-Golay": "savgol",
                "Rolling Mean": "rolling_mean",
                "LOWESS": "lowess"
            }
            config["parameters"]["method"] = method_map[self.smooth_method_combo.currentText()]

            if self.smooth_method_combo.currentText() == "Savitzky-Golay":
                config["parameters"]["window_length"] = self.window_length_spin.value()
                config["parameters"]["polynomial_order"] = self.poly_order_spin.value()
            elif self.smooth_method_combo.currentText() == "Rolling Mean":
                config["parameters"]["window"] = self.window_spin.value()

        elif analysis_type == "Interpolation":
            method_map = {
                "Linear": "linear",
                "Cubic": "cubic",
                "Quadratic": "quadratic",
                "Nearest": "nearest"
            }
            config["parameters"]["method"] = method_map[self.interp_method_combo.currentText()]
            config["parameters"]["num_points"] = self.num_points_spin.value()

        return config

    def clear_inputs(self):
        """Clear all input fields."""
        self.result_column_name.clear()
        self.replace_existing.setChecked(False)
        self.start_index.setValue(self.start_index.minimum())
        self.end_index.setValue(self.end_index.maximum())
        self.preview_text.clear()
        self.status_message.clear()

        # Reset to defaults
        self.analysis_type_combo.setCurrentIndex(0)

    @override
    def setup_event_subscriptions(self):
        """Setup event subscriptions for this component."""
        self.subscribe_to_multiple_events([
            # Generic dataset change (for broad awareness)
            (DatasetEvents.DATASET_CHANGED, self.on_dataset_changed),

            # Specific dataset operations (for detailed column handling)
            (DatasetOperationEvents.DATASET_COLUMN_ADDED, self.on_column_added),
            (DatasetOperationEvents.DATASET_COLUMN_REMOVED, self.on_column_removed),

            # UI events
            (UIEvents.TAB_CHANGED, self.on_tab_changed),
        ])
        self._setup_tab_context(frozenset({"dataset"}))

    def on_dataset_changed(self, event_data):
        """Handle generic dataset changes."""
        dataset_id = event_data.get("dataset_id")
        if dataset_id == self.current_dataset_id:
            self.refresh_ui_state()

    def on_column_added(self, event_data):
        """Handle specific column additions."""
        dataset_id = event_data.get("dataset_id")
        column_name = event_data.get("column_name")
        if dataset_id == self.current_dataset_id and column_name:
            # Refresh column choices
            self.refresh_column_choices()

    def on_column_removed(self, event_data):
        """Handle specific column removals."""
        dataset_id = event_data.get("dataset_id")
        column_name = event_data.get("column_name")
        if dataset_id == self.current_dataset_id and column_name:
            # Refresh column choices
            self.refresh_column_choices()

    def on_tab_changed(self, event_data):
        """Handle tab change events, keeping each dataset tab's inputs."""
        context = self._save_and_switch_tab_context(event_data)
        if event_data.get("tab_type") == "dataset":
            new_dataset_id = event_data.get("tab_id")
            if new_dataset_id == self.current_dataset_id:
                return
            self.current_dataset_id = new_dataset_id

            # Get the actual dataset object from the project
            dataset = None
            project = self.app_context.get_app_state().current_project
            if new_dataset_id and project:
                found = project.find_item(new_dataset_id)
                dataset = found if isinstance(found, Dataset) else None
            self.current_dataset = dataset
        else:
            # Clear dataset context for non-dataset tabs
            self.current_dataset = None
            self.current_dataset_id = None
        self.update_column_choices()
        self._restore_tab_context(context)

    @override
    def _capture_tab_context(self) -> AnalysisContext:
        """Snapshot the inputs of the tab being left."""
        dataset = self.current_dataset
        x_name, y_name = self.x_column_combo.currentText(), self.y_column_combo.currentText()
        fields: dict[str, Any] = {}
        analysis_type = self.analysis_type_combo.currentText()
        if analysis_type == "Derivative":
            fields["derivative_method"] = self.method_combo.currentText()
        elif analysis_type == "Smoothing":
            fields["smoothing_method"] = self.smooth_method_combo.currentText()
            if self.smooth_method_combo.currentText() == "Savitzky-Golay":
                fields["window_length"] = self.window_length_spin.value()
                fields["polynomial_order"] = self.poly_order_spin.value()
            elif self.smooth_method_combo.currentText() == "Rolling Mean":
                fields["window_size"] = self.window_spin.value()
        elif analysis_type == "Interpolation":
            fields["interpolation_method"] = self.interp_method_combo.currentText()
            fields["num_points"] = self.num_points_spin.value()
        result_name = self.result_column_name.text()
        return AnalysisContext(
            analysis_type=analysis_type,
            x_column_id=dataset.column_id(x_name) if dataset is not None and x_name else None,
            y_column_id=dataset.column_id(y_name) if dataset is not None and y_name else None,
            start_row=self.start_index.value(),
            end_row=self.end_index.value(),
            result_name=result_name,
            replace_existing=self.replace_existing.isChecked(),
            ends_at_last_row=self.end_index.value() == self.end_index.maximum(),
            auto_named=result_name == self._generated_result_name(),
            **fields,
        )

    @override
    def _restore_tab_context(self, context: AnalysisContext | None) -> None:
        """Show a tab's saved inputs, or the defaults on its first visit, and clear any preview of another tab."""
        self.preview_text.clear()
        self.status_message.clear()

        # The type decides which parameter widgets exist, so it is restored before them. The result name is set
        # explicitly below, so the type change must not auto-generate one over it. The parameter widgets are only
        # rebuilt when the type changes, which keeps their place in the keyboard focus order.
        type_index = max(self.analysis_type_combo.findText(context.analysis_type), 0) if context is not None else 0
        if type_index != self.analysis_type_combo.currentIndex():
            self.analysis_type_combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.analysis_type_combo.setCurrentIndex(type_index)
            self.analysis_type_combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
            self.update_parameters_ui()
            self._update_result_section()
        if context is not None:
            self._restore_parameters(context)
        elif self.analysis_type_combo.currentText() == "Derivative":
            self.method_combo.setCurrentIndex(0)

        dataset = self.current_dataset
        if dataset is None:
            self.result_column_name.clear()
            self.replace_existing.setChecked(context.replace_existing if context is not None else False)
            return

        self.x_column_combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.y_column_combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self._select_default_columns()
        if context is not None:
            for combo, column_id in ((self.x_column_combo, context.x_column_id), (self.y_column_combo, context.y_column_id)):
                name = dataset.column_name(column_id) if column_id is not None else None
                index = combo.findText(name) if name is not None else -1
                if index >= 0:
                    combo.setCurrentIndex(index)
        self.x_column_combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
        self.y_column_combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only

        if context is None:
            self.start_index.setValue(self.start_index.minimum())
            self.end_index.setValue(self.end_index.maximum())
        else:
            # The dataset may have gained or lost rows while the tab was inactive.
            end_row = self.end_index.maximum() if context.ends_at_last_row else context.end_row
            for spin, row in ((self.start_index, context.start_row), (self.end_index, end_row)):
                spin.setValue(min(max(row, spin.minimum()), spin.maximum()))
        self._update_range_labels()

        self.replace_existing.setChecked(context.replace_existing if context is not None else False)
        if context is not None:
            self.result_column_name.setText(context.result_name)
        if context is None or context.auto_named:
            self.auto_generate_result_name()

    def _restore_parameters(self, context: AnalysisContext) -> None:
        """Set the parameter widgets (already rebuilt for the restored analysis type) from ``context``."""
        analysis_type = self.analysis_type_combo.currentText()
        if analysis_type == "Derivative" and context.derivative_method is not None:
            self._select_text(self.method_combo, context.derivative_method)
        elif analysis_type == "Smoothing" and context.smoothing_method is not None:
            # Changing the method rebuilds the rows below it, so it is set before their values.
            self._select_text(self.smooth_method_combo, context.smoothing_method)
            if self.smooth_method_combo.currentText() == "Savitzky-Golay":
                if context.window_length is not None:
                    self.window_length_spin.setValue(context.window_length)
                if context.polynomial_order is not None:
                    self.poly_order_spin.setValue(context.polynomial_order)
            elif self.smooth_method_combo.currentText() == "Rolling Mean" and context.window_size is not None:
                self.window_spin.setValue(context.window_size)
        elif analysis_type == "Interpolation":
            if context.interpolation_method is not None:
                self._select_text(self.interp_method_combo, context.interpolation_method)
            if context.num_points is not None:
                self.num_points_spin.setValue(context.num_points)

    @staticmethod
    def _select_text(combo: DropDownComboBox, text: str) -> None:
        """Select the item called ``text``, leaving the current one if there is none."""
        index = combo.findText(text)
        if index >= 0:
            combo.setCurrentIndex(index)

    @override
    def _clear_tab_target(self) -> None:
        """Forget the dataset when its tab closed or the project changed."""
        self.current_dataset = None
        self.current_dataset_id = None
        self.x_column_combo.clear()
        self.y_column_combo.clear()
        for spin in (self.start_index, self.end_index):
            spin.setRange(0, 0)
            spin.setValue(0)
        self._update_range_labels()

    def refresh_ui_state(self):
        """Refresh the UI state when dataset changes."""
        self.update_column_choices()

    def refresh_column_choices(self):
        """Refresh the column choices in the combo boxes."""
        self.update_column_choices()
        if self.x_column_combo.count() > 0:
            self.x_column_combo.setCurrentIndex(0)
        if self.y_column_combo.count() > 1:
            self.y_column_combo.setCurrentIndex(1)
