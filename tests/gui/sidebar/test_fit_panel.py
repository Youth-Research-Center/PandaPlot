"""Smoke tests for FitPanel construction.

FitPanel moved its `apply_button`/`fit_button`/`clear_button` `.clicked.connect(...)`
calls into the constructor via PButton's `on_click=`/`enabled=` params. That made
construction order matter: `fit_button` is enabled by a check that starts with `scipy_available`,
which requires `self.scipy_available` to already be assigned before
`_create_action_buttons` runs. Nothing previously constructed FitPanel in tests, so a
future construction-order regression (e.g. reordering the scipy check after UI setup)
would go unnoticed. These tests just build the panel and check the buttons exist.
"""
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFrame, QPlainTextEdit

from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.project.chart.apply_fit_command import ApplyFitCommand
from pandaplot.gui.components.common.icon_label import IconLabel
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind
from pandaplot.gui.components.sidebar.fit.fit_panel import CUSTOM_SERIES_SENTINEL, FitPanel
from pandaplot.models.chart.chart_type import ChartType
from pandaplot.models.events import ProjectEvents
from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.project.items.chart import Chart, DataSeries, YAxis, restore_chart_state, snapshot_chart_state
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.project import Project
from pandaplot.models.state.app_context import AppContext
from pandaplot.models.state.config import Theme
from pandaplot.services.fit.fit_service import CUSTOM_FUNCTION_FIT, FIT_CATEGORIES, FIT_DEFINITIONS, FitResult
from pandaplot.utils.error_messages import ErrorDescription
from tests.commands.project.conftest import SyncTaskScheduler
from tests.gui.icon_testing import assert_tinted, strongest_pixel
from tests.gui.theme_testing import design_tokens, surface_palette


@pytest.fixture(scope="module", autouse=True)
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def app_context():
    ctx = Mock(spec=AppContext)
    ctx.event_bus = Mock()
    ctx.get_manager.return_value.get_design_tokens.return_value = design_tokens()
    return ctx


@pytest.fixture
def fit_panel(app_context):
    return FitPanel(app_context)


def test_fit_panel_constructs_with_expected_buttons(fit_panel):
    expected = [
        (fit_panel.fit_button, "Perform Fit", "primary"),
        (fit_panel.apply_button, "Apply", "secondary"),
        (fit_panel.clear_button, "Clear Results", "secondary"),
    ]
    for button, text, role in expected:
        assert isinstance(button, PButton)
        assert button.text() == text
        assert button.property(role) is True
        assert button.receivers("2clicked(bool)") == 1
    assert fit_panel.apply_button.isEnabled() is False
    assert fit_panel.clear_button.isEnabled() is True


def test_fit_button_enabled_state_matches_scipy_availability(app_context):
    # fit_button's enabled state must reflect scipy_available as computed
    # at construction time, not some later/default value.
    #
    # A valid series with enough data points must be loaded first: the fit
    # button is also gated on data availability (see
    # test_fit_button_disabled_when_data_is_insufficient), so with no chart
    # loaded the button is disabled regardless of scipy_available.
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    assert panel.fit_button.isEnabled() == panel.scipy_available


def test_fit_button_disabled_when_data_is_insufficient(fit_panel):
    assert fit_panel.fit_button.isEnabled() is False


def test_apply_button_starts_disabled(fit_panel):
    assert fit_panel.apply_button.isEnabled() is False


def test_equation_label_uses_theme_tokens_not_hardcoded_colors(app_context):
    """equation_label used to hardcode background-color: #f5f5f5; color:
    #333333; border: 1px solid #ddd at construction, never refreshed by
    _apply_theme() -- a light-mode-only box against a dark app theme."""
    palette = surface_palette(Theme.DARK)
    theme_manager = Mock()
    theme_manager.get_surface_palette.return_value = palette
    theme_manager.get_design_tokens.return_value = design_tokens(Theme.DARK)
    app_context.get_manager.return_value = theme_manager

    panel = FitPanel(app_context)
    panel._apply_theme()

    style = panel.equation_label.styleSheet()
    # The old hard-coded light-mode colours.
    assert "#f5f5f5" not in style
    assert "#333333" not in style
    assert "#ddd" not in style
    assert palette["card_bg"] in style
    assert palette["card_border"] in style
    assert palette["base_fg"] in style


def test_fit_models_are_filtered_by_category(app_context):
    panel = FitPanel(app_context)

    assert [panel.fit_type_combo.itemData(i) for i in range(panel.fit_type_combo.count())] == [
        "Linear", "Quadratic", "Cubic", "Quartic", "Quintic"
    ]

    panel.fit_category_combo.setCurrentText("Exponential")

    assert [panel.fit_type_combo.itemData(i) for i in range(panel.fit_type_combo.count())] == [
        "Exponential", "Exponential Decay", "Exponential Growth to Maximum"
    ]

    panel.fit_category_combo.setCurrentText("Custom")
    assert [panel.fit_type_combo.itemData(i) for i in range(panel.fit_type_combo.count())] == [
        "Custom Function"
    ]


def test_fit_model_combos_have_the_expected_labels_and_accessible_names(app_context):
    panel = FitPanel(app_context)

    assert panel.fit_category_combo.accessibleName() == "Category"
    assert panel.fit_type_combo.accessibleName() == "Model"
    categories = [panel.fit_category_combo.itemText(i) for i in range(panel.fit_category_combo.count())]
    assert categories == list(FIT_CATEGORIES)
    for category, fit_names in FIT_CATEGORIES.items():
        panel.fit_category_combo.setCurrentText(category)
        labels = [panel.fit_type_combo.itemText(i) for i in range(panel.fit_type_combo.count())]
        assert labels == [
            name if name == CUSTOM_FUNCTION_FIT else f"{name} ({FIT_DEFINITIONS[name]['description']})" for name in fit_names
        ]


def test_returning_to_a_fit_category_restores_its_model_with_one_update_per_change(app_context, monkeypatch):
    seen = []
    original = FitPanel._on_fit_type_changed

    def record(panel):
        seen.append(panel.fit_type_combo.currentData())
        original(panel)

    monkeypatch.setattr(FitPanel, "_on_fit_type_changed", record)
    panel = FitPanel(app_context)
    seen.clear()

    panel.fit_type_combo.setCurrentText("Cubic (polynomial, degree 3)")
    panel.fit_category_combo.setCurrentText("Periodic")
    panel.fit_category_combo.setCurrentText("Polynomial")

    assert panel.fit_type_combo.currentData() == "Cubic"
    assert seen == ["Cubic", "Sine", "Cubic"]


def test_fit_results_use_a_transparent_plain_text_display(app_context):
    panel = FitPanel(app_context)

    assert isinstance(panel.results_text, QPlainTextEdit)
    assert panel.results_text.frameShape() == QFrame.Shape.NoFrame
    assert "background-color: transparent" in panel.results_text.styleSheet()


def test_fit_points_control_is_left_aligned_with_other_inputs(app_context):
    panel = FitPanel(app_context)
    fit_points_item = panel.fit_options_layout.itemAtPosition(0, 1)

    assert fit_points_item.alignment() & Qt.AlignmentFlag.AlignLeft


def test_series_and_category_combos_are_left_aligned_with_fit_points(app_context):
    panel = FitPanel(app_context)

    assert panel.data_source_layout.itemAtPosition(0, 1).alignment() & Qt.AlignmentFlag.AlignLeft
    assert panel.fit_type_layout.itemAtPosition(0, 1).alignment() & Qt.AlignmentFlag.AlignLeft
    assert panel.fit_type_layout.itemAtPosition(1, 1).alignment() & Qt.AlignmentFlag.AlignLeft


def test_series_and_category_combos_match_model_combo_minimum_width(app_context):
    panel = FitPanel(app_context)

    assert panel.series_combo.minimumWidth() == panel.fit_type_combo.minimumWidth()
    assert panel.fit_category_combo.minimumWidth() == panel.fit_type_combo.minimumWidth()


def test_fit_button_requires_enough_points_for_selected_polynomial_degree(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)
    panel.fit_type_combo.setCurrentText("Quintic (polynomial, degree 5)")

    assert panel.fit_button.isEnabled() is False
    assert panel.fit_button.toolTip().startswith("At least 6 valid")


def test_clear_button_click_invokes_clear_results(app_context):
    panel = FitPanel(app_context)
    panel.results_text.setPlainText("some results")

    panel.clear_button.click()

    assert panel.results_text.toPlainText() == ""


def _make_dataset_and_chart_with_id_only_series():
    """Build a Dataset + Chart whose series references columns only via ids.

    This mirrors what the wizard / "+Add series" actually produce: the
    legacy ``x_column``/``y_column`` name fields are left empty, and only
    ``x_column_id``/``y_column_id`` are populated.
    """
    df = pd.DataFrame({"time": [1, 2, 3, 4], "value": [10, 20, 30, 40]})
    dataset = Dataset(id="ds-1", name="dataset", data=df)
    x_id = dataset.column_id("time")
    y_id = dataset.column_id("value")
    assert x_id is not None
    assert y_id is not None

    chart = Chart(id="chart-1", name="chart")
    chart.add_data_series(dataset_id=dataset.id, x_column_id=x_id, y_column_id=y_id)
    return dataset, chart


def _make_fake_fit_result():
    return FitResult(
        fit_type="Linear",
        parameters=np.array([1.0, 0.0]),
        errors=np.array([0.1, 0.1]),
        param_names=["a", "b"],
        params={"a": 1.0, "b": 0.0},
        r_squared=0.99,
        x_fit=np.array([1.0, 2.0]),
        y_fit=np.array([1.0, 2.0]),
        x_data=np.array([1.0, 2.0]),
        y_data=np.array([1.0, 2.0]),
        covariance=np.eye(2),
    )


