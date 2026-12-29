"""Helpers for driving the modal item link picker (#615) from tests."""

from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QDialog, QTextBrowser
from pytestqt.qtbot import QtBot

from pandaplot.gui.dialogs.note.item_link_picker_dialog import ItemLinkPickerDialog


def drive_item_link_picker(interact: Callable[[ItemLinkPickerDialog], None]) -> tuple[QTimer, list[BaseException]]:
    """Run `interact` on the item link picker once it is the active modal dialog.

    The picker runs its own event loop in ``exec()``, so this polls from a timer. A failing `interact` rejects the
    dialog and is returned in the error list, and the poll gives up after five seconds, so a test never hangs.
    Stop the returned timer once the picker has closed.
    """
    errors: list[BaseException] = []
    timer = QTimer()
    timer.setInterval(10)
    attempts = 0

    def poll() -> None:
        nonlocal attempts
        attempts += 1
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, ItemLinkPickerDialog):
            timer.stop()
            try:
                interact(dialog)
            except Exception as error:  # noqa: BLE001 - returned to the test, which asserts there were none
                errors.append(error)
                dialog.reject()
        elif attempts >= 500:
            timer.stop()
            errors.append(AssertionError("The item link picker did not open"))
            if isinstance(dialog, QDialog):
                dialog.reject()

    timer.timeout.connect(poll)
    timer.start()
    return timer, errors


def type_filter_and_press_enter(qtbot: QtBot, text: str) -> Callable[[ItemLinkPickerDialog], None]:
    """An interaction that types `text` into the picker's filter field and presses Enter, as a user would."""

    def interact(dialog: ItemLinkPickerDialog) -> None:
        qtbot.keyClicks(dialog.filter_edit, text)
        qtbot.keyClick(dialog.filter_edit, Qt.Key.Key_Return)

    return interact


def press_escape(qtbot: QtBot) -> Callable[[ItemLinkPickerDialog], None]:
    """An interaction that cancels the picker with Escape."""

    def interact(dialog: ItemLinkPickerDialog) -> None:
        qtbot.keyClick(dialog.filter_edit, Qt.Key.Key_Escape)

    return interact


def point_inside_text(browser: QTextBrowser, text: str) -> QPoint:
    """A viewport point inside the first occurrence of `text` in `browser`, away from its edges."""
    found = browser.document().find(text)
    assert not found.isNull(), f"{text!r} is not in the browser"
    start, end = QTextCursor(browser.document()), QTextCursor(browser.document())
    start.setPosition(found.selectionStart() + 1)
    end.setPosition(found.selectionEnd() - 1)
    return QPoint((browser.cursorRect(start).x() + browser.cursorRect(end).x()) // 2, browser.cursorRect(start).center().y())
