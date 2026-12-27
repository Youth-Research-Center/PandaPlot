"""Delete confirmations and messages shown from real widgets through a real UIController."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtCore import QBuffer, QCoreApplication, QEvent, QIODevice, Qt, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton, QTextEdit, QWidget
from pytestqt.qtbot import QtBot

from pandaplot.app import build_app_context
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.tabs.image.image_gallery_tab import ImageGalleryTab
from pandaplot.gui.components.tabs.image.image_lightbox_dialog import ImageLightboxDialog
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.gui.dialogs.image.image_editor_dialog import ImageEditorDialog
from pandaplot.gui.dialogs.note.note_artefacts_dialog import NoteArtefactsDialog
from pandaplot.gui.dialogs.project import project_details_dialog
from pandaplot.gui.dialogs.project.project_details_dialog import ProjectDetailsDialog
from pandaplot.models.project import Project
from pandaplot.models.project.items import Image, ImageGallery, Note
from pandaplot.models.state.app_context import AppContext

Yes = QMessageBox.StandardButton.Yes
No = QMessageBox.StandardButton.No


@pytest.fixture
def main_window(qtbot: QtBot) -> QWidget:
    window = QWidget()
    qtbot.addWidget(window)
    window.show()
    return window


@pytest.fixture
def context(main_window: QWidget) -> Iterator[AppContext]:
    app_context = build_app_context()
    app_context.get_ui_controller().set_parent_widget(main_window)
    yield app_context
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class ModalDriver:
    """Answers each expected modal in turn, from inside its own exec() loop."""

    def __init__(self) -> None:
        self.errors: list[Exception] = []
        self._steps: list[tuple[type[QDialog], Callable[[QDialog], None]]] = []
        self._idle_polls = 0
        self._timer = QTimer()
        self._timer.setInterval(5)
        self._timer.timeout.connect(self._poll)

    def expect(self, dialog_type: type[QDialog], answer: Callable[[QDialog], None]) -> None:
        self._steps.append((dialog_type, answer))
        self._timer.start()

    def _poll(self) -> None:
        dialog = QApplication.activeModalWidget()
        if self._steps and isinstance(dialog, self._steps[0][0]):
            self._idle_polls = 0
            _, answer = self._steps.pop(0)
            try:
                answer(dialog)
            except Exception as error:  # noqa: BLE001 - reported by finish(), a slot cannot fail the test
                self.errors.append(error)
                self._steps.clear()
                dialog.reject()
            return
        self._idle_polls += 1
        # A modal nobody expects would block the test forever, so close it.
        if isinstance(dialog, QDialog) and self._idle_polls > 200:
            self.errors.append(AssertionError(f"Unexpected modal: {dialog!r} {dialog.windowTitle()!r}"))
            self._steps.clear()
            dialog.reject()

    def finish(self) -> None:
        self._timer.stop()
        assert not self.errors, self.errors
        assert not self._steps, f"These dialogs never opened: {self._steps}"


@pytest.fixture
def modals(qtbot: QtBot) -> Iterator[ModalDriver]:
    driver = ModalDriver()
    yield driver
    driver.finish()


def _png() -> bytes:
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")  # ty: ignore[no-matching-overload]
    return bytes(buffer.data().data())


def _gallery_tab(qtbot: QtBot, context: AppContext, main_window: QWidget, data: bytes) -> tuple[ImageGalleryTab, Project, Image]:
    project = Project("P")
    gallery = ImageGallery(name="Trip")
    project.add_item(gallery)
    image = Image(name="Beach")
    if data:
        image.set_bytes(data)
    project.add_item(image, parent_id=gallery.id)
    context.get_app_state().load_project(project)
    tab = ImageGalleryTab(app_context=context, gallery=gallery, parent=main_window)
    tab.show()
    tab.grid.item(0).setSelected(True)
    return tab, project, image


def _artefacts_dialog(context: AppContext, main_window: QWidget) -> tuple[NoteArtefactsDialog, QTextEdit, QPushButton]:
    project = Project("P")
    note = Note(name="Note", content="![Gone](missing-id =500x)")
    project.add_item(note)
    context.get_app_state().load_project(project)
    text_edit = QTextEdit(main_window)
    text_edit.setPlainText(note.content)
    dialog = NoteArtefactsDialog(context, note, text_edit, parent=main_window)
    dialog.show()
    button = next(button for button in dialog.table.cellWidget(0, 4).findChildren(PButton) if button.text() == "Delete")
    return dialog, text_edit, button


def _press(qtbot: QtBot, key: Qt.Key, shown: list[tuple[QWidget | None, str, bool]]) -> Callable[[QDialog], None]:
    """Press `key` on whatever has the focus, as the user would; `shown` gets the box's parent, text and whether No is its default."""

    def answer(box: QDialog) -> None:
        assert isinstance(box, QMessageBox)
        shown.append((box.parentWidget(), box.text(), box.defaultButton() is box.button(No)))
        qtbot.keyClick(box.focusWidget() or box, key)

    return answer


