"""
Descriptive statistics panel: a guided side panel for computing summary
statistics (mean, standard deviation, quartiles, etc.) for dataset columns,
previewing a report, and adding the results to the project as data.
"""

import weakref
from typing import Any, override

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from pandaplot.analysis import DescriptiveStatsResult
from pandaplot.commands.project.dataset.descriptive_stats_command import DescriptiveStatsCommand
from pandaplot.gui.components.common.number_input import IntegerInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind, StatusMessage
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.models.events import DatasetEvents, DatasetOperationEvents, UIEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.help.help_types import PANEL_TOPIC_DESCRIPTIVE
from pandaplot.services.theme.theme_manager import ThemeManager
from pandaplot.utils.error_messages import describe_error


class DescriptiveStatsPanel(SidebarPanel):
    """Side panel for computing descriptive statistics on dataset columns."""

    ICON_NAME = "table"

    def __init__(self, app_context: AppContext, parent: QWidget | None = None):
        super().__init__(app_context=app_context, parent=parent)
        self.current_dataset: Dataset | None = None
        self.current_dataset_id: str | None = None
        self.last_result: DescriptiveStatsResult | None = None
        # What `last_result` was calculated from (see _current_inputs), to notice when it is out of date.
        self._result_inputs: dict[str, Any] | None = None

        self._initialize()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    @override
    def _init_ui(self):
        self._init_panel_layout()

        self._set_title("Descriptive Statistics", help_topic=PANEL_TOPIC_DESCRIPTIVE)

        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(4, 4, 4, 4)
        content_layout.setSpacing(6)

        self._create_input_section(content_layout)
        self._create_options_section(content_layout)
        self._create_results_section(content_layout)
        self._create_action_buttons(content_layout)

        content_layout.addStretch()
        self._set_content(content_widget, scrollable=True)

        self.column_list.itemSelectionChanged.connect(self._update_readiness)
        self.digits_spin.valueChanged.connect(self._update_readiness)
        self.report_check.toggled.connect(self._update_readiness)
        self._update_readiness()

    def _create_input_section(self, layout):
        group = QGroupBox("Columns")
        group_layout = QVBoxLayout()

        self.column_list = QListWidget()
        self.column_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.column_list.setMaximumHeight(160)
        group_layout.addWidget(self.column_list)

        hint = QLabel("Select one or more numeric columns (Ctrl/Shift-click).")
        hint.setWordWrap(True)
        self._apply_hint_label_theme(hint)
        group_layout.addWidget(hint)

        self.select_all_btn = PButton(
            "Select all", role="secondary", on_click=self.column_list.selectAll
        )
        group_layout.addWidget(self.select_all_btn)

        group.setLayout(group_layout)
        layout.addWidget(group)

    def _create_options_section(self, layout):
        group = QGroupBox("Options")
        group_layout = QVBoxLayout()

        digits_row = QHBoxLayout()
        digits_row.addWidget(QLabel("Significant digits:"))
        self.digits_spin = IntegerInput()
        self.digits_spin.setRange(1, 12)
        self.digits_spin.setValue(6)
        digits_row.addWidget(self.digits_spin)
        digits_row.addStretch()
        group_layout.addLayout(digits_row)

        self.report_check = QCheckBox("Also add a written report (note)")
        self.report_check.setChecked(True)
        group_layout.addWidget(self.report_check)

        group.setLayout(group_layout)
        layout.addWidget(group)

    def _create_results_section(self, layout):
        group = QGroupBox("Results")
        group_layout = QVBoxLayout()

        self.run_btn = PButton("Compute", role="secondary", on_click=self.compute)
        group_layout.addWidget(self.run_btn)

        self.results_text = QTextEdit()
        self.results_text.setReadOnly(True)
        self.results_text.setMinimumHeight(180)
        self.results_text.setPlaceholderText("Compute statistics to see a preview here...")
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
    # Actions
    # ------------------------------------------------------------------

    def _selected_columns(self) -> list[str]:
        return [item.text() for item in self.column_list.selectedItems()]

    def _not_ready_reason(self) -> str | None:
        """Why the statistics cannot be computed with the current inputs, or `None` when they can."""
        if not self.current_dataset_id:
            return "No dataset selected."
        if not self._selected_columns():
            return "Please select at least one column."
        return None

    @staticmethod
    def _comparable_columns(columns: list[str]) -> list[str]:
        """`columns` in one order, because the order of selecting them makes no difference."""
        return sorted(columns)

    def _current_inputs(self) -> dict[str, Any]:
        """Everything the preview depends on, for comparison with the inputs of the last computation.

        The dataset object is part of it, because a reloaded project or an undone delete brings back the same ID. Whether
        a report note is added too does not change the statistics, so it is left out.
        """
        return {
            "dataset_id": self.current_dataset_id,
            "dataset": weakref.ref(self.current_dataset) if self.current_dataset is not None else None,
            "columns": self._comparable_columns(self._selected_columns()),
            "digits": self.digits_spin.value(),
        }

    def _drop_result(self) -> None:
        """Forget the last result and remove its report, which no longer describes the inputs."""
        self.last_result = None
        self._result_inputs = None
        self.results_text.clear()

    def _update_readiness(self) -> None:
        """Enable Compute for valid inputs, and Add to Project once statistics have also been computed."""
        # Without a dataset (another kind of tab is active) nothing replaced the inputs, so the result waits for the way back.
        if self.last_result is not None and self.current_dataset_id is not None and self._current_inputs() != self._result_inputs:
            self._drop_result()
        reason = self._not_ready_reason()
        self._show_readiness(reason, self.run_btn, self.add_btn)
        if reason is None and self.last_result is None:
            self.add_btn.setEnabled(False)
            self.add_btn.setToolTip("Compute the statistics first.")

    def _build_command(self) -> DescriptiveStatsCommand | None:
        """The command for the current inputs, or `None` after showing why they are not ready."""
        reason = self._not_ready_reason()
        if reason is not None:
            self._show_error(reason)
            return None
        assert self.current_dataset_id is not None, "_not_ready_reason() reports a missing dataset"

        return DescriptiveStatsCommand(
            app_context=self.app_context,
            source_dataset_id=self.current_dataset_id,
            column_names=self._selected_columns(),
            digits=self.digits_spin.value(),
            include_report=self.report_check.isChecked(),
        )

    @override
    def _status_output(self) -> QTextEdit:
        """The text area a status message replaces."""
        return self.results_text

    def compute(self):
        """Compute statistics and preview them (without adding to the project)."""
        command = self._build_command()
        if command is None:
            return
        try:
            result = command.compute()
        except Exception as e:
            self.logger.exception("Descriptive statistics failed")
            self._drop_result()
            self._update_readiness()
            self._show_status(StatusKind.ERROR, f"Computation failed: {describe_error(e).inline_text}")
            return

        self.last_result = result
        self._result_inputs = self._current_inputs()
        self.status_message.clear()
        self._update_readiness()
        self.results_text.setPlainText(result.report())

    def add_results_to_project(self):
        """Run the command through the executor, adding a dataset (+ report note)."""
        command = self._build_command()
        if command is None:
            return
        executed = self.app_context.get_command_executor().execute_command(command)
        if executed and command.result_dataset_id:
            self.last_result = command.result
            self._result_inputs = self._current_inputs()
            name = command.result.result_name() if command.result else "results"
            report = command.result.report() if command.result else ""
            self.results_text.setPlainText(report)
            self.status_message.set_message(StatusKind.SUCCESS, f"Results added to project as dataset: '{name}'")
        else:
            self._show_status(StatusKind.ERROR, "Failed to add results. Please check your selection.")

    def clear(self):
        self._drop_result()
        self.status_message.clear()
        self._update_readiness()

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
        """Rebuild the column list against the current dataset's columns.

        Args:
            keep: Columns to reselect; defaults to the current selection. All columns are selected when none are kept.
        """
        selected = set(self._selected_columns() if keep is None else keep)
        # Judge only the finished list: a half-rebuilt one would replace a success message with "select a column".
        with QSignalBlocker(self.column_list):
            self.column_list.clear()
            self.column_list.addItems(self._numeric_columns())
            # Preserve selection where possible; otherwise select all as a default.
            if selected:
                for i in range(self.column_list.count()):
                    item = self.column_list.item(i)
                    if item.text() in selected:
                        item.setSelected(True)
            else:
                self.column_list.selectAll()
        self._update_readiness()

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
        """Rebuild the column list after a column is added, removed or renamed, keeping the user's columns."""
        if event_data.get("dataset_id") != self.current_dataset_id:
            return
        if self._result_inputs is not None:
            self._result_inputs["columns"] = self._comparable_columns(
                self._follow_column_rename(self._result_inputs["columns"], event_data)
            )
        kept = self._follow_column_rename(self._selected_columns(), event_data)
        self._refresh_inputs(keep=kept)
        if self._column_selection_changed(kept, self._selected_columns()):
            # A computed column is gone (or an empty selection became select-all),
            # so the shown result no longer matches the selection.
            self.clear()

    def on_dataset_data_changed(self, event_data: dict) -> None:
        """Remove a result that was calculated from values that have changed since."""
        if self._result_inputs is not None and event_data.get("dataset_id") == self._result_inputs["dataset_id"]:
            self._drop_result()
            self._update_readiness()

    # ------------------------------------------------------------------
    # Helpers / theming
    # ------------------------------------------------------------------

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
            DescriptiveStatsPanel {{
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
