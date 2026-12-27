"""Data tab edits of Chart Properties preview live, and Apply/Revert cover them (#590), in the real window."""

import logging
from collections.abc import Iterator

import numpy as np
import pandas as pd
import pytest
from matplotlib.quiver import Quiver
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox
from pytestqt.qtbot import QtBot

from pandaplot.commands.project.chart.apply_chart_properties_command import ApplyChartPropertiesCommand
from pandaplot.gui.components.sidebar.chart.chart_properties_panel import ChartPropertiesPanel
from pandaplot.gui.components.sidebar.fit.fit_panel import FitPanel
from pandaplot.gui.components.tabs.chart.chart_editor import ChartEditorWidget
from pandaplot.gui.components.tabs.chart.chart_tab import ChartTab
from pandaplot.gui.main_window import PandaMainWindow
from pandaplot.models.chart.series_style.line import LineSeriesStyle
from pandaplot.models.chart.series_style.vector import VectorSeriesStyle
from pandaplot.models.chart.series_type import SeriesType
from pandaplot.models.events import ChartEvents
from pandaplot.models.events.event_data import SeriesSelectedData
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.items.chart import YAxis, snapshot_chart_state
from pandaplot.models.project.project import Project

X = np.arange(5.0)


class LiveChart:
    """An open chart with two line series and its Chart Properties panel on the Data tab, driven by mouse and keyboard."""

    def __init__(self, window: PandaMainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch):
        self.window = window
        self.qtbot = qtbot
        self.context = window.app_context
        self.executor = self.context.get_command_executor()
        # Room for the chart toolbar and the sidebar: on the small offscreen screen the sidebar is squeezed shut.
        window.showNormal()
        window.resize(2400, 1000)

        self.project = Project(name="live")
        self.first = Dataset(name="first", data=pd.DataFrame({"x": X, "y1": X + 1, "y2": 2 * X + 1, "err": X / 10}))
        self.second = Dataset(name="second", data=pd.DataFrame({"t": X + 10, "v": 5 * X}))
        self.empty = Dataset(name="empty")
        for dataset in (self.first, self.second, self.empty):
            self.project.add_item(dataset)
        self.chart = Chart(name="A")
        self.chart.config.width_cm, self.chart.config.height_cm = 15.0, 8.0
        for column in ("y1", "y2"):
            self.chart.add_data_series(
                self.first.id, x_column_id=_column_id(self.first, "x"), y_column_id=_column_id(self.first, column), label=f"S {column}")
        self.project.add_item(self.chart)
        self.context.app_state.load_project(self.project)
        window.tab_container.open_tab(self.chart.id)
        window.main_splitter.setSizes([400, 2000])
        QApplication.processEvents()
        window.sidebar.check_auto_collapse()
        self.show_panel("chart_properties")

        panel = window.sidebar.panel_area.panels["chart_properties"]
        assert isinstance(panel, ChartPropertiesPanel)
        self.panel = panel
        self.data_tab = panel.data_tab
        self.panel.tab_widget.setCurrentIndex(1)
        QApplication.processEvents()
        self.editor = next(tab for tab in window.findChildren(ChartTab) if tab.chart is self.chart).chart_editor

        self.redraws = 0
        update_chart = ChartEditorWidget.update_chart

        def counted_update(editor: ChartEditorWidget) -> None:
            self.redraws += 1
            update_chart(editor)

        monkeypatch.setattr(ChartEditorWidget, "update_chart", counted_update)

    def show_panel(self, name: str) -> None:
        if self.window.sidebar.active_panel != name or self.window.sidebar.is_collapsed:
            self.window.sidebar.show_panel(name)
        QApplication.processEvents()

    def pick(self, combo: QComboBox, text: str) -> None:
        """Open the drop-down list and click the entry `text`."""
        assert combo.isVisible() and combo.isEnabled()
        combo.showPopup()
        view = combo.view()
        index = combo.model().index(combo.findText(text), 0)
        assert index.isValid()
        view.scrollTo(index)
        self.qtbot.mouseMove(view.viewport(), view.visualRect(index).center())
        self.qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(index).center())
        QApplication.processEvents()
        assert combo.currentText() == text

    def select_series(self, index: int) -> None:
        """Click the card of a series that is not selected."""
        item = self.data_tab._series_cards_layout.itemAt(index)
        card = item.widget() if item else None
        assert card is not None
        self.qtbot.mouseClick(card, Qt.MouseButton.LeftButton, pos=card.rect().center())
        QApplication.processEvents()
        assert self.data_tab.selected_index == index

    def type_label(self, text: str) -> None:
        edit = self.data_tab.series_label_edit
        self.window.activateWindow()
        edit.setFocus()
        self.qtbot.waitUntil(edit.hasFocus)
        edit.selectAll()
        self.qtbot.keyClicks(edit, text)

    def click_apply(self) -> None:
        self.qtbot.mouseClick(self.panel.footer._apply_button, Qt.MouseButton.LeftButton)
        QApplication.processEvents()

    def click_revert(self) -> None:
        self.qtbot.mouseClick(self.panel.footer._revert_button, Qt.MouseButton.LeftButton)
        QApplication.processEvents()

    def take_redraws(self) -> int:
        redraws, self.redraws = self.redraws, 0
        return redraws

    def lines(self) -> dict[str, tuple[list[float], list[float]]]:
        """What the chart draws on its main axes, by legend label."""
        return {
            str(line.get_label()): (np.asarray(line.get_xdata()).tolist(), np.asarray(line.get_ydata()).tolist())
            for line in self.editor.chart_canvas.axes.get_lines()
            if not str(line.get_label()).startswith("_")
        }


