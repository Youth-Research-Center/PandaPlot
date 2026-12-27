"""Every edit in Chart Properties is on the chart at once and is an undo step (#332), in the real window."""

from typing import Any

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QLineEdit, QSlider, QStyle, QStyleOptionSlider, QWidget

from pandaplot.commands.base_command import Command
from pandaplot.commands.project.chart import AddSeriesCommand, RemoveSeriesCommand
from pandaplot.commands.project.dataset.rename_column_command import RenameColumnCommand
from pandaplot.commands.project.item.delete_item_command import DeleteItemCommand
from pandaplot.commands.project.item.rename_item_command import RenameItemCommand
from pandaplot.commands.project.project.save_project_command import SaveProjectCommand
from pandaplot.commands.project.project.unsaved_changes import confirm_discard_unsaved_changes
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.number_input import NumberInput
from pandaplot.gui.components.common.slider_with_spinbox import SliderWithSpinbox
from pandaplot.gui.components.sidebar.fit.fit_panel import FitPanel
from pandaplot.models.chart.series_style.line import LineSeriesStyle
from pandaplot.models.chart.series_type import SeriesType
from pandaplot.models.events import ChartEvents
from pandaplot.models.events.event_data import SeriesSelectedData
from pandaplot.models.project.items import Chart
from pandaplot.models.project.items.chart import DataSeries, snapshot_chart_state
from tests.e2e.live_chart import LiveChart, column_id

CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


def title_field(live: LiveChart) -> QLineEdit:
    """The focused title field, with the cursor at the end."""
    live.open_tab("Chart")
    edit = live.panel.chart_tab.title_edit
    live.focus(edit)
    edit.end(False)  # noqa: FBT003 -- Qt method, takes the value positionally
    return edit


def line_width(state: Chart | dict[str, Any]) -> float:
    """The line width of the first series of a chart or of its snapshot."""
    series = state.data_series if isinstance(state, Chart) else state["data_series"]
    style = series[0].style
    assert isinstance(style, LineSeriesStyle)
    return style.line_width


def steps(live: LiveChart) -> int:
    return len(live.executor.undo_stack)


def wheel(widget: QWidget, notches: int) -> None:
    for _ in range(abs(notches)):
        position = QPointF(widget.rect().center())
        QApplication.sendEvent(widget, QWheelEvent(
            position, widget.mapToGlobal(position), QPoint(), QPoint(0, 120 if notches > 0 else -120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,  # noqa: FBT003 -- Qt constructor
        ))


class Drag:
    """A drag of a slider's knob with the left mouse button."""

    def __init__(self, live: LiveChart, control: SliderWithSpinbox):
        self.qtbot = live.qtbot
        self.slider: QSlider = control._slider
        assert self.slider.isVisible() and self.slider.isEnabled()
        option = QStyleOptionSlider()
        self.slider.initStyleOption(option)
        knob = self.slider.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self.slider)
        self.position = knob.center()
        self.qtbot.mousePress(self.slider, Qt.MouseButton.LeftButton, pos=self.position)
        assert self.slider.isSliderDown()

    def move(self, pixels: int) -> None:
        self.position += QPoint(pixels, 0)
        self.qtbot.mouseMove(self.slider, self.position)

    def release(self) -> None:
        self.qtbot.mouseRelease(self.slider, Qt.MouseButton.LeftButton, pos=self.position)


# -- One step per edit session ------------------------------------------------


def test_typing_a_title_is_one_step_with_one_redraw_per_key(live: LiveChart) -> None:
    edit = title_field(live)
    before = snapshot_chart_state(live.chart)
    live.take_redraws()

    live.qtbot.keyClicks(edit, " new")

    assert live.take_redraws() == 4
    assert live.chart.config.title == "A new"
    assert steps(live) == 1
    after = snapshot_chart_state(live.chart)
    for _ in range(2):
        live.undo()
        assert snapshot_chart_state(live.chart) == before
        assert edit.text() == "A"
        live.redo()
        assert snapshot_chart_state(live.chart) == after
        assert edit.text() == "A new"
    live.undo()
    assert not live.executor.can_undo()


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Tab])
def test_finishing_a_field_ends_the_step(live: LiveChart, key: Qt.Key) -> None:
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "1")
    live.qtbot.keyClick(edit, key)
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "23")

    assert steps(live) == 2
    live.undo()
    assert live.chart.config.title == "A1"
    live.undo()
    assert live.chart.config.title == "A"