def test_get_current_data_resolves_id_only_series(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    result = panel.get_current_data()

    assert result is not None
    _df, _mask, x_data, y_data, _series = result
    assert len(x_data) == 4
    assert len(y_data) == 4


def test_load_chart_object_excludes_fit_series_from_the_source_combo(app_context):
    """A fit isn't a valid source for a new fit (#304): its dataset_id/
    x_column/y_column mean "source columns the fit was computed from",
    not a live column to re-read -- offering it here would let a user
    silently re-fit the ORIGINAL source data (not the fit's own curve),
    and fail outright once that source dataset is gone (which a fit is
    specifically designed to survive)."""
    from pandaplot.models.chart.fit_style import FitStyle

    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    chart.add_fit_series(
        source_dataset_id=dataset.id, x_data=np.array([1.0]), y_data=np.array([2.0]),
        label="A Fit", style=FitStyle(fit_type="linear"),
    )

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    labels = [panel.series_combo.itemText(i) for i in range(panel.series_combo.count())]
    assert not any("Fit" in label or "\U0001f527" in label for label in labels)
    # Plain series + trailing "Custom..." entry, no fit row.
    assert panel.series_combo.count() == 2


def test_load_chart_object_clears_stale_fit_results_across_charts(app_context):
    dataset, chart_a = _make_dataset_and_chart_with_id_only_series()
    _, chart_b = _make_dataset_and_chart_with_id_only_series()
    chart_b.id = "chart-2"

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart_a)

    panel.fit_results = _make_fake_fit_result()
    panel.apply_button.setEnabled(True)

    panel.load_chart_object(chart_b)

    assert panel.fit_results is None
    assert panel.apply_button.isEnabled() is False


def test_load_chart_object_calls_get_current_data_exactly_once(app_context):
    """Regression test (PR review): populating series_combo in
    load_chart_object() used to fire currentIndexChanged mid-update (via
    clear()/addItem()), triggering get_current_data() multiple times for
    the same load and producing duplicate/misleading log warnings for one
    state change. blockSignals() fixed it; this pins the fix down so a
    regression (e.g. removing blockSignals, or moving the explicit
    _on_series_changed() call back inside an `if count() > 0` guard) fails
    a test instead of silently reintroducing the duplicate calls."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    call_count = 0
    original_get_current_data = panel.get_current_data

    def _counting_get_current_data():
        nonlocal call_count
        call_count += 1
        return original_get_current_data()

    panel.get_current_data = _counting_get_current_data

    panel.load_chart_object(chart)

    assert call_count == 1


def test_current_project_reflects_app_state_without_explicit_sync(app_context):
    """`current_project` must be a live read of app_state, not a cache that
    needs an explicit setter call to stay in sync (see issue #246 follow-up:
    every real call site was already re-deriving the same value moments
    later via load_chart_object, making the old set_project() cache
    write-only and pointless)."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    project_a = Mock()
    project_a.find_item = Mock(return_value=dataset)
    project_b = Mock()
    project_b.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project_a
    panel.load_chart_object(chart)

    assert panel.current_project is project_a

    # Swap the project directly on app_state, with no set_project() call.
    panel.app_context.app_state.current_project = project_b

    assert panel.current_project is project_b


def test_get_current_data_returns_none_when_project_goes_away(app_context):
    """A project that disappears out from under an already-loaded chart
    (e.g. project closed) must make get_current_data() return None, even
    though series_combo still has a selected series -- proving there's no
    stale cached project keeping stale data usable."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    assert panel.get_current_data() is not None  # sanity check: data loads fine first

    panel.app_context.app_state.current_project = None

    assert panel.series_combo.currentData() is not None  # series selection untouched
    assert panel.get_current_data() is None


def test_apply_fit_resolves_id_only_series_columns(app_context):
    """`_apply_fit` must resolve the id-only series' columns via
    `resolve_series_column` (not read the empty legacy name fields directly),
    and must carry the raw column ids through to the `ApplyFitCommand` it
    executes alongside the resolved names, so downstream axis/series pairing
    in chart_editor (which matches by column name) doesn't misattribute the
    fit to the wrong series when several id-only series share empty legacy
    names.
    """
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    series = chart.data_series[0]

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    panel.fit_results = _make_fake_fit_result()

    executed = {}

    def _capture_execute(command):
        executed["command"] = command
        return True

    panel.app_context.get_command_executor.return_value.execute_command = _capture_execute

    panel._apply_fit()

    command = executed["command"]
    assert isinstance(command, ApplyFitCommand)
    assert command.source_dataset_id == series.dataset_id
    assert command.source_x_column == "time"
    assert command.source_y_column == "value"
    assert command.source_x_column_id == series.x_column_id
    assert command.source_y_column_id == series.y_column_id


def test_on_tab_changed_skips_work_while_panel_not_visible(app_context):
    """Regression test for issue #246: FitPanel must not do get_current_data()
    work (via load_chart_object) on tab-change events while it isn't the
    visible sidebar panel."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(side_effect=lambda item_id: chart if item_id == chart.id else dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    assert panel.isVisible() is False

    panel._on_tab_changed({"tab_type": "chart", "tab_id": chart.id})

    assert panel.current_chart is None
    assert panel.series_combo.count() == 0


def test_on_tab_changed_resyncs_when_panel_becomes_visible(app_context):
    """The tab-change event skipped while hidden must be replayed once the
    panel is shown again, so its context catches up."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(side_effect=lambda item_id: chart if item_id == chart.id else dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    panel._on_tab_changed({"tab_type": "chart", "tab_id": chart.id})
    assert panel.current_chart is None

    panel.show()
    QApplication.processEvents()

    assert panel.current_chart is not None
    assert panel.current_chart.id == chart.id
    # +1 for the always-present "Custom..." sentinel entry.
    assert panel.series_combo.count() == len(chart.data_series) + 1

    panel.close()


def test_on_chart_updated_skips_work_while_panel_not_visible(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    assert panel.isVisible() is False

    panel._on_chart_updated({"chart": chart})

    assert panel.current_chart is None
    assert panel.series_combo.count() == 0


def test_reshowing_panel_without_new_tab_change_preserves_fit_results(app_context):
    """Regression test: showEvent must not replay a tab-change event that
    was already applied while the panel was visible -- otherwise switching
    to another sidebar panel and back would silently wipe completed fit
    results even though nothing changed while the Fit panel was hidden."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(side_effect=lambda item_id: chart if item_id == chart.id else dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    panel.show()
    QApplication.processEvents()

    panel._on_tab_changed({"tab_type": "chart", "tab_id": chart.id})
    panel.fit_results = _make_fake_fit_result()
    panel.apply_button.setEnabled(True)

    # Simulate switching to another sidebar panel and back -- no new
    # tab-change event occurs in between.
    panel.hide()
    QApplication.processEvents()
    panel.show()
    QApplication.processEvents()

    assert panel.fit_results is not None
    assert panel.apply_button.isEnabled() is True

    panel.close()


