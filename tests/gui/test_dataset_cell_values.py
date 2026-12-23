"""Typing and pasting into the dataset table stores exactly what was entered, or changes nothing and says why."""

from unittest.mock import Mock

import pandas as pd
import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QToolTip

from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.gui.components.tabs.dataset.dataset_table_view import DatasetTableView
from pandaplot.gui.components.tabs.dataset.date_cell_delegate import DateCellEditor
from pandaplot.gui.components.tabs.dataset.pandas_table_model import PandasTableModel
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events import EventBus
from pandaplot.models.project import Project
from pandaplot.models.project.items import Dataset
from pandaplot.models.state import AppState

BIG = 9007199254740993  # 2**53 + 1: not representable as a float.


@pytest.fixture
def table(qtbot):
    data = pd.DataFrame(
        {
            "count": [1, BIG, 3],
            "price": [1.5, 2.5, 3.5],
            "ok": [True, False, True],
            "note": ["a", None, "c"],
            "day": pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"]),
        }
    )
    dataset = Dataset(id="cells", name="Cells", data=data)
    bus = EventBus()
    state = AppState(bus)
    project = Project(name="Cells")
    project.add_item(dataset)
    state.load_project(project)
    context = Mock()
    context.event_bus = bus
    context.app_state = state
    context.get_app_state.return_value = state
    context.command_executor = CommandExecutor(on_project_modified=state.mark_modified)
    context.get_ui_controller.return_value = Mock(spec=UIController)
    model = PandasTableModel(context, dataset)
    view = DatasetTableView(context, model)
    qtbot.addWidget(view)
    view.resize(700, 250)
    view.show()
    yield view, model, dataset, context
    model.unsubscribe_all()


def paste(view, model, text, row, column):
    QApplication.clipboard().setText(text)
    view.setCurrentIndex(model.index(row, column))
    view.pasteSelection()


@pytest.mark.parametrize(("column", "text"), [(0, "3.7"), (0, "1,5"), (0, "abc"), (1, "1,5"), (2, "maybe")])
def test_a_typed_value_that_does_not_fit_is_refused_with_a_message(table, column, text):
    _, model, dataset, context = table
    before = dataset.data.copy()

    assert model.setData(model.index(0, column), text) is False

    pd.testing.assert_frame_equal(dataset.data, before)
    assert not context.command_executor.can_undo()
    title, message = context.get_ui_controller().show_warning_message.call_args.args
    assert title == "Edit Cell"
    assert text in message


def test_typing_shows_one_dialog_and_keeps_the_old_value(table, qtbot):
    view, model, dataset, context = table
    controller = UIController(view)
    context.get_ui_controller.return_value = controller
    shown = []

    def close_dialog():
        box = QApplication.activeModalWidget()
        if isinstance(box, QMessageBox):
            shown.append(box.text())
            box.accept()

    timer = QTimer(view)
    timer.timeout.connect(close_dialog)
    timer.start(20)
    index = model.index(0, 0)
    view.setCurrentIndex(index)
    view.edit(index)
    editor = view.findChild(QLineEdit)
    editor.selectAll()
    qtbot.keyClicks(editor, "3.7")
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: bool(shown))
    qtbot.waitUntil(lambda: view.state() != view.State.EditingState)
    timer.stop()

    assert len(shown) == 1
    assert "'3.7' is not a whole number" in shown[0]
    assert dataset.data.iloc[0, 0] == 1


def test_a_large_integer_is_stored_exactly(table):
    _, model, dataset, _ = table

    assert model.setData(model.index(0, 0), str(BIG))

    assert dataset.data["count"].tolist() == [BIG, BIG, 3]
    assert dataset.data["count"].dtype == "int64"


def test_closing_the_editor_without_a_change_adds_no_history(table):
    _, model, dataset, context = table
    before = dataset.data.copy()

    for row in range(3):
        for column in range(5):
            index = model.index(row, column)
            assert model.setData(index, model.data(index, Qt.ItemDataRole.EditRole))

    pd.testing.assert_frame_equal(dataset.data, before)  # The missing note stays missing, not "".
    assert not context.command_executor.can_undo()


