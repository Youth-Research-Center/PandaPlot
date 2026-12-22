"""Tests for PredictionPanel: the data check, Run and Add to Project, and invalidation of a shown forecast.

The panel runs with a real Project, CommandExecutor and EventBus. The forecast runs inline through
SyncTaskScheduler, or is held by DeferredTaskScheduler to test what happens while it is running.
"""

from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from PySide6.QtWidgets import QApplication

from pandaplot.analysis import FORECAST_MODELS, ForecastModel
from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.gui.components.common.status_message import StatusKind
from pandaplot.gui.components.sidebar.prediction.prediction_panel import (
    COMPARE_ALL_LABEL,
    DATA_CHANGED_MESSAGE,
    STALE_RUN_MESSAGE,
    PredictionPanel,
)
from pandaplot.models.events import DatasetEvents, DatasetOperationEvents, ProjectEvents, UIEvents
from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.project import Project
from pandaplot.models.state import AppContext, AppState
from pandaplot.services.help.content import panel_defaults as defaults
from pandaplot.utils.errors import UserFacingError
from tests.commands.project.conftest import DeferredTaskScheduler, SyncTaskScheduler
from tests.gui.theme_testing import design_tokens

N_POINTS = 60


@pytest.fixture(scope="module", autouse=True)
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _data(n: int = N_POINTS) -> pd.DataFrame:
    steps = np.arange(n)
    noise = np.random.default_rng(0).normal(0.0, 0.2, n)
    return pd.DataFrame({
        "date": pd.date_range("2020-01-31", periods=n, freq="ME"),
        "sales": 10.0 + 0.5 * steps + noise,
        7: 100.0 - steps + noise,
        "label": ["a"] * n,
    })


@pytest.fixture
def env():
    bus = EventBus()
    project = Project(name="P")
    dataset = Dataset(id="ds-1", name="Shop", data=_data())
    project.add_item(dataset)

    app_state = Mock(spec=AppState)
    app_state.current_project = project
    app_state.has_project = True
    app_state.event_bus = bus

    app_context = Mock(spec=AppContext)
    app_context.event_bus = bus
    app_context.get_app_state.return_value = app_state
    app_context.get_task_scheduler.return_value = SyncTaskScheduler()
    executor = CommandExecutor()
    app_context.get_command_executor.return_value = executor
    app_context.get_manager.return_value.get_design_tokens.return_value = design_tokens()

    panel = PredictionPanel(app_context)
    bus.emit(UIEvents.TAB_CHANGED, {"tab_type": "dataset", "tab_id": dataset.id})
    yield panel, project, dataset, bus, executor
    panel.deleteLater()


def _choose_model(panel: PredictionPanel, label: str) -> None:
    index = panel.model_combo.findText(label)
    assert index >= 0
    panel.model_combo.setCurrentIndex(index)


def _choose_trend_line(panel: PredictionPanel) -> None:
    _choose_model(panel, FORECAST_MODELS[ForecastModel.LINEAR_TREND].label)