def _click(qtbot: QtBot, button: QMessageBox.StandardButton) -> Callable[[QDialog], None]:
    def answer(box: QDialog) -> None:
        assert isinstance(box, QMessageBox)
        qtbot.mouseClick(box.button(button), Qt.MouseButton.LeftButton)

    return answer


def _dismiss(qtbot: QtBot, parent: QWidget, title: str) -> Callable[[QDialog], None]:
    def answer(box: QDialog) -> None:
        assert isinstance(box, QMessageBox)
        assert box.windowTitle() == title
        assert box.parentWidget() is parent
        qtbot.mouseClick(box.button(QMessageBox.StandardButton.Ok), Qt.MouseButton.LeftButton)

    return answer


NOT_CONFIRMING_KEYS = [Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape]


@pytest.mark.parametrize("key", NOT_CONFIRMING_KEYS)
def test_enter_and_escape_do_not_delete_gallery_items(
    qtbot: QtBot, context: AppContext, main_window: QWidget, modals: ModalDriver, key: Qt.Key
) -> None:
    tab, project, image = _gallery_tab(qtbot, context, main_window, _png())
    shown: list[tuple[QWidget | None, str, bool]] = []

    modals.expect(QMessageBox, _press(qtbot, key, shown))
    qtbot.mouseClick(tab.delete_button, Qt.MouseButton.LeftButton)

    assert project.find_item(image.id) is image
    assert shown == [(tab, "Delete 1 item(s)? (Beach)", True)]


def test_yes_deletes_the_selected_gallery_items(qtbot: QtBot, context: AppContext, main_window: QWidget, modals: ModalDriver) -> None:
    tab, project, image = _gallery_tab(qtbot, context, main_window, _png())

    modals.expect(QMessageBox, _click(qtbot, Yes))
    qtbot.mouseClick(tab.delete_button, Qt.MouseButton.LeftButton)

    assert project.find_item(image.id) is None


@pytest.mark.parametrize("key", NOT_CONFIRMING_KEYS)
def test_enter_and_escape_do_not_delete_a_note_artefact(
    qtbot: QtBot, context: AppContext, main_window: QWidget, modals: ModalDriver, key: Qt.Key
) -> None:
    dialog, text_edit, delete_button = _artefacts_dialog(context, main_window)
    before = text_edit.toPlainText()
    shown: list[tuple[QWidget | None, str, bool]] = []

    modals.expect(QMessageBox, _press(qtbot, key, shown))
    qtbot.mouseClick(delete_button, Qt.MouseButton.LeftButton)

    assert text_edit.toPlainText() == before
    assert shown == [(dialog, "Remove this artefact from the note? (missing-id)", True)]
    dialog.close()


def test_yes_deletes_a_note_artefact(qtbot: QtBot, context: AppContext, main_window: QWidget, modals: ModalDriver) -> None:
    dialog, text_edit, delete_button = _artefacts_dialog(context, main_window)

    modals.expect(QMessageBox, _click(qtbot, Yes))
    qtbot.mouseClick(delete_button, Qt.MouseButton.LeftButton)

    assert text_edit.toPlainText() == ""
    dialog.close()


def test_the_note_changed_warning_is_shown_over_the_artefacts_dialog(
    qtbot: QtBot, context: AppContext, main_window: QWidget, modals: ModalDriver
) -> None:
    dialog, text_edit, delete_button = _artefacts_dialog(context, main_window)

    def change_note_and_confirm(box: QDialog) -> None:
        text_edit.setPlainText("above\n" + text_edit.toPlainText())
        _click(qtbot, Yes)(box)

    modals.expect(QMessageBox, change_note_and_confirm)
    modals.expect(QMessageBox, _dismiss(qtbot, dialog, "Delete Artefact"))
    qtbot.mouseClick(delete_button, Qt.MouseButton.LeftButton)

    assert text_edit.toPlainText() == "above\n![Gone](missing-id =500x)"
    dialog.close()


def _open_lightbox_and_edit(qtbot: QtBot, tab: ImageGalleryTab, modals: ModalDriver, answers: Callable[[ImageLightboxDialog], None]) -> None:
    """Double-click the image, click Edit Image... in the lightbox, and close the lightbox afterwards."""

    def edit(lightbox: QDialog) -> None:
        assert isinstance(lightbox, ImageLightboxDialog)
        answers(lightbox)
        qtbot.mouseClick(lightbox.edit_button, Qt.MouseButton.LeftButton)
        lightbox.reject()

    modals.expect(ImageLightboxDialog, edit)
    tab.grid.itemDoubleClicked.emit(tab.grid.item(0))


