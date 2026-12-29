"""
Chart Analysis panel.

Runs the full set of analysis operations (derivative, integral, arc length,
smoothing, interpolation) on any series of the active chart — a plotted data
series or a fitted curve — and stores the result as a new dataset.
"""

from dataclasses import dataclass, field
from typing import override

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

from pandaplot.analysis import AnalysisType
from pandaplot.commands.composite_command import CompositeCommand
from pandaplot.commands.project.chart.analyze_chart_series_command import (
    AnalyzeChartSeriesCommand,
)
from pandaplot.commands.project.chart.create_chart_with_analysis_series_command import (
    build_quick_plot_command,
)
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.number_input import IntegerInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind, StatusMessage
from pandaplot.gui.components.sidebar.chart.chart_series_context_mixin import (
    ChartSeriesContextMixin,
)
from pandaplot.gui.components.sidebar.chart.series_result_messages import (
    format_apply_failure,
    format_preview_error,
    format_series_result_preview,
)
from pandaplot.gui.components.sidebar.chart.series_source_picker import (
    populate_chart_target_combo,
    populate_series_fit_sources,
    refresh_chart_target_combo_preserving_selection,
    series_source_hint,
)
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.models.project.items.chart import Chart, DataSeries
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.help.help_types import PANEL_TOPIC_CHART_ANALYSIS
from pandaplot.services.theme.theme_manager import ThemeManager


@dataclass(frozen=True)
class ChartAnalysisContext:
    """The inputs of the Chart Analysis panel for one chart tab (inputs only, no preview).

    The analyzed series is found again by object identity first, then by ``series_key``
    (preferring ``series_index`` among equal keys), because series are not unique by
    dataset and columns and their list positions shift when the chart is edited.
    Parameter fields are None when the operation has no such widget.

    Attributes:
        operation: The selected analysis operation.
        series: The analyzed series object, if one was selected. Excluded from equality.
        series_key: ``(dataset_id, x column, y column)`` of that series.
        series_index: Its position in ``chart.data_series``.
        start_index: Segment start (an index into the series).
        end_index: Segment end, the last included point.
        result_name: Text of the result dataset name field.
        plot_result: Whether the result is plotted.
        plot_target_id: Id of the chart the result is plotted on, or None for a new chart.
        ends_at_last_point: Whether the segment reached the last point, so it follows points added later.
        derivative_method: Data of the derivative method.
        smoothing_method: Data of the smoothing method.
        window_length: Savitzky-Golay window length.
        polynomial_order: Savitzky-Golay polynomial order.
        window_size: Rolling-mean window size.
        interpolation_method: Data of the interpolation method.
        num_points: Number of interpolation points.
    """

    operation: AnalysisType
    series: DataSeries | None = field(compare=False)
    series_key: tuple[str, str, str] | None
    series_index: int | None
    start_index: int
    end_index: int
    result_name: str
    plot_result: bool
    plot_target_id: str | None
    ends_at_last_point: bool
    derivative_method: str | None = None
    smoothing_method: str | None = None
    window_length: int | None = None
    polynomial_order: int | None = None
    window_size: int | None = None
    interpolation_method: str | None = None
    num_points: int | None = None


def _series_key(series: DataSeries) -> tuple[str, str, str]:
    """Identify a series by its dataset and columns (ids where set), without its position."""
    return (series.dataset_id, series.x_column_id or series.x_column, series.y_column_id or series.y_column)