def test_typing_in_another_field_is_another_step(live: LiveChart) -> None:
    title = title_field(live)
    live.qtbot.keyClicks(title, "12")
    subtitle = live.panel.chart_tab.subtitle_edit
    live.focus(subtitle)
    live.qtbot.keyClicks(subtitle, "sub")

    assert steps(live) == 2
    live.undo()
    assert (live.chart.config.title, live.chart.config.subtitle) == ("A12", "")


def test_dragging_a_slider_is_one_step(live: LiveChart) -> None:
    live.open_tab("Style")
    control = live.panel.style_tab.line_width_slider
    before = snapshot_chart_state(live.chart)

    drag = Drag(live, control)
    for _ in range(5):
        drag.move(6)
    drag.release()

    first = control.value()
    assert first > line_width(before)
    assert line_width(live.chart) == first
    assert steps(live) == 1

    drag = Drag(live, control)
    drag.move(12)
    drag.release()
    assert steps(live) == 2
    live.undo()
    assert (control.value(), line_width(live.chart)) == (first, first)
    live.undo()
    assert snapshot_chart_state(live.chart) == before
    live.redo()
    assert line_width(live.chart) == first


def test_an_undo_during_a_drag_stops_the_drag(live: LiveChart) -> None:
    live.open_tab("Style")
    control = live.panel.style_tab.line_width_slider
    before = snapshot_chart_state(live.chart)

    drag = Drag(live, control)
    drag.move(20)
    live.undo()
    drag.move(10)
    drag.move(10)
    drag.release()

    assert snapshot_chart_state(live.chart) == before
    assert control.value() == line_width(before)
    assert (live.executor.can_undo(), live.executor.can_redo()) == (False, True)

    drag = Drag(live, control)
    drag.move(20)
    drag.release()
    assert steps(live) == 1
    assert line_width(live.chart) > line_width(before)