@pytest.mark.parametrize("data", [b"", b"not an image"])
def test_edit_warnings_are_shown_over_the_lightbox(
    qtbot: QtBot, context: AppContext, main_window: QWidget, modals: ModalDriver, data: bytes
) -> None:
    tab, _project, _image = _gallery_tab(qtbot, context, main_window, data)

    _open_lightbox_and_edit(
        qtbot, tab, modals,
        lambda lightbox: modals.expect(QMessageBox, _dismiss(qtbot, lightbox, "Edit Image Error")))


@pytest.mark.parametrize("data", [b"", b"not an image"])
def test_edit_warnings_are_shown_over_the_gallery_tab_without_a_lightbox(
    qtbot: QtBot, context: AppContext, main_window: QWidget, modals: ModalDriver, data: bytes
) -> None:
    tab, _project, _image = _gallery_tab(qtbot, context, main_window, data)

    modals.expect(QMessageBox, _dismiss(qtbot, tab, "Edit Image Error"))
    qtbot.mouseClick(tab.edit_image_button, Qt.MouseButton.LeftButton)


def test_a_failed_image_load_is_reported_over_the_lightbox(
    qtbot: QtBot, context: AppContext, main_window: QWidget, modals: ModalDriver, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab, _project, _image = _gallery_tab(qtbot, context, main_window, b"")

    def fail(_source: str) -> bytes:
        raise ConnectionError("network is unreachable")

    monkeypatch.setattr(tab, "_load_external_bytes", fail)
    _open_lightbox_and_edit(
        qtbot, tab, modals,
        lambda lightbox: modals.expect(QMessageBox, _dismiss(qtbot, lightbox, "Edit Image Error")))


def test_a_failed_save_of_an_edited_image_is_reported_over_the_lightbox(
    qtbot: QtBot, context: AppContext, main_window: QWidget, modals: ModalDriver, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab, _project, _image = _gallery_tab(qtbot, context, main_window, _png())

    def fail(_dialog: ImageEditorDialog) -> bytes:
        raise OSError("disk full")

    monkeypatch.setattr(ImageEditorDialog, "has_edits", lambda _dialog: True)
    monkeypatch.setattr(ImageEditorDialog, "get_result_bytes", fail)

    def answers(lightbox: ImageLightboxDialog) -> None:
        modals.expect(ImageEditorDialog, lambda editor: editor.accept())
        modals.expect(QMessageBox, _dismiss(qtbot, lightbox, "Edit Image Error"))

    _open_lightbox_and_edit(qtbot, tab, modals, answers)


def test_an_unusable_cover_image_is_reported_over_project_details(
    qtbot: QtBot, context: AppContext, main_window: QWidget, modals: ModalDriver, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("not an image", encoding="utf-8")
    monkeypatch.setattr(project_details_dialog.QFileDialog, "getOpenFileName", lambda *_args: (str(path), ""))
    dialog = ProjectDetailsDialog(context, Project("P"), main_window)
    dialog.show()

    modals.expect(QMessageBox, _dismiss(qtbot, dialog, "Cover Image"))
    qtbot.mouseClick(dialog.choose_cover_button, Qt.MouseButton.LeftButton)

    dialog.close()


@pytest.mark.parametrize("show", [
    lambda ui, **kwargs: ui.show_question("T", "M", **kwargs),
    lambda ui, **kwargs: ui.show_warning_message("T", "M", **kwargs),
    lambda ui, **kwargs: ui.show_error_message("T", "M", **kwargs),
    lambda ui, **kwargs: ui.show_error_message("T", "M", error=OSError("disk full"), **kwargs),
], ids=["question", "warning", "error", "error-with-cause"])
@pytest.mark.parametrize("explicit", [True, False], ids=["given-parent", "main-window"])
def test_message_boxes_use_the_given_parent_or_the_main_window(
    qtbot: QtBot, main_window: QWidget, modals: ModalDriver, show: Callable[..., object], *, explicit: bool
) -> None:
    child = QDialog(main_window)
    ui_controller = UIController(main_window)
    parents: list[QWidget | None] = []

    def close(box: QDialog) -> None:
        parents.append(box.parentWidget())
        box.reject()

    modals.expect(QMessageBox, close)
    show(ui_controller, **({"parent": child} if explicit else {}))

    assert parents == [child if explicit else main_window]
    assert ui_controller.parent_widget is main_window  # a one-off parent is never remembered
    assert shiboken6.isValid(child)
