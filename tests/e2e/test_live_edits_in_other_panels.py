"""An edit in Chart Properties reaches the panels that use the chart's series (#332), in the real window."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox

from pandaplot.commands.project.chart import RemoveSeriesCommand
from pandaplot.gui.components.sidebar.chart_analysis.chart_analysis_panel import ChartAnalysisPanel
from pandaplot.gui.components.sidebar.chart_signal.chart_signal_analysis_panel import ChartSignalAnalysisPanel
from pandaplot.gui.components.sidebar.chart_transform.chart_transform_panel import ChartTransformPanel
from pandaplot.gui.components.sidebar.fit.fit_panel import FitPanel
from pandaplot.models.events import ChartEvents
from tests.e2e.live_chart import LiveChart, column_id


def fit_panel(live: LiveChart, *, fitted: bool = True) -> FitPanel:
    """The Fit panel, by default showing the result of a linear fit of the first series."""
    panel = live.window.sidebar.panel_area.panels["fit"]
    assert isinstance(panel, FitPanel)
    if fitted:
        live.show_panel("fit")
        live.click(panel.fit_button)
        live.qtbot.waitUntil(lambda: panel.fit_results is not None)
        assert panel.apply_button.isEnabled()
    return panel


def entries(combo: QComboBox) -> list[str]:
    return [combo.itemText(row) for row in range(combo.count())]


def pick_column(live: LiveChart, how: str) -> None:
    """Change what the first series plots."""
    if how == "dataset":
        live.pick(live.data_tab.dataset_combo, "second")
    else:
        live.pick(live.data_tab.x_column_combo if how == "x" else live.data_tab.y_column_combo, "y2")


def edit_first_series(live: LiveChart, how: str, *, fit_panel_visible: bool) -> None:
    """Make an edit in Chart Properties; the Fit panel is hidden meanwhile unless it floats beside it."""
    if fit_panel_visible:
        # Only one panel shows in the sidebar, so drive the controls of the hidden properties panel directly.
        series = live.chart.data_series[0]
        if how == "label":
            live.data_tab.series_label_edit.selectAll()
            live.qtbot.keyClicks(live.data_tab.series_label_edit, "Renamed")
        else:
            combo = live.data_tab.dataset_combo if how == "dataset" else live.data_tab.x_column_combo if how == "x" else live.data_tab.y_column_combo
            combo.setCurrentIndex(combo.findText("second" if how == "dataset" else "y2"))
        assert live.chart.data_series[0] is series
        return
    live.show_panel("chart_properties")
    live.open_tab("Data")
    if how == "label":
        live.type_label("Renamed")
    else:
        pick_column(live, how)


@pytest.mark.parametrize("visible", [True, False])
@pytest.mark.parametrize("how", ["dataset", "x", "y"])
def test_changing_what_a_series_plots_drops_its_fit_result(live: LiveChart, how: str, *, visible: bool) -> None:
    panel = fit_panel(live)
    panel.fit_points_spin.setValue(321)

    edit_first_series(live, how, fit_panel_visible=visible)
    live.show_panel("fit")

    assert panel.fit_results is None
    assert not panel.apply_button.isEnabled()
    assert panel.results_text.toPlainText() == ""
    assert panel.series_combo.currentData() is live.chart.data_series[0]
    assert panel.fit_points_spin.value() == 321
    assert panel.fit_button.isEnabled()


@pytest.mark.parametrize("visible", [True, False])
def test_a_new_label_shows_in_the_fit_panel_and_keeps_the_result(live: LiveChart, *, visible: bool) -> None:
    panel = fit_panel(live)
    panel.fit_points_spin.setValue(321)
    results, text = panel.fit_results, panel.results_text.toPlainText()

    edit_first_series(live, "label", fit_panel_visible=visible)
    live.show_panel("fit")

    assert entries(panel.series_combo) == ["Renamed", "S y2", "Custom..."]
    assert panel.fit_results is results
    assert panel.results_text.toPlainText() == text
    assert panel.apply_button.isEnabled()
    assert panel.fit_points_spin.value() == 321


def test_the_name_of_a_series_without_a_label_follows_its_columns(live: LiveChart) -> None:
    panel = fit_panel(live, fitted=False)
    live.chart.data_series[0].label = ""
    live.pick(live.data_tab.y_column_combo, "err")
    live.show_panel("fit")
    assert entries(panel.series_combo)[0] == "err vs x"


def test_undoing_a_label_keeps_the_fit_result(live: LiveChart) -> None:
    panel = fit_panel(live)
    results = panel.fit_results
    edit_first_series(live, "label", fit_panel_visible=False)
    live.show_panel("fit")

    live.undo()

    assert entries(panel.series_combo)[0] == "S y1"
    assert panel.fit_results is results
    assert panel.apply_button.isEnabled()
    live.click(panel.apply_button)
    assert live.chart.data_series[-1].y_column_id == column_id(live.first, "y1")


def test_undoing_a_column_change_drops_the_fit_of_the_other_column(live: LiveChart) -> None:
    live.select_series(1)
    live.pick(live.data_tab.y_column_combo, "err")
    panel = fit_panel(live, fitted=False)
    live.show_panel("fit")
    panel.series_combo.setCurrentIndex(1)
    live.click(panel.fit_button)
    live.qtbot.waitUntil(lambda: panel.fit_results is not None)

    live.undo()

    assert panel.fit_results is None
    assert not panel.apply_button.isEnabled()
    assert panel.series_combo.currentData() is live.chart.data_series[1]


def test_a_column_change_undone_before_the_fit_panel_shows_keeps_the_result(live: LiveChart) -> None:
    panel = fit_panel(live)
    results = panel.fit_results
    edit_first_series(live, "y", fit_panel_visible=False)
    live.undo()
    live.show_panel("fit")

    assert panel.fit_results is results
    assert panel.series_combo.currentData() is live.chart.data_series[0]


def test_a_change_made_while_the_panel_was_hidden_survives_a_visit_to_another_tab(live: LiveChart) -> None:
    panel = fit_panel(live)
    edit_first_series(live, "y", fit_panel_visible=False)
    live.window.tab_container.open_tab(live.second.id)
    QApplication.processEvents()
    live.window.tab_container.open_tab(live.chart.id)
    live.show_panel("fit")

    assert panel.fit_results is None
    assert not panel.apply_button.isEnabled()


@pytest.mark.parametrize("undone", [False, True])
def test_a_fit_that_is_running_when_the_column_changes_is_not_shown(live: LiveChart, *, undone: bool) -> None:
    panel = fit_panel(live)
    # Its result arrives through the event loop, so not before the next wait.
    live.qtbot.mouseClick(panel.fit_button, Qt.MouseButton.LeftButton)
    assert panel._pending_fit_command is not None
    edit_first_series(live, "y", fit_panel_visible=True)
    if undone:
        assert live.executor.undo()
    assert panel.busy_spinner.isVisible(), "the fit is still running"

    live.qtbot.waitUntil(lambda: panel._pending_fit_command is None)
    QApplication.processEvents()

    assert panel.fit_button.isEnabled()
    assert panel.fit_results is None
    assert not panel.apply_button.isEnabled()


PANELS = {"chart_analysis": ChartAnalysisPanel, "chart_signal": ChartSignalAnalysisPanel, "chart_transform": ChartTransformPanel}


@pytest.mark.parametrize("name", PANELS)
def test_the_chart_analysis_panels_keep_the_chosen_series(live: LiveChart, name: str) -> None:
    panel = live.window.sidebar.panel_area.panels[name]
    assert isinstance(panel, PANELS[name])
    live.show_panel(name)
    panel.source_combo.setCurrentIndex(1)
    live.show_panel("chart_properties")
    live.select_series(1)
    live.type_label("Renamed")
    live.qtbot.keyClick(live.data_tab.series_label_edit, Qt.Key.Key_Return)
    live.show_panel(name)

    assert entries(panel.source_combo) == ["S y1", "Renamed"]
    assert panel.source_combo.currentData() == 1

    live.undo()
    assert entries(panel.source_combo) == ["S y1", "S y2"]
    assert panel.source_combo.currentData() == 1


@pytest.mark.parametrize("name", ["chart_analysis", "chart_transform"])
def test_a_preview_is_dropped_when_the_series_plots_something_else(live: LiveChart, name: str) -> None:
    panel = live.window.sidebar.panel_area.panels[name]
    assert isinstance(panel, ChartAnalysisPanel | ChartTransformPanel)
    live.show_panel(name)
    if isinstance(panel, ChartTransformPanel):
        panel.expression_text.setPlainText("y * 2")
    live.click(panel.preview_btn)
    preview = panel.preview_text.toPlainText()
    assert "S y1" in preview

    live.show_panel("chart_properties")
    live.select_series(1)
    live.type_label("Other")
    assert panel.preview_text.toPlainText() == preview
    live.select_series(0)
    live.pick(live.data_tab.y_column_combo, "y2")

    assert panel.preview_text.toPlainText() == ""


@pytest.mark.parametrize("name", ["chart_analysis", "chart_signal"])
def test_the_chosen_points_stay_until_the_series_plots_something_else(live: LiveChart, name: str) -> None:
    panel = live.window.sidebar.panel_area.panels[name]
    assert isinstance(panel, ChartAnalysisPanel | ChartSignalAnalysisPanel)
    live.show_panel(name)
    panel.start_index.setValue(1)
    panel.end_index.setValue(3)

    live.show_panel("chart_properties")
    live.type_label("Renamed")
    live.show_panel(name)
    assert (panel.start_index.value(), panel.end_index.value()) == (1, 3)

    live.show_panel("chart_properties")
    live.pick(live.data_tab.y_column_combo, "y2")
    live.show_panel(name)
    assert panel.end_index.value() == 4


def test_removing_another_series_keeps_the_chosen_one(live: LiveChart) -> None:
    panel = live.window.sidebar.panel_area.panels["chart_analysis"]
    assert isinstance(panel, ChartAnalysisPanel)
    live.show_panel("chart_analysis")
    panel.source_combo.setCurrentIndex(1)

    assert live.executor.execute_command(RemoveSeriesCommand(live.context, live.chart.id, 0))
    assert (panel.source_combo.currentText(), panel.source_combo.currentData()) == ("S y2", 0)


def test_a_text_column_leaves_no_points_to_fit(live: LiveChart) -> None:
    live.first.data["name"] = ["a", "b", "c", "d", "5"]
    panel = fit_panel(live)
    series = live.chart.data_series[0]
    series.x_column, series.x_column_id = "name", ""

    live.context.event_bus.emit(ChartEvents.CHART_UPDATED, {"chart_id": live.chart.id, "update_type": "config_updated"})

    assert panel.fit_results is None
    assert panel.data_points_label.text() == "1 points"
    assert not panel.fit_button.isEnabled()