class TestInputsAndDataCheck:
    def test_date_column_becomes_x_and_the_first_other_numeric_column_y(self, env):
        panel, *_ = env

        assert panel.x_combo.currentText() == "date"
        assert panel.y_combo.currentText() == "sales"
        assert [panel.y_combo.itemText(i) for i in range(panel.y_combo.count())] == ["sales", "7"]
        assert panel.model_combo.currentText() == COMPARE_ALL_LABEL

    def test_data_check_lists_every_model_and_enables_run(self, env):
        panel, *_ = env

        text = panel.check_label.text()
        assert "60 usable points of 60 rows. X step: regular dates (frequency ME)." in text
        assert "The models learn from 48 points and are checked on the last 12." in text
        for info in FORECAST_MODELS.values():
            assert info.label in text
        assert "ARIMA: OK" in text
        assert panel.check_status.kind() is StatusKind.SUCCESS
        assert panel.run_btn.isEnabled() is True
        assert panel.add_btn.isEnabled() is False

    def test_too_little_data_disables_run_and_says_why(self, env):
        panel, _, dataset, bus, _ = env
        dataset.data = _data(4)
        bus.emit(DatasetEvents.DATASET_DATA_CHANGED, {"dataset_id": dataset.id})

        assert panel.check_status.kind() is StatusKind.ERROR
        assert "At least 5 are needed" in panel.check_status.message()
        assert panel.run_btn.isEnabled() is False

    def test_a_single_blocked_model_disables_run(self, env):
        panel, _, dataset, bus, _ = env
        dataset.data = _data(20)
        bus.emit(DatasetEvents.DATASET_DATA_CHANGED, {"dataset_id": dataset.id})

        _choose_model(panel, FORECAST_MODELS[ForecastModel.ARIMA].label)

        assert "ARIMA: Not available. Needs at least 30 points" in panel.check_label.text()
        assert panel.check_status.message() == "None of the chosen models can run on this data."
        assert panel.run_btn.isEnabled() is False

    def test_settings_rows_follow_the_chosen_model(self, env):
        panel, *_ = env
        layout = panel.settings_layout

        _choose_trend_line(panel)
        assert layout.isRowVisible(panel.degree_input) is True
        assert layout.isRowVisible(panel.season_input) is False
        assert layout.isRowVisible(panel.lags_input) is False

        _choose_model(panel, FORECAST_MODELS[ForecastModel.RANDOM_FOREST].label)
        assert layout.isRowVisible(panel.degree_input) is False
        assert layout.isRowVisible(panel.season_input) is True
        assert layout.isRowVisible(panel.lags_input) is True

    def test_controls_match_the_defaults_stated_in_the_help(self, env):
        panel, *_ = env
        for widget, spin in (
            (panel.steps_input, defaults.FORECAST_STEPS),
            (panel.test_percent_input, defaults.FORECAST_TEST_PERCENT),
            (panel.degree_input, defaults.FORECAST_DEGREE),
            (panel.season_input, defaults.FORECAST_SEASON_LENGTH),
            (panel.lags_input, defaults.FORECAST_LAGS),
        ):
            assert (widget.value(), widget.minimum(), widget.maximum()) == (spin.default, spin.minimum, spin.maximum)


class TestRunAndAdd:
    def test_run_shows_the_forecast_and_add_creates_an_undoable_dataset(self, env):
        panel, project, dataset, _, executor = env
        _choose_trend_line(panel)

        panel.run_btn.click()

        assert panel.busy_spinner.is_running is False
        assert panel.status_message.kind() is StatusKind.SUCCESS
        text = panel.results_text.toPlainText()
        assert "Forecast of sales against date" in text
        assert "Model used: Straight trend line" in text
        assert "1. Straight trend line: RMSE" in text
        assert panel.add_btn.isEnabled() is True
        assert executor.undo_stack == []

        panel.add_btn.click()

        added = [item for item in project.get_root_items() if isinstance(item, Dataset) and item.id != dataset.id]
        assert len(added) == 1
        forecast = added[0]
        assert forecast.name == "sales forecast (Trend line (regression))"
        assert list(forecast.data.columns) == ["date", "sales", "sales forecast", "sales lower 95%", "sales upper 95%"]
        assert len(forecast.data) == N_POINTS + defaults.FORECAST_STEPS.default
        assert forecast.data["date"].iloc[-1] == pd.Timestamp("2025-10-31")
        assert panel.status_message.message() == f"Forecast added to the project as dataset '{forecast.name}'."
        assert panel.add_btn.isEnabled() is False

        assert executor.undo() is True
        assert project.find_item(forecast.id) is None
        assert executor.redo() is True
        assert project.find_item(forecast.id) is forecast

    def test_column_with_an_int_label_is_forecast_under_its_raw_label(self, env):
        panel, *_ = env
        _choose_trend_line(panel)
        panel.y_combo.setCurrentIndex(panel.y_combo.findText("7"))

        panel.run_btn.click()

        assert panel.last_result is not None
        assert panel.last_result.y_label == 7
        assert list(panel.last_result.to_dataframe().columns)[:3] == ["date", 7, "7 forecast"]

    def test_failed_forecast_shows_the_reason(self, env, monkeypatch):
        panel, *_ = env
        monkeypatch.setattr(
            "pandaplot.commands.project.dataset.prediction_command.PredictionEngine.forecast",
            Mock(side_effect=UserFacingError("The series is too short.")),
        )

        panel.run_btn.click()

        assert panel.status_message.kind() is StatusKind.ERROR
        assert panel.status_message.message() == "Forecast failed: The series is too short."
        assert panel.add_btn.isEnabled() is False
        assert panel.run_btn.isEnabled() is True
        assert panel.busy_spinner.is_running is False