@pytest.fixture
def live(app_window: PandaMainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> Iterator[LiveChart]:
    yield LiveChart(app_window, qtbot, monkeypatch)
    assert [record.getMessage() for record in caplog.get_records("call") if record.levelno >= logging.ERROR] == []


def _column_id(dataset: Dataset, name: str) -> str:
    column_id = dataset.column_id(name)
    assert column_id
    return column_id


def _edit_dataset(live: LiveChart) -> None:
    live.pick(live.data_tab.dataset_combo, "second")
    series = live.chart.data_series[0]
    assert (series.dataset_id, series.x_column_id, series.y_column_id) == (
        live.second.id, _column_id(live.second, "t"), _column_id(live.second, "v"))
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
    baseline = snapshot_chart_state(live.chart)

    edit(live)

    assert live.take_redraws() == 1
    assert live.panel.footer._apply_button.isEnabled()
    assert live.panel._loaded_snapshot == baseline
    assert live.executor.undo_stack == []


@pytest.mark.parametrize("edit", EDITS)
def test_apply_records_one_undo_step_and_revert_restores_the_chart(live: LiveChart, edit) -> None:
    before, lines_before = snapshot_chart_state(live.chart), live.lines()

    edit(live)
    live.click_revert()
    assert snapshot_chart_state(live.chart) == before
    assert live.lines() == lines_before
    assert not live.panel.footer._apply_button.isEnabled()

    edit(live)
    lines_after = live.lines()
    live.click_apply()
    after = snapshot_chart_state(live.chart)
    assert [type(command) for command in live.executor.undo_stack] == [ApplyChartPropertiesCommand]
    assert after != before
    assert live.lines() == lines_after

    assert live.executor.undo()
    assert snapshot_chart_state(live.chart) == before
    assert live.lines() == lines_before
    assert live.executor.redo()
    assert snapshot_chart_state(live.chart) == after
    assert live.lines() == lines_after


def test_edits_of_several_series_and_tabs_are_one_undo_step(live: LiveChart) -> None:
    before = snapshot_chart_state(live.chart)
    _edit_dataset(live)
    live.select_series(1)
    live.pick(live.data_tab.y_column_combo, "err")
    live.panel.chart_tab.title_edit.insert("!")
    live.click_apply()

    assert len(live.executor.undo_stack) == 1
    assert live.executor.undo()
    assert snapshot_chart_state(live.chart) == before


def test_typing_a_label_does_not_redraw_until_it_is_finished(live: LiveChart) -> None:
    live.type_label("Long name")
    assert live.take_redraws() == 0
    assert live.panel.footer._apply_button.isEnabled()

    live.qtbot.keyClick(live.data_tab.series_label_edit, Qt.Key.Key_Tab)
    assert live.take_redraws() == 1
    assert "Long name" in live.lines()


@pytest.mark.parametrize("button_takes_focus", [True, False])
def test_apply_right_after_typing_keeps_the_label(live: LiveChart, *, button_takes_focus: bool) -> None:
    """On macOS a clicked button does not take the focus, so the label field never reports that editing finished."""
    if not button_takes_focus:
        live.panel.footer._apply_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    live.type_label("Typed")
    live.click_apply()

    assert live.chart.data_series[0].label == "Typed"
    assert "Typed" in live.lines()
    assert live.data_tab.series_label_edit.text() == "Typed"
    assert len(live.executor.undo_stack) == 1
    assert live.executor.undo()
    assert live.chart.data_series[0].label == "S y1"


@pytest.mark.parametrize("button_takes_focus", [True, False])
def test_revert_right_after_typing_drops_the_label(live: LiveChart, *, button_takes_focus: bool) -> None:
    if not button_takes_focus:
        live.panel.footer._revert_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    live.type_label("Typed")
    live.click_revert()

    assert live.chart.data_series[0].label == "S y1"
    assert live.data_tab.series_label_edit.text() == "S y1"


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
    err = _column_id(live.first, "err")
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

    live.click_revert()
    assert sorted(live.lines()) == ["S y1", "S y2"]


def test_a_live_edit_keeps_the_selection_expanded_rows_and_focus(live: LiveChart, monkeypatch: pytest.MonkeyPatch) -> None:
    live.chart.add_data_series(live.first.id, x_column_id=_column_id(live.first, "x"), y_column_id=_column_id(live.first, "err"), label="S err")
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
    assert live.chart.data_series[1].y_column_id == _column_id(live.first, "err")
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

    assert live.redraws == 2
    live.show_panel("fit")
    assert fit_panel.fit_results is results
    assert fit_panel.apply_button.isEnabled()
