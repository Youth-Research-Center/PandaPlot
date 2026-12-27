"""Data tab edits of Chart Properties preview live (#590) and can be undone (#332), in the real window."""


import numpy as np
import pytest
from matplotlib.quiver import Quiver
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from pandaplot.commands.project.chart import EditChartCommand
from pandaplot.gui.components.sidebar.fit.fit_panel import FitPanel
from pandaplot.models.chart.series_style.line import LineSeriesStyle
from pandaplot.models.chart.series_style.vector import VectorSeriesStyle
from pandaplot.models.chart.series_type import SeriesType
from pandaplot.models.events import ChartEvents
from pandaplot.models.events.event_data import SeriesSelectedData
from pandaplot.models.project.items.chart import YAxis, snapshot_chart_state
from tests.e2e.live_chart import LiveChart, X, column_id


def _edit_dataset(live: LiveChart) -> None:
    live.pick(live.data_tab.dataset_combo, "second")
    series = live.chart.data_series[0]
    assert (series.dataset_id, series.x_column_id, series.y_column_id) == (
        live.second.id, column_id(live.second, "t"), column_id(live.second, "v"))
    assert live.lines()["S y1"] == ((X + 10).tolist(), (5 * X).tolist())


def _edit_x_column(live: LiveChart) -> None:
    live.pick(live.data_tab.x_column_combo, "y2")
    assert live.lines()["S y1"] == ((2 * X + 1).tolist(), (X + 1).tolist())


def _edit_y_column(live: LiveChart) -> None:
    live.pick(live.data_tab.y_column_combo, "y2")
    assert live.lines()["S y1"] == (X.tolist(), (2 * X + 1).tolist())


def _edit_twin_y_column(live: LiveChart) -> None:
    live.pick(live.data_tab.twin_y_column_combo, "y2")
    axes2 = live.editor.chart_canvas.axes2
    assert [line.get_ydata().tolist() for line in axes2.get_lines()] == [(2 * X + 1).tolist()]


def _edit_error_column(live: LiveChart) -> None:
    live.pick(live.data_tab.y_error_column_combo, "err")
    (container,) = [c for c in live.editor.chart_canvas.axes.containers if type(c).__name__ == "ErrorbarContainer"]
    (bars,) = container.lines[2]
    assert np.allclose([segment[1, 1] - segment[0, 1] for segment in bars.get_segments()], 2 * X / 10)


def _edit_y_axis(live: LiveChart) -> None:
    live.qtbot.mouseClick(live.data_tab.series_y_axis_control._buttons[1], Qt.MouseButton.LeftButton)
    assert live.chart.data_series[0].y_axis == YAxis.SECONDARY
    assert "S y1" not in live.lines()
    assert [line.get_ydata().tolist() for line in live.editor.chart_canvas.axes2.get_lines()] == [(X + 1).tolist()]


def _edit_series_type(live: LiveChart) -> None:
    live.pick(live.data_tab.series_type_combo, "Scatter")
    assert live.chart.data_series[0].series_type is SeriesType.SCATTER
    assert len(live.editor.chart_canvas.axes.collections) == 1


def _edit_label(live: LiveChart) -> None:
    live.type_label("Renamed")
    live.qtbot.keyClick(live.data_tab.series_label_edit, Qt.Key.Key_Return)
    assert live.lines()["Renamed"] == (X.tolist(), (X + 1).tolist())


EDITS = [
    _edit_dataset, _edit_x_column, _edit_y_column, _edit_twin_y_column, _edit_error_column, _edit_y_axis, _edit_series_type, _edit_label,
]


@pytest.mark.parametrize("edit", EDITS)
def test_an_edit_redraws_the_chart_once_with_the_new_data(live: LiveChart, edit) -> None:
    edit(live)

    # A label is drawn with every keystroke.
    assert live.take_redraws() == (len("Renamed") if edit is _edit_label else 1)


@pytest.mark.parametrize("edit", EDITS)
def test_an_edit_is_one_undo_step(live: LiveChart, edit) -> None:
    before, lines_before = snapshot_chart_state(live.chart), live.lines()

    edit(live)
    after, lines_after = snapshot_chart_state(live.chart), live.lines()
    assert [type(command) for command in live.executor.undo_stack] == [EditChartCommand]
    assert after != before

    for _ in range(2):
        live.undo()
        assert snapshot_chart_state(live.chart) == before
        assert live.lines() == lines_before
        assert not live.executor.can_undo()
        live.redo()
        assert snapshot_chart_state(live.chart) == after
        assert live.lines() == lines_after


def test_edits_of_several_series_and_tabs_are_undone_one_by_one(live: LiveChart) -> None:
    states = [snapshot_chart_state(live.chart)]
    _edit_dataset(live)
    states.append(snapshot_chart_state(live.chart))
    live.select_series(1)
    live.pick(live.data_tab.y_column_combo, "err")
    states.append(snapshot_chart_state(live.chart))
    live.open_tab("Chart")
    live.focus(live.panel.chart_tab.title_edit)
    live.qtbot.keyClicks(live.panel.chart_tab.title_edit, "!")

    assert len(live.executor.undo_stack) == 3
    for state in reversed(states):
        live.undo()
        assert snapshot_chart_state(live.chart) == state


@pytest.mark.parametrize("how", ["card", "chart"])
def test_selecting_another_series_right_after_typing_renames_the_right_one(live: LiveChart, how: str) -> None:
    live.type_label("Typed")
    if how == "card":
        live.select_series(1)
    else:
        # A click on the chart selects the series without taking the focus from the label field first.
        live.context.event_bus.emit(
            ChartEvents.SERIES_SELECTED, SeriesSelectedData(chart_id=live.chart.id, series_index=1, kind="series").to_dict())

    assert live.data_tab.selected_index == 1
    assert [series.label for series in live.chart.data_series] == ["Typed", "S y2"]
    assert live.data_tab.series_label_edit.text() == "S y2"
    assert sorted(live.lines()) == ["S y2", "Typed"]