def test_clicks_beside_the_knob_are_separate_steps(live: LiveChart) -> None:
    live.open_tab("Style")
    slider = live.panel.style_tab.line_width_slider._slider
    for x in (slider.width() - 4, 4):
        live.qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(x, slider.height() // 2))
    assert steps(live) == 2


def test_two_switches_are_two_steps(live: LiveChart) -> None:
    live.open_tab("Legend")
    tab = live.panel.legend_tab
    config = live.chart.config
    assert (config.legend_show_frame, config.show_legend) == (True, True)
    live.click(tab.legend_show_frame_toggle)
    live.click(tab.show_legend_toggle)

    assert steps(live) == 2
    for expected in ((False, True), (True, True)):
        live.undo()
        config = live.chart.config
        assert (config.legend_show_frame, config.show_legend) == expected


def test_switching_the_same_switch_twice_is_two_steps(live: LiveChart) -> None:
    live.open_tab("Legend")
    toggle = live.panel.legend_tab.show_legend_toggle
    live.click(toggle)
    live.click(toggle)
    assert steps(live) == 2


@pytest.mark.parametrize("how", ["wheel", "keys"])
def test_stepping_through_a_list_is_one_step(live: LiveChart, how: str) -> None:
    combo = live.data_tab.y_column_combo
    live.focus(combo)
    before = snapshot_chart_state(live.chart)
    if how == "wheel":
        wheel(combo, -2)
    else:
        for _ in range(2):
            live.qtbot.keyClick(combo, Qt.Key.Key_Down)

    assert combo.currentText() == "err"
    assert steps(live) == 1
    live.undo()
    assert snapshot_chart_state(live.chart) == before


def test_picking_from_a_list_twice_is_two_steps(live: LiveChart) -> None:
    live.pick(live.data_tab.y_column_combo, "y2")
    live.pick(live.data_tab.y_column_combo, "err")
    assert steps(live) == 2


def test_clicks_on_a_number_stepper_are_one_step_until_another_control_is_used(live: LiveChart) -> None:
    live.open_tab("Style")
    style_tab = live.panel.style_tab
    live.pick(style_tab.style_series_chips, "Chart")
    number = style_tab.title_font_size_spin
    before = live.chart.config.title_font_size
    for _ in range(3):
        live.click(number._increase)
    assert (live.chart.config.title_font_size, steps(live)) == (before + 3, 1)

    live.click(style_tab.title_bold_check)
    live.click(number._increase)
    assert steps(live) == 3


# -- What is not a step ----------------------------------------------------------


def test_an_edit_that_changes_nothing_is_not_a_step(live: LiveChart) -> None:
    live.open_tab("Chart")
    live.panel.chart_tab.configChanged.emit()
    live.pick(live.panel.chart_tab.chart_type_control.value_combo, "Line")

    assert steps(live) == 0
    assert live.take_redraws() == 0
    assert not live.context.app_state.is_modified


def test_opening_the_tabs_and_series_is_not_a_step(live: LiveChart) -> None:
    before = snapshot_chart_state(live.chart)
    for name in ("Chart", "Data", "Style", "Axes", "Legend", "Data"):
        live.open_tab(name)
    live.select_series(1)
    live.select_series(0)
    assert steps(live) == 0
    assert snapshot_chart_state(live.chart) == before


# -- Undo in a field ----------------------------------------------------------


UNDO_REDO_KEYS = [
    ((Qt.Key.Key_Z, CTRL), (Qt.Key.Key_Y, CTRL)),
    ((Qt.Key.Key_Z, CTRL), (Qt.Key.Key_Z, CTRL | SHIFT)),
]


@pytest.mark.parametrize(("undo", "redo"), UNDO_REDO_KEYS)
def test_the_keys_undo_and_redo_the_chart_edit_in_a_field(live: LiveChart, undo, redo) -> None:
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "bc")
    live.qtbot.keyClick(edit, *undo)
    assert (edit.text(), live.chart.config.title, steps(live)) == ("A", "A", 0)
    assert edit.hasFocus()

    live.qtbot.keyClick(edit, *redo)
    assert (edit.text(), live.chart.config.title, steps(live)) == ("Abc", "Abc", 1)
    assert edit.hasFocus()


def test_the_keys_reach_an_edit_of_another_kind(live: LiveChart) -> None:
    """The field has no text of its own to undo, but the application has a step."""
    live.open_tab("Legend")
    live.click(live.panel.legend_tab.show_legend_toggle)
    edit = title_field(live)
    live.qtbot.keyClick(edit, Qt.Key.Key_Z, CTRL)
    assert live.chart.config.show_legend
    assert steps(live) == 0


def test_the_keys_work_in_number_fields(live: LiveChart) -> None:
    live.open_tab("Style")
    field = live.panel.style_tab.line_width_slider._spinbox._edit
    before = line_width(live.chart)
    live.focus(field)
    field.selectAll()
    live.qtbot.keyClicks(field, "7.5")
    assert (line_width(live.chart), steps(live)) == (7.5, 1)
    live.qtbot.keyClick(field, Qt.Key.Key_Z, CTRL)
    assert (line_width(live.chart), steps(live)) == (before, 0)
    assert field.hasFocus()
    live.qtbot.keyClick(field, Qt.Key.Key_Tab)
    assert steps(live) == 0


def test_a_field_outside_the_panel_keeps_its_own_undo(live: LiveChart) -> None:
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "bc")
    other = QLineEdit(live.window)
    other.show()
    live.focus(other)
    live.qtbot.keyClicks(other, "text")
    live.qtbot.keyClick(other, Qt.Key.Key_Z, CTRL)
    assert other.text() == ""
    assert live.chart.config.title == "Abc"


