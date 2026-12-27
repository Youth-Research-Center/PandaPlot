"""Edits in Chart Properties of a chart that draws slowly share one redraw (#332), in the real window."""

from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QFileDialog
from shiboken6 import isValid

from pandaplot.gui.components.tabs.chart import chart_editor
from pandaplot.models.project.items import Chart
from pandaplot.models.project.project import Project
from tests.e2e.live_chart import LiveChart

NEVER = 100_000  # A delay in ms that no test waits for: only a flush can make the redraw.


def title(live: LiveChart) -> str:
    """The title that is drawn."""
    suptitle = live.editor.chart_canvas.fig._suptitle
    return suptitle.get_text() if suptitle else live.editor.chart_canvas.axes.get_title()


def type_title(live: LiveChart, text: str) -> None:
    live.open_tab("Chart")
    edit = live.panel.chart_tab.title_edit
    live.focus(edit)
    edit.selectAll()
    live.take_redraws()
    live.qtbot.keyClicks(edit, text)
    assert live.chart.config.title == text


def test_typing_redraws_once_after_the_last_key(live: LiveChart) -> None:
    live.make_drawing_slow()
    type_title(live, "Typed")
    assert live.take_redraws() == 0
    assert title(live) == "A"

    live.qtbot.waitUntil(lambda: title(live) == "Typed")
    live.qtbot.wait(2 * chart_editor.REDRAW_DELAY_MS)
    assert live.take_redraws() == 1


def test_each_key_starts_the_wait_again(live: LiveChart) -> None:
    live.make_drawing_slow()
    type_title(live, "a")
    first_wait = live.editor._redraw_timer.remainingTime()
    live.qtbot.wait(chart_editor.REDRAW_DELAY_MS // 2)
    if live.take_redraws():
        pytest.skip("the machine is too slow to type a second key in time")
    live.qtbot.keyClicks(live.panel.chart_tab.title_edit, "b")
    assert live.editor._redraw_timer.remainingTime() > first_wait // 2


def test_a_chart_that_draws_fast_is_redrawn_with_each_key(live: LiveChart) -> None:
    type_title(live, "Typed")
    assert live.take_redraws() == len("Typed")


@pytest.mark.parametrize(("seconds", "redraws"), [(0.001, 1), (1.0, 0)])
def test_the_last_redraw_decides(live: LiveChart, monkeypatch: pytest.MonkeyPatch, seconds: float, redraws: int) -> None:
    monkeypatch.setattr(chart_editor, "IMMEDIATE_REDRAW_SECONDS", 0.1)
    live.editor._redraw_timer.setInterval(NEVER)
    live.editor._last_redraw_seconds = seconds
    type_title(live, "T")
    assert live.take_redraws() == redraws


def test_undo_and_redo_redraw_at_once_and_only_once(live: LiveChart) -> None:
    live.make_drawing_slow(delay_ms=50)
    type_title(live, "Typed")

    live.executor.undo()
    assert (live.take_redraws(), title(live)) == (1, "A")
    live.executor.redo()
    assert (live.take_redraws(), title(live)) == (1, "Typed")
    live.qtbot.wait(150)
    assert live.take_redraws() == 0


def test_a_dataset_change_redraws_at_once(live: LiveChart) -> None:
    live.make_drawing_slow(delay_ms=NEVER)
    type_title(live, "Typed")
    live.context.event_bus.emit("dataset.data_changed", {"dataset_id": live.first.id})
    assert (live.take_redraws(), title(live)) == (1, "Typed")
    assert not live.editor._redraw_timer.isActive()


def test_saving_the_figure_draws_the_last_edit_first(live: LiveChart, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    live.make_drawing_slow(delay_ms=NEVER)
    type_title(live, "Typed")
    target = tmp_path / "chart.svg"
    drawn: list[str] = []

    def choose(*_args: object) -> tuple[str, str]:
        drawn.append(title(live))
        return str(target), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    live.editor.chart_canvas.navigation_toolbar._actions["save_figure"].trigger()

    assert drawn == ["Typed"]
    assert target.stat().st_size > 0


def test_a_tab_shows_the_last_edit_when_it_comes_back(live: LiveChart) -> None:
    live.make_drawing_slow(delay_ms=NEVER)
    type_title(live, "Typed")
    live.window.tab_container.open_tab(live.second.id)
    QApplication.processEvents()
    assert not live.editor.isVisible()

    live.window.tab_container.open_tab(live.chart.id)
    assert live.editor.isVisible()
    assert title(live) == "Typed"


@pytest.mark.parametrize("how", ["tab", "chart", "project"])
def test_closing_the_chart_drops_the_redraw(live: LiveChart, how: str) -> None:
    """The `live` fixture fails the test if anything logs an error."""
    live.make_drawing_slow(delay_ms=20)
    type_title(live, "Typed")
    editor = live.editor
    if how == "tab":
        live.window.tab_container.close_tab_by_item_id(live.chart.id)
    elif how == "chart":
        live.project.remove_item(live.chart)
        live.window.tab_container.close_tab_by_item_id(live.chart.id)
    else:
        project = Project(name="other")
        project.add_item(Chart(name="B"))
        live.context.app_state.load_project(project)
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    live.qtbot.wait(80)
    assert not isValid(editor)


def test_dragging_a_slider_redraws_when_it_pauses(live: LiveChart) -> None:
    live.make_drawing_slow()
    live.open_tab("Style")
    slider = live.panel.style_tab.line_width_slider._slider
    live.focus(slider)
    live.take_redraws()
    for _ in range(5):
        live.qtbot.keyClick(slider, Qt.Key.Key_Right)
    assert live.take_redraws() == 0
    live.qtbot.waitUntil(lambda: live.redraws == 1)
