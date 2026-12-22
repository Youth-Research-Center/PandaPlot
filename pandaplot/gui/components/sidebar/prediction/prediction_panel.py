"""
Prediction panel: a guided side panel that forecasts a numeric dataset column
against an X column (time or another evenly growing measurement), shows
whether there is enough data for each model before anything runs, compares
the models on the last part of the data, and adds the forecast to the project
as a new dataset.
"""

from collections.abc import Hashable
from typing import override

import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from pandaplot.analysis import (
    FORECAST_MODELS,
    DataAssessment,
    ForecastModel,
    PredictionConfig,
    PredictionEngine,
    PredictionResult,
    SufficiencyLevel,
)
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.project.dataset.apply_analysis_dataset_result_command import ApplyAnalysisDatasetResultCommand
from pandaplot.commands.project.dataset.prediction_command import PredictionCommand
from pandaplot.gui.components.common.busy_spinner import BusySpinner
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.icon_label import IconLabel
from pandaplot.gui.components.common.number_input import IntegerInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind, StatusMessage
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.gui.resources.themed_icons import IconRole
from pandaplot.models.events import DatasetEvents, ProjectEvents, UIEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.help.content.panel_defaults import (
    FORECAST_DEGREE,
    FORECAST_LAGS,
    FORECAST_SEASON_LENGTH,
    FORECAST_STEPS,
    FORECAST_TEST_PERCENT,
    SpinRange,
)
from pandaplot.services.help.help_types import PANEL_TOPIC_PREDICTION
from pandaplot.services.theme.theme_manager import ThemeManager

COMPARE_ALL_LABEL = "Compare all models (recommended)"
STALE_RUN_MESSAGE = "The inputs changed while the forecast was running. Click Run to forecast with the current settings."
DATA_CHANGED_MESSAGE = "The data or settings changed since the last run. Click Run to forecast again."
RUNNING_MESSAGE = "Fitting and comparing the models..."
_PREVIEW_STEPS = 5

_LEVEL_WORDS: dict[SufficiencyLevel, str] = {
    SufficiencyLevel.OK: "OK",
    SufficiencyLevel.WARNING: "Warning",
    SufficiencyLevel.BLOCKED: "Not available",
}


class _Nothing:
    """Marks "no column": unlike None, which is a valid column label."""

    def __repr__(self) -> str:
        return "<no column>"


_NOTHING = _Nothing()


def _format_number(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.4g}"


def _format_x(value: object) -> str:
    """Show a date without a midnight time of day."""
    if isinstance(value, pd.Timestamp) and value == value.normalize():
        return value.strftime("%Y-%m-%d")
    return str(value)