def test_typing_after_an_undo_is_a_new_step(live: LiveChart) -> None:
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "bc")
    live.qtbot.keyClick(edit, Qt.Key.Key_Z, CTRL)
    live.qtbot.keyClicks(edit, "de")
    assert (live.chart.config.title, steps(live), live.executor.can_redo()) == ("Ade", 1, False)
    live.undo()
    assert live.chart.config.title == "A"


def test_an_undo_keeps_the_cursor(live: LiveChart) -> None:
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "bcdef")
    live.qtbot.keyClick(edit, Qt.Key.Key_Return)
    edit.setCursorPosition(2)
    live.qtbot.keyClicks(edit, "X")
    assert edit.text() == "AbXcdef"
    live.undo()
    assert (edit.text(), edit.cursorPosition(), edit.hasFocus()) == ("Abcdef", 3, True)


@pytest.mark.parametrize("index", [0, 1])
def test_an_undo_keeps_the_focus_in_the_label_field(live: LiveChart, index: int) -> None:
    """The reload takes the form out of the series card and puts it into a new one."""
    if index:
        live.select_series(index)
    label = live.chart.data_series[index].label
    live.type_label("Typed")
    edit = live.data_tab.series_label_edit
    live.qtbot.keyClick(edit, Qt.Key.Key_Z, CTRL)
    QApplication.processEvents()

    assert (edit.text(), live.chart.data_series[index].label) == (label, label)
    assert live.data_tab.selected_index == index
    assert edit.isVisible() and edit.hasFocus()
    live.qtbot.keyClicks(edit, "!")
    assert live.chart.data_series[index].label == label + "!"


def test_an_undo_keeps_the_chosen_axis(live: LiveChart) -> None:
    live.open_tab("Axes")
    axes_tab = live.panel.axes_tab
    axes_tab.axis_chips.setCurrentValue("y")
    axes_tab._show_axis_form("y")
    live.click(axes_tab.axes_forms["y"]["grid_toggle"])
    live.undo()
    assert axes_tab.axis_chips.currentValue() == "y"
    assert axes_tab.axes_forms["y"]["widget"].isVisible()


# -- Other changes during an edit -----------------------------------------------


def test_saving_ends_the_step(live: LiveChart, tmp_path) -> None:
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "1")
    live.project.project_file_path = str(tmp_path / "live.pplot")
    assert live.executor.execute_command(SaveProjectCommand(live.context))
    live.qtbot.waitUntil(lambda: not live.context.app_state.is_modified, timeout=10000)

    live.qtbot.keyClicks(edit, "2")
    assert live.context.app_state.is_modified
    assert steps(live) == 2
    live.undo()
    assert live.chart.config.title == "A1"


def _add_series(live: LiveChart) -> None:
    series = DataSeries(
        dataset_id=live.first.id, x_column_id=column_id(live.first, "x"), y_column_id=column_id(live.first, "err"), label="added")
    assert live.executor.execute_command(AddSeriesCommand(live.context, live.chart.id, series))


def _rename_chart(live: LiveChart) -> None:
    assert live.executor.execute_command(RenameItemCommand(live.context, live.chart.id, "renamed"))


@pytest.mark.parametrize("change", [_add_series, _rename_chart])
def test_another_command_while_typing_splits_the_step(live: LiveChart, change) -> None:
    edit = title_field(live)
    states = [snapshot_chart_state(live.chart)]
    live.qtbot.keyClicks(edit, "bc")
    states.append(snapshot_chart_state(live.chart))
    change(live)
    QApplication.processEvents()
    states.append(snapshot_chart_state(live.chart))
    assert edit.hasFocus()
    live.qtbot.keyClicks(edit, "de")
    states.append(snapshot_chart_state(live.chart))

    assert live.chart.config.title == "Abcde"
    assert steps(live) == 3
    for _ in range(2):
        for state in states[-2::-1]:
            live.undo()
            assert snapshot_chart_state(live.chart) == state
        for state in states[1:]:
            live.redo()
            assert snapshot_chart_state(live.chart) == state


