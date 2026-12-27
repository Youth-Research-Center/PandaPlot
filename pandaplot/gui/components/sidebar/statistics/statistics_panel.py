"""
Statistics panel: a guided side panel for running the most common statistical
hypothesis tests on dataset columns and adding the results to the project as data.
"""

import weakref
from typing import Any, override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from pandaplot.analysis import STAT_TESTS, InputMode, StatTestResult, StatTestType
from pandaplot.commands.project.dataset.statistical_test_command import StatisticalTestCommand
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.icon_label import IconLabel
from pandaplot.gui.components.common.number_input import DecimalInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind, StatusMessage
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.gui.components.sidebar.statistics.test_info_dialog import InfoDialogHelper
from pandaplot.gui.resources.themed_icons import ActionIcons, IconRole
from pandaplot.models.events import DatasetEvents, DatasetOperationEvents, UIEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.help.help_types import PANEL_TOPIC_STATISTICS
from pandaplot.services.theme.theme_manager import ThemeManager
from pandaplot.utils.error_messages import describe_error


class StatisticsPanel(SidebarPanel):
    """Side panel for guided statistical testing on dataset columns."""

    ICON_NAME = "flask"

    def __init__(self, app_context: AppContext, parent: QWidget | None = None):
        super().__init__(app_context=app_context, parent=parent)
        self.current_dataset: Dataset | None = None
        self.current_dataset_id: str | None = None
        self.last_result: StatTestResult | None = None
        # What `last_result` was calculated from (see _current_inputs), to notice when it is out of date.
        self._result_inputs: dict[str, Any] | None = None
        self._icons = ActionIcons(app_context)

        self._initialize()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    @override
    def _init_ui(self):
        self._init_panel_layout()

        self._set_title("Statistical Tests", help_topic=PANEL_TOPIC_STATISTICS)

        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(4, 4, 4, 4)
        content_layout.setSpacing(6)

        self._create_test_type_section(content_layout)
        self._create_input_section(content_layout)
        self._create_parameters_section(content_layout)
        self._create_results_section(content_layout)
        self._create_action_buttons(content_layout)

        content_layout.addStretch()
        self._set_content(content_widget, scrollable=True)

        # Populate for the initially selected test.
        self._on_test_type_changed()

    def _create_test_type_section(self, layout):
        group = QGroupBox("Test")
        group_layout = QVBoxLayout()

        form = QFormLayout()
        self.test_type_combo = DropDownComboBox()
        for test_type, info in STAT_TESTS.items():
            self.test_type_combo.addItem(info.label, test_type)
        self.test_type_combo.currentIndexChanged.connect(self._on_test_type_changed)

        # Combo + an info button that opens a learner-friendly explanation.
        selector_row = QHBoxLayout()
        selector_row.setContentsMargins(0, 0, 0, 0)
        selector_row.addWidget(self.test_type_combo, 1)
        self.info_btn = PButton("", role="secondary", icon=True, on_click=self._show_test_info)
        self._icons.bind(self.info_btn, "info")
        self.info_btn.setFixedWidth(32)
        self.info_btn.setToolTip("Learn about this test: explanation, formula and an example")
        self.info_btn.setAccessibleName("About this test")
        selector_row.addWidget(self.info_btn)
        form.addRow("Test:", selector_row)
        group_layout.addLayout(form)

        description_row = QHBoxLayout()
        description_row.setContentsMargins(0, 0, 0, 0)
        self.description_icon = IconLabel(self.app_context, "info", role=IconRole.INFO)
        self.description_label = QLabel()
        self.description_label.setWordWrap(True)
        description_row.addWidget(self.description_icon, 0, Qt.AlignmentFlag.AlignTop)
        description_row.addWidget(self.description_label, 1)
        group_layout.addLayout(description_row)

        self.assumptions_label = QLabel()
        self.assumptions_label.setWordWrap(True)
        group_layout.addWidget(self.assumptions_label)

        group.setLayout(group_layout)
        layout.addWidget(group)

    def _create_input_section(self, layout):
        self.input_group = QGroupBox("Data Selection")
        self.input_layout = QFormLayout()
        self.input_group.setLayout(self.input_layout)
        layout.addWidget(self.input_group)

    def _create_parameters_section(self, layout):
        self.parameters_group = QGroupBox("Parameters")
        self.parameters_layout = QFormLayout()
        self.parameters_group.setLayout(self.parameters_layout)
        layout.addWidget(self.parameters_group)

    def _create_results_section(self, layout):
        group = QGroupBox("Results")
        group_layout = QVBoxLayout()

        self.run_btn = PButton("Run", role="secondary", on_click=self.run_test)
        group_layout.addWidget(self.run_btn)

        self.results_text = QTextEdit()
        self.results_text.setReadOnly(True)
        self.results_text.setMinimumHeight(160)
        self.results_text.setPlaceholderText("Run a test to see results here...")
        self.status_message = StatusMessage(self.app_context)
        group_layout.addWidget(self.status_message)
        group_layout.addWidget(self.results_text)

        group.setLayout(group_layout)
        layout.addWidget(group)

    def _create_action_buttons(self, layout):
        button_layout = QHBoxLayout()

        self.add_btn = PButton(
            "Add to Project", role="primary", on_click=self.add_results_to_project, enabled=False
        )

        self.clear_btn = PButton("Clear", role="secondary", on_click=self.clear)

        button_layout.addWidget(self.add_btn)
        button_layout.addWidget(self.clear_btn)
        layout.addLayout(button_layout)

    # ------------------------------------------------------------------
    # Dynamic form building
    # ------------------------------------------------------------------

    def _current_test_type(self) -> StatTestType:
        return self.test_type_combo.currentData()

    def _show_test_info(self):
        """Open the educational dialog for the currently selected test."""
        test_type = self._current_test_type()
        if test_type is None:
            return
        dialog = InfoDialogHelper(self.app_context, STAT_TESTS[test_type], parent=self)
        dialog.exec()

    def _on_test_type_changed(self):
        test_type = self._current_test_type()
        if test_type is None:
            return
        info = STAT_TESTS[test_type]

        self.description_label.setText(info.description)
        self.assumptions_label.setText(f"Assumptions: {info.assumptions}" if info.assumptions else "")
        self._apply_hint_label_theme(self.description_label)
        self._apply_hint_label_theme(self.assumptions_label)

        self._build_input_widgets(info.input_mode)
        self._build_parameter_widgets(info)

        # Selecting a new test invalidates the previous result.
        self._drop_result()
        self._watch_input_widgets()
        self._update_readiness()

    def _build_input_widgets(self, input_mode: InputMode):
        self._clear_layout(self.input_layout)
        self.column_combos: list[QComboBox] = []
        self.group_list: QListWidget | None = None

        columns = self._numeric_columns()

        if input_mode == InputMode.ONE:
            combo = DropDownComboBox()
            combo.addItems(columns)
            self.column_combos.append(combo)
            self.input_layout.addRow("Sample column:", combo)

        elif input_mode == InputMode.TWO:
            combo_a = DropDownComboBox()
            combo_b = DropDownComboBox()
            combo_a.addItems(columns)
            combo_b.addItems(columns)
            if len(columns) >= 2:
                combo_b.setCurrentIndex(1)
            self.column_combos.extend([combo_a, combo_b])
            self.input_layout.addRow("Column A:", combo_a)
            self.input_layout.addRow("Column B:", combo_b)

        else:  # MANY
            self.group_list = QListWidget()
            self.group_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            self.group_list.addItems(columns)
            self.group_list.setMaximumHeight(140)
            # Preselect first two groups as a convenience.
            for i in range(min(2, len(columns))):
                self.group_list.item(i).setSelected(True)
            hint = QLabel("Select 2+ numeric group columns (Ctrl/Shift-click).")
            self._apply_hint_label_theme(hint)
            self.input_layout.addRow("Groups:", self.group_list)
            self.input_layout.addRow("", hint)

        self._restore_form_tab_order(self.input_group, self.input_layout)

    def _watch_input_widgets(self) -> None:
        """Follow the user's changes to the column pickers. Call once per rebuild, after the pickers have their selection."""
        for combo in self.column_combos:
            combo.currentIndexChanged.connect(self._update_readiness)
        if self.group_list is not None:
            self.group_list.itemSelectionChanged.connect(self._update_readiness)

    def _build_parameter_widgets(self, info):
        self._clear_layout(self.parameters_layout)

        # Significance level is common to every test.
        self.alpha_spin = DecimalInput()
        self.alpha_spin.setDecimals(4)
        self.alpha_spin.setRange(0.0001, 0.5)
        self.alpha_spin.setSingleStep(0.01)
        self.alpha_spin.setValue(0.05)
        self.alpha_spin.valueChanged.connect(self._update_readiness)
        self.parameters_layout.addRow("Significance (α):", self.alpha_spin)

        self.popmean_spin = None
        if info.uses_popmean:
            self.popmean_spin = DecimalInput()
            self.popmean_spin.setDecimals(6)
            self.popmean_spin.setRange(-1e12, 1e12)
            self.popmean_spin.setValue(0.0)
            self.popmean_spin.valueChanged.connect(self._update_readiness)
            self.parameters_layout.addRow("Expected mean (μ₀):", self.popmean_spin)

        self.alternative_combo = None
        if info.uses_alternative:
            self.alternative_combo = DropDownComboBox()
            self.alternative_combo.addItems(["two-sided", "less", "greater"])
            self.alternative_combo.currentIndexChanged.connect(self._update_readiness)
            self.parameters_layout.addRow("Alternative:", self.alternative_combo)

        self.equal_var_check = None
        if info.uses_equal_var:
            self.equal_var_check = QCheckBox("Assume equal variance (uncheck for Welch)")
            self.equal_var_check.setChecked(True)
            self.equal_var_check.toggled.connect(self._update_readiness)
            self.parameters_layout.addRow("", self.equal_var_check)

        self._restore_form_tab_order(self.parameters_group, self.parameters_layout)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _selected_columns(self) -> list[str]:
        info = STAT_TESTS[self._current_test_type()]
        if info.input_mode == InputMode.MANY:
            if self.group_list is None:
                return []
            return [item.text() for item in self.group_list.selectedItems()]
        return [combo.currentText() for combo in self.column_combos if combo.currentText()]

    def _not_ready_reason(self) -> str | None:
        """Why the selected test cannot run with the current inputs, or `None` when it can."""
        if not self.current_dataset_id:
            return "No dataset selected."
        input_mode = STAT_TESTS[self._current_test_type()].input_mode
        columns = self._selected_columns()
        if input_mode == InputMode.MANY and len(columns) < 2:
            return "Please select at least 2 group columns."
        if input_mode == InputMode.TWO and (len(columns) < 2 or columns[0] == columns[1]):
            return "Please select two different columns."
        if input_mode == InputMode.ONE and not columns:
            return "Please select a column."
        return None

    def _comparable_columns(self, columns: list[str]) -> list[str]:
        """`columns` in the order that matters for the selected test: groups have none, columns A and B do."""
        return sorted(columns) if self.group_list is not None else list(columns)

    def _current_inputs(self) -> dict[str, Any]:
        """Everything the test result depends on, for comparison with the inputs of the last run.

        The dataset object is part of it, because a reloaded project or an undone delete brings back the same ID.
        """
        return {
            "dataset_id": self.current_dataset_id,
            "dataset": weakref.ref(self.current_dataset) if self.current_dataset is not None else None,
            "test_type": self._current_test_type(),
            "columns": self._comparable_columns(self._selected_columns()),
            "alpha": self.alpha_spin.value(),
            "popmean": self.popmean_spin.value() if self.popmean_spin else None,
            "alternative": self.alternative_combo.currentText() if self.alternative_combo else None,
            "equal_var": self.equal_var_check.isChecked() if self.equal_var_check else None,
        }

    def _drop_result(self) -> None:
        """Forget the last result and remove its report, which no longer describes the inputs."""
        self.last_result = None
        self._result_inputs = None
        self.results_text.clear()

    def _update_readiness(self) -> None:
        """Enable Run for valid inputs, and Add to Project once a test has also been run."""
        # Without a dataset (another kind of tab is active) nothing replaced the inputs, so the result waits for the way back.
        if self.last_result is not None and self.current_dataset_id is not None and self._current_inputs() != self._result_inputs:
            self._drop_result()
        reason = self._not_ready_reason()
        self._show_readiness(reason, self.run_btn, self.add_btn)
        if reason is None and self.last_result is None:
            self.add_btn.setEnabled(False)
            self.add_btn.setToolTip("Run the test first.")

    def _build_command(self) -> StatisticalTestCommand | None:
        """The command for the current inputs, or `None` after showing why they are not ready."""
        reason = self._not_ready_reason()
        if reason is not None:
            self._show_error(reason)
            return None
        assert self.current_dataset_id is not None, "_not_ready_reason() reports a missing dataset"

        return StatisticalTestCommand(
            app_context=self.app_context,
            source_dataset_id=self.current_dataset_id,
            test_type=self._current_test_type(),
            column_names=self._selected_columns(),
            alpha=self.alpha_spin.value(),
            alternative=self.alternative_combo.currentText() if self.alternative_combo else "two-sided",
            popmean=self.popmean_spin.value() if self.popmean_spin else 0.0,
            equal_var=self.equal_var_check.isChecked() if self.equal_var_check else True,
        )

    @override
    def _status_output(self) -> QTextEdit:
        """The text area a status message replaces."""
        return self.results_text

    def run_test(self):
        """Run the selected test and preview results (without adding to project)."""
        command = self._build_command()
        if command is None:
            return
        try:
            result = command.run_test()
        except Exception as e:
            self.logger.exception("Statistical test failed")
            self._drop_result()
            self._update_readiness()
            self._show_status(StatusKind.ERROR, f"Test failed: {describe_error(e).inline_text}")
            return

        self.last_result = result
        self._result_inputs = self._current_inputs()
        self.status_message.clear()
        self._update_readiness()
        self.results_text.setPlainText(self._format_result(result))

    def add_results_to_project(self):
        """Run the test through the command executor and add results as a dataset."""
        command = self._build_command()
        if command is None:
            return
        executed = self.app_context.get_command_executor().execute_command(command)
        if executed and command.result_dataset_id:
            self.last_result = command.result
            self._result_inputs = self._current_inputs()
            name = command.result.result_name() if command.result else "results"
            self.results_text.setPlainText(self._format_result(command.result) if command.result else "")
            self.status_message.set_message(StatusKind.SUCCESS, f"Results added to project as dataset: '{name}'")
        else:
            self._show_status(StatusKind.ERROR, "Failed to add results. Please check your selection.")

    def clear(self):
        self._drop_result()
        self.status_message.clear()
        self._update_readiness()

    @staticmethod
    def _format_result(result: StatTestResult) -> str:
        lines = [f"{result.test_name}", "=" * 32]
        for metric, value in result.rows:
            if metric == "Conclusion":
                continue
            lines.append(f"{metric}: {value}")
        if result.conclusion:
            lines.append("")
            lines.append(result.conclusion)
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Dataset context handling
    # ------------------------------------------------------------------

    def _numeric_columns(self) -> list[str]:
        if not self.current_dataset or self.current_dataset.data is None:
            return []
        import pandas as pd

        df = self.current_dataset.data
        return [str(c) for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]

    def _refresh_inputs(self, *, keep: list[str] | None = None) -> None:
        """Rebuild the input widgets against the current dataset's columns.

        Args:
            keep: Columns to reselect where they still exist. A column picker whose kept column is gone keeps
                its default; in group mode the default groups stay selected when none of the kept groups exist.
        """
        test_type = self._current_test_type()
        if test_type is None:
            return
        self._build_input_widgets(STAT_TESTS[test_type].input_mode)
        if keep:
            self._reselect_columns(keep)
        self._watch_input_widgets()
        self._update_readiness()

    def _reselect_columns(self, keep: list[str]) -> None:
        """Select the columns of `keep` that the pickers still offer."""
        if self.group_list is not None:
            rows = [self.group_list.item(i) for i in range(self.group_list.count())]
            if any(item.text() in keep for item in rows):
                for item in rows:
                    item.setSelected(item.text() in keep)
        else:
            for combo, name in zip(self.column_combos, keep, strict=False):
                if combo.findText(name) >= 0:
                    combo.setCurrentText(name)

    def update_context(self, tab_widget):
        """Update panel context from the active tab (called by sidebar wiring)."""
        self.current_dataset = getattr(tab_widget, "dataset", None) or None
        self.current_dataset_id = self.current_dataset.id if self.current_dataset is not None else None
        self._refresh_inputs()

    @override
    def setup_event_subscriptions(self):
        self.subscribe_to_multiple_events([
            (UIEvents.TAB_CHANGED, self.on_tab_changed),
            (DatasetOperationEvents.DATASET_COLUMN_ADDED, self.on_columns_changed),
            (DatasetOperationEvents.DATASET_COLUMN_REMOVED, self.on_columns_changed),
            (DatasetOperationEvents.DATASET_COLUMN_RENAMED, self.on_columns_changed),
            (DatasetEvents.DATASET_DATA_CHANGED, self.on_dataset_data_changed),
            (DatasetOperationEvents.DATASET_ROW_ADDED, self.on_dataset_data_changed),
            (DatasetOperationEvents.DATASET_ROW_REMOVED, self.on_dataset_data_changed),
        ])

    def on_tab_changed(self, event_data):
        if event_data.get("tab_type") == "dataset":
            dataset_id = event_data.get("tab_id")
            self.current_dataset_id = dataset_id
            self.current_dataset = None
            if dataset_id:
                project = self.app_context.get_app_state().current_project
                if project:
                    item = project.find_item(dataset_id)
                    if isinstance(item, Dataset):
                        self.current_dataset = item
            self._refresh_inputs()
        else:
            self.current_dataset = None
            self.current_dataset_id = None
            self._refresh_inputs()

    def on_columns_changed(self, event_data: dict) -> None:
        """Rebuild the pickers after a column is added, removed or renamed, keeping the user's columns."""
        if event_data.get("dataset_id") != self.current_dataset_id:
            return
        if self._result_inputs is not None:
            self._result_inputs["columns"] = self._comparable_columns(
                self._follow_column_rename(self._result_inputs["columns"], event_data)
            )
        kept = self._follow_column_rename(self._selected_columns(), event_data)
        self._refresh_inputs(keep=kept)
        if self._column_selection_changed(kept, self._selected_columns()):
            # A tested column is gone, so the shown result no longer matches the pickers.
            self.clear()

    def on_dataset_data_changed(self, event_data: dict) -> None:
        """Remove a result that was calculated from values that have changed since."""
        if self._result_inputs is not None and event_data.get("dataset_id") == self._result_inputs["dataset_id"]:
            self._drop_result()
            self._update_readiness()

    # ------------------------------------------------------------------
    # Helpers / theming
    # ------------------------------------------------------------------

    @staticmethod
    def _clear_layout(layout: QFormLayout):
        while layout.rowCount():
            layout.removeRow(0)

    def _apply_hint_label_theme(self, label: QLabel):
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        secondary_fg = palette.get("secondary_fg", "#666666")
        label.setStyleSheet(f"QLabel {{ color: {secondary_fg}; font-style: italic; background-color: transparent; }}")

    @override
    def _apply_theme(self):
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        tokens = theme_manager.get_design_tokens()

        card_bg = palette.get("card_bg", "#ffffff")
        card_border = palette.get("card_border", "#dee2e6")
        base_fg = palette.get("base_fg", "#333333")

        self.setStyleSheet(f"""
            StatisticsPanel {{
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
        self._icons.retint()
        self.description_icon.retint()
        self.status_message.retint()