def test_chart_updated_while_hidden_refreshes_chart_on_show(app_context):
    """A chart update skipped while the panel is hidden -- with no
    tab-change event at all in this scenario, pending or otherwise -- must
    still be picked up once the panel becomes visible again. Seeds context
    via load_chart_object() directly (not _on_tab_changed) so this only
    exercises the chart-refresh path, not the tab-change-replay path."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(side_effect=lambda item_id: chart if item_id == chart.id else dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    panel.load_chart_object(chart)
    panel.show()
    QApplication.processEvents()
    panel.hide()
    QApplication.processEvents()

    # Chart gains a second series while the panel is hidden; find_item
    # keeps returning the same (mutated) chart object.
    x_id = dataset.column_id("time")
    y_id = dataset.column_id("value")
    chart.add_data_series(dataset_id=dataset.id, x_column_id=x_id, y_column_id=y_id, label="second series")

    panel._on_chart_updated({"chart": chart})
    # +1 for the always-present "Custom..." sentinel entry.
    assert panel.series_combo.count() == 2  # not yet refreshed while hidden

    panel.show()
    QApplication.processEvents()

    assert panel.series_combo.count() == 3

    panel.close()


def test_chart_updated_for_unrelated_chart_while_hidden_does_not_trigger_refresh(app_context):
    """Regression test: a CHART_UPDATED event for some *other* chart while
    the Fit panel is hidden must not mark a refresh as owed -- otherwise an
    unrelated chart edit elsewhere would cause the panel to reload its own
    chart (wiping fit results) the next time it's shown, for no reason."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    _, other_chart = _make_dataset_and_chart_with_id_only_series()
    other_chart.id = "chart-2"

    project = Mock()
    project.find_item = Mock(side_effect=lambda item_id: chart if item_id == chart.id else dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    panel.load_chart_object(chart)
    panel.fit_results = _make_fake_fit_result()
    panel.apply_button.setEnabled(True)

    panel.show()
    QApplication.processEvents()
    panel.hide()
    QApplication.processEvents()

    panel._on_chart_updated({"chart": other_chart})
    assert panel._needs_chart_refresh is False

    panel.show()
    QApplication.processEvents()

    assert panel.fit_results is not None
    assert panel.apply_button.isEnabled() is True

    panel.close()


def test_on_series_changed_clears_stale_fit_results_within_same_chart(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    x_id = dataset.column_id("time")
    y_id = dataset.column_id("value")
    chart.add_data_series(dataset_id=dataset.id, x_column_id=x_id, y_column_id=y_id, label="second series")

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    panel.fit_results = _make_fake_fit_result()
    panel.apply_button.setEnabled(True)

    panel.series_combo.setCurrentIndex(1)

    assert panel.fit_results is None
    assert panel.apply_button.isEnabled() is False


def test_range_controls_start_in_auto_mode(fit_panel):
    # isHidden() reflects each widget's own explicit hide state, unlike
    # isVisible() which is always False for a widget whose top-level
    # ancestor has never been shown -- so this works without panel.show().
    assert fit_panel.range_auto_check.isChecked() is True
    assert fit_panel.range_min_spin.isHidden() is True
    assert fit_panel.range_max_spin.isHidden() is True
    assert fit_panel.range_min_value_label.isHidden() is False
    assert fit_panel.range_max_value_label.isHidden() is False


def test_unchecking_auto_enables_range_spinboxes_and_seeds_data_range(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    panel.range_auto_check.setChecked(False)

    assert panel.range_min_spin.isHidden() is False
    assert panel.range_max_spin.isHidden() is False
    assert panel.range_min_value_label.isHidden() is True
    assert panel.range_max_value_label.isHidden() is True
    assert panel.range_min_spin.value() == 1.0  # min of the "time" column [1, 2, 3, 4]
    assert panel.range_max_spin.value() == 4.0  # max of the "time" column


def test_changing_series_resets_range_to_auto(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    x_id = dataset.column_id("time")
    y_id = dataset.column_id("value")
    chart.add_data_series(dataset_id=dataset.id, x_column_id=x_id, y_column_id=y_id, label="second series")

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    panel.range_auto_check.setChecked(False)
    panel.range_min_spin.setValue(-5.0)
    panel.range_max_spin.setValue(10.0)

    panel.series_combo.setCurrentIndex(1)

    assert panel.range_auto_check.isChecked() is True
    assert panel.range_min_spin.isHidden() is True
    assert panel.range_max_spin.isHidden() is True


def test_loading_a_new_chart_resets_range_to_auto(app_context):
    dataset, chart_a = _make_dataset_and_chart_with_id_only_series()
    _, chart_b = _make_dataset_and_chart_with_id_only_series()
    chart_b.id = "chart-2"

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart_a)

    panel.range_auto_check.setChecked(False)
    panel.range_min_spin.setValue(-5.0)
    panel.range_max_spin.setValue(10.0)

    panel.load_chart_object(chart_b)

    assert panel.range_auto_check.isChecked() is True
    assert panel.range_min_spin.isHidden() is True
    assert panel.range_max_spin.isHidden() is True


def test_non_positive_min_invalid_for_logarithmic_fit(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    panel.show()
    QApplication.processEvents()

    panel.fit_category_combo.setCurrentText("Power & Logarithmic")
    panel.fit_type_combo.setCurrentText("Logarithmic (y = a*ln(x) + b)")
    panel.range_auto_check.setChecked(False)
    panel.range_min_spin.setValue(0.0)
    panel.range_max_spin.setValue(10.0)

    assert panel.fit_button.isEnabled() is False
    assert panel.range_warning_label.isVisible() is True

    panel.close()


def test_non_positive_min_valid_for_linear_fit(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    panel.fit_category_combo.setCurrentText("Polynomial")
    panel.fit_type_combo.setCurrentText("Linear (y = ax + b)")
    panel.range_auto_check.setChecked(False)
    panel.range_min_spin.setValue(-5.0)
    panel.range_max_spin.setValue(10.0)

    assert panel.fit_button.isEnabled() is True
    assert panel.range_warning_label.isVisible() is False


def test_invalid_range_disables_fit_button_and_shows_warning(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    # isVisible() only reflects the widget's own setVisible() flag once the
    # panel itself has actually been shown (Qt reports False for any
    # descendant of a never-shown top-level regardless of its own flag).
    panel.show()
    QApplication.processEvents()

    panel.range_auto_check.setChecked(False)
    panel.range_min_spin.setValue(10.0)
    panel.range_max_spin.setValue(5.0)

    assert panel.fit_button.isEnabled() is False
    assert panel.range_warning_label.isVisible() is True

    panel.close()


def test_perform_fit_passes_custom_range_to_command(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    panel.range_auto_check.setChecked(False)
    panel.range_min_spin.setValue(-5.0)
    panel.range_max_spin.setValue(10.0)

    executed = {}

    def _capture_execute(command):
        executed["command"] = command
        return True

    panel.app_context.get_command_executor.return_value.execute_command = _capture_execute

    panel._perform_fit()

    command = executed["command"]
    assert command.x_min == -5.0
    assert command.x_max == 10.0


def test_perform_fit_passes_none_range_when_auto(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    executed = {}

    def _capture_execute(command):
        executed["command"] = command
        return True

    panel.app_context.get_command_executor.return_value.execute_command = _capture_execute

    panel._perform_fit()

    command = executed["command"]
    assert command.x_min is None
    assert command.x_max is None


def test_auto_range_labels_show_current_series_data_range(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    assert panel.range_min_value_label.text() == "1"  # min of the "time" column [1, 2, 3, 4]
    assert panel.range_max_value_label.text() == "4"  # max of the "time" column


def test_auto_range_labels_refresh_on_series_change(app_context):
    """Regression test: the disabled spinboxes used before this feature's
    labels never refreshed once Auto was re-enabled (e.g. after applying a
    fit, or on a tab/series change) -- they just kept showing whatever
    value was last typed. The read-only labels must always reflect the
    currently selected series' real data range instead."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    y_id = dataset.column_id("value")
    dataset.set_data(dataset.data.assign(time2=[100, 200, 300, 400]))
    chart.add_data_series(dataset_id=dataset.id, x_column_id=dataset.column_id("time2"), y_column_id=y_id, label="second series")

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    assert panel.range_min_value_label.text() == "1"
    assert panel.range_max_value_label.text() == "4"

    panel.series_combo.setCurrentIndex(1)

    assert panel.range_min_value_label.text() == "100"
    assert panel.range_max_value_label.text() == "400"


def test_auto_range_labels_refresh_after_reapplying_tab_change(app_context):
    """Regression test: switching chart tabs (via _apply_tab_change ->
    load_chart_object) must refresh the Auto-mode range labels to the new
    chart's data, not leave the previous chart's range on screen."""
    dataset, chart_a = _make_dataset_and_chart_with_id_only_series()
    dataset.set_data(dataset.data.assign(time2=[100, 200, 300, 400]))
    y_id = dataset.column_id("value")
    chart_b = Chart(id="chart-2", name="chart-b")
    chart_b.add_data_series(dataset_id=dataset.id, x_column_id=dataset.column_id("time2"), y_column_id=y_id)

    project = Mock()
    project.find_item = Mock(side_effect=lambda item_id: {
        "chart-1": chart_a, "chart-2": chart_b,
    }.get(item_id, dataset))
    chart_a.id = "chart-1"

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    panel._apply_tab_change({"tab_type": "chart", "tab_id": "chart-1"})
    assert panel.range_min_value_label.text() == "1"
    assert panel.range_max_value_label.text() == "4"

    panel._apply_tab_change({"tab_type": "chart", "tab_id": "chart-2"})
    assert panel.range_min_value_label.text() == "100"
    assert panel.range_max_value_label.text() == "400"


def test_auto_range_label_resets_after_applying_fit(app_context):
    """Regression test: ApplyFitCommand emits CHART_UPDATED, which reloads
    the chart into the panel (resetting Auto per _on_series_changed). The
    Auto-mode labels must reflect the (possibly changed) data at that point
    too, not a stale value left over from before the reload."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    panel.range_auto_check.setChecked(False)
    panel.range_min_spin.setValue(-5.0)
    panel.range_max_spin.setValue(10.0)

    # Simulate what ApplyFitCommand's CHART_UPDATED handler does: reload the
    # same chart object fresh, as _on_chart_updated -> load_chart_object would.
    panel.load_chart_object(chart)

    assert panel.range_auto_check.isChecked() is True
    assert panel.range_min_value_label.text() == "1"
    assert panel.range_max_value_label.text() == "4"


def _make_dataset_and_chart_with_all_nan_y():
    """Build a Dataset + Chart whose y column is entirely NaN, so
    get_current_data()'s NaN mask filters out every row -- x_data/y_data
    both come back empty (len 0)."""
    df = pd.DataFrame({"time": [1, 2, 3, 4], "value": [float("nan")] * 4})
    dataset = Dataset(id="ds-nan", name="dataset", data=df)
    x_id = dataset.column_id("time")
    y_id = dataset.column_id("value")

    chart = Chart(id="chart-nan", name="chart")
    chart.add_data_series(dataset_id=dataset.id, x_column_id=x_id, y_column_id=y_id)
    return dataset, chart


def test_unchecking_auto_with_no_valid_data_points_does_not_crash(app_context):
    """Regression test: get_current_data() can return an empty x_data array
    when every row is NaN-masked out. Unchecking Auto used to call
    x_data.min()/max() unconditionally, which raises ValueError on an empty
    numpy array and would crash the panel."""
    dataset, chart = _make_dataset_and_chart_with_all_nan_y()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    panel.range_auto_check.setChecked(False)  # must not raise

    assert panel.range_min_spin.isHidden() is False
    assert panel.range_max_spin.isHidden() is False


def _make_project_with_two_datasets_and_series_on_first():
    """A real Project with two datasets: `chart`'s only real series sources
    from `dataset_a`; `dataset_b` is never referenced by any series, so it
    only shows up in the Custom picker if that picker lists every dataset
    in the project (not just ones already on the chart -- see issue #274).
    """
    project = Project(name="Custom Source Project")

    df_a = pd.DataFrame({"time": [1, 2, 3, 4], "value": [10, 20, 30, 40]})
    dataset_a = Dataset(name="dataset-a", data=df_a)
    project.add_item(dataset_a)

    df_b = pd.DataFrame({"t2": [5, 6, 7, 8], "v2": [1.0, 2.0, 3.0, 4.0]})
    dataset_b = Dataset(name="dataset-b", data=df_b)
    project.add_item(dataset_b)

    chart = Chart(id="chart-1", name="chart")
    chart.add_data_series(
        dataset_id=dataset_a.id,
        x_column_id=dataset_a.column_id("time"),
        y_column_id=dataset_a.column_id("value"),
    )
    project.add_item(chart)

    return project, dataset_a, dataset_b, chart


def _select_custom_source(panel, dataset, x_column, y_column):
    """Select "Custom..." and configure its dataset/X/Y combos."""
    custom_index = panel.series_combo.findData(CUSTOM_SERIES_SENTINEL)
    panel.series_combo.setCurrentIndex(custom_index)

    dataset_index = panel.custom_dataset_combo.findData(dataset.id)
    panel.custom_dataset_combo.setCurrentIndex(dataset_index)

    x_index = panel.custom_x_column_combo.findData(dataset.column_id(x_column))
    panel.custom_x_column_combo.setCurrentIndex(x_index)

    y_index = panel.custom_y_column_combo.findData(dataset.column_id(y_column))
    panel.custom_y_column_combo.setCurrentIndex(y_index)


def _show_panel_on_project(app_context, project):
    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock(current_project=project, modification_revision=0)
    panel.show()
    QApplication.processEvents()
    return panel


def _switch_fit_tab(panel, item_type, item_id):
    panel._on_tab_changed({"tab_type": item_type, "tab_id": item_id})


def test_fit_inputs_are_independent_per_tab_and_close_discards_context(app_context):
    project, dataset_a, dataset_b, chart_a = _make_project_with_two_datasets_and_series_on_first()
    chart_b = Chart(id="chart-2", name="second chart")
    chart_b.add_data_series(
        dataset_id=dataset_b.id,
        x_column_id=dataset_b.column_id("t2"),
        y_column_id=dataset_b.column_id("v2"),
    )
    project.add_item(chart_b)
    panel = _show_panel_on_project(app_context, project)

    _switch_fit_tab(panel, "chart", chart_a.id)
    _select_custom_source(panel, dataset_b, "t2", "v2")
    panel.fit_category_combo.setCurrentText("Custom")
    panel.fit_type_combo.setCurrentIndex(panel.fit_type_combo.findText("Custom Function"))
    panel.custom_function_edit.setText("a*x+b")
    panel.custom_params_edit.setText("a,b")
    panel.initial_guess_edit.setText("a=2")
    panel.fit_points_spin.setValue(900)
    panel.confidence_check.setChecked(True)
    panel.r_squared_check.setChecked(False)
    panel.range_auto_check.setChecked(False)
    panel.range_min_spin.setValue(6)
    panel.range_max_spin.setValue(7)
    panel.fit_results = _make_fake_fit_result()

    _switch_fit_tab(panel, "dataset", dataset_a.id)
    assert panel.fit_category_combo.currentText() == panel.fit_category_combo.itemText(0)
    assert panel.fit_type_combo.currentIndex() == 0
    assert panel.custom_function_edit.text() == ""
    assert panel.fit_results is None
    _switch_fit_tab(panel, "chart", chart_b.id)
    assert panel.fit_points_spin.value() == 500
    panel.fit_points_spin.setValue(700)

    _switch_fit_tab(panel, "chart", chart_a.id)
    assert panel.series_combo.currentData() == CUSTOM_SERIES_SENTINEL
    assert panel.custom_dataset_combo.currentData() == dataset_b.id
    assert panel.custom_x_column_combo.currentData() == dataset_b.column_id("t2")
    assert panel.custom_y_column_combo.currentData() == dataset_b.column_id("v2")
    assert panel.fit_type_combo.currentText() == "Custom Function"
    assert panel.fit_category_combo.currentText() == "Custom"
    assert panel.custom_function_edit.text() == "a*x+b"
    assert panel.custom_params_edit.text() == "a,b"
    assert panel.initial_guess_edit.text() == "a=2"
    assert panel.fit_points_spin.value() == 900
    assert panel.confidence_check.isChecked()
    assert not panel.r_squared_check.isChecked()
    assert not panel.range_auto_check.isChecked()
    assert panel.range_min_spin.value() == 6
    assert panel.range_max_spin.value() == 7
    assert panel.fit_results is None
    assert all("fit_results" not in state for state in panel._tab_inputs.values())

    _switch_fit_tab(panel, "chart", chart_b.id)
    assert panel.fit_points_spin.value() == 700
    panel._on_tab_closed({"tab_type": "chart", "tab_id": chart_a.id})
    _switch_fit_tab(panel, "chart", chart_a.id)
    assert panel.fit_points_spin.value() == 500
    assert panel.custom_function_edit.text() == ""
    panel.close()


def _choose_model(panel, category, fit_name):
    panel.fit_category_combo.setCurrentText(category)
    panel.fit_type_combo.setCurrentIndex(panel.fit_type_combo.findData(fit_name))
    assert panel.fit_type_combo.currentData() == fit_name


def test_each_tab_restores_its_model_and_custom_group(app_context, qtbot):
    project, dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    panel = _show_panel_on_project(app_context, project)
    qtbot.addWidget(panel)
    _switch_fit_tab(panel, "chart", chart.id)
    _choose_model(panel, "Periodic", "Damped Sine")
    _switch_fit_tab(panel, "dataset", dataset_a.id)
    _choose_model(panel, "Custom", "Custom Function")
    assert not panel.custom_group.isHidden()

    _switch_fit_tab(panel, "chart", chart.id)
    assert panel.fit_category_combo.currentText() == "Periodic"
    assert panel.fit_type_combo.currentData() == "Damped Sine"
    assert panel.custom_group.isHidden()

    _switch_fit_tab(panel, "dataset", dataset_a.id)
    assert panel.fit_category_combo.currentText() == "Custom"
    assert panel.fit_type_combo.currentData() == "Custom Function"
    assert not panel.custom_group.isHidden()


def test_remembered_models_do_not_leak_into_another_tab(app_context, qtbot):
    project, dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    panel = _show_panel_on_project(app_context, project)
    qtbot.addWidget(panel)
    _switch_fit_tab(panel, "chart", chart.id)
    _choose_model(panel, "Exponential", "Exponential Decay")
    _choose_model(panel, "Periodic", "Damped Sine")

    _switch_fit_tab(panel, "dataset", dataset_a.id)

    assert panel.fit_type_combo.currentData() == "Linear"
    panel.fit_category_combo.setCurrentText("Exponential")
    assert panel.fit_type_combo.currentData() == "Exponential"
    panel.fit_category_combo.setCurrentText("Periodic")
    assert panel.fit_type_combo.currentData() == "Sine"


def test_remembered_models_do_not_leak_into_another_project(app_context, qtbot):
    project, _dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    panel = _show_panel_on_project(app_context, project)
    qtbot.addWidget(panel)
    _switch_fit_tab(panel, "chart", chart.id)
    _choose_model(panel, "Exponential", "Exponential Decay")
    _choose_model(panel, "Periodic", "Damped Sine")

    panel._on_project_changed({})

    assert panel.fit_type_combo.currentData() == "Linear"
    panel.fit_category_combo.setCurrentText("Exponential")
    assert panel.fit_type_combo.currentData() == "Exponential"
    panel.fit_category_combo.setCurrentText("Periodic")
    assert panel.fit_type_combo.currentData() == "Sine"


def test_remembered_model_survives_a_chart_update(app_context, qtbot):
    project, _dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    panel = _show_panel_on_project(app_context, project)
    qtbot.addWidget(panel)
    _switch_fit_tab(panel, "chart", chart.id)
    _choose_model(panel, "Polynomial", "Cubic")
    _choose_model(panel, "Periodic", "Damped Sine")

    panel._on_chart_updated({"chart_id": chart.id, "chart": chart})

    assert panel.fit_type_combo.currentData() == "Damped Sine"
    panel.fit_category_combo.setCurrentText("Polynomial")
    assert panel.fit_type_combo.currentData() == "Cubic"


def test_hidden_fit_panel_restores_latest_tab_without_losing_previous_inputs(app_context):
    project, _dataset_a, _dataset_b, chart_a = _make_project_with_two_datasets_and_series_on_first()
    chart_b = Chart(id="chart-2", name="second chart")
    project.add_item(chart_b)
    panel = _show_panel_on_project(app_context, project)

    _switch_fit_tab(panel, "chart", chart_a.id)
    panel.fit_points_spin.setValue(1111)
    panel.hide()
    _switch_fit_tab(panel, "chart", chart_b.id)
    assert panel.fit_points_spin.value() == 1111
    panel.show()
    QApplication.processEvents()
    assert panel.current_chart is chart_b
    assert panel.fit_points_spin.value() == 500
    _switch_fit_tab(panel, "chart", chart_a.id)
    assert panel.fit_points_spin.value() == 1111
    panel.close()


def test_fit_context_drops_removed_custom_columns_and_remaps_renamed_columns(app_context):
    project, _dataset_a, dataset_b, chart_a = _make_project_with_two_datasets_and_series_on_first()
    chart_b = Chart(id="chart-2", name="second chart")
    project.add_item(chart_b)
    panel = _show_panel_on_project(app_context, project)

    _switch_fit_tab(panel, "chart", chart_a.id)
    _select_custom_source(panel, dataset_b, "t2", "v2")
    saved_x = panel.custom_x_column_combo.currentData()
    _switch_fit_tab(panel, "chart", chart_b.id)
    dataset_b.data.rename(columns={"t2": "renamed"}, inplace=True)
    dataset_b.rename_column("t2", "renamed")
    _switch_fit_tab(panel, "chart", chart_a.id)
    assert panel.custom_x_column_combo.currentData() == saved_x
    assert panel.custom_x_column_combo.currentText() == "renamed"

    _switch_fit_tab(panel, "chart", chart_b.id)
    dataset_b.set_data(dataset_b.data.drop(columns=["renamed"]))
    _switch_fit_tab(panel, "chart", chart_a.id)
    assert panel.custom_x_column_combo.currentData() != saved_x
    assert panel.custom_x_column_combo.currentData() in dataset_b.column_ids
    panel.close()


def test_fit_series_selection_follows_series_after_reorder_and_falls_back_after_delete(app_context):
    project, dataset_a, dataset_b, chart_a = _make_project_with_two_datasets_and_series_on_first()
    chart_a.add_data_series(
        dataset_id=dataset_b.id,
        x_column_id=dataset_b.column_id("t2"),
        y_column_id=dataset_b.column_id("v2"),
    )
    chart_b = Chart(id="chart-2", name="second chart")
    project.add_item(chart_b)
    panel = _show_panel_on_project(app_context, project)

    _switch_fit_tab(panel, "chart", chart_a.id)
    panel.series_combo.setCurrentIndex(1)
    _switch_fit_tab(panel, "chart", chart_b.id)
    chart_a.data_series.reverse()
    _switch_fit_tab(panel, "chart", chart_a.id)
    assert panel.series_combo.currentIndex() == 0
    assert panel.series_combo.currentData().dataset_id == dataset_b.id

    _switch_fit_tab(panel, "chart", chart_b.id)
    chart_a.data_series.pop(0)
    _switch_fit_tab(panel, "chart", chart_a.id)
    assert panel.series_combo.currentIndex() == 0
    assert panel.series_combo.currentData().dataset_id == dataset_a.id
    panel.close()


def test_restore_empty_series_selection_clears_a_current_selection(app_context, qtbot):
    project, _dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    panel = _show_panel_on_project(app_context, project)
    qtbot.addWidget(panel)
    panel.load_chart_object(chart)
    panel.series_combo.setCurrentIndex(-1)
    saved = panel._capture_inputs()
    panel.series_combo.setCurrentIndex(0)

    panel._restore_inputs(saved)

    assert panel.series_combo.currentIndex() == -1
    assert panel._resolve_selected_series() is None
    assert not panel.fit_button.isEnabled()


def test_empty_series_selection_remains_empty_after_leaving_and_returning(app_context, qtbot):
    project, _dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    panel = _show_panel_on_project(app_context, project)
    qtbot.addWidget(panel)
    _switch_fit_tab(panel, "chart", chart.id)
    panel.series_combo.setCurrentIndex(-1)
    _switch_fit_tab(panel, "other", "welcome")

    _switch_fit_tab(panel, "chart", chart.id)

    assert panel.series_combo.currentIndex() == -1


def test_duplicate_series_selection_follows_object_after_reordering(app_context, qtbot):
    project, dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    chart.add_data_series(
        dataset_id=dataset_a.id,
        x_column_id=dataset_a.column_id("time"),
        y_column_id=dataset_a.column_id("value"),
    )
    selected = chart.data_series[1]
    panel = _show_panel_on_project(app_context, project)
    qtbot.addWidget(panel)
    _switch_fit_tab(panel, "chart", chart.id)
    panel.series_combo.setCurrentIndex(1)
    _switch_fit_tab(panel, "other", "welcome")
    chart.data_series.reverse()

    _switch_fit_tab(panel, "chart", chart.id)

    assert panel.series_combo.currentIndex() == 0
    assert panel.series_combo.currentData() is selected


def test_replaced_series_selection_falls_back_to_column_identity(app_context, qtbot):
    project, _dataset_a, dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    chart.add_data_series(
        dataset_id=dataset_b.id,
        x_column_id=dataset_b.column_id("t2"),
        y_column_id=dataset_b.column_id("v2"),
    )
    panel = _show_panel_on_project(app_context, project)
    qtbot.addWidget(panel)
    _switch_fit_tab(panel, "chart", chart.id)
    panel.series_combo.setCurrentIndex(1)
    _switch_fit_tab(panel, "other", "welcome")
    chart.data_series[1] = DataSeries(
        dataset_id=dataset_b.id,
        x_column_id=dataset_b.column_id("t2"),
        y_column_id=dataset_b.column_id("v2"),
    )
    replacement = chart.data_series[1]
    chart.data_series.reverse()

    _switch_fit_tab(panel, "chart", chart.id)

    assert panel.series_combo.currentData() is replacement


def test_project_close_drops_all_fit_tab_inputs(app_context):
    project, _dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    panel = _show_panel_on_project(app_context, project)
    _switch_fit_tab(panel, "chart", chart.id)
    panel.fit_points_spin.setValue(800)
    _switch_fit_tab(panel, "other", "welcome")
    assert panel._tab_inputs

    panel._on_project_changed({})

    assert panel._tab_inputs == {}
    assert panel._active_tab_key is None
    panel.close()


def test_project_loaded_event_drops_fit_tab_inputs(app_context):
    app_context.event_bus = EventBus()
    project, _dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    panel = _show_panel_on_project(app_context, project)
    _switch_fit_tab(panel, "chart", chart.id)
    panel.fit_points_spin.setValue(800)
    _switch_fit_tab(panel, "other", "welcome")
    assert panel._tab_inputs

    app_context.event_bus.emit(ProjectEvents.PROJECT_LOADED, {"project": project, "previous_project": project})

    assert panel._tab_inputs == {}
    assert panel._active_tab_key is None
    assert panel.fit_points_spin.value() == 500
    panel.close()


def test_chart_update_does_not_replace_dataset_tab_context(app_context):
    project, dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()
    panel = _show_panel_on_project(app_context, project)
    _switch_fit_tab(panel, "dataset", dataset_a.id)

    panel._on_chart_updated({"chart": chart})

    assert panel.current_chart is None
    assert panel.series_combo.count() == 0
    panel.close()


def _dispatch_fit_on_chart_a(app_context):
    project, _dataset_a, dataset_b, chart_a = _make_project_with_two_datasets_and_series_on_first()
    chart_b = Chart(id="chart-2", name="second chart")
    chart_b.add_data_series(
        dataset_id=dataset_b.id,
        x_column_id=dataset_b.column_id("t2"),
        y_column_id=dataset_b.column_id("v2"),
    )
    project.add_item(chart_b)
    panel = _show_panel_on_project(app_context, project)
    _switch_fit_tab(panel, "chart", chart_a.id)
    executed = {}

    def _capture_execute(command):
        executed["command"] = command
        return True

    panel.app_context.get_command_executor.return_value.execute_command = _capture_execute
    panel._perform_fit()
    return panel, chart_a, chart_b, executed["command"]


def test_fit_result_is_applied_when_user_returns_to_the_dispatch_tab(app_context):
    panel, chart_a, chart_b, command = _dispatch_fit_on_chart_a(app_context)

    _switch_fit_tab(panel, "chart", chart_b.id)
    _switch_fit_tab(panel, "chart", chart_a.id)
    command.result = _make_fake_fit_result()
    command.fixed_parameters = None
    command.on_complete(CommandResult.SUCCESS)

    assert panel.fit_results is command.result
    assert panel._pending_fit_command is None
    panel.close()


def test_fit_result_is_discarded_while_another_tab_is_active(app_context):
    panel, _chart_a, chart_b, command = _dispatch_fit_on_chart_a(app_context)

    _switch_fit_tab(panel, "chart", chart_b.id)
    command.result = _make_fake_fit_result()
    command.fixed_parameters = None
    command.on_complete(CommandResult.SUCCESS)

    assert panel.fit_results is None
    assert not panel.apply_button.isEnabled()
    assert panel._pending_fit_command is None
    panel.close()


def test_fit_result_is_discarded_when_project_is_modified_on_another_tab(app_context):
    panel, chart_a, chart_b, command = _dispatch_fit_on_chart_a(app_context)

    _switch_fit_tab(panel, "chart", chart_b.id)
    panel.app_context.app_state.modification_revision += 1
    _switch_fit_tab(panel, "chart", chart_a.id)
    command.result = _make_fake_fit_result()
    command.fixed_parameters = None
    command.on_complete(CommandResult.SUCCESS)

    assert panel.fit_results is None
    assert not panel.apply_button.isEnabled()
    assert panel._pending_fit_command is None
    panel.close()


def test_fit_result_is_discarded_after_dispatch_tab_is_closed(app_context):
    panel, chart_a, _chart_b, command = _dispatch_fit_on_chart_a(app_context)

    panel._on_tab_closed({"tab_type": "chart", "tab_id": chart_a.id})
    command.result = _make_fake_fit_result()
    command.fixed_parameters = None
    command.on_complete(CommandResult.SUCCESS)

    assert panel.fit_results is None
    panel.close()


def test_series_combo_gets_custom_sentinel_entry_when_chart_loaded(app_context):
    project, _dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    last_index = panel.series_combo.count() - 1
    assert panel.series_combo.itemData(last_index) == CUSTOM_SERIES_SENTINEL
    assert panel.series_combo.itemText(last_index) == "Custom..."


def test_fit_panel_explains_unsupported_chart_and_disables_fit_controls(app_context):
    chart = Chart(id="box-chart", name="box chart", chart_type="box")
    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    project = Mock()
    project.find_item.return_value = None
    project.get_all_items.return_value = []
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    assert panel.fit_availability_label.text() == "Curve fits aren't available for Box Plot charts. Use an XY chart instead."
    assert panel.fit_availability_label.isHidden() is False
    assert panel.fit_configuration_group.isEnabled() is False
    assert panel.fit_button.isEnabled() is False
    assert panel._perform_fit() is None


def test_fit_panel_explains_series_without_x_column(app_context):
    from pandaplot.models.chart.chart_type import ChartType

    dataset = Dataset(id="values", name="values", data=pd.DataFrame({"value": [1.0, 2.0, 3.0]}))
    chart = Chart(id="hist-chart", name="hist chart", chart_type=ChartType.HIST)
    chart.add_data_series(dataset_id=dataset.id, y_column_id=dataset.column_id("value"))
    project = Mock()
    project.find_item = Mock(return_value=dataset)
    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    assert panel.fit_availability_label.text() == (
        "This series has no X column for curve fitting. Select an XY series or choose Custom... with X and Y columns."
    )
    assert panel.fit_availability_label.isHidden() is False
    assert panel.fit_configuration_group.isEnabled()
    assert panel.fit_button.isEnabled() is False


def test_fit_controls_reenable_for_fit_capable_chart(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    project = Mock()
    project.find_item = Mock(return_value=dataset)
    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    chart.set_chart_type("box")
    panel.load_chart_object(chart)
    assert panel.fit_configuration_group.isEnabled() is False

    chart.set_chart_type("scatter")
    panel.load_chart_object(chart)
    assert panel.fit_availability_label.isHidden()
    assert panel.fit_configuration_group.isEnabled()


def test_no_chart_leaves_series_combo_empty(app_context):
    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = None
    panel.load_chart_object(None)

    assert panel.series_combo.count() == 0


def test_clearing_chart_after_custom_selected_hides_custom_widget(app_context):
    """Regression test (PR review): load_chart_object(None) clears the
    combo and returns early, before _on_series_changed() would normally run
    to hide custom_source_widget -- it must hide the widget itself instead,
    otherwise switching away from a chart tab with "Custom..." selected
    left the picker visible with no chart (or selection) backing it."""
    project, dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    _select_custom_source(panel, dataset_a, "time", "value")
    assert panel.custom_source_widget.isHidden() is False

    panel.load_chart_object(None)

    assert panel.custom_source_widget.isHidden() is True


def test_custom_source_widget_hidden_until_custom_selected(app_context):
    project, dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    assert panel.custom_source_widget.isHidden() is True

    _select_custom_source(panel, dataset_a, "time", "value")

    assert panel.custom_source_widget.isHidden() is False


def test_selecting_custom_populates_dataset_combo_with_every_project_dataset(app_context):
    project, dataset_a, dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    custom_index = panel.series_combo.findData(CUSTOM_SERIES_SENTINEL)
    panel.series_combo.setCurrentIndex(custom_index)

    dataset_ids = {
        panel.custom_dataset_combo.itemData(i)
        for i in range(panel.custom_dataset_combo.count())
    }
    assert dataset_ids == {dataset_a.id, dataset_b.id}


def test_get_current_data_uses_custom_source_when_selected(app_context):
    project, _dataset_a, dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    _select_custom_source(panel, dataset_b, "t2", "v2")

    result = panel.get_current_data()

    assert result is not None
    _df, _mask, x_data, y_data, series = result
    assert series.dataset_id == dataset_b.id
    assert list(x_data) == [5, 6, 7, 8]
    assert list(y_data) == [1.0, 2.0, 3.0, 4.0]


def test_resolve_selected_series_returns_none_when_custom_selection_incomplete(app_context):
    project, _dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    custom_index = panel.series_combo.findData(CUSTOM_SERIES_SENTINEL)
    panel.series_combo.setCurrentIndex(custom_index)
    # Dataset gets auto-selected by _populate_custom_dataset_combo, but X/Y
    # default to whatever _populate_custom_column_combos seeds (dataset_a's
    # own first two columns) -- clear them to simulate an incomplete pick.
    panel.custom_x_column_combo.setCurrentIndex(-1)
    panel.custom_y_column_combo.setCurrentIndex(-1)

    assert panel.get_current_data() is None


def test_apply_fit_uses_custom_source_dataset_and_columns(app_context):
    project, _dataset_a, dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    _select_custom_source(panel, dataset_b, "t2", "v2")

    panel.fit_results = _make_fake_fit_result()

    executed = {}

    def _capture_execute(command):
        executed["command"] = command
        return True

    panel.app_context.get_command_executor.return_value.execute_command = _capture_execute

    panel._apply_fit()

    command = executed["command"]
    assert isinstance(command, ApplyFitCommand)
    assert command.source_dataset_id == dataset_b.id
    assert command.source_x_column == "t2"
    assert command.source_y_column == "v2"


def test_switching_back_to_real_series_hides_custom_widget(app_context):
    project, dataset_a, _dataset_b, chart = _make_project_with_two_datasets_and_series_on_first()

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    _select_custom_source(panel, dataset_a, "time", "value")
    assert panel.custom_source_widget.isHidden() is False

    panel.series_combo.setCurrentIndex(0)

    assert panel.custom_source_widget.isHidden() is True


def _build_panel_ready_to_fit(app_context):
    """Build a FitPanel loaded with a chart/series that has enough data
    points and a mocked `execute_command` that captures the dispatched
    `PerformFitCommand` and returns True (simulating a successful async
    dispatch)."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    executed = {}

    def _capture_execute(command):
        executed["command"] = command
        return True

    panel.app_context.get_command_executor.return_value.execute_command = _capture_execute

    return panel, executed


def test_perform_fit_discards_stale_result_after_switch_to_duplicate_series(app_context, qtbot):
    panel, executed = _build_panel_ready_to_fit(app_context)
    qtbot.addWidget(panel)
    source = panel.current_chart.data_series[0]
    panel.current_chart.add_data_series(
        dataset_id=source.dataset_id,
        x_column_id=source.x_column_id,
        y_column_id=source.y_column_id,
    )
    panel.load_chart_object(panel.current_chart)
    panel._perform_fit()
    command = executed["command"]
    panel.series_combo.setCurrentIndex(1)
    command.result = _make_fake_fit_result()
    command.fixed_parameters = None

    command.on_complete(CommandResult.SUCCESS)

    assert panel.fit_results is None
    assert not panel.apply_button.isEnabled()


def test_perform_fit_discards_stale_result_after_chart_switch(app_context):
    """Regression test (PR review): chart/series navigation stays enabled
    while a fit computes in the background. If the user switches to a
    different chart/series before the result comes back, installing it into
    fit_results/apply_button would silently attach the wrong chart's fit
    data to whatever is now selected."""
    panel, executed = _build_panel_ready_to_fit(app_context)

    panel._perform_fit()
    command = executed["command"]

    # Switch to a different chart while the fit is still "running".
    other_dataset, other_chart = _make_dataset_and_chart_with_id_only_series()
    other_chart.id = "chart-2"
    panel.app_context.app_state.current_project.find_item = Mock(return_value=other_dataset)
    panel.load_chart_object(other_chart)

    command.result = _make_fake_fit_result()
    command.fixed_parameters = None
    command.on_complete(CommandResult.SUCCESS)

    # The stale result must not have been installed over the new context.
    assert panel.fit_results is None
    assert panel.apply_button.isEnabled() is False
    # But the panel isn't stuck busy either -- the fit did finish, just for
    # a context that's no longer current.
    assert panel.busy_spinner.is_running is False
    assert panel.fit_button.isEnabled() is True


def test_perform_fit_completion_keeps_fit_disabled_after_switch_to_unsupported_chart(app_context):
    """Regression test (PR review): an in-flight fit completing after the user
    loads a chart without fit support must not re-enable the Fit button."""
    panel, executed = _build_panel_ready_to_fit(app_context)

    panel._perform_fit()
    command = executed["command"]

    panel.app_context.app_state.current_project.get_all_items = Mock(return_value=[])
    panel.load_chart_object(Chart(id="box-chart", name="box chart", chart_type="box"))
    assert panel.fit_button.isEnabled() is False

    command.result = _make_fake_fit_result()
    command.fixed_parameters = None
    command.on_complete(CommandResult.SUCCESS)

    assert panel.busy_spinner.is_running is False
    assert panel.fit_button.isEnabled() is False
    assert panel.fit_availability_label.isHidden() is False


def test_perform_fit_success_path_populates_results_and_stops_spinner(app_context):
    panel, executed = _build_panel_ready_to_fit(app_context)

    panel._perform_fit()

    command = executed["command"]
    assert panel.busy_spinner.is_running is True
    assert panel.fit_button.isEnabled() is False

    command.result = _make_fake_fit_result()
    command.fixed_parameters = None
    command.on_complete(CommandResult.SUCCESS)

    assert panel.busy_spinner.is_running is False
    assert panel.fit_button.isEnabled() is True
    assert panel.apply_button.isEnabled() is True
    assert panel.fit_results is command.result
    assert panel.equation_label.text() == (command.result.equation or "No equation")
    assert "Fit Type: Linear" in panel.results_text.toPlainText()


def test_perform_fit_is_a_no_op_while_a_fit_is_already_pending(app_context):
    """Regression test (PR review): update_data_points_display() (fired by
    unrelated range/series-change signals) re-enables fit_button based only
    on data validity, not on whether a fit is already running -- so a click
    reaching _perform_fit() must still be rejected while a fit is pending,
    even if the button looked clickable."""
    panel, executed = _build_panel_ready_to_fit(app_context)

    panel._perform_fit()
    first_command = executed["command"]
    assert panel._pending_fit_command is first_command

    # Simulate the button having been (incorrectly) re-enabled by an
    # unrelated handler while the first fit is still in flight.
    panel.fit_button.setEnabled(True)

    second_attempted = {}

    def _capture_second(command):
        second_attempted["command"] = command
        return True

    panel.app_context.get_command_executor.return_value.execute_command = _capture_second
    panel._perform_fit()

    assert "command" not in second_attempted  # no second dispatch happened
    assert panel._pending_fit_command is first_command  # first reference untouched


def test_update_data_points_display_keeps_fit_button_disabled_while_pending(app_context):
    panel, _executed = _build_panel_ready_to_fit(app_context)

    panel._perform_fit()
    assert panel._pending_fit_command is not None

    panel.update_data_points_display()

    assert panel.fit_button.isEnabled() is False


def test_perform_fit_disables_apply_while_a_refit_is_in_flight(app_context):
    """Regression test (PR review): Apply must not stay enabled -- bound to
    the *previous* fit_results -- while a new fit is still computing in the
    background, or clicking it mid-flight would silently commit stale data."""
    panel, executed = _build_panel_ready_to_fit(app_context)

    # A previous fit already succeeded, so Apply starts out enabled and
    # fit_results points at the first result.
    panel._perform_fit()
    first_command = executed["command"]
    first_command.result = _make_fake_fit_result()
    first_command.fixed_parameters = None
    first_command.on_complete(CommandResult.SUCCESS)
    assert panel.apply_button.isEnabled() is True
    first_result = panel.fit_results

    # Trigger a second fit; while it's in flight, Apply must be disabled so
    # it can't commit `first_result` again under the user's belief they're
    # applying the fit they just requested.
    panel._perform_fit()

    assert panel.apply_button.isEnabled() is False
    assert panel.fit_results is first_result  # unchanged until the new fit completes


def test_perform_fit_sync_dispatch_failure_restores_previous_apply_state(app_context):
    """A dispatch failure (e.g. a fit already in progress) never reaches
    on_complete, so the previous fit is still valid -- Apply's enabled state
    must be restored to what it was, not left disabled."""
    panel, executed = _build_panel_ready_to_fit(app_context)

    panel._perform_fit()
    first_command = executed["command"]
    first_command.result = _make_fake_fit_result()
    first_command.fixed_parameters = None
    first_command.on_complete(CommandResult.SUCCESS)
    assert panel.apply_button.isEnabled() is True

    panel.app_context.get_command_executor.return_value.execute_command = lambda command: False

    panel._perform_fit()

    assert panel.apply_button.isEnabled() is True


def test_perform_fit_failure_path_shows_error_and_stops_spinner(app_context):
    panel, executed = _build_panel_ready_to_fit(app_context)

    panel._perform_fit()

    command = executed["command"]
    command.error_message = "Fit did not converge"
    command.error_description = ErrorDescription(reason="The fit did not converge.", next_step="Try another model.", details="")
    command.on_complete(CommandResult.FAILURE)

    assert panel.busy_spinner.is_running is False
    assert panel.fit_button.isEnabled() is True
    assert panel.apply_button.isEnabled() is False
    assert panel.fit_results is None
    assert panel.status_message.kind() is StatusKind.ERROR
    assert panel.status_message.message() == "The fit did not converge. Try another model."
    assert panel.results_text.toPlainText() == ""
    assert "background-color: transparent;" in panel.results_text.styleSheet()


def test_scipy_non_convergence_shows_plain_text_without_library_wording(app_context, monkeypatch):
    import scipy.optimize

    from pandaplot.services.fit.fit_service import FitService

    panel, executed = _build_panel_ready_to_fit(app_context)
    panel._perform_fit()

    command = executed["command"]
    command.task_scheduler = SyncTaskScheduler()
    command.fit_service = FitService()
    monkeypatch.setattr(scipy.optimize, "curve_fit", Mock(side_effect=RuntimeError(
        "Optimal parameters not found: Number of calls to function has reached maxfev = 800."
    )))
    command.execute()

    text = panel.status_message.message()
    assert text == "The fit did not converge for this data. Try another model or a narrower X range."
    assert "RuntimeError" not in text
    assert "Optimal parameters" not in text
    assert "maxfev" not in text


def test_failed_fit_without_a_description_shows_a_generic_plain_text(app_context):
    panel, executed = _build_panel_ready_to_fit(app_context)
    panel._perform_fit()

    command = executed["command"]
    command.error_message = "raw text"
    command.error_description = None
    command.on_complete(CommandResult.FAILURE)

    assert panel.status_message.message() == "The fit could not be calculated."


def test_perform_fit_sync_dispatch_failure_stops_spinner_without_on_complete(app_context):
    """When execute_command() returns False (e.g. a fit already in
    progress), on_complete never fires -- _perform_fit itself must undo the
    spinner/button state it set before dispatching."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    executed = {}

    def _capture_execute(command):
        executed["command"] = command
        return False

    panel.app_context.get_command_executor.return_value.execute_command = _capture_execute

    panel._perform_fit()

    command = executed["command"]
    assert panel.busy_spinner.is_running is False
    assert panel.fit_button.isEnabled() is True
    assert panel._pending_fit_command is None
    # on_complete's effects (populating fit_results, enabling apply_button)
    # must not have happened -- it was never invoked.
    assert panel.fit_results is None
    assert panel.apply_button.isEnabled() is False
    assert command.result is None


def test_range_labels_show_placeholder_when_no_valid_data_points(app_context):
    """Regression test: the Auto-mode range labels must not crash (and
    should fall back to a placeholder) when the current series has no valid
    (x, y) points left after NaN masking."""
    dataset, chart = _make_dataset_and_chart_with_all_nan_y()

    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)  # must not raise

    assert panel.range_min_value_label.text() == "—"
    assert panel.range_max_value_label.text() == "—"


class TestFitPanelSeriesSelectedEvent:
    """Clicking a data series on the chart canvas or its legend (#341,
    #107) should also select it here as the fit source; a fitted-curve
    click is ignored, since a fit isn't itself a valid source for a new
    fit."""

    def _make_two_series_chart(self):
        df = pd.DataFrame({"time": [1, 2, 3, 4], "value": [10, 20, 30, 40]})
        dataset = Dataset(id="ds-1", name="dataset", data=df)
        chart = Chart(id="chart-1", name="chart")
        chart.add_data_series(dataset_id=dataset.id, x_column="time", y_column="value", label="First")
        chart.add_data_series(dataset_id=dataset.id, x_column="time", y_column="value", label="Second")
        return dataset, chart

    def test_series_click_selects_matching_combo_row(self, app_context):
        dataset, chart = self._make_two_series_chart()
        project = Mock()
        project.find_item = Mock(return_value=dataset)

        panel = FitPanel(app_context)
        panel.show()
        panel.app_context.app_state = Mock()
        panel.app_context.app_state.current_project = project
        panel.load_chart_object(chart)
        panel.series_combo.setCurrentIndex(0)

        panel._on_series_selected_event(
            {"chart_id": "chart-1", "kind": "series", "index": 1}
        )

        assert panel.series_combo.currentIndex() == 1
        assert panel.series_combo.currentData() is chart.data_series[1]

    def test_fit_click_is_ignored(self, app_context):
        """A fit isn't a valid source for a new fit -- selection must not
        change."""
        dataset, chart = self._make_two_series_chart()
        project = Mock()
        project.find_item = Mock(return_value=dataset)

        panel = FitPanel(app_context)
        panel.show()
        panel.app_context.app_state = Mock()
        panel.app_context.app_state.current_project = project
        panel.load_chart_object(chart)
        panel.series_combo.setCurrentIndex(0)

        panel._on_series_selected_event(
            {"chart_id": "chart-1", "kind": "fit", "index": 0}
        )

        assert panel.series_combo.currentIndex() == 0

    def test_ignores_event_while_panel_is_hidden(self, app_context):
        dataset, chart = self._make_two_series_chart()
        project = Mock()
        project.find_item = Mock(return_value=dataset)

        panel = FitPanel(app_context)
        panel.app_context.app_state = Mock()
        panel.app_context.app_state.current_project = project
        panel.load_chart_object(chart)
        panel.series_combo.setCurrentIndex(0)

        assert panel.isVisible() is False
        panel._on_series_selected_event(
            {"chart_id": "chart-1", "kind": "series", "index": 1}
        )

        assert panel.series_combo.currentIndex() == 0

    def test_ignores_event_for_a_different_chart(self, app_context):
        dataset, chart = self._make_two_series_chart()
        project = Mock()
        project.find_item = Mock(return_value=dataset)

        panel = FitPanel(app_context)
        panel.show()
        panel.app_context.app_state = Mock()
        panel.app_context.app_state.current_project = project
        panel.load_chart_object(chart)
        panel.series_combo.setCurrentIndex(0)

        panel._on_series_selected_event(
            {"chart_id": "some-other-chart", "kind": "series", "index": 1}
        )

        assert panel.series_combo.currentIndex() == 0

    def test_series_click_still_selects_after_a_reset_replaced_the_series_objects(self, app_context):
        """PR #416 review: Reset (and undo of a dataset delete) swap
        deep-copied DataSeries into the chart and publish CHART_UPDATED
        with only chart_id. The combo kept the old objects, so the
        identity-based click sync never matched again."""
        dataset, chart = self._make_two_series_chart()
        project = Mock()
        project.find_item = Mock(return_value=dataset)

        panel = FitPanel(app_context)
        panel.show()
        panel.app_context.app_state = Mock()
        panel.app_context.app_state.current_project = project
        panel.load_chart_object(chart)

        restore_chart_state(chart, snapshot_chart_state(chart))  # new DataSeries objects
        panel._on_chart_updated({"chart_id": "chart-1"})
        panel._on_series_selected_event({"chart_id": "chart-1", "kind": "series", "index": 1})

        assert panel.series_combo.currentData() is chart.data_series[1]

    def test_a_chart_id_only_update_that_replaced_nothing_keeps_the_fit_results(self, app_context):
        """A live style edit publishes the same chart_id-only event without
        replacing any series -- it must not reload (which clears results)."""
        dataset, chart = self._make_two_series_chart()
        project = Mock()
        project.find_item = Mock(return_value=dataset)

        panel = FitPanel(app_context)
        panel.show()
        panel.app_context.app_state = Mock()
        panel.app_context.app_state.current_project = project
        panel.load_chart_object(chart)
        fit_result = _make_fake_fit_result()
        panel.fit_results = fit_result

        panel._on_chart_updated({"chart_id": "chart-1"})

        assert panel.fit_results is fit_result


def test_apply_stays_disabled_with_a_tooltip_on_a_chart_type_that_does_not_allow_fits(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    chart.set_chart_type("scatter3d")
    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)
    panel.fit_results = _make_fake_fit_result()

    panel._update_apply_enabled()

    assert panel.apply_button.isEnabled() is False
    assert "3D Scatter" in panel.apply_button.toolTip()


def test_apply_is_enabled_once_a_fit_result_exists_on_a_chart_type_that_allows_fits(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)
    panel.fit_results = _make_fake_fit_result()

    panel._update_apply_enabled()

    assert panel.apply_button.isEnabled() is True
    assert panel.apply_button.toolTip() == ""


def test_apply_goes_stale_after_a_live_type_switch_to_a_disallowed_type(app_context):
    """PR #416 round-2 review: a live chart-type switch (Chart tab's combo,
    ChartTab._on_chart_type_index_changed -> set_chart_type) publishes
    CHART_UPDATED with only chart_id, since no series objects are replaced.
    Apply's enabled/tooltip state must still be recomputed for it."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.show()
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)
    panel.fit_results = _make_fake_fit_result()
    panel._update_apply_enabled()
    assert panel.apply_button.isEnabled() is True

    chart.set_chart_type("colormap")
    panel._on_chart_updated({"chart_id": chart.id})

    assert panel.apply_button.isEnabled() is False
    assert "Color Map" in panel.apply_button.toolTip()


def test_apply_goes_fresh_again_after_a_live_type_switch_back_to_an_allowed_type(app_context):
    """Reverse case of the above: switching back to an allowed type live
    must clear the stale tooltip and offer the chart's series again."""
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    chart.set_chart_type("colormap")
    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.show()
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)
    panel.fit_results = _make_fake_fit_result()
    panel._update_apply_enabled()
    assert panel.apply_button.isEnabled() is False

    chart.set_chart_type("line")
    panel._on_chart_updated({"chart_id": chart.id})

    # The series combo was empty on the disallowed type, so it reloads (which
    # clears the stale result); Apply stays off until a new fit runs, but the
    # "isn't available" tooltip is gone and the series are offered again.
    assert panel.series_combo.count() > 0
    assert panel.apply_button.toolTip() == "Perform a fit first."


def test_apply_fit_passes_the_fitted_series_y_axis(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    chart.data_series[0].y_axis = YAxis.SECONDARY
    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)
    panel.fit_results = _make_fake_fit_result()

    executed = {}

    def _capture_execute(command):
        executed["command"] = command
        return True

    panel.app_context.get_command_executor.return_value.execute_command = _capture_execute

    panel._apply_fit()

    assert executed["command"].y_axis == YAxis.SECONDARY


def test_load_chart_object_offers_no_series_when_chart_type_disallows_fits(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    project = Mock()
    project.find_item = Mock(return_value=dataset)
    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    panel.load_chart_object(chart)
    assert panel.series_combo.count() > 1

    chart.set_chart_type(ChartType.STACKED_BAR)
    panel.load_chart_object(chart)

    assert panel.current_chart is chart
    assert panel.series_combo.count() == 0

    chart.set_chart_type(ChartType.BAR)
    panel.load_chart_object(chart)

    assert panel.series_combo.count() > 1


def _make_hist_panel(app_context):
    from pandaplot.models.chart.chart_type import ChartType

    dataset = Dataset(id="values", name="values", data=pd.DataFrame({"value": [1.0, 2.0, 3.0, 4.0, 5.0]}))
    chart = Chart(id="hist-chart", name="hist chart", chart_type=ChartType.HIST)
    chart.add_data_series(dataset_id=dataset.id, y_column_id=dataset.column_id("value"))
    project = Mock()
    project.find_item = Mock(return_value=dataset)
    project.get_all_items = Mock(return_value=[dataset])
    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)
    return panel


def test_custom_mode_with_incomplete_picks_does_not_show_no_x_column_reason(app_context):
    """Regression test for #468: Custom... is a user-in-progress state, not a series without X."""
    panel = _make_hist_panel(app_context)
    assert panel.fit_availability_label.isHidden() is False

    panel.series_combo.setCurrentIndex(panel.series_combo.findData(CUSTOM_SERIES_SENTINEL))
    panel.custom_x_column_combo.setCurrentIndex(-1)

    assert panel._resolve_selected_series() is None
    assert panel._fit_unavailable_reason() is None
    assert panel.fit_availability_label.isHidden() is True


def test_fit_button_disabled_with_reason_tooltip_for_series_without_x_column(app_context):
    """Regression test for #469: a series-level unavailable reason must not leave Fit clickable."""
    panel = _make_hist_panel(app_context)

    assert panel.fit_availability_label.isHidden() is False
    assert panel.fit_button.isEnabled() is False
    assert panel.fit_button.toolTip() == panel.fit_availability_label.text()


def test_switching_to_unsupported_chart_clears_stale_points_and_range_warning(app_context):
    """Regression test for #470: chart-level disallowance must clear the previous chart's readouts."""
    panel, _executed = _build_panel_ready_to_fit(app_context)
    assert panel.data_points_label.text() != "No data selected"
    panel.range_warning_label.setVisible(True)

    panel.app_context.app_state.current_project.get_all_items = Mock(return_value=[])
    panel.load_chart_object(Chart(id="box-chart", name="box chart", chart_type="box"))

    assert panel.data_points_label.text() == "No data selected"
    assert panel.range_min_value_label.text() == "—"
    assert panel.range_max_value_label.text() == "—"
    assert panel.range_warning_label.isHidden() is True
    assert panel.data_points_warning_icon.isHidden() is True


def test_data_points_warning_is_a_warning_icon_without_emoji(app_context):
    panel = FitPanel(app_context)

    icon = panel.data_points_warning_icon
    assert isinstance(icon, IconLabel)
    assert icon.icon_name == "warning"
    assert icon.text() == ""
    assert_tinted(strongest_pixel(icon.pixmap()), design_tokens()["status_modified_text"])


def test_data_points_warning_icon_shows_with_its_tooltip_when_no_data_is_selected(app_context):
    panel = FitPanel(app_context)

    panel.update_data_points_display()

    icon = panel.data_points_warning_icon
    assert icon.isHidden() is False
    assert icon.toolTip() == "Select a chart series with valid data to perform a fit."


def test_data_points_warning_icon_hides_again_once_data_is_available(app_context):
    panel, _executed = _build_panel_ready_to_fit(app_context)

    panel.update_data_points_display()

    assert panel.data_points_warning_icon.isHidden() is True


def test_data_points_warning_icon_follows_the_theme(app_context):
    panel = FitPanel(app_context)
    app_context.get_manager.return_value.get_design_tokens.return_value["status_modified_text"] = "#00AA00"

    panel._apply_theme()

    assert_tinted(strongest_pixel(panel.data_points_warning_icon.pixmap()), "#00AA00")


def _panel_with_too_few_points(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    project = Mock()
    project.find_item = Mock(return_value=dataset)
    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)
    panel.fit_type_combo.setCurrentText("Quintic (polynomial, degree 5)")
    return panel


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_data_points_text_shares_the_warning_icon_colour(app_context, theme):
    tokens = design_tokens(theme)
    warning_colour = tokens["status_modified_text"]
    app_context.get_manager.return_value.get_design_tokens.return_value = tokens

    panel = _panel_with_too_few_points(app_context)

    assert panel.data_points_label.text() == "4 points"
    assert panel.data_points_warning_icon.isHidden() is False
    assert f"color: {warning_colour}" in panel.data_points_label.styleSheet()
    assert "red" not in panel.data_points_label.styleSheet()
    assert_tinted(strongest_pixel(panel.data_points_warning_icon.pixmap()), warning_colour)


def test_data_points_text_follows_a_theme_change(app_context):
    panel = _panel_with_too_few_points(app_context)
    app_context.get_manager.return_value.get_design_tokens.return_value["status_modified_text"] = "#00AA00"

    panel._apply_theme()

    assert "color: #00AA00" in panel.data_points_label.styleSheet()
    assert_tinted(strongest_pixel(panel.data_points_warning_icon.pixmap()), "#00AA00")


def test_range_warning_uses_the_theme_warning_colour(app_context):
    # A sentinel distinct from every real token, so the assertion proves which token the label uses.
    app_context.get_manager.return_value.get_design_tokens.return_value = design_tokens(status_modified_text="#123456")
    panel = FitPanel(app_context)
    panel._apply_theme()

    assert "color: #123456" in panel.range_warning_label.styleSheet()
    assert "red" not in panel.range_warning_label.styleSheet()

    app_context.get_manager.return_value.get_design_tokens.return_value["status_modified_text"] = "#00AA00"
    panel._apply_theme()

    assert "color: #00AA00" in panel.range_warning_label.styleSheet()


def test_availability_label_uses_theme_warning_color(app_context):
    # A sentinel distinct from every real token, so the assertion proves which token the label uses.
    app_context.get_manager.return_value.get_design_tokens.return_value = design_tokens(status_modified_text="#123456")
    panel = FitPanel(app_context)
    panel._apply_theme()

    assert "#123456" in panel.fit_availability_label.styleSheet()


def test_panel_refresh_does_not_crash_when_series_dataset_has_no_data(app_context):
    from pandaplot.models.chart.chart_type import ChartType

    dataset = Dataset(id="empty", name="empty")
    dataset.data = None  # the constructor normalizes None to an empty frame; this state arises later
    chart = Chart(id="line-chart", name="line chart", chart_type=ChartType.LINE)
    series = chart.add_data_series(dataset_id=dataset.id, y_column_id="y")
    series.x_column = "x"  # legacy name-only reference, resolves without reading dataset.data
    project = Mock()
    project.find_item = Mock(return_value=dataset)
    project.get_all_items = Mock(return_value=[dataset])
    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project

    panel.load_chart_object(chart)

    assert panel.fit_button.isEnabled() is False


def test_no_x_column_hint_ignores_a_leading_fit_series(app_context):
    """A fit is never offered as a source, so a fit at index 0 (which does
    carry x column ids) must not hide the hint for the series that are."""
    from pandaplot.models.chart.chart_type import ChartType
    from pandaplot.models.chart.fit_style import FitStyle

    dataset = Dataset(id="values", name="values", data=pd.DataFrame({"value": [1.0, 2.0, 3.0]}))
    chart = Chart(id="hist-chart", name="hist chart", chart_type=ChartType.HIST)
    chart.add_fit_series(dataset.id, np.array([1.0, 2.0]), np.array([1.0, 2.0]), "Fit", FitStyle(fit_type="Linear"),
                         source_x_column_id=dataset.column_id("value"), source_y_column_id=dataset.column_id("value"))
    chart.add_data_series(dataset_id=dataset.id, y_column_id=dataset.column_id("value"))
    project = Mock()
    project.find_item = Mock(return_value=dataset)
    panel = FitPanel(app_context)
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)

    assert all(panel.series_combo.itemData(row) is not chart.data_series[0] for row in range(panel.series_combo.count()))
    assert "no X column" in panel.fit_availability_label.text()


def test_live_switch_to_a_type_that_disallows_fits_disables_the_fit_controls_and_keeps_results(app_context):
    dataset, chart = _make_dataset_and_chart_with_id_only_series()
    project = Mock()
    project.find_item = Mock(return_value=dataset)

    panel = FitPanel(app_context)
    panel.show()
    panel.app_context.app_state = Mock()
    panel.app_context.app_state.current_project = project
    panel.load_chart_object(chart)
    panel.fit_results = _make_fake_fit_result()
    assert panel.fit_configuration_group.isEnabled()

    chart.set_chart_type("colormap")
    panel._on_chart_updated({"chart_id": chart.id})

    assert panel.fit_configuration_group.isEnabled() is False
    assert panel.series_combo.isEnabled() is False
    assert panel.fit_button.isEnabled() is False
    assert panel.fit_results is not None


def test_function_menu_belongs_to_the_panel(app_context):
    """A parentless menu outlives its panel as a top-level widget that every later stylesheet change re-polishes (#648)."""
    panel = FitPanel(app_context)
    menu = panel.menu

    assert menu.parent() is panel

    shiboken6.delete(panel)

    assert not shiboken6.isValid(menu)
