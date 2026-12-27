"""Chart Transform panel.

Applies a transform expression -- the same expression syntax the dataset
Transform panel uses -- to a chart series' X or Y values and stores the
result as a new dataset. The chart-series-scoped analogue of Chart
Analysis, powered by the transform expression engine instead of the
analysis engine (#268).
"""

import re
from typing import override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pandaplot.commands.project.chart.transform_chart_series_command import (
    TransformChartSeriesCommand,
)
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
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
    missing_source_reason,
    populate_series_fit_sources,
    series_source_hint,
)
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.gui.components.sidebar.transform.function_menu import build_function_menu
from pandaplot.gui.resources.themed_icons import ActionIcons
from pandaplot.models.project.items.chart import Chart
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.help.help_types import PANEL_TOPIC_CHART_TRANSFORM
from pandaplot.services.theme.theme_manager import ThemeManager
from pandaplot.services.transform import expression_engine

_EXPRESSION_REFERENCE_HTML = (
    "<b>Variables</b>: <code>x</code> and <code>y</code> are the series' full "
    "current axes -- both are always available, whichever one is the Target.<br>"
    "<b>Math</b>: <code>np.sqrt</code>, <code>np.log</code>, <code>np.log10</code>, "
    "<code>np.exp</code>, <code>np.abs</code>, <code>np.sin/cos/tan</code>, "
    "<code>np.sign</code>.<br>"
    "<b>Stats</b>: <code>x.mean()</code>, <code>x.std()</code>, "
    "<code>x.rolling(n).mean()</code>, <code>x.shift(1)</code>."
)