def test_a_fit_between_two_edits_is_undone_on_its_own(live: LiveChart) -> None:
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "1")
    live.show_panel("fit")
    fit_panel = live.window.sidebar.panel_area.panels["fit"]
    assert isinstance(fit_panel, FitPanel)
    live.click(fit_panel.fit_button)
    live.qtbot.waitUntil(lambda: fit_panel.fit_results is not None, timeout=10000)
    live.click(fit_panel.apply_button)
    live.qtbot.waitUntil(lambda: len(live.chart.data_series) == 3, timeout=10000)
    live.show_panel("chart_properties")
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "2")

    assert steps(live) == 3
    live.undo()
    assert (live.chart.config.title, len(live.chart.data_series)) == ("A1", 3)
    assert live.chart.data_series[2].precomputed_y_data is not None
    live.undo()
    assert (live.chart.config.title, len(live.chart.data_series)) == ("A1", 2)
    live.redo()
    live.redo()
    assert (live.chart.config.title, len(live.chart.data_series)) == ("A12", 3)


def test_switching_the_series_while_typing_starts_a_new_step(live: LiveChart) -> None:
    live.type_label("Typed")
    # A click on the chart selects the series without taking the focus from the label field.
    live.context.event_bus.emit(
        ChartEvents.SERIES_SELECTED, SeriesSelectedData(chart_id=live.chart.id, series_index=1, kind="series").to_dict())
    edit = live.data_tab.series_label_edit
    live.focus(edit)
    edit.selectAll()
    live.qtbot.keyClicks(edit, "Other")

    assert [series.label for series in live.chart.data_series] == ["Typed", "Other"]
    assert steps(live) == 2
    live.undo()
    assert [series.label for series in live.chart.data_series] == ["Typed", "S y2"]


def test_switching_the_chart_while_typing_starts_a_new_step(live: LiveChart) -> None:
    other = Chart(name="Other")
    other.config.width_cm, other.config.height_cm = 15.0, 8.0
    live.project.add_item(other)
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "1")
    live.window.tab_container.open_tab(other.id)
    QApplication.processEvents()
    assert live.panel.current_chart is other
    live.qtbot.keyClicks(title_field(live), "2")

    assert (live.chart.config.title, other.config.title) == ("A1", "Other2")
    assert steps(live) == 2
    live.undo()
    live.undo()
    assert (live.chart.config.title, other.config.title) == ("A", "Other")


def test_an_edit_of_a_chart_that_is_gone_is_taken_back(live: LiveChart) -> None:
    edit = title_field(live)
    live.project.remove_item(live.chart)
    live.qtbot.keyClicks(edit, "1")
    assert (live.chart.config.title, edit.text(), steps(live)) == ("A", "A", 0)
    dialogs: list[tuple[str, str, str]] = getattr(live.window, "test_dialog_errors")  # noqa: B009 -- set by the app_window fixture
    titles = [title for title, *_ in dialogs]
    dialogs.clear()
    assert titles == ["Edit Chart Error"]


# -- Unsaved changes ---------------------------------------------------------