def test_ticking_asymmetric_error_bars_redraws_once(live: LiveChart) -> None:
    live.pick(live.data_tab.x_error_column_combo, "err")
    live.pick(live.data_tab.y_error_column_combo, "err")
    live.take_redraws()

    live.data_tab.error_asymmetric_check.click()

    assert live.take_redraws() == 1
    style = live.chart.data_series[0].style
    assert isinstance(style, LineSeriesStyle)
    error_bars = style.error_bars
    err = column_id(live.first, "err")
    assert not error_bars.error_symmetric
    assert (error_bars.x_error_minus_column_id, error_bars.y_error_minus_column_id) == (err, err)


def test_an_incomplete_vector_series_is_skipped_until_its_columns_are_chosen(live: LiveChart) -> None:
    live.panel.tab_widget.setCurrentIndex(0)
    live.pick(live.panel.chart_tab.chart_type_control.value_combo, "Scatter")
    live.panel.tab_widget.setCurrentIndex(1)
    QApplication.processEvents()
    live.take_redraws()

    live.pick(live.data_tab.series_type_combo, "Vector")
    assert live.chart.data_series[0].series_type is SeriesType.VECTOR
    assert live.take_redraws() == 1
    assert live.editor.status_label.text() == "Skipped: S y1: no U/V column configured"

    live.pick(live.data_tab.u_column_combo, "y1")
    assert live.take_redraws() == 1
    assert "S y1: no U/V column configured" in live.editor.status_label.text()
    assert not any(isinstance(artist, Quiver) for artist in live.editor.chart_canvas.axes.collections)

    live.pick(live.data_tab.v_column_combo, "y2")
    assert live.take_redraws() == 1
    assert "S y1" not in live.editor.status_label.text()
    (quiver,) = [artist for artist in live.editor.chart_canvas.axes.collections if isinstance(artist, Quiver)]
    assert (quiver.U.tolist(), quiver.V.tolist()) == ((X + 1).tolist(), (2 * X + 1).tolist())

    # The new dataset has none of the old columns.
    live.pick(live.data_tab.dataset_combo, "second")
    assert live.take_redraws() == 1
    style = live.chart.data_series[0].style
    assert isinstance(style, VectorSeriesStyle)
    assert (style.u_column_id, style.v_column_id) == ("", "")
    assert "S y1: no U/V column configured" in live.editor.status_label.text()


def test_an_empty_dataset_skips_the_series_and_keeps_the_others(live: LiveChart) -> None:
    live.pick(live.data_tab.dataset_combo, "empty")

    assert live.take_redraws() == 1
    assert live.lines() == {"S y2": (X.tolist(), (2 * X + 1).tolist())}
    assert live.editor.status_label.text().startswith("Skipped: S y1")

    live.undo()
    assert sorted(live.lines()) == ["S y1", "S y2"]


def test_a_live_edit_keeps_the_selection_expanded_rows_and_focus(live: LiveChart, monkeypatch: pytest.MonkeyPatch) -> None:
    live.chart.add_data_series(live.first.id, x_column_id=column_id(live.first, "x"), y_column_id=column_id(live.first, "err"), label="S err")
    live.panel.load_chart_object(live.chart)
    live.select_series(1)
    rebuilds: list[None] = []
    monkeypatch.setattr(live.data_tab, "_rebuild_series_cards", lambda: rebuilds.append(None))
    live.window.activateWindow()
    combo = live.data_tab.y_column_combo
    combo.setFocus()
    live.qtbot.waitUntil(combo.hasFocus)

    live.qtbot.keyClick(combo, Qt.Key.Key_Down)

    assert live.take_redraws() == 1
    assert live.chart.data_series[1].y_column_id == column_id(live.first, "err")
    assert combo.hasFocus()
    assert rebuilds == []
    assert live.data_tab.selected_index == 1
    assert live.data_tab._expanded_card_indices == {0, 1}
    assert live.panel.style_tab._current_target[1] is live.chart.data_series[1]


def test_a_manual_fit_previews_a_new_source_column(live: LiveChart) -> None:
    live.pick(live.data_tab.series_type_combo, "Fit")
    assert live.chart.data_series[0].is_fit
    live.take_redraws()

    live.pick(live.data_tab.y_column_combo, "y2")

    assert live.take_redraws() == 1
    fit = live.chart.data_series[0]
    assert fit.precomputed_y_data is not None
    assert fit.precomputed_y_data.tolist() == (2 * X + 1).tolist()
    assert live.editor.chart_canvas.axes.get_lines()[0].get_ydata().tolist() == (2 * X + 1).tolist()


def test_a_live_edit_keeps_the_fit_panel_results(live: LiveChart, qtbot: QtBot) -> None:
    live.show_panel("fit")
    fit_panel = live.window.sidebar.panel_area.panels["fit"]
    assert isinstance(fit_panel, FitPanel)
    qtbot.mouseClick(fit_panel.fit_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: fit_panel.fit_results is not None, timeout=10000)
    results = fit_panel.fit_results
    live.show_panel("chart_properties")

    live.type_label("Renamed")
    live.qtbot.keyClick(live.data_tab.series_label_edit, Qt.Key.Key_Return)
    live.select_series(1)
    live.pick(live.data_tab.x_column_combo, "y1")

    assert live.redraws == len("Renamed") + 1
    live.show_panel("fit")
    assert fit_panel.fit_results is results
    assert fit_panel.apply_button.isEnabled()
