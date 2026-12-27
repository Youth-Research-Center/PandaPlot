"""An open chart and its Chart Properties panel in the real window, for tests that edit it like a user."""

import numpy as np
import pandas as pd
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QWidget
from pytestqt.qtbot import QtBot

from pandaplot.gui.components.sidebar.chart.chart_properties_panel import ChartPropertiesPanel
from pandaplot.gui.components.tabs.chart import chart_editor
from pandaplot.gui.components.tabs.chart.chart_editor import ChartEditorWidget
from pandaplot.gui.components.tabs.chart.chart_tab import ChartTab
from pandaplot.gui.main_window import PandaMainWindow
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.project import Project

X = np.arange(5.0)


def column_id(dataset: Dataset, name: str) -> str:
    column_id = dataset.column_id(name)
    assert column_id
    return column_id


class LiveChart:
    """An open chart with two line series and its Chart Properties panel on the Data tab, driven by mouse and keyboard."""

    def __init__(self, window: PandaMainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch):
        self.window = window
        self.qtbot = qtbot
        self.context = window.app_context
        self.executor = self.context.get_command_executor()
        # How long drawing takes depends on the machine; `make_drawing_slow()` tests what happens on a slow one.
        self._monkeypatch = monkeypatch
        monkeypatch.setattr(chart_editor, "IMMEDIATE_REDRAW_SECONDS", float("inf"))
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
                self.first.id, x_column_id=column_id(self.first, "x"), y_column_id=column_id(self.first, column), label=f"S {column}")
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

    def make_drawing_slow(self, *, delay_ms: int | None = None) -> None:
        """Make the app treat every drawing of the chart as slow, so that the redraws of a burst of edits are combined.

        Args:
            delay_ms: How long after an edit the chart is redrawn; None for the app's own delay.
        """
        self._monkeypatch.setattr(chart_editor, "IMMEDIATE_REDRAW_SECONDS", -1.0)
        if delay_ms is not None:
            self.editor._redraw_timer.setInterval(delay_ms)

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
        self.focus(edit)
        edit.selectAll()
        self.qtbot.keyClicks(edit, text)

    def click(self, widget: QWidget) -> None:
        """Click the middle of a button, switch, check box, or the like."""
        assert widget.isVisible() and widget.isEnabled()
        self.qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())
        QApplication.processEvents()

    def focus(self, widget: QWidget) -> None:
        self.window.activateWindow()
        widget.setFocus()
        self.qtbot.waitUntil(widget.hasFocus)

    def open_tab(self, name: str) -> None:
        """Show the panel's tab with the title `name`."""
        tabs = self.panel.tab_widget
        tabs.setCurrentIndex(next(index for index in range(tabs.count()) if tabs.tabText(index) == name))
        QApplication.processEvents()

    def undo(self) -> None:
        assert self.executor.undo()
        QApplication.processEvents()

    def redo(self) -> None:
        assert self.executor.redo()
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