class TestInvalidation:
    def test_changing_a_setting_after_a_run_requires_a_new_run(self, env):
        panel, *_ = env
        _choose_trend_line(panel)
        panel.run_btn.click()
        assert panel.add_btn.isEnabled() is True

        panel.steps_input.setValue(5)

        assert panel.last_result is None
        assert panel.add_btn.isEnabled() is False
        assert panel.status_message.message() == DATA_CHANGED_MESSAGE

    def test_a_data_edit_announced_on_the_event_bus_forgets_the_forecast(self, env):
        panel, _, dataset, bus, _ = env
        _choose_trend_line(panel)
        panel.run_btn.click()

        dataset.data.loc[0, "sales"] = 1000.0
        bus.emit(DatasetOperationEvents.DATASET_ROW_UPDATED, {"dataset_id": dataset.id, "row": 0})

        assert panel.last_result is None
        assert panel.add_btn.isEnabled() is False
        assert panel.status_message.message() == DATA_CHANGED_MESSAGE

    def test_an_edit_of_another_dataset_keeps_the_forecast(self, env):
        panel, _, _, bus, _ = env
        _choose_trend_line(panel)
        panel.run_btn.click()

        bus.emit(DatasetEvents.DATASET_DATA_CHANGED, {"dataset_id": "other"})

        assert panel.last_result is not None
        assert panel.add_btn.isEnabled() is True

    def test_renaming_the_chosen_column_keeps_it_chosen(self, env):
        panel, _, dataset, bus, _ = env
        dataset.data = dataset.data.rename(columns={"sales": "revenue"})
        bus.emit(DatasetOperationEvents.DATASET_COLUMN_RENAMED, {"dataset_id": dataset.id, "old_name": "sales", "new_name": "revenue"})

        assert panel.y_combo.currentText() == "revenue"
        assert panel.x_combo.currentText() == "date"

    def test_result_is_discarded_when_the_inputs_change_while_it_runs(self, env):
        panel, *_ = env
        scheduler = DeferredTaskScheduler()
        panel.app_context.get_task_scheduler.return_value = scheduler
        _choose_trend_line(panel)

        panel.run_btn.click()
        assert panel.busy_spinner.is_running is True
        assert panel.run_btn.isEnabled() is False

        panel.y_combo.setCurrentIndex(panel.y_combo.findText("7"))
        scheduler.flush()

        assert panel.last_result is None
        assert panel.status_message.message() == STALE_RUN_MESSAGE
        assert panel.add_btn.isEnabled() is False
        assert panel.run_btn.isEnabled() is True
        assert panel.busy_spinner.is_running is False

    def test_a_dataset_rebuilt_by_undo_is_read_live(self, env):
        """Undoing a delete rebuilds the Dataset object under the same ID; the panel must not keep the old copy."""
        panel, project, dataset, bus, _ = env
        project.remove_item(dataset)
        rebuilt = Dataset(id=dataset.id, name=dataset.name, data=_data(40))
        project.add_item(rebuilt)

        bus.emit(DatasetEvents.DATASET_DATA_CHANGED, {"dataset_id": dataset.id})

        assert panel.current_dataset is rebuilt
        assert "40 usable points of 40 rows." in panel.check_label.text()

    def test_removing_the_dataset_clears_the_panel(self, env):
        panel, _, dataset, bus, _ = env
        _choose_trend_line(panel)
        panel.run_btn.click()

        bus.emit(ProjectEvents.PROJECT_ITEM_REMOVED, {"item_id": dataset.id, "item_type": "dataset"})

        assert panel.current_dataset is None
        assert panel.x_combo.count() == 0
        assert panel.last_result is None
        assert panel.run_btn.isEnabled() is False
        assert panel.add_btn.isEnabled() is False