class PredictionPanel(SidebarPanel):
    """Side panel for forecasting a dataset column."""

    ICON_NAME = "trend-up"

    def __init__(self, app_context: AppContext, parent: QWidget | None = None):
        super().__init__(app_context=app_context, parent=parent)
        # Only the ID is kept: undoing a delete rebuilds the Dataset object, so the live
        # dataset is looked up again whenever it is needed (see `current_dataset`).
        self.current_dataset_id: str | None = None
        self.last_result: PredictionResult | None = None
        self._last_run_key: tuple | None = None
        self._pending_command: PredictionCommand | None = None
        self._assessment: DataAssessment | None = None
        # Python-side copies of what the combos show: raw column labels (which can be None,
        # numbers or tuples) and model tuples would not survive a round trip through Qt item data.
        self._model_choices: list[tuple[ForecastModel, ...]] = []
        self._x_labels: list[Hashable] = []
        self._y_labels: list[Hashable] = []
        # Bumped when the dataset's data changes or a project is opened or closed, so a
        # forecast of the old data never counts as the forecast of the current one.
        self._data_generation = 0

        self._initialize()

    @property
    def current_dataset(self) -> Dataset | None:
        """The live dataset of the current dataset tab, or None."""
        return self._find_dataset(self.current_dataset_id)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    @override
    def _init_ui(self):
        self._init_panel_layout()
        self._set_title("Prediction", help_topic=PANEL_TOPIC_PREDICTION)

        content_widget = QWidget()
        layout = QVBoxLayout(content_widget)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        self._create_data_section(layout)
        self._create_model_section(layout)
        self._create_settings_section(layout)
        self._create_check_section(layout)
        self._create_results_section(layout)
        self._create_action_buttons(layout)

        layout.addStretch()
        self._set_content(content_widget, scrollable=True)

        self._on_model_changed()

    def _create_data_section(self, layout: QVBoxLayout) -> None:
        group = QGroupBox("Data")
        form = QFormLayout()
        self.x_combo = DropDownComboBox()
        self.x_combo.setToolTip("Time, date or another value that grows in even steps")
        self.y_combo = DropDownComboBox()
        form.addRow("X (time):", self.x_combo)
        form.addRow("Forecast:", self.y_combo)
        self.x_combo.currentIndexChanged.connect(self._on_inputs_changed)
        self.y_combo.currentIndexChanged.connect(self._on_inputs_changed)
        group.setLayout(form)
        layout.addWidget(group)

    def _create_model_section(self, layout: QVBoxLayout) -> None:
        group = QGroupBox("Model")
        group_layout = QVBoxLayout()
        form = QFormLayout()
        self.model_combo = DropDownComboBox()
        self._model_choices = [tuple(FORECAST_MODELS)] + [(model,) for model in FORECAST_MODELS]
        self.model_combo.addItem(COMPARE_ALL_LABEL)
        for info in FORECAST_MODELS.values():
            self.model_combo.addItem(info.label)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        form.addRow("Model:", self.model_combo)
        group_layout.addLayout(form)

        description_row = QHBoxLayout()
        description_row.setContentsMargins(0, 0, 0, 0)
        self.description_icon = IconLabel(self.app_context, "info", role=IconRole.INFO)
        self.description_label = QLabel()
        self.description_label.setWordWrap(True)
        description_row.addWidget(self.description_icon, 0, Qt.AlignmentFlag.AlignTop)
        description_row.addWidget(self.description_label, 1)
        group_layout.addLayout(description_row)

        group.setLayout(group_layout)
        layout.addWidget(group)

    def _create_settings_section(self, layout: QVBoxLayout) -> None:
        group = QGroupBox("Settings")
        self.settings_layout = QFormLayout()
        self.steps_input = self._integer_input(FORECAST_STEPS, "How many steps past the last X value to forecast")
        self.test_percent_input = self._integer_input(
            FORECAST_TEST_PERCENT, "Share of the points, at the end, kept aside to check the models"
        )
        self.test_percent_input.setSuffix(" %")
        self.degree_input = self._integer_input(FORECAST_DEGREE, "1 is a straight line; higher degrees bend the curve")
        self.season_input = self._integer_input(
            FORECAST_SEASON_LENGTH, "Steps in one repeating cycle, for example 12 for monthly data; 0 for none"
        )
        self.season_input.setSpecialValueText("None")
        self.lags_input = self._integer_input(FORECAST_LAGS, "How many previous values the machine-learning models learn from")

        self.settings_layout.addRow("Steps ahead:", self.steps_input)
        self.settings_layout.addRow("Check on last:", self.test_percent_input)
        self.settings_layout.addRow("Trend degree:", self.degree_input)
        self.settings_layout.addRow("Season length:", self.season_input)
        self.settings_layout.addRow("Lags:", self.lags_input)
        group.setLayout(self.settings_layout)
        layout.addWidget(group)

    def _integer_input(self, spin_range: SpinRange, description: str) -> IntegerInput:
        """A whole-number field; its accessible name comes from its form label."""
        widget = IntegerInput()
        widget.setRange(spin_range.minimum, spin_range.maximum)
        widget.setValue(spin_range.default)
        widget.setAccessibleDescription(description)
        widget.setToolTip(description)
        widget.valueChanged.connect(self._on_inputs_changed)
        return widget

    def _create_check_section(self, layout: QVBoxLayout) -> None:
        group = QGroupBox("Data Check")
        group_layout = QVBoxLayout()
        self.check_status = StatusMessage(self.app_context)
        self.check_label = QLabel()
        self.check_label.setWordWrap(True)
        self.check_label.setTextFormat(Qt.TextFormat.PlainText)
        self.check_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        group_layout.addWidget(self.check_status)
        group_layout.addWidget(self.check_label)
        group.setLayout(group_layout)
        layout.addWidget(group)

    def _create_results_section(self, layout: QVBoxLayout) -> None:
        group = QGroupBox("Results")
        group_layout = QVBoxLayout()

        run_row = QHBoxLayout()
        self.run_btn = PButton("Run", role="secondary", on_click=self.run_forecast)
        self.run_btn.setAccessibleDescription("Compare the models on the data and forecast with the best one")
        self.busy_spinner = BusySpinner()
        run_row.addWidget(self.run_btn, 1)
        run_row.addWidget(self.busy_spinner)
        group_layout.addLayout(run_row)

        self.status_message = StatusMessage(self.app_context)
        self.results_text = QTextEdit()
        self.results_text.setReadOnly(True)
        self.results_text.setMinimumHeight(200)
        self.results_text.setPlaceholderText("Run a forecast to see the model comparison and the forecast here...")
        group_layout.addWidget(self.status_message)
        group_layout.addWidget(self.results_text)

        group.setLayout(group_layout)
        layout.addWidget(group)

    def _create_action_buttons(self, layout: QVBoxLayout) -> None:
        button_layout = QHBoxLayout()
        self.add_btn = PButton("Add to Project", role="primary", on_click=self.add_results_to_project, enabled=False)
        self.add_btn.setAccessibleDescription("Save the forecast shown above as a new dataset")
        self.clear_btn = PButton("Clear", role="secondary", on_click=self.clear)
        button_layout.addWidget(self.add_btn)
        button_layout.addWidget(self.clear_btn)
        layout.addLayout(button_layout)

    # ------------------------------------------------------------------
    # Inputs
    # ------------------------------------------------------------------

    def _selected_models(self) -> tuple[ForecastModel, ...]:
        index = self.model_combo.currentIndex()
        return self._model_choices[index] if 0 <= index < len(self._model_choices) else tuple(FORECAST_MODELS)

    def _on_model_changed(self, _index: int = 0) -> None:
        models = self._selected_models()
        if len(models) == 1:
            self.description_label.setText(FORECAST_MODELS[models[0]].description)
        else:
            self.description_label.setText(
                "Checks every model that has enough data on the last part of the series and forecasts with the one "
                "that made the smallest error there."
            )
        self._apply_hint_label_theme(self.description_label)
        infos = [FORECAST_MODELS[model] for model in models]
        self.settings_layout.setRowVisible(self.degree_input, any(info.uses_degree for info in infos))
        self.settings_layout.setRowVisible(self.season_input, any(info.uses_season for info in infos))
        self.settings_layout.setRowVisible(self.lags_input, any(info.uses_lags for info in infos))
        self._on_inputs_changed()

    def _on_inputs_changed(self, *_args: object) -> None:
        """Re-run the data check; a shown forecast no longer matches once an input changes."""
        self._refresh_check()
        if self.last_result is not None and self._last_run_key != self._run_key():
            self._forget_result(DATA_CHANGED_MESSAGE)
        self._update_buttons()

    def _build_config(self) -> PredictionConfig:
        season = self.season_input.value()
        return PredictionConfig(
            models=self._selected_models(),
            horizon=self.steps_input.value(),
            test_fraction=self.test_percent_input.value() / 100.0,
            degree=self.degree_input.value(),
            season_length=season if season >= 2 else 0,
            n_lags=self.lags_input.value(),
        )

    def _selected_columns(self) -> tuple[Hashable, Hashable] | None:
        x_index, y_index = self.x_combo.currentIndex(), self.y_combo.currentIndex()
        if not (0 <= x_index < len(self._x_labels) and 0 <= y_index < len(self._y_labels)):
            return None
        return self._x_labels[x_index], self._y_labels[y_index]

    def _run_key(self) -> tuple | None:
        """Everything a forecast depends on; a result is shown only while this is unchanged."""
        columns = self._selected_columns()
        if self.current_dataset_id is None or columns is None:
            return None
        return (self.current_dataset_id, columns, self._build_config(), self._data_generation)

    def _assess(self) -> DataAssessment | None:
        columns = self._selected_columns()
        dataset = self.current_dataset
        if dataset is None or dataset.data is None or columns is None:
            return None
        data = dataset.data
        x_label, y_label = columns
        if x_label not in data.columns or y_label not in data.columns:
            return None
        x, y = data[x_label], data[y_label]
        if not isinstance(x, pd.Series) or not isinstance(y, pd.Series):
            return None
        return PredictionEngine.assess(x, y, self._build_config())

    def _refresh_check(self) -> None:
        assessment = self._assess()
        self._assessment = assessment
        if assessment is None:
            self.check_status.clear()
            self.check_label.setText("Open a dataset with a numeric column to forecast.")
            return

        models = self._selected_models()
        lines = [
            f"{assessment.n_points} usable points of {assessment.n_rows} rows. X step: {assessment.step_description}.",
        ]
        if assessment.n_points:
            lines.append(f"The models learn from {assessment.n_train} points and are checked on the last {assessment.n_test}.")
        lines.append("")
        for model in models:
            check = assessment.check_for(model)
            line = f"{FORECAST_MODELS[model].label}: {_LEVEL_WORDS[check.level]}"
            lines.append(f"{line}. {check.message}" if check.message else line)
        self.check_label.setText("\n".join(lines))

        usable = assessment.usable_models(models)
        if assessment.issues:
            self.check_status.set_message(StatusKind.ERROR, " ".join(assessment.issues))
        elif not usable:
            self.check_status.set_message(StatusKind.ERROR, "None of the chosen models can run on this data.")
        elif assessment.warnings or any(assessment.check_for(model).level is SufficiencyLevel.WARNING for model in usable):
            caveats = " ".join(assessment.warnings) or "Some models have only just enough data."
            self.check_status.set_message(StatusKind.WARNING, caveats)
        else:
            self.check_status.set_message(StatusKind.SUCCESS, "There is enough data for a forecast.")

    def _can_run(self) -> bool:
        return (
            self._pending_command is None
            and self._assessment is not None
            and bool(self._assessment.usable_models(self._selected_models()))
        )

    def _update_buttons(self) -> None:
        self.run_btn.setEnabled(self._can_run())
        self.add_btn.setEnabled(
            self._pending_command is None and self.last_result is not None and self._last_run_key == self._run_key()
        )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    @override
    def _status_output(self) -> QTextEdit:
        """The text area a status message replaces."""
        return self.results_text

    def run_forecast(self) -> None:
        """Compare the models and forecast on a background thread, without changing the project."""
        if self._pending_command is not None:
            return
        key = self._run_key()
        columns = self._selected_columns()
        if key is None or columns is None or self.current_dataset_id is None:
            self._show_error("Open a dataset and choose an X column and a column to forecast.")
            return
        if not self._can_run():
            self._show_error(self.check_status.message() or "There is not enough data for a forecast.")
            return

        command = PredictionCommand(
            self.app_context, self.current_dataset_id, x_column=columns[0], y_column=columns[1], config=key[2],
        )

        def _on_complete(result: CommandResult) -> None:
            self.busy_spinner.stop()
            self._pending_command = None
            if self._run_key() != key:
                self.logger.info("Discarding a forecast whose inputs changed while it ran")
                self._forget_result(STALE_RUN_MESSAGE)
                self._update_buttons()
                return
            if result is CommandResult.SUCCESS and command.result is not None:
                self._show_result(command.result, key)
            else:
                self._forget_result()
                self._show_error(f"Forecast failed: {command.error or 'unknown error'}")
            self._update_buttons()

        command.on_complete = _on_complete
        self._pending_command = command
        self.last_result = None
        self._last_run_key = None
        self.busy_spinner.start()
        self._show_status(StatusKind.INFO, RUNNING_MESSAGE)
        self._update_buttons()

        # CommandExecutor catches and logs exceptions from execute() and reports them as False.
        dispatched = self.app_context.get_command_executor().execute_command(command)
        if not dispatched and self._pending_command is command:
            # Failed before dispatch: on_complete will never fire.
            self.busy_spinner.stop()
            self._pending_command = None
            self._show_error(f"Forecast failed: {command.error or 'the forecast could not start'}")
            self._update_buttons()

    def _show_result(self, result: PredictionResult, key: tuple) -> None:
        self.last_result = result
        self._last_run_key = key
        self.results_text.setPlainText(self._format_result(result))
        best = result.evaluations[0]
        if best.mase is not None and best.mase >= 1.0:
            self.status_message.set_message(
                StatusKind.WARNING,
                "Even the best model did not forecast the checked points better than repeating the previous value. "
                "Treat this forecast with caution.",
            )
        else:
            self.status_message.set_message(StatusKind.SUCCESS, "Forecast ready. Click Add to Project to save it as a dataset.")

    def add_results_to_project(self) -> None:
        """Add the forecast shown in the panel to the project as a new dataset (undoable)."""
        if self._pending_command is not None:
            return
        if self.last_result is None or self._last_run_key != self._run_key():
            self._forget_result(DATA_CHANGED_MESSAGE)
            self._update_buttons()
            return
        dataset = self.current_dataset
        folder_id = dataset.parent_id if dataset is not None else None
        command = ApplyAnalysisDatasetResultCommand(
            self.app_context, self.last_result.result_name(), self.last_result.to_dataframe(), folder_id=folder_id,
        )
        if self.app_context.get_command_executor().execute_command(command) and command.result_dataset is not None:
            self.status_message.set_message(
                StatusKind.SUCCESS, f"Forecast added to the project as dataset '{command.result_dataset.name}'."
            )
            self.add_btn.setEnabled(False)
        else:
            self.status_message.set_message(StatusKind.ERROR, "Couldn't add the forecast to the project.")

    def _forget_result(self, message: str = "") -> None:
        self.last_result = None
        self._last_run_key = None
        if message:
            self._show_status(StatusKind.INFO, message)
        else:
            self.results_text.clear()
            self.status_message.clear()

    def clear(self) -> None:
        """Remove the shown forecast and its messages."""
        self._forget_result()
        if self._pending_command is None:
            self.busy_spinner.stop()
        self._update_buttons()

    def _format_result(self, result: PredictionResult) -> str:
        assessment = result.assessment
        lines = [
            f"Forecast of {result.y_label} against {result.x_label}",
            "=" * 32,
            f"Model used: {result.model_detail}",
            f"Learned from {assessment.n_train} points and checked on the last {assessment.n_test}.",
            "",
            "Errors on the checked points (lower is better):",
        ]
        for rank, evaluation in enumerate(result.evaluations, start=1):
            if evaluation.succeeded:
                lines.append(
                    f"{rank}. {evaluation.detail}: RMSE {_format_number(evaluation.rmse)}, MAE {_format_number(evaluation.mae)}, "
                    f"MASE {_format_number(evaluation.mase)}"
                )
            else:
                lines.append(f"{rank}. {evaluation.detail}: {evaluation.error}")
        lines += [
            "",
            "MASE below 1 means the model forecast the checked points better than repeating the previous value.",
            "",
            f"Forecast of {len(result.forecast)} steps with a {result.interval_level * 100:g}% prediction interval:",
        ]
        for index in range(min(_PREVIEW_STEPS, len(result.forecast))):
            lines.append(
                f"{_format_x(result.x_forecast.iloc[index])}: {_format_number(result.forecast[index])} "
                f"({_format_number(result.lower[index])} to {_format_number(result.upper[index])})"
            )
        if len(result.forecast) > _PREVIEW_STEPS:
            lines.append(f"... {len(result.forecast) - _PREVIEW_STEPS} more steps in the dataset added to the project.")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Dataset context handling
    # ------------------------------------------------------------------

    @staticmethod
    def _x_candidates(data: pd.DataFrame | None) -> list[Hashable]:
        if data is None:
            return []
        return [
            label for label in data.columns
            if isinstance(data[label], pd.Series)
            and (pd.api.types.is_numeric_dtype(data[label]) or pd.api.types.is_datetime64_any_dtype(data[label]))
            and not pd.api.types.is_bool_dtype(data[label])
        ]

    @staticmethod
    def _y_candidates(data: pd.DataFrame | None) -> list[Hashable]:
        if data is None:
            return []
        return [
            label for label in data.columns
            if isinstance(data[label], pd.Series)
            and pd.api.types.is_numeric_dtype(data[label])
            and not pd.api.types.is_bool_dtype(data[label])
        ]

    @staticmethod
    def _fill_combo(combo: DropDownComboBox, labels: list[Hashable], keep: object, default_index: int) -> None:
        combo.clear()
        for label in labels:
            combo.addItem(str(label))
        kept = next((index for index, label in enumerate(labels) if keep is not _NOTHING and label == keep), None)
        if kept is not None:
            combo.setCurrentIndex(kept)
        elif labels:
            combo.setCurrentIndex(min(default_index, len(labels) - 1))

    def _refresh_columns(self, *, keep_x: object = _NOTHING, keep_y: object = _NOTHING) -> None:
        """Rebuild both column pickers, keeping the given columns where they still exist.

        By default the first date column (or else the first numeric column) becomes X and
        the first other numeric column becomes the column to forecast.
        """
        dataset = self.current_dataset
        data = dataset.data if dataset is not None else None
        x_labels = self._x_candidates(data)
        y_labels = self._y_candidates(data)
        default_x = next(
            (index for index, label in enumerate(x_labels) if data is not None and pd.api.types.is_datetime64_any_dtype(data[label])), 0
        )
        for combo in (self.x_combo, self.y_combo):
            combo.blockSignals(True)  # noqa: FBT003 - Qt bound method, positional-only
        try:
            self._x_labels = x_labels
            self._fill_combo(self.x_combo, x_labels, keep_x, default_x)
            x_index = self.x_combo.currentIndex()
            x_label = x_labels[x_index] if 0 <= x_index < len(x_labels) else _NOTHING
            default_y = next((index for index, label in enumerate(y_labels) if x_label is _NOTHING or label != x_label), 0)
            self._y_labels = y_labels
            self._fill_combo(self.y_combo, y_labels, keep_y, default_y)
        finally:
            for combo in (self.x_combo, self.y_combo):
                combo.blockSignals(False)  # noqa: FBT003 - Qt bound method, positional-only
        self._on_inputs_changed()

    def _current_selection(self) -> tuple[object, object]:
        columns = self._selected_columns()
        if columns is None:
            return _NOTHING, _NOTHING
        return columns

    def _set_dataset(self, dataset: Dataset | None) -> None:
        self.current_dataset_id = dataset.id if dataset is not None else None
        self._data_generation += 1
        self._forget_result()
        self._refresh_columns()

    def update_context(self, tab_widget: QWidget | None) -> None:
        """Update panel context from the active tab (called by sidebar wiring)."""
        dataset = getattr(tab_widget, "dataset", None) if tab_widget is not None else None
        if isinstance(dataset, Dataset):
            self.setEnabled(True)
            if dataset.id != self.current_dataset_id:
                self._set_dataset(dataset)
        else:
            self.setEnabled(False)
            self._set_dataset(None)

    @override
    def setup_event_subscriptions(self):
        self.subscribe_to_multiple_events([
            (UIEvents.TAB_CHANGED, self.on_tab_changed),
            # Reached through EventHierarchy by every column, row and cell change of a dataset.
            (DatasetEvents.DATASET_CHANGED, self.on_dataset_changed),
            (ProjectEvents.PROJECT_ITEM_REMOVED, self.on_item_removed),
            (ProjectEvents.PROJECT_LOADED, self.on_project_lifecycle),
            (ProjectEvents.PROJECT_CLOSED, self.on_project_lifecycle),
        ])

    def _find_dataset(self, dataset_id: str | None) -> Dataset | None:
        if not dataset_id:
            return None
        project = self.app_context.get_app_state().current_project
        item = project.find_item(dataset_id) if project is not None else None
        return item if isinstance(item, Dataset) else None

    def on_tab_changed(self, event_data: dict) -> None:
        dataset = self._find_dataset(event_data.get("tab_id")) if event_data.get("tab_type") == "dataset" else None
        if (dataset.id if dataset is not None else None) != self.current_dataset_id:
            self._set_dataset(dataset)

    def on_dataset_changed(self, event_data: dict) -> None:
        """Rebuild the pickers and the data check after the current dataset changes, keeping the chosen columns."""
        if not isinstance(event_data, dict) or event_data.get("dataset_id") != self.current_dataset_id:
            return
        self._data_generation += 1
        keep_x, keep_y = self._current_selection()
        if "old_name" in event_data:
            old_name, new_name = event_data["old_name"], event_data.get("new_name")
            keep_x = new_name if keep_x is not _NOTHING and keep_x == old_name else keep_x
            keep_y = new_name if keep_y is not _NOTHING and keep_y == old_name else keep_y
        self._refresh_columns(keep_x=keep_x, keep_y=keep_y)

    def on_item_removed(self, event_data: dict) -> None:
        if isinstance(event_data, dict) and event_data.get("item_id") == self.current_dataset_id and self.current_dataset_id is not None:
            self._set_dataset(None)

    def on_project_lifecycle(self, _event_data: dict) -> None:
        """A project was opened or closed: the dataset object may be gone even if a dataset keeps its ID."""
        self._set_dataset(self._find_dataset(self.current_dataset_id))

    # ------------------------------------------------------------------
    # Theming
    # ------------------------------------------------------------------

    def _apply_hint_label_theme(self, label: QLabel) -> None:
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
            PredictionPanel {{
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
        self._apply_hint_label_theme(self.description_label)
        self.description_icon.retint()
        self.status_message.retint()
        self.check_status.retint()