def test_closing_asks_after_a_single_edit(live: LiveChart, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def cancel(title: str, _message: str) -> str:
        asked.append(title)
        return "cancel"

    monkeypatch.setattr(live.context.get_ui_controller(), "show_save_as_discard_cancel", cancel)
    live.context.app_state.mark_saved()
    assert confirm_discard_unsaved_changes(live.context)
    assert asked == []

    live.open_tab("Legend")
    live.click(live.panel.legend_tab.show_legend_toggle)

    assert live.context.app_state.is_modified
    assert not confirm_discard_unsaved_changes(live.context)
    assert asked == ["Unsaved Changes"]


# -- Controls that follow an edit made elsewhere in the panel ---------------------


def test_a_new_label_shows_on_the_card_and_in_the_style_tab(live: LiveChart) -> None:
    live.type_label("Renamed")
    title = live.data_tab._expanded_card_title
    assert title is not None and title.text() == "Renamed"
    chips = live.panel.style_tab.style_series_chips
    assert chips.itemText(chips.findData(0)) == "Renamed"
    live.select_series(1)
    targets = live.panel.style_tab.fill_to_control
    assert "Renamed" in [targets.itemText(index) for index in range(targets.count())]


def test_a_new_chart_type_reaches_the_other_tabs(live: LiveChart) -> None:
    """Switching from Bar to Stacked Bar retypes the series, so the other tabs must follow the new ones."""
    live.chart.set_chart_type("bar")
    live.panel.load_chart_object(live.chart)
    before = snapshot_chart_state(live.chart)
    live.open_tab("Chart")
    live.pick(live.panel.chart_tab.chart_type_control.value_combo, "Stacked Bar")
    assert steps(live) == 1
    assert {series.series_type for series in live.chart.data_series} == {SeriesType.STACKED_BAR}
    assert live.data_tab.series_type_combo.currentText() == "Stacked Bar"
    stacked = snapshot_chart_state(live.chart)

    live.open_tab("Style")
    drag = Drag(live, live.panel.style_tab.line_opacity_slider)
    drag.move(-20)
    drag.release()
    assert steps(live) == 2
    assert live.chart.data_series[0].series_type is SeriesType.STACKED_BAR
    assert live.chart.data_series[0].alpha < 1
    live.undo()
    assert snapshot_chart_state(live.chart) == stacked
    live.undo()
    assert snapshot_chart_state(live.chart) == before
    assert live.data_tab.series_type_combo.currentText() == "Bar"


# -- Nothing is left that only Apply would have written ----------------------------


def _change(control: QWidget) -> None:
    """Change one control the way its user does, ignoring what kind of value it has."""
    if isinstance(control, NumberInput):
        (control._increase if control._increase.isEnabled() else control._decrease).click()
    elif isinstance(control, SliderWithSpinbox):
        slider = control._slider
        slider.setValue(slider.minimum() if slider.value() > slider.minimum() else slider.maximum())
    elif isinstance(control, DropDownComboBox):
        control.setCurrentIndex((control.currentIndex() + 1) % control.count())
    elif isinstance(control, QAbstractButton):
        control.click()
    elif isinstance(control, QLineEdit):
        control.insert("x")


def _shown(live: LiveChart) -> list[tuple[str, str]]:
    panel = live.panel
    values = []
    for tab in (panel.chart_tab, panel.data_tab, panel.style_tab, panel.axes_tab, panel.legend_tab):
        for widget in tab.findChildren(QWidget):
            if not widget.isVisibleTo(tab):
                continue
            if isinstance(widget, QLineEdit):
                values.append(("text", widget.text()))
            elif isinstance(widget, DropDownComboBox):
                values.append(("list", widget.currentText()))
            elif isinstance(widget, QAbstractButton) and widget.isCheckable():
                values.append((type(widget).__name__, str(widget.isChecked())))
    return sorted(values)


@pytest.mark.parametrize("tab_name", ["Chart", "Data", "Style", "Axes", "Legend"])
def test_every_control_writes_what_it_shows(live: LiveChart, tab_name: str) -> None:
    """Change every control of a tab in turn; the chart must hold the value, so that a reload shows it again."""
    live.open_tab(tab_name)
    tab = {
        "Chart": live.panel.chart_tab, "Data": live.panel.data_tab, "Style": live.panel.style_tab, "Axes": live.panel.axes_tab,
        "Legend": live.panel.legend_tab,
    }[tab_name]
    kinds = NumberInput | SliderWithSpinbox | DropDownComboBox | QAbstractButton | QLineEdit
    # Not part of a series: they are only read when the series is converted to a fit.
    changed: set[int] = {id(combo) for combo in (live.data_tab.confidence_lower_column_combo, live.data_tab.confidence_upper_column_combo)}

    def next_control() -> QWidget | None:
        for control in tab.findChildren(QWidget):
            if not isinstance(control, kinds) or id(control) in changed or not control.isVisible() or not control.isEnabled():
                continue
            if isinstance(control, QAbstractButton) and not control.isCheckable():
                continue
            parent = control.parentWidget()
            if isinstance(parent, NumberInput | SliderWithSpinbox) or (parent and isinstance(parent.parentWidget(), SliderWithSpinbox)):
                continue
            return control
        return None

    kept = []
    while (control := next_control()) is not None:
        changed.add(id(control))
        kept.append(control)
        # A switch goes back on the second time, so that the controls it hid get their turn.
        for _ in range(2 if isinstance(control, QAbstractButton) else 1):
            _change(control)
            # The displayed range of an automatic axis follows once the Axes tab is shown.
            live.open_tab("Axes")
            live.open_tab(tab_name)
            shown = _shown(live)
            live.panel.load_chart_object(live.chart)
            assert _shown(live) == shown, f"{type(control).__name__} {control.accessibleName()!r}"
    assert len(kept) >= 3


# -- An edit that ends where it began ------------------------------------------


def test_text_typed_and_deleted_again_is_no_step(live: LiveChart) -> None:
    edit = title_field(live)
    live.click(edit)
    before = snapshot_chart_state(live.chart)
    live.qtbot.keyClicks(edit, "xy")
    live.qtbot.keyClick(edit, Qt.Key.Key_Backspace)
    live.qtbot.keyClick(edit, Qt.Key.Key_Backspace)

    assert snapshot_chart_state(live.chart) == before
    assert not live.executor.can_undo()

    # Typing on is an edit again, one step from the same state.
    live.qtbot.keyClicks(edit, "12")
    assert steps(live) == 1
    live.undo()
    assert snapshot_chart_state(live.chart) == before
    live.redo()
    assert live.chart.config.title == edit.text() == "A12"


def test_a_step_without_effect_leaves_the_earlier_step_alone(live: LiveChart) -> None:
    edit = title_field(live)
    live.qtbot.keyClicks(edit, "1")
    live.qtbot.keyClick(edit, Qt.Key.Key_Return)
    live.qtbot.keyClicks(edit, "2")
    live.qtbot.keyClick(edit, Qt.Key.Key_Backspace)

    assert steps(live) == 1
    live.undo()
    assert live.chart.config.title == "A"


# -- Undo while a field shows a text that is not the value -----------------------


def pending_padding(live: LiveChart, text: str = "200") -> QLineEdit:
    """The focused Padding field of the Style tab, showing `text`, which is no allowed value."""
    live.open_tab("Style")
    live.panel.style_tab.style_series_chips.setCurrentIndex(0)
    QApplication.processEvents()
    field = live.panel.style_tab.chart_padding_spin
    edit = field._edit
    live.focus(edit)
    edit.selectAll()
    live.qtbot.keyClick(edit, Qt.Key.Key_Backspace)
    live.qtbot.keyClicks(edit, text)
    return edit


@pytest.mark.parametrize("earlier_steps", [0, 1])
def test_the_undo_key_first_restores_the_text_of_a_number_field(live: LiveChart, earlier_steps: int) -> None:
    if earlier_steps:
        live.open_tab("Style")
        live.panel.style_tab.style_series_chips.setCurrentIndex(0)
        live.click(live.panel.style_tab.title_bold_check)
    bold = live.chart.config.title_bold
    edit = pending_padding(live, "")
    assert (edit.text(), steps(live)) == ("", earlier_steps)

    live.qtbot.keyClick(edit, Qt.Key.Key_Z, CTRL)

    assert edit.text() == live.panel.style_tab.chart_padding_spin._format(live.chart.config.chart_padding)
    assert edit.hasFocus()
    assert steps(live) == earlier_steps
    assert not live.executor.can_redo()
    assert live.chart.config.title_bold is bold

    live.qtbot.keyClick(edit, Qt.Key.Key_Z, CTRL)
    assert steps(live) == 0
    assert live.chart.config.title_bold is (not bold if earlier_steps else bold)


def test_a_redo_drops_the_text_of_a_number_field(live: LiveChart) -> None:
    title = title_field(live)
    live.qtbot.keyClicks(title, "!")
    live.undo()
    edit = pending_padding(live, "")
    padding = live.chart.config.chart_padding

    live.qtbot.keyClick(edit, Qt.Key.Key_Y, CTRL)

    assert live.chart.config.title == "A!"
    assert live.panel.style_tab.chart_padding_spin.value() == live.chart.config.chart_padding == padding
    assert edit.text() != ""


COMMANDS = {
    "dataset rename": lambda live: RenameItemCommand(live.context, live.first.id, "renamed"),
    "chart rename": lambda live: RenameItemCommand(live.context, live.chart.id, "renamed"),
    "column rename": lambda live: RenameColumnCommand(live.context, live.first.id, 1, "renamed"),
    "series removal": lambda live: RemoveSeriesCommand(live.context, live.chart.id, 1),
    "dataset deletion": lambda live: DeleteItemCommand(live.context, live.second.id, confirm=False),
}


@pytest.mark.parametrize("tab_name", ["Chart", "Data", "Style"])
@pytest.mark.parametrize("command", COMMANDS)
def test_undo_and_redo_keep_the_focus_in_the_field(live: LiveChart, command: str, tab_name: str) -> None:
    assert live.executor.execute_command(COMMANDS[command](live))
    QApplication.processEvents()
    live.open_tab(tab_name)
    live.panel.style_tab.style_series_chips.setCurrentIndex(0)
    QApplication.processEvents()
    field = {
        "Chart": live.panel.chart_tab.title_edit,
        "Data": live.data_tab.series_label_edit,
        "Style": live.panel.style_tab.chart_padding_spin._edit,
    }[tab_name]
    live.focus(field)

    for key in (Qt.Key.Key_Z, Qt.Key.Key_Y):
        live.qtbot.keyClick(field, key, CTRL)
        QApplication.processEvents()
        assert field.hasFocus()
    assert (steps(live), len(live.executor.redo_stack)) == (1, 0)


@pytest.mark.parametrize("command", COMMANDS)
def test_no_edit_is_committed_during_an_undo_or_redo(live: LiveChart, command: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Edit menu undoes and redoes without taking the focus from a field first."""
    assert live.executor.execute_command(COMMANDS[command](live))
    QApplication.processEvents()
    padding = live.chart.config.chart_padding
    executed: list[Command] = []
    execute_command = live.executor.execute_command

    def record(command: Command, **options: bool) -> bool:
        executed.append(command)
        return execute_command(command, **options)

    for replay in (live.undo, live.redo):
        # Leaving the field would set the padding to its maximum. The first digit is the current value, so no step.
        edit = pending_padding(live)
        assert live.chart.config.chart_padding == padding
        with monkeypatch.context() as patch:
            patch.setattr(live.executor, "execute_command", record)
            replay()
        assert executed == []
        assert live.panel.style_tab.chart_padding_spin.value() == live.chart.config.chart_padding == padding
        # A command that does not concern the panel leaves the user's text alone.
        assert edit.hasFocus()
        assert edit.text() in (live.panel.style_tab.chart_padding_spin._format(padding), "200")


# -- The size a chart gets when it is first displayed ------------------------------


def test_the_first_size_reaches_the_steps_of_a_chart_the_panel_does_not_show(live: LiveChart) -> None:
    style_tab = live.panel.style_tab
    live.open_tab("Style")
    style_tab.style_series_chips.setCurrentIndex(0)
    live.pick(style_tab.chart_size_combo, "Use app default")
    live.click(style_tab.title_bold_check)
    assert live.chart.config.width_cm is None
    other = Chart(name="B")
    other.config.width_cm, other.config.height_cm = 10.0, 8.0
    live.project.add_item(other)
    tabs = live.window.tab_container
    tabs.open_tab(other.id)
    live.show_panel("fit")
    tabs.close_tab_by_item_id(live.chart.id)
    QApplication.processEvents()

    tabs.open_tab(live.chart.id)
    live.qtbot.waitUntil(lambda: live.chart.config.width_cm is not None)
    size = (live.chart.config.width_cm, live.chart.config.height_cm)

    live.undo()
    assert (live.chart.config.width_cm, live.chart.config.height_cm) == size
    live.redo()
    assert (live.chart.config.width_cm, live.chart.config.height_cm) == size
