from typing import override

from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from pandaplot.analysis import SIGNAL_ANALYSES, SignalAnalysisResult
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.project.dataset.apply_signal_analysis_result_command import (
    ApplySignalAnalysisResultCommand,
)
from pandaplot.commands.project.dataset.signal_analysis_command import SignalAnalysisCommand
from pandaplot.gui.components.common.busy_spinner import BusySpinner
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind, StatusMessage
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.gui.components.sidebar.signal.signal_parameter_widgets import (
    RESULTS_ADDED_REASON,
    RUN_FIRST_REASON,
    build_signal_parameter_widgets,
    connect_signal_parameter_changes,
)
from pandaplot.models.events import DatasetEvents, DatasetOperationEvents, UIEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.help.help_types import PANEL_TOPIC_SIGNAL
from pandaplot.services.theme.theme_manager import ThemeManager
from pandaplot.utils.error_messages import describe_error

STALE_RUN_MESSAGE = "Inputs changed while the analysis was running. Click Run to analyse the current settings."


class SignalPanel(SidebarPanel):
    """Sidebar panel for signal analysis."""

    ICON_NAME = "waveform"

    def __init__(
        self,
        app_context: AppContext,
        parent: QWidget | None = None,
    ):
        super().__init__(app_context=app_context, parent=parent)

        self.current_dataset: Dataset | None = None
        self.current_dataset_id: str | None = None

        self.last_result: SignalAnalysisResult | None = None
        self._last_run_params = None
        self._pending_command = None
        # Why "Add to Project" has nothing to add, besides the inputs themselves; None once a result can be added.
        self._add_blocked_reason: str | None = RUN_FIRST_REASON

        self._initialize()

    @override
    def _init_ui(self):
        self._init_panel_layout()

        self._set_title("Signal Analysis", help_topic=PANEL_TOPIC_SIGNAL)

        content_widget = QWidget()
        layout = QVBoxLayout(content_widget)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(8)

        # Analysis selector
        group = QGroupBox("Analysis")
        form = QFormLayout()

        self.analysis_combo = DropDownComboBox()

        for analysis_type, info in SIGNAL_ANALYSES.items():
            self.analysis_combo.addItem(
                info.label,
                analysis_type,
            )

        self.analysis_combo.currentIndexChanged.connect(
            self._on_analysis_changed
        )

        form.addRow("Method:", self.analysis_combo)

        self.description_label = QLabel()
        self.description_label.setWordWrap(True)

        form.addRow("", self.description_label)

        group.setLayout(form)
        layout.addWidget(group)

        # Input
        self.input_group = QGroupBox("Input")
        self.input_layout = QFormLayout()
        self.input_group.setLayout(self.input_layout)

        layout.addWidget(self.input_group)

        self.column_combo = DropDownComboBox()
        self.input_layout.addRow(
            "Signal column:",
            self.column_combo
        )

        # Parameters
        self.parameters_group = QGroupBox("Parameters")
        self.parameters_layout = QFormLayout()
        self.parameters_group.setLayout(self.parameters_layout)

        layout.addWidget(self.parameters_group)

        # Results
        results_group = QGroupBox("Results")
        results_layout = QVBoxLayout()

        self.run_btn = PButton("Run", role="secondary", on_click=self.run_analysis)

        results_layout.addWidget(self.run_btn)

        self.busy_spinner = BusySpinner()
        results_layout.addWidget(self.busy_spinner)

        self.results_text = QTextEdit()
        self.results_text.setReadOnly(True)
        self.results_text.setPlaceholderText("Run analysis to see results...")

        self.status_message = StatusMessage(self.app_context)

        results_layout.addWidget(self.status_message)
        results_layout.addWidget(self.results_text)
        results_group.setLayout(results_layout)
        layout.addWidget(results_group)

        button_layout = QHBoxLayout()

        self.add_btn = PButton(
            "Add to Project", role="primary", on_click=self.add_results_to_project, enabled=False
        )

        self.clear_btn = PButton("Clear", role="secondary", on_click=self.clear)

        button_layout.addWidget(self.add_btn)
        button_layout.addWidget(self.clear_btn)

        layout.addLayout(button_layout)

        layout.addStretch()

        self._set_content(content_widget, scrollable=True)
        self.column_combo.currentIndexChanged.connect(self._update_readiness)
        self._on_analysis_changed()

    def _on_analysis_changed(self):
        analysis_type = self.analysis_combo.currentData()

        if analysis_type is None:
            return

        info = SIGNAL_ANALYSES[analysis_type]

        self.description_label.setText(
            info.description
        )

        self._build_parameter_widgets(info)
        self.clear()

    def _build_parameter_widgets(self, info):
        while self.parameters_layout.rowCount():
            self.parameters_layout.removeRow(0)

        # reset references
        self.sampling_rate = None
        self.nfft_spin = None
        self.window_combo = None
        self.nperseg_spin = None
        self.overlap_spin = None

        self.height_spin = None
        self.distance_spin = None
        self.prominence_spin = None
        self.threshold_spin = None

        widgets = build_signal_parameter_widgets(self.parameters_layout, info)
        self._restore_form_tab_order(self.parameters_group, self.parameters_layout)

        self.sampling_rate = widgets.get("sampling_rate")
        self.nfft_spin = widgets.get("nfft")
        self.window_combo = widgets.get("window")
        self.nperseg_spin = widgets.get("nperseg")
        self.overlap_spin = widgets.get("overlap")

        self.height_spin = widgets.get("height")
        self.distance_spin = widgets.get("distance")
        self.prominence_spin = widgets.get("prominence")
        self.threshold_spin = widgets.get("threshold")

        connect_signal_parameter_changes(widgets, self._update_readiness)

    def _numeric_columns(self) -> list[str]:
        if not self.current_dataset or self.current_dataset.data is None:
            return []

        import pandas as pd

        df = self.current_dataset.data

        return [
            str(c)
            for c in df.columns
            if pd.api.types.is_numeric_dtype(df[c])
        ]

    def _refresh_columns(self, *, keep: str | None = None) -> None:
        """Rebuild the column picker from the current dataset.

        Args:
            keep: Column to keep selected if it still exists; otherwise the first column is selected.
        """
        self.column_combo.blockSignals(True)  # noqa: FBT003 - Qt method rejects keyword args
        self.column_combo.clear()
        self.column_combo.addItems(
            self._numeric_columns()
        )
        if keep and self.column_combo.findText(keep) >= 0:
            self.column_combo.setCurrentText(keep)
        self.column_combo.blockSignals(False)  # noqa: FBT003 - Qt method rejects keyword args

        self._update_readiness()

    def _not_ready_reason(self) -> str | None:
        """Why the analysis cannot run yet, or `None` when it can."""
        if not self.current_dataset_id or self.current_dataset is None:
            return "No dataset selected."
        if self.current_dataset.data is None:
            return "Dataset data is not available."
        if self.column_combo.count() == 0:
            return "This dataset has no numeric columns."
        if not self.column_combo.currentText():
            return "Please select a signal column."
        return None

    def _update_readiness(self) -> None:
        """Enable Run and Add to Project for the current inputs; neither can start while a Run/Add command is in flight.

        The panel text shows only why Run is not ready. What Add to Project waits for is on its tooltip, and the empty
        results area already asks for a run.
        """
        reason = self._not_ready_reason()
        self._show_readiness(reason, self.run_btn)
        add_reason = reason or self._add_blocked_reason
        self.add_btn.setToolTip(add_reason or "")
        self.add_btn.setEnabled(add_reason is None and self._pending_command is None)
        if self._pending_command is not None:
            self.run_btn.setEnabled(False)

    def _set_add_blocked(self, reason: str | None) -> None:
        """Record why there is no result to add (`None` when there is one) and update the buttons."""
        self._add_blocked_reason = reason
        self._update_readiness()

    def on_tab_changed(self, event_data):
        if event_data.get("tab_type") == "dataset":

            dataset_id = event_data.get("tab_id")

            self.current_dataset_id = dataset_id
            self.current_dataset = None

            if dataset_id:
                project = (
                    self.app_context
                    .get_app_state()
                    .current_project
                )

                if project:
                    item = project.find_item(dataset_id)

                    if isinstance(item, Dataset):
                        self.current_dataset = item

            self._refresh_columns()

        else:
            self.current_dataset = None
            self.current_dataset_id = None
            self._refresh_columns()

    def on_columns_changed(self, event_data: dict) -> None:
        """Rebuild the column picker after a column is added, removed or renamed, keeping the user's column."""
        if event_data.get("dataset_id") != self.current_dataset_id:
            return
        kept = self._follow_column_rename([self.column_combo.currentText()], event_data)
        self._refresh_columns(keep=kept[0])
        self._forget_last_run_if_column_changed(event_data)
        if self._column_selection_changed(kept, [self.column_combo.currentText()]):
            # The previewed column is gone, so its result no longer matches the picker.
            self.clear()

    def _forget_last_run_if_column_changed(self, event_data: dict) -> None:
        """Make Add recompute when the cached run's column was renamed or removed.

        The cached parameters and the result's name ("FFT [a]") identify the
        column by name, so after a rename or removal a different column could
        take that name and receive the cached result.
        """
        if self._last_run_params is None:
            return
        column = self._last_run_params[2]
        renamed = "old_name" in event_data and str(event_data["old_name"]) == column
        if renamed or column not in self._numeric_columns():
            self._last_run_params = None

    def on_dataset_data_changed(self, event_data):
        dataset_id = event_data.get("dataset_id") if isinstance(event_data, dict) else getattr(event_data, "dataset_id", None)
        if dataset_id is None or dataset_id == self.current_dataset_id:
            self.last_result = None
            self._last_run_params = None
            if self._numeric_columns() != [self.column_combo.itemText(i) for i in range(self.column_combo.count())]:
                # Edited cells can make a column numeric or not, and fill a dataset that had none.
                self.on_columns_changed({"dataset_id": self.current_dataset_id})
            else:
                self._update_readiness()

    def _current_analysis_type(self):
        return self.analysis_combo.currentData()

    def _get_dispatch_params(self):
        if not self.current_dataset_id:
            return None

        column_name = self.column_combo.currentText()
        if not column_name:
            return None

        parameters = {}

        if self.window_combo:
            parameters["window"] = self.window_combo.currentText()

        if self.nfft_spin:
            parameters["nfft"] = self.nfft_spin.value()

        if self.nperseg_spin:
            parameters["nperseg"] = self.nperseg_spin.value()

        if self.overlap_spin:
            parameters["overlap"] = self.overlap_spin.value()

        if self.height_spin:
            parameters["height"] = self.height_spin.value()

        if self.distance_spin:
            parameters["distance"] = self.distance_spin.value()

        if self.prominence_spin:
            parameters["prominence"] = self.prominence_spin.value()

        if self.threshold_spin:
            parameters["threshold"] = self.threshold_spin.value()

        return (
            self.current_dataset_id,
            self._current_analysis_type(),
            column_name,
            self.sampling_rate.value() if self.sampling_rate else None,
            parameters,
        )

    def _build_command(self):
        params = self._get_dispatch_params()
        if params is None:
            return None

        dataset_id, analysis_type, column_name, sampling_rate, parameters = params

        return SignalAnalysisCommand(
            app_context=self.app_context,
            source_dataset_id=dataset_id,
            analysis_type=analysis_type,
            column_name=column_name,
            sampling_rate=sampling_rate,
            parameters=parameters,
        )

    def run_analysis(self):
        # Run and "Add to Project" share one busy spinner and one
        # _pending_command slot -- letting both run at once would have
        # whichever finishes first stop the spinner and clear the other's
        # still-active reference out from under it, so treat them as mutually
        # exclusive rather than tracking two independent in-flight jobs.
        if self._pending_command is not None:
            return

        command = self._build_command()
        if command is None:
            return

        # Tab/column/method navigation stays enabled while a preview computes
        # in the background -- capture what was actually requested so a stale
        # completion (dataset, column, analysis method or its parameters
        # changed mid-flight) can be discarded instead of overwriting
        # whatever the panel now shows.
        dispatch_params = self._get_dispatch_params()

        self._pending_command = command  # keep alive until on_complete fires
        self._update_readiness()
        self.busy_spinner.start()

        def _on_complete(result, error):
            self.busy_spinner.stop()
            self._pending_command = None

            if self._get_dispatch_params() != dispatch_params:
                self.logger.info(
                    "Discarding stale signal analysis preview: dispatch parameters changed."
                )
                # Replace the previous result too: it no longer describes the current inputs.
                self.clear()
                if self._get_dispatch_params() is not None:  # there is something to re-run
                    self.results_text.setPlainText(STALE_RUN_MESSAGE)
                return

            if error is not None:
                self.last_result = None
                self._last_run_params = None
                self._set_add_blocked(RUN_FIRST_REASON)
                self._show_error(f"Analysis failed: {error}")
                return

            self.last_result = result
            self._last_run_params = dispatch_params
            try:
                self.results_text.setPlainText(self._format_result(result))
                self.status_message.clear()
                self._set_add_blocked(None)
            except Exception as e:
                self.logger.exception("Failed to display the signal analysis result")
                self.last_result = None
                self._last_run_params = None
                self._set_add_blocked(RUN_FIRST_REASON)
                self._show_error(f"Analysis failed: {describe_error(e).inline_text}")

        try:
            command.run_analysis_async(_on_complete)
        except Exception as e:  # a failed dispatch must release the busy state, or Run stays dead
            self.logger.exception("Failed to start signal analysis")
            self.busy_spinner.stop()
            self._pending_command = None
            self.last_result = None
            self._last_run_params = None
            self._set_add_blocked(RUN_FIRST_REASON)
            self._show_error(f"Analysis failed: {describe_error(e).inline_text}")


    @staticmethod
    def _format_result(result):

        lines = [
            result.analysis_name,
            "=" * 30,
            "",
            f"Rows: {len(result.data)}",
            "",
            "Columns:"
        ]

        for col in result.data.columns:
            lines.append(f"- {col}")

        if result.metadata:
            lines.append("")
            lines.append("Parameters:")

            dominant = result.metadata.get("dominant_frequencies")

            for key, value in result.metadata.items():
                if key == "dominant_frequencies":
                    continue
                lines.append(f"{key}: {value}")

            if dominant:
                lines.append("")
                lines.append("Dominant frequencies:")

                for freq, amp in dominant:
                    lines.append(
                        f"- {freq:.2f} Hz (amplitude {amp:.3f})"
                    )

        return "\n".join(lines)

    def add_results_to_project(self):
        # See the matching guard/comment in run_analysis(): Run and Add
        # share one spinner and one _pending_command slot, so they must not
        # both be in flight at once.
        if self._pending_command is not None:
            return

        current_params = self._get_dispatch_params()
        if current_params is None:
            return

        # If parameters are unchanged since the last successful Run preview,
        # commit self.last_result directly without re-computing on a background thread.
        if self.last_result is not None and self._last_run_params == current_params:
            apply_command = ApplySignalAnalysisResultCommand(
                app_context=self.app_context,
                result_name=None,
                folder_id=None,
                result=self.last_result,
            )
            executor = self.app_context.get_command_executor()
            if executor.execute_command(apply_command):
                self._set_add_blocked(RESULTS_ADDED_REASON)
                self.status_message.set_message(StatusKind.SUCCESS, "Results added to project")
            return

        command = self._build_command()
        if command is None:
            return

        # See the matching capture/comment in run_analysis(): the commit
        # itself already happened for real (the dataset was created in the
        # project regardless of what the panel shows by the time it
        # completes), but the *display* of that outcome belongs to whatever
        # dataset/column/method is now selected -- skip it if that's changed.

        self._pending_command = command
        self._update_readiness()
        self.busy_spinner.start()

        def _on_complete(result):
            self.busy_spinner.stop()
            self._pending_command = None

            if self._get_dispatch_params() != current_params:
                self.logger.info(
                    "Not displaying signal analysis commit result: dispatch parameters changed."
                )
                self._set_add_blocked(RUN_FIRST_REASON)
                return

            if result is CommandResult.SUCCESS:
                self.last_result = command.result
                self._last_run_params = current_params
                self._set_add_blocked(RESULTS_ADDED_REASON)
                self.status_message.set_message(StatusKind.SUCCESS, "Results added to project")
            else:
                self._set_add_blocked(None)  # let the user retry

        command.on_complete = _on_complete
        executor = self.app_context.get_command_executor()
        if not executor.execute_command(command):
            # Synchronous validation failure -- on_complete never fires.
            self.busy_spinner.stop()
            self._pending_command = None
            self._set_add_blocked(None)

    @override
    def _status_output(self) -> QTextEdit:
        """The text area a status message replaces."""
        return self.results_text

    def clear(self):
        if hasattr(self, "results_text"):
            self.results_text.clear()
        if hasattr(self, "status_message"):
            self.status_message.clear()

        self.last_result = None
        self._last_run_params = None
        self._set_add_blocked(RUN_FIRST_REASON)
        # Keep the spinner running while a Run/Add command is still in flight
        # (clear() also runs on every analysis-method change); its completion
        # callback stops it once _pending_command is released.
        if self._pending_command is None and hasattr(self, "busy_spinner"):
            self.busy_spinner.stop()

    @override
    def _apply_theme(self):
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        tokens = theme_manager.get_design_tokens()

        card_bg = palette.get("card_bg", "#ffffff")
        card_border = palette.get("card_border", "#dee2e6")
        base_fg = palette.get("base_fg", "#333333")

        self.setStyleSheet(f"""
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
                padding: 0 5px;
                background-color: {card_bg};
            }}
        """)

        self._apply_title_theme(base_fg, card_border)
        self.status_message.retint()

        self.results_text.setStyleSheet(f"""
            QTextEdit {{
                background-color: {card_bg};
                color: {base_fg};
                border: 1px solid {card_border};
                border-radius: 4px;
            }}
        """)

    @override
    def setup_event_subscriptions(self):
        self.subscribe_to_multiple_events([
            (UIEvents.TAB_CHANGED, self.on_tab_changed),
            (
                DatasetOperationEvents.DATASET_COLUMN_ADDED,
                self.on_columns_changed
            ),
            (
                DatasetOperationEvents.DATASET_COLUMN_REMOVED,
                self.on_columns_changed
            ),
            (DatasetOperationEvents.DATASET_COLUMN_RENAMED, self.on_columns_changed),
            (
                DatasetEvents.DATASET_DATA_CHANGED,
                self.on_dataset_data_changed
            ),
            (
                DatasetOperationEvents.DATASET_ROW_ADDED,
                self.on_dataset_data_changed
            ),
            (
                DatasetOperationEvents.DATASET_ROW_REMOVED,
                self.on_dataset_data_changed
            ),
        ])