class ChartAnalysisPanel(SidebarPanel, ChartSeriesContextMixin):
    """Side panel for analysis operations on chart data/fit series."""

    ICON_NAME = "calculator"

    def __init__(self, app_context: AppContext, parent: QWidget | None = None):
        super().__init__(app_context=app_context, parent=parent)
        self.current_chart: Chart | None = None
        self.current_chart_id: str | None = None

        self._initialize()
        self._connect_signals()
        self._update_parameters_ui()

    @override
    def _init_ui(self):
        self._init_panel_layout()
        self._set_title("Chart Analysis", help_topic=PANEL_TOPIC_CHART_ANALYSIS)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(4, 4, 4, 4)
        content_layout.setSpacing(6)

        self._create_source_section(content_layout)
        self._create_operation_section(content_layout)
        self._create_parameters_section(content_layout)
        self._create_range_section(content_layout)
        self._create_result_section(content_layout)
        self._create_preview_section(content_layout)
        self._create_action_buttons(content_layout)
        content_layout.addStretch()

        self._set_content(content, scrollable=True)

    # -- sections ---------------------------------------------------------

    def _create_source_section(self, layout):
        group = QGroupBox("Series")
        form = QFormLayout(group)
        self.source_combo = DropDownComboBox()
        form.addRow("Analyze:", self.source_combo)
        self.source_hint = QLabel("Data series and fitted curves of this chart.")
        self.source_hint.setWordWrap(True)
        form.addRow(self.source_hint)
        layout.addWidget(group)

    def _create_operation_section(self, layout):
        group = QGroupBox("Operation")
        form = QFormLayout(group)
        self.operation_combo = DropDownComboBox()
        self.operation_combo.addItem("Derivative", AnalysisType.DERIVATIVE)
        self.operation_combo.addItem("Integral", AnalysisType.INTEGRAL)
        self.operation_combo.addItem("Arc length (line length)", AnalysisType.ARC_LENGTH)
        self.operation_combo.addItem("Smoothing", AnalysisType.SMOOTHING)
        self.operation_combo.addItem("Interpolation", AnalysisType.INTERPOLATION)
        form.addRow("Type:", self.operation_combo)
        layout.addWidget(group)

    def _create_parameters_section(self, layout):
        self.parameters_group = QGroupBox("Parameters")
        self.parameters_layout = QFormLayout(self.parameters_group)
        layout.addWidget(self.parameters_group)

    def _create_range_section(self, layout):
        group = QGroupBox("Segment (index range)")
        form = QFormLayout(group)

        self.start_index = IntegerInput()
        self.start_index.setMinimum(0)
        self.start_index.setMaximum(0)
        self.start_value_label = QLabel("–")
        start_row = QHBoxLayout()
        start_row.addWidget(self.start_index)
        start_row.addWidget(self.start_value_label)
        form.addRow("Start index:", start_row)

        self.end_index = IntegerInput()
        self.end_index.setMinimum(0)
        self.end_index.setMaximum(0)
        self.end_value_label = QLabel("–")
        end_row = QHBoxLayout()
        end_row.addWidget(self.end_index)
        end_row.addWidget(self.end_value_label)
        form.addRow("End index:", end_row)

        layout.addWidget(group)

    def _create_result_section(self, layout):
        group = QGroupBox("Result")
        form = QFormLayout(group)
        self.result_name = QLineEdit()
        self.result_name.setPlaceholderText("Auto-named from operation and series")
        form.addRow("Dataset name:", self.result_name)
        self.plot_result_cb = QCheckBox("Plot result")
        self.plot_result_cb.setChecked(True)
        form.addRow("", self.plot_result_cb)
        self.plot_target_row = QWidget()
        target_row_layout = QHBoxLayout(self.plot_target_row)
        target_row_layout.setContentsMargins(0, 0, 0, 0)
        target_row_layout.addWidget(QLabel("Plot on:"))
        self.plot_target_combo = DropDownComboBox()
        target_row_layout.addWidget(self.plot_target_combo)
        form.addRow("", self.plot_target_row)
        layout.addWidget(group)

    def _create_preview_section(self, layout):
        group = QGroupBox("Preview")
        vbox = QVBoxLayout(group)
        self.preview_btn = PButton("Preview", role="secondary", on_click=self.preview)
        self.preview_text = QTextEdit()
        self.preview_text.setReadOnly(True)
        self.preview_text.setMaximumHeight(140)
        self.preview_text.setPlaceholderText("Preview results will appear here...")
        vbox.addWidget(self.preview_btn)
        self.status_message = StatusMessage(self.app_context)
        vbox.addWidget(self.status_message)
        vbox.addWidget(self.preview_text)
        layout.addWidget(group)

    def _create_action_buttons(self, layout):
        row = QHBoxLayout()
        self.apply_btn = PButton("Apply", role="primary", on_click=self.apply)
        self.clear_btn = PButton("Clear", role="secondary", on_click=self.clear_inputs)
        row.addWidget(self.apply_btn)
        row.addWidget(self.clear_btn)
        layout.addLayout(row)

    def _connect_signals(self):
        self.operation_combo.currentIndexChanged.connect(self._update_parameters_ui)
        self.operation_combo.currentIndexChanged.connect(self._auto_name)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        self.start_index.valueChanged.connect(self._update_range_labels)
        self.end_index.valueChanged.connect(self._update_range_labels)
        self.plot_result_cb.toggled.connect(self._update_plot_target_visibility)

    # -- dynamic parameters ----------------------------------------------

    def _clear_parameters(self):
        # removeRow deletes the row's widgets synchronously (and disconnects
        # their signals), unlike takeAt + deleteLater which would leave stale
        # widgets and connections around until the event loop runs.
        while self.parameters_layout.rowCount() > 0:
            self.parameters_layout.removeRow(0)
        # Drop references so hasattr()-style checks stay honest.
        for attr in ("method_combo", "smooth_method_combo", "window_length_spin",
                     "poly_order_spin", "window_spin", "interp_method_combo",
                     "num_points_spin"):
            if hasattr(self, attr):
                delattr(self, attr)

    def _update_parameters_ui(self):
        self._clear_parameters()
        op = self.operation_combo.currentData()

        if op == AnalysisType.DERIVATIVE:
            self.method_combo = DropDownComboBox()
            self.method_combo.addItem("Central difference", "central")
            self.method_combo.addItem("Forward difference", "forward")
            self.method_combo.addItem("Backward difference", "backward")
            self.parameters_layout.addRow("Method:", self.method_combo)

        elif op in (AnalysisType.INTEGRAL, AnalysisType.ARC_LENGTH):
            label = "Trapezoidal rule" if op == AnalysisType.INTEGRAL else "Euclidean distance"
            self.parameters_layout.addRow(QLabel(f"Method: {label}"))

        elif op == AnalysisType.SMOOTHING:
            self.smooth_method_combo = DropDownComboBox()
            self.smooth_method_combo.addItem("Savitzky-Golay", "savgol")
            self.smooth_method_combo.addItem("Rolling mean", "rolling_mean")
            self.smooth_method_combo.addItem("LOWESS", "lowess")
            self.smooth_method_combo.currentIndexChanged.connect(self._update_smoothing_params)
            self.parameters_layout.addRow("Method:", self.smooth_method_combo)
            self._update_smoothing_params()

        elif op == AnalysisType.INTERPOLATION:
            self.interp_method_combo = DropDownComboBox()
            for name, value in (("Linear", "linear"), ("Cubic", "cubic"),
                                ("Quadratic", "quadratic"), ("Nearest", "nearest")):
                self.interp_method_combo.addItem(name, value)
            self.parameters_layout.addRow("Method:", self.interp_method_combo)
            self.num_points_spin = IntegerInput()
            self.num_points_spin.setRange(10, 100000)
            self.num_points_spin.setValue(200)
            self.parameters_layout.addRow("Points:", self.num_points_spin)

        self._restore_form_tab_order(self.parameters_group, self.parameters_layout)

    def _update_smoothing_params(self):
        # Remove any rows previously added below the method row.
        while self.parameters_layout.rowCount() > 1:
            self.parameters_layout.removeRow(1)
        for attr in ("window_length_spin", "poly_order_spin", "window_spin"):
            if hasattr(self, attr):
                delattr(self, attr)

        method = self.smooth_method_combo.currentData()
        if method == "savgol":
            self.window_length_spin = IntegerInput()
            self.window_length_spin.setRange(3, 101)
            self.window_length_spin.setValue(11)
            self.parameters_layout.addRow("Window length:", self.window_length_spin)
            self.poly_order_spin = IntegerInput()
            self.poly_order_spin.setRange(1, 10)
            self.poly_order_spin.setValue(3)
            self.parameters_layout.addRow("Polynomial order:", self.poly_order_spin)
        elif method == "rolling_mean":
            self.window_spin = IntegerInput()
            self.window_spin.setRange(2, 100)
            self.window_spin.setValue(5)
            self.parameters_layout.addRow("Window size:", self.window_spin)

        self._restore_form_tab_order(self.parameters_group, self.parameters_layout)

    # -- config -----------------------------------------------------------

    def _selected_source(self) -> int | None:
        """Return the selected series/fit's chart.data_series index, or None."""
        return self.source_combo.currentData()

    def _build_parameters(self) -> dict:
        params: dict = {
            "start_index": self.start_index.value(),
            # end_index shown in the UI is the last included point; the
            # engine takes an exclusive slice boundary.
            "end_index": self.end_index.value() + 1,
        }
        op = self.operation_combo.currentData()
        if op == AnalysisType.DERIVATIVE and hasattr(self, "method_combo"):
            params["method"] = self.method_combo.currentData()
        elif op == AnalysisType.SMOOTHING and hasattr(self, "smooth_method_combo"):
            params["method"] = self.smooth_method_combo.currentData()
            if hasattr(self, "window_length_spin"):
                params["window_length"] = self.window_length_spin.value()
            if hasattr(self, "poly_order_spin"):
                params["polynomial_order"] = self.poly_order_spin.value()
            if hasattr(self, "window_spin"):
                params["window"] = self.window_spin.value()
        elif op == AnalysisType.INTERPOLATION and hasattr(self, "interp_method_combo"):
            params["method"] = self.interp_method_combo.currentData()
            params["num_points"] = self.num_points_spin.value()
        return params

    def _make_command(self) -> AnalyzeChartSeriesCommand | None:
        index = self._selected_source()
        if index is None or self.current_chart_id is None:
            return None
        name = self.result_name.text().strip() or None
        folder_id = self.current_chart.parent_id if self.current_chart else None
        return AnalyzeChartSeriesCommand(
            self.app_context,
            chart_id=self.current_chart_id,
            source_index=index,
            analysis_type=self.operation_combo.currentData(),
            parameters=self._build_parameters(),
            result_name=name,
            folder_id=folder_id,
        )

    # -- actions ----------------------------------------------------------

    @override
    def _status_output(self) -> QTextEdit:
        """The text area a status message replaces."""
        return self.preview_text

    def preview(self):
        self.status_message.clear()
        command = self._make_command()
        if command is None:
            self._show_status(StatusKind.ERROR, "Select a series to analyze.")
            return
        try:
            df, default_name = command.run_analysis()
            header_lines = [
                f"Operation: {self.operation_combo.currentText()}",
                f"Series: {self.source_combo.currentText()}",
                f"Result: {len(df)} points → dataset '{self.result_name.text().strip() or default_name}'",
            ]
            self.preview_text.setPlainText(format_series_result_preview(header_lines, df))
        except Exception as e:  # noqa: BLE001 -- GUI event-handler safety net -- an unexpected error here must not crash the UI
            self._show_status(StatusKind.ERROR, format_preview_error(e))

    def apply(self):
        command = self._make_command()
        if command is None:
            self._show_status(StatusKind.ERROR, "Select a series to analyze.")
            return

        executor = self.app_context.get_command_executor()
        plot_result = self.plot_result_cb.isChecked() and self.plot_result_cb.isEnabled()
        target_chart_id = self.plot_target_combo.currentData() if plot_result else None
        target_chart_name = self.plot_target_combo.currentText() if plot_result else None
        if plot_result:
            plot_command = build_quick_plot_command(
                self.app_context,
                command,
                target_chart_id=target_chart_id,
                folder_id=command.folder_id,
            )
            success = executor.execute_command(CompositeCommand([command, plot_command], display_name="Analyze chart series"))
        else:
            success = executor.execute_command(command)

        if success:
            self._show_status(StatusKind.SUCCESS, "Created a new dataset from the analysis. Find it in the project explorer.")
            if plot_result:
                if target_chart_id is None:
                    self.preview_text.setPlainText("Plotted on a new chart.")
                else:
                    self.preview_text.setPlainText(f"Plotted on '{target_chart_name}'.")
        else:
            self._show_status(StatusKind.ERROR, format_apply_failure("analyze"))

    def clear_inputs(self):
        self.result_name.clear()
        self.start_index.setValue(0)
        self.end_index.setValue(self.end_index.maximum())
        self.operation_combo.setCurrentIndex(0)
        self.preview_text.clear()
        self.status_message.clear()
        self._update_range_labels()

    # -- chart context ----------------------------------------------------

    def _range_command(self, index: int) -> AnalyzeChartSeriesCommand | None:
        """Build a throwaway command to resolve the selected series.

        Used for the segment bounds and index → (x, y) previews, so both
        stay in sync with what will actually be analyzed — a data series'
        raw row count can be larger once rows with missing x/y are dropped.
        """
        if self.current_chart is None or self.current_chart_id is None:
            return None
        return AnalyzeChartSeriesCommand(
            self.app_context,
            chart_id=self.current_chart_id,
            source_index=index,
            analysis_type=AnalysisType.DERIVATIVE,
        )

    def _series_length(self, index: int) -> int:
        """Best-effort length of a source series, for the segment bounds."""
        command = self._range_command(index)
        return command.source_length() if command else 0

    def _on_source_changed(self):
        source = self._selected_source()
        if source is None:
            last = 0
        else:
            last = max(self._series_length(source) - 1, 0)
        self.start_index.setMaximum(last)
        self.end_index.setMaximum(last)
        # Default to the whole series — the last included point — whenever
        # the source changes, since a previous value may no longer make
        # sense against the new series' length.
        self.end_index.setValue(last)
        self._auto_name()
        self._update_range_labels()

    def _format_point(self, point: tuple[float, float] | None) -> str:
        if point is None:
            return "–"
        x, y = point
        return f"x={x:.4g}, y={y:.4g}"

    def _update_range_labels(self):
        source = self._selected_source()
        command = self._range_command(source) if source is not None else None
        if command is None:
            self.start_value_label.setText("–")
            self.end_value_label.setText("–")
            return

        self.start_value_label.setText(self._format_point(command.resolve_point(self.start_index.value())))
        self.end_value_label.setText(self._format_point(command.resolve_point(self.end_index.value())))

    def _auto_name(self):
        if self.source_combo.count() == 0:
            return
        op = self.operation_combo.currentText().split(" (")[0]
        # Leave any user-entered name untouched; only fill the placeholder.
        self.result_name.setPlaceholderText(f"{op} — {self.source_combo.currentText()}")

    def _update_plot_target_visibility(self):
        self.plot_target_row.setVisible(self.plot_result_cb.isChecked() and self.plot_result_cb.isEnabled())

    def _update_quick_plot_compatibility(self, *, has_sources: bool):
        self.plot_result_cb.setEnabled(has_sources)
        self._update_plot_target_visibility()

    def _populate_sources(self):
        has_sources, any_series_excluded = populate_series_fit_sources(self.source_combo, self.current_chart, app_context=self.app_context)
        self.apply_btn.setEnabled(has_sources)
        self.preview_btn.setEnabled(has_sources)
        self.source_hint.setText(
            series_source_hint(has_sources=has_sources, any_series_excluded=any_series_excluded)
        )
        project = self.app_context.get_app_state().current_project
        populate_chart_target_combo(self.plot_target_combo, project, app_context=self.app_context)
        self._update_quick_plot_compatibility(has_sources=has_sources)
        self._on_source_changed()

    @override
    def setup_event_subscriptions(self):
        self.setup_chart_series_context_subscriptions()
        self._setup_tab_context(frozenset({"chart"}))

    # -- per-tab inputs ----------------------------------------------------

    def _on_tab_changed(self, event_data: dict) -> None:
        """Keep each chart tab's inputs across a tab switch.

        Only a tab switch goes through the save/restore path: `CHART_UPDATED` of the
        current chart repopulates the sources without touching the inputs.
        """
        context = self._save_and_switch_tab_context(event_data)
        super()._on_tab_changed(event_data)
        self._restore_tab_context(context)

    @override
    def _capture_tab_context(self) -> ChartAnalysisContext:
        """Snapshot the inputs of the tab being left."""
        index = self._selected_source()
        series = None
        if self.current_chart is not None and index is not None and 0 <= index < len(self.current_chart.data_series):
            series = self.current_chart.data_series[index]
        fields: dict = {}
        operation = self.operation_combo.currentData()
        if operation == AnalysisType.DERIVATIVE and hasattr(self, "method_combo"):
            fields["derivative_method"] = self.method_combo.currentData()
        elif operation == AnalysisType.SMOOTHING and hasattr(self, "smooth_method_combo"):
            fields["smoothing_method"] = self.smooth_method_combo.currentData()
            if hasattr(self, "window_length_spin"):
                fields["window_length"] = self.window_length_spin.value()
            if hasattr(self, "poly_order_spin"):
                fields["polynomial_order"] = self.poly_order_spin.value()
            if hasattr(self, "window_spin"):
                fields["window_size"] = self.window_spin.value()
        elif operation == AnalysisType.INTERPOLATION and hasattr(self, "interp_method_combo"):
            fields["interpolation_method"] = self.interp_method_combo.currentData()
            fields["num_points"] = self.num_points_spin.value()
        return ChartAnalysisContext(
            operation=operation,
            series=series,
            series_key=_series_key(series) if series is not None else None,
            series_index=index if series is not None else None,
            start_index=self.start_index.value(),
            end_index=self.end_index.value(),
            result_name=self.result_name.text(),
            plot_result=self.plot_result_cb.isChecked(),
            plot_target_id=self.plot_target_combo.currentData(),
            ends_at_last_point=self.end_index.value() == self.end_index.maximum(),
            **fields,
        )

    def _find_source_row(self, context: ChartAnalysisContext) -> int:
        """Row of the source combo holding the context's series, or -1 if it is gone from the chart."""
        if self.current_chart is None or context.series_key is None:
            return -1
        data_series = self.current_chart.data_series
        rows = [(row, self.source_combo.itemData(row)) for row in range(self.source_combo.count())]
        for row, series_index in rows:
            if data_series[series_index] is context.series:
                return row
        matches = [row for row, series_index in rows if _series_key(data_series[series_index]) == context.series_key]
        for row in matches:
            if self.source_combo.itemData(row) == context.series_index:
                return row
        return matches[0] if matches else -1

    @override
    def _restore_tab_context(self, context: ChartAnalysisContext | None) -> None:
        """Show a tab's saved inputs, or the defaults on its first visit, and clear any preview of another tab."""
        self.preview_text.clear()
        self.status_message.clear()
        if context is None:
            self._set_operation(AnalysisType.DERIVATIVE)
            if hasattr(self, "method_combo"):
                self.method_combo.setCurrentIndex(0)
            self.result_name.clear()
            self.plot_result_cb.setChecked(True)
            self.plot_target_combo.setCurrentIndex(0)
            self.start_index.setValue(0)
            self._on_source_changed()
            return

        # The operation decides which parameter widgets exist, so it is restored before them.
        self._set_operation(context.operation)
        self._restore_parameters(context)
        self.start_index.setValue(0)

        # Restoring the series also resets the segment to the whole series, so the saved segment is applied after it.
        row = self._find_source_row(context)
        if row >= 0 and row != self.source_combo.currentIndex():
            self.source_combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
            self.source_combo.setCurrentIndex(row)
            self.source_combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
        self._on_source_changed()
        if row >= 0:
            self.start_index.setValue(min(max(context.start_index, self.start_index.minimum()), self.start_index.maximum()))
            if not context.ends_at_last_point:
                self.end_index.setValue(min(max(context.end_index, self.end_index.minimum()), self.end_index.maximum()))
        self._update_range_labels()

        self.result_name.setText(context.result_name)
        self.plot_result_cb.setChecked(context.plot_result)
        target_row = self.plot_target_combo.findData(context.plot_target_id) if context.plot_target_id is not None else 0
        self.plot_target_combo.setCurrentIndex(max(target_row, 0))

    def _set_operation(self, operation: AnalysisType) -> None:
        """Select ``operation`` without auto-naming, rebuilding its parameter widgets only if it changed.

        Keeping the widgets of an unchanged operation keeps their place in the keyboard focus order.
        """
        index = max(self.operation_combo.findData(operation), 0)
        if index == self.operation_combo.currentIndex():
            return
        self.operation_combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        self.operation_combo.setCurrentIndex(index)
        self.operation_combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
        self._update_parameters_ui()

    def _restore_parameters(self, context: ChartAnalysisContext) -> None:
        """Set the parameter widgets (already rebuilt for the restored operation) from ``context``."""
        operation = self.operation_combo.currentData()
        if operation == AnalysisType.DERIVATIVE and context.derivative_method is not None and hasattr(self, "method_combo"):
            self._select_data(self.method_combo, context.derivative_method)
        elif operation == AnalysisType.SMOOTHING and context.smoothing_method is not None and hasattr(self, "smooth_method_combo"):
            # Changing the method rebuilds the rows below it, so it is set before their values.
            self._select_data(self.smooth_method_combo, context.smoothing_method)
            if hasattr(self, "window_length_spin") and context.window_length is not None:
                self.window_length_spin.setValue(context.window_length)
            if hasattr(self, "poly_order_spin") and context.polynomial_order is not None:
                self.poly_order_spin.setValue(context.polynomial_order)
            if hasattr(self, "window_spin") and context.window_size is not None:
                self.window_spin.setValue(context.window_size)
        elif operation == AnalysisType.INTERPOLATION and hasattr(self, "interp_method_combo"):
            if context.interpolation_method is not None:
                self._select_data(self.interp_method_combo, context.interpolation_method)
            if context.num_points is not None:
                self.num_points_spin.setValue(context.num_points)

    @staticmethod
    def _select_data(combo: DropDownComboBox, data: object) -> None:
        """Select the item holding ``data``, leaving the current one if there is none."""
        index = combo.findData(data)
        if index >= 0:
            combo.setCurrentIndex(index)

    @override
    def _clear_tab_target(self) -> None:
        """Forget the chart when its tab closed or the project changed."""
        self.current_chart = None
        self.current_chart_id = None
        self._populate_sources()

    def _refresh_chart_references(self):
        project = self.app_context.get_app_state().current_project
        refresh_chart_target_combo_preserving_selection(self.plot_target_combo, project, app_context=self.app_context)

    @override
    def _apply_theme(self):
        self._retint_source_combos()
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        tokens = theme_manager.get_design_tokens()

        card_bg = palette.get("card_bg", "#ffffff")
        card_border = palette.get("card_border", "#dee2e6")
        base_fg = palette.get("base_fg", "#333333")
        secondary_fg = palette.get("secondary_fg", "#666666")

        self.setStyleSheet(f"""
            ChartAnalysisPanel {{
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
        self._apply_title_theme(base_fg, card_border)
        self.status_message.retint()
        self.source_hint.setStyleSheet(
            f"QLabel {{ color: {secondary_fg}; background-color: transparent; }}"
        )
        value_label_style = f"QLabel {{ color: {secondary_fg}; background-color: transparent; }}"
        self.start_value_label.setStyleSheet(value_label_style)
        self.end_value_label.setStyleSheet(value_label_style)
        self.plot_result_cb.setStyleSheet(f"QCheckBox {{ color: {base_fg}; background-color: transparent; }}")