class ChartTransformPanel(SidebarPanel, ChartSeriesContextMixin):
    """Side panel for expression transforms on chart data/fit series."""

    ICON_NAME = "wrench"

    def __init__(self, app_context: AppContext, parent: QWidget | None = None):
        super().__init__(app_context=app_context, parent=parent)
        # Must exist before _initialize() builds the toolbar, which binds its icon.
        self._icons = ActionIcons(app_context)
        self.current_chart: Chart | None = None
        self.current_chart_id: str | None = None

        self._initialize()
        self._connect_signals()
        self._update_target_hint()
        self._update_readiness()

    @override
    def _init_ui(self):
        self._init_panel_layout()
        self._set_title("Chart Transform", help_topic=PANEL_TOPIC_CHART_TRANSFORM)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(4, 4, 4, 4)
        content_layout.setSpacing(6)

        self._create_source_section(content_layout)
        self._create_target_section(content_layout)
        self._create_expression_section(content_layout)
        self._create_result_section(content_layout)
        self._create_preview_section(content_layout)
        self._create_action_buttons(content_layout)
        content_layout.addStretch()

        self._set_content(content, scrollable=True)

    def _create_source_section(self, layout):
        group = QGroupBox("Series")
        form = QFormLayout(group)
        self.source_combo = DropDownComboBox()
        form.addRow("Transform:", self.source_combo)
        self.source_hint = QLabel("Data series and fitted curves of this chart.")
        self.source_hint.setWordWrap(True)
        form.addRow(self.source_hint)
        layout.addWidget(group)

    def _create_target_section(self, layout):
        group = QGroupBox("Target")
        form = QFormLayout(group)
        self.target_combo = DropDownComboBox()
        self.target_combo.addItem("Y", "y")
        self.target_combo.addItem("X", "x")
        form.addRow("Replace:", self.target_combo)
        self.target_hint = QLabel()
        self.target_hint.setWordWrap(True)
        form.addRow(self.target_hint)
        layout.addWidget(group)

    def _update_target_hint(self):
        """Spell out, in the UI, which axis the expression's result replaces
        -- both x and y stay available in the expression regardless of which
        one is the Target, so this is the only place that says which one
        actually changes (#268 follow-up: this was reported as unclear)."""
        target = self.target_combo.currentData() or "y"
        other = "x" if target == "y" else "y"
        self.target_hint.setText(
            f"The expression's result becomes the series' new {target.upper()} values "
            f"-- {other} stays as-is. Write the expression in terms of x and/or y."
        )

    def _create_expression_section(self, layout):
        group = QGroupBox("Transform Expression")
        vbox = QVBoxLayout(group)

        toolbar = QHBoxLayout()
        self.insert_function_btn = QToolButton()
        self.insert_function_btn.setText("Insert function")
        self.insert_function_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._icons.bind(self.insert_function_btn, "function")
        self.insert_function_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.insert_function_btn.setMenu(self._build_function_menu())
        self.reference_btn = QToolButton()
        self.reference_btn.setText("?")
        self.reference_btn.setToolTip("Show the variables and functions you can use")
        self.reference_btn.clicked.connect(self._toggle_reference)
        toolbar.addWidget(self.insert_function_btn)
        toolbar.addStretch()
        toolbar.addWidget(self.reference_btn)
        vbox.addLayout(toolbar)

        self.expression_text = QTextEdit()
        self.expression_text.setMaximumHeight(100)
        self.expression_text.setPlaceholderText(
            "x and y are the series' current axes -- e.g.\n"
            "  y * 2                (double the plotted values)\n"
            "  np.sqrt(y)           (square root)\n"
            "  (x - x.min()) / (x.max() - x.min())   (normalize x to 0-1)"
        )
        vbox.addWidget(self.expression_text)

        self.reference_label = QLabel(_EXPRESSION_REFERENCE_HTML)
        self.reference_label.setWordWrap(True)
        self.reference_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.reference_label.setVisible(False)
        vbox.addWidget(self.reference_label)

        layout.addWidget(group)

    def _build_function_menu(self) -> QMenu:
        templates = expression_engine.get_transformation_templates()
        return build_function_menu(self, templates, on_insert=self._insert_function_code)

    def _insert_function_code(self, code: str):
        """Insert a template's code, rewritten to the current Target axis.

        The templates (shared with the dataset Transform panel) are all
        written in terms of ``x``, e.g. ``"x * 2"``. Here that's a stand-in
        for "whichever axis you're replacing" -- so when Target is Y, insert
        ``"y * 2"`` instead, matching what the user is actually about to
        produce. \\b word-boundaries keep this from corrupting an
        identifier that merely contains an "x", e.g. ``np.exp(x)``.
        """
        target = self.target_combo.currentData() or "y"
        if target != "x":
            code = re.sub(r"\bx\b", target, code)
        if not self.expression_text.toPlainText().strip():
            self.expression_text.setPlainText(code)
        else:
            self.expression_text.insertPlainText(code)
        self.expression_text.setFocus()

    def _toggle_reference(self):
        self.reference_label.setVisible(not self.reference_label.isVisible())

    def _create_result_section(self, layout):
        group = QGroupBox("Result")
        form = QFormLayout(group)
        self.result_name = QLineEdit()
        self.result_name.setPlaceholderText("Auto-named from series and target")
        form.addRow("Dataset name:", self.result_name)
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
        self.source_combo.currentIndexChanged.connect(self._auto_name)
        self.target_combo.currentIndexChanged.connect(self._auto_name)
        self.target_combo.currentIndexChanged.connect(self._update_target_hint)
        self.source_combo.currentIndexChanged.connect(self._update_readiness)
        self.target_combo.currentIndexChanged.connect(self._update_readiness)
        self.expression_text.textChanged.connect(self._update_readiness)
        self.result_name.textChanged.connect(self._update_readiness)

    # -- readiness ----------------------------------------------------

    def _not_ready_reason(self) -> str | None:
        """Why the series cannot be transformed yet, or `None` when it can.

        The expression is only parsed and checked against the allowed syntax. Whether it works on the values of the
        series is known only after Preview or Apply ran it.
        """
        reason = missing_source_reason(self.current_chart, self.source_combo)
        if reason is not None:
            return reason
        expression = self.expression_text.toPlainText().strip()
        if not expression:
            return "Please enter an expression."
        is_valid, message = expression_engine.validate_expression(expression)
        return None if is_valid else message

    def _update_readiness(self) -> None:
        """Enable Preview and Apply only while the inputs are valid, and show what is missing."""
        self._show_readiness(self._not_ready_reason(), self.preview_btn, self.apply_btn)

    # -- config -------------------------------------------------------

    def _selected_source(self) -> int | None:
        return self.source_combo.currentData()

    def _make_command(self) -> TransformChartSeriesCommand | None:
        index = self._selected_source()
        if index is None or self.current_chart_id is None:
            return None
        name = self.result_name.text().strip() or None
        folder_id = self.current_chart.parent_id if self.current_chart else None
        return TransformChartSeriesCommand(
            self.app_context,
            chart_id=self.current_chart_id,
            source_index=index,
            target=self.target_combo.currentData(),
            expression=self.expression_text.toPlainText().strip(),
            result_name=name,
            folder_id=folder_id,
        )

    # -- actions -------------------------------------------------------

    @override
    def _status_output(self) -> QTextEdit:
        """The text area a status message replaces."""
        return self.preview_text

    def preview(self):
        reason = self._not_ready_reason()
        command = self._make_command() if reason is None else None
        if command is None:
            self._show_error(reason or "The series is no longer available.")
            return
        self.status_message.clear()
        try:
            df, default_name = command.run_transform()
            header_lines = [
                f"Target: {self.target_combo.currentText()}",
                f"Series: {self.source_combo.currentText()}",
                f"Result: {len(df)} points → dataset '{self.result_name.text().strip() or default_name}'",
            ]
            self.preview_text.setPlainText(format_series_result_preview(header_lines, df))
        except Exception as e:  # noqa: BLE001 -- GUI event-handler safety net -- an unexpected error here must not crash the UI
            self._show_status(StatusKind.ERROR, format_preview_error(e))

    def apply(self):
        reason = self._not_ready_reason()
        command = self._make_command() if reason is None else None
        if command is None:
            self._show_error(reason or "The series is no longer available.")
            return
        if self.app_context.get_command_executor().execute_command(command):
            self._show_status(StatusKind.SUCCESS, "Created a new dataset and added it to the chart as a series.")
        else:
            self._show_status(StatusKind.ERROR, format_apply_failure("transform"))

    def clear_inputs(self):
        self.result_name.clear()
        self.expression_text.clear()
        self.target_combo.setCurrentIndex(0)
        self.preview_text.clear()
        self.status_message.clear()
        self._update_readiness()

    # -- chart context ---------------------------------------------------

    def _auto_name(self):
        if self.source_combo.count() == 0:
            return
        target = self.target_combo.currentText()
        self.result_name.setPlaceholderText(f"{self.source_combo.currentText()} ({target} transformed)")

    def _populate_sources(self):
        has_sources, any_series_excluded = populate_series_fit_sources(self.source_combo, self.current_chart, app_context=self.app_context)
        self.source_hint.setText(
            series_source_hint(has_sources=has_sources, any_series_excluded=any_series_excluded)
        )
        self._auto_name()
        self._update_readiness()

    @override
    def setup_event_subscriptions(self):
        self.setup_chart_series_context_subscriptions()

    @override
    def _apply_theme(self):
        self._retint_source_combos()
        self._icons.retint()
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        tokens = theme_manager.get_design_tokens()

        card_bg = palette.get("card_bg", "#ffffff")
        card_border = palette.get("card_border", "#dee2e6")
        base_fg = palette.get("base_fg", "#333333")
        secondary_fg = palette.get("secondary_fg", "#666666")

        self.setStyleSheet(f"""
            ChartTransformPanel {{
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
        self.target_hint.setStyleSheet(
            f"QLabel {{ color: {secondary_fg}; background-color: transparent; }}"
        )