def test_undo_after_clearing_an_integer_restores_dtype_and_every_value(table):
    _, model, dataset, context = table
    before = dataset.data.copy()

    assert model.setData(model.index(0, 0), "")
    cleared = dataset.data.copy()
    assert pd.isna(cleared.iloc[0, 0])
    for _ in range(2):
        assert context.command_executor.undo()
        pd.testing.assert_frame_equal(dataset.data, before)
        assert context.command_executor.redo()
        pd.testing.assert_frame_equal(dataset.data, cleared)


def test_undo_after_pasting_blanks_restores_dtype_and_every_value(table):
    view, model, dataset, context = table
    before = dataset.data.copy()

    paste(view, model, "\t9.5\n7\t\n", 0, 0)
    pasted = dataset.data.copy()
    assert pd.isna(pasted.iloc[0, 0])
    assert pasted.iloc[1, 0] == 7
    for _ in range(2):
        assert context.command_executor.undo()
        pd.testing.assert_frame_equal(dataset.data, before)
        assert context.command_executor.redo()
        pd.testing.assert_frame_equal(dataset.data, pasted)


def test_a_paste_with_one_bad_cell_changes_nothing_and_names_the_cell(table):
    view, model, dataset, context = table
    before = dataset.data.copy()

    paste(view, model, "10\t1.25\n20\t1,5", 1, 0)

    pd.testing.assert_frame_equal(dataset.data, before)
    assert not context.command_executor.can_undo()
    context.get_ui_controller().show_warning_message.assert_called_once()
    title, message = context.get_ui_controller().show_warning_message.call_args.args
    assert title == "Paste"
    assert message.startswith("Nothing was pasted. Row 3, column \"price\": '1,5' is not a number.")


def test_an_invalid_pasted_date_is_refused_instead_of_clearing_the_cell(table):
    view, model, dataset, context = table

    paste(view, model, "junk", 0, 4)

    assert dataset.data.iloc[0, 4] == pd.Timestamp("2026-01-01")
    assert "not a valid date" in context.get_ui_controller().show_warning_message.call_args.args[1]


def test_a_paste_that_adds_a_row_converts_the_new_cells(table):
    view, model, dataset, context = table
    before = dataset.data.copy()

    paste(view, model, "8\t0.5\n9\t0.25", 2, 0)

    assert dataset.data["count"].tolist() == [1, BIG, 8, 9]
    assert dataset.data["price"].tolist() == [1.5, 2.5, 0.5, 0.25]
    assert dataset.data["count"].dtype == "int64"
    assert context.command_executor.undo()
    pd.testing.assert_frame_equal(dataset.data, before)


def test_pasted_dotted_dates_are_all_read_day_first(table):
    view, model, dataset, _ = table

    paste(view, model, "31.12.2025\n01.02.2026", 0, 4)

    assert dataset.data["day"].tolist()[:2] == [pd.Timestamp("2025-12-31"), pd.Timestamp("2026-02-01")]


def test_a_pasted_date_that_could_mean_two_dates_is_refused(table):
    view, model, dataset, context = table
    before = dataset.data.copy()

    paste(view, model, "13/02/2026\n01/02/2026", 0, 4)

    pd.testing.assert_frame_equal(dataset.data, before)
    assert "'01/02/2026' could mean two different dates" in context.get_ui_controller().show_warning_message.call_args.args[1]


def test_the_date_editor_shows_why_a_date_is_refused(table, qtbot):
    view, model, dataset, _ = table
    index = model.index(0, 4)
    view.setCurrentIndex(index)
    view.edit(index)
    editor = view.findChild(DateCellEditor)
    editor.text.selectAll()
    qtbot.keyClicks(editor.text, "May")
    qtbot.keyClick(editor.text, Qt.Key.Key_Return)

    qtbot.waitUntil(lambda: "not a complete date" in QToolTip.text())
    assert "not a complete date" in editor.text.toolTip()
    assert editor.isVisible()
    assert dataset.data.iloc[0, 4] == pd.Timestamp("2026-01-01")
    QToolTip.hideText()
