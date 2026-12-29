"""Links from a note to project items in the note editor: inserting, rendering, refreshing and clicking (#615)."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QDialog, QWidget
from pytestqt.qtbot import QtBot

from pandaplot.app import build_app_context
from pandaplot.commands.project.dataset.create_empty_dataset_command import CreateEmptyDatasetCommand
from pandaplot.commands.project.item.delete_item_command import DeleteItemCommand
from pandaplot.commands.project.item.move_item_command import MoveItemCommand
from pandaplot.commands.project.item.rename_item_command import RenameItemCommand
from pandaplot.gui.components.common.item_links import open_linked_item
from pandaplot.gui.components.tabs.note import note_editor
from pandaplot.gui.components.tabs.note.note_editor import NoteEditorWidget
from pandaplot.gui.dialogs.note.item_link_picker_dialog import ItemLinkPickerDialog
from pandaplot.models.events.event_types import UIEvents
from pandaplot.models.project.items import Chart, Dataset, Folder, Image, ImageGallery, Note
from pandaplot.models.project.project import Project
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.note_links.item_links import BROKEN_ITEM_LINK_TOOLTIP
from tests.gui.item_link_testing import drive_item_link_picker, point_inside_text, press_escape, type_filter_and_press_enter

LINK = "[Raw data](pandaplot://item/ds-1)"


@pytest.fixture
def ctx() -> tuple[AppContext, Project]:
    app_context = build_app_context()
    project = Project(name="Lab")
    project.add_item(Folder(id="folder-1", name="Week 1"))
    project.add_item(Folder(id="folder-2", name="Archive"))
    project.add_item(Dataset(id="ds-1", name="Raw data"), parent_id="folder-1")
    project.add_item(Chart(id="ch-1", name="Pendulum fit"))
    project.add_item(Note(id="note-1", name="Findings", content=""))
    app_context.app_state.load_project(project)
    return app_context, project


@pytest.fixture
def make_editor(qtbot: QtBot, ctx) -> Callable[[str], NoteEditorWidget]:
    """Build a shown note editor for note-1 with the given content, inside a host widget kept alive for the test."""
    app_context, project = ctx
    hosts: list[QWidget] = []

    def make(content: str) -> NoteEditorWidget:
        note = project.find_item("note-1")
        assert isinstance(note, Note)
        note.content = content
        host = QWidget()
        hosts.append(host)
        qtbot.addWidget(host)
        editor = NoteEditorWidget(app_context=app_context, note=note, parent=host)
        host.resize(900, 500)
        editor.resize(900, 500)
        host.show()
        qtbot.waitExposed(host)
        return editor

    return make


@pytest.fixture
def opened(ctx) -> Iterator[list[tuple[str, str]]]:
    """(item_id, item_name) of every TAB_OPEN_REQUESTED emitted on the real event bus."""
    app_context, _project = ctx
    events: list[tuple[str, str]] = []

    def record(event_data: dict[str, Any]) -> None:
        events.append((event_data["item_id"], event_data["item_name"]))

    app_context.event_bus.subscribe(UIEvents.TAB_OPEN_REQUESTED, record)
    yield events
    app_context.event_bus.unsubscribe(UIEvents.TAB_OPEN_REQUESTED, record)


def _execute(app_context: AppContext, command) -> None:
    assert app_context.get_command_executor().execute_command(command)


def _char_format_inside(editor: NoteEditorWidget, text: str):
    found = editor.preview.document().find(text)
    assert not found.isNull(), f"{text!r} is not in the preview: {editor.preview.toPlainText()!r}"
    cursor = QTextCursor(editor.preview.document())
    cursor.setPosition(found.selectionStart() + 1)
    return cursor.charFormat()


def _is_live_link(editor: NoteEditorWidget, text: str, item_id: str) -> bool:
    fmt = _char_format_inside(editor, text)
    return fmt.isAnchor() and fmt.anchorHref() == f"pandaplot://item/{item_id}" and not fmt.fontStrikeOut()


def _is_broken_link(editor: NoteEditorWidget, text: str) -> bool:
    fmt = _char_format_inside(editor, text)
    return not fmt.isAnchor() and fmt.fontStrikeOut() and fmt.toolTip() == BROKEN_ITEM_LINK_TOOLTIP


def _type_at_end(qtbot: QtBot, editor: NoteEditorWidget, text: str) -> None:
    editor.text_edit.setFocus()
    editor.text_edit.moveCursor(QTextCursor.MoveOperation.End)
    qtbot.keyClicks(editor.text_edit, text)


# ---------------------------------------------------------------------------------------------- inserting


def test_insert_link_action_inserts_the_picked_item_at_the_cursor(qtbot, make_editor):
    editor = make_editor("")
    _type_at_end(qtbot, editor, "See ")
    action = next(a for a in editor.toolbar.actions() if a.text() == "Insert Link")

    timer, errors = drive_item_link_picker(type_filter_and_press_enter(qtbot, "pendulum"))
    action.trigger()
    timer.stop()

    assert not errors
    assert editor.text_edit.toPlainText() == "See [Pendulum fit](pandaplot://item/ch-1)"
    assert editor.text_edit.textCursor().position() == len(editor.text_edit.toPlainText())
    # Saved like any other edit, by the auto-save that the text change starts.
    assert editor.is_modified
    assert editor.auto_save_timer.isActive()


def test_typing_two_brackets_after_emoji_replaces_them_with_the_link(qtbot, make_editor):
    editor = make_editor("😀 Outliers in 🧪 ")

    timer, errors = drive_item_link_picker(type_filter_and_press_enter(qtbot, "raw"))
    _type_at_end(qtbot, editor, "[[")
    qtbot.waitUntil(lambda: "pandaplot://item/" in editor.text_edit.toPlainText(), timeout=5000)
    timer.stop()

    assert not errors
    assert editor.text_edit.toPlainText() == f"😀 Outliers in 🧪 {LINK}"
    # One undo removes the link and brings the typed brackets back.
    editor.text_edit.undo()
    assert editor.text_edit.toPlainText() == "😀 Outliers in 🧪 [["


def test_cancelling_the_picker_keeps_the_typed_brackets_and_a_third_bracket_does_not_reopen_it(qtbot, make_editor, monkeypatch):
    editor = make_editor("")

    timer, errors = drive_item_link_picker(press_escape(qtbot))
    _type_at_end(qtbot, editor, "x [[")
    qtbot.waitUntil(lambda: not timer.isActive(), timeout=5000)
    assert not errors
    assert editor.text_edit.toPlainText() == "x [["

    opened_pickers: list[object] = []
    monkeypatch.setattr(ItemLinkPickerDialog, "exec", lambda dialog: opened_pickers.append(dialog) or QDialog.DialogCode.Rejected)
    qtbot.keyClicks(editor.text_edit, "[")
    qtbot.wait(50)

    assert opened_pickers == []
    assert editor.text_edit.toPlainText() == "x [[["


@pytest.mark.parametrize(
    ("content", "position_after"),
    [("😀 `code ` end", "😀 `code"), ("```\n😀 \n```", "```\n😀 "), ("a \\", "a \\")],
    ids=["inline-code", "fenced-code", "escaped"],
)
def test_two_brackets_in_code_or_after_a_backslash_do_not_open_the_picker(qtbot, make_editor, monkeypatch, content, position_after):
    editor = make_editor(content)
    opened_pickers: list[object] = []
    monkeypatch.setattr(ItemLinkPickerDialog, "exec", lambda dialog: opened_pickers.append(dialog) or QDialog.DialogCode.Rejected)
    cursor = editor.text_edit.textCursor()
    # Qt counts UTF-16 code units: each emoji before the cursor is two.
    cursor.setPosition(len(position_after.encode("utf-16-le")) // 2)
    editor.text_edit.setTextCursor(cursor)
    editor.text_edit.setFocus()

    qtbot.keyClicks(editor.text_edit, "[[")
    qtbot.wait(50)

    assert opened_pickers == []
    assert "[[" in editor.text_edit.toPlainText()


# ---------------------------------------------------------------------------------------------- rendering


def test_preview_shows_the_current_name_after_rename_and_move(qtbot, ctx, make_editor):
    app_context, _project = ctx
    editor = make_editor(f"Outliers in {LINK.replace('Raw data', 'Old name')}.")
    editor.set_mode("preview")
    assert _is_live_link(editor, "Raw data", "ds-1")
    assert "Old name" not in editor.preview.toPlainText()

    _execute(app_context, RenameItemCommand(app_context, "ds-1", "Cleaned data"))
    qtbot.waitUntil(lambda: "Cleaned data" in editor.preview.toPlainText())
    assert _is_live_link(editor, "Cleaned data", "ds-1")

    _execute(app_context, MoveItemCommand(app_context, item_id="ds-1", item_type="dataset", source_folder_id="folder-1", target_folder_id="folder-2"))
    assert _is_live_link(editor, "Cleaned data", "ds-1")


def test_deleting_the_target_or_its_folder_shows_a_broken_link_and_undo_restores_it(qtbot, ctx, make_editor):
    app_context, _project = ctx
    executor = app_context.get_command_executor()
    editor = make_editor(f"{LINK} and [Fit](pandaplot://item/ch-1)")
    editor.set_mode("split")

    _execute(app_context, DeleteItemCommand(app_context, "folder-1", confirm=False))
    qtbot.waitUntil(lambda: _is_broken_link(editor, "Raw data"))
    # Only the deleted item's link: the chart link next to it still works.
    assert _is_live_link(editor, "Pendulum fit", "ch-1")

    executor.undo()
    qtbot.waitUntil(lambda: _is_live_link(editor, "Raw data", "ds-1"))

    _execute(app_context, DeleteItemCommand(app_context, "ch-1", confirm=False))
    qtbot.waitUntil(lambda: _is_broken_link(editor, "Fit"))
    executor.undo()
    qtbot.waitUntil(lambda: _is_live_link(editor, "Pendulum fit", "ch-1"))


def test_undoing_the_creation_of_the_target_breaks_the_link(qtbot, ctx, make_editor):
    """Undoing a dataset creation only emits dataset.deleted, which reaches PROJECT_CHANGED but not PROJECT_ITEM_REMOVED."""
    app_context, _project = ctx
    create = CreateEmptyDatasetCommand(app_context, dataset_name="Fresh")
    _execute(app_context, create)
    editor = make_editor(f"[Fresh](pandaplot://item/{create.dataset_id})")
    editor.set_mode("preview")
    assert _is_live_link(editor, "Fresh", str(create.dataset_id))

    app_context.get_command_executor().undo()

    qtbot.waitUntil(lambda: _is_broken_link(editor, "Fresh"))


def test_a_note_without_item_links_is_not_rendered_again_on_project_changes(qtbot, ctx, make_editor, monkeypatch):
    app_context, _project = ctx
    editor = make_editor("Plain text, [web](https://example.com)")
    editor.set_mode("preview")
    renders: list[None] = []
    monkeypatch.setattr(editor, "update_preview", lambda: renders.append(None))

    _execute(app_context, RenameItemCommand(app_context, "ds-1", "Cleaned data"))
    qtbot.wait(20)

    assert renders == []


def test_export_pdf_writes_item_links_as_plain_text(qtbot, make_editor, monkeypatch, tmp_path: Path):
    editor = make_editor(f"{LINK.replace('Raw data', 'Old name')} and [Gone](pandaplot://item/gone-1)")
    pdf_path = tmp_path / "note.pdf"
    monkeypatch.setattr(note_editor.QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(pdf_path), "PDF Files (*.pdf)"))
    bodies: list[str] = []
    real_render = note_editor.render_body_html

    def recording_render(*args, **kwargs) -> str:
        bodies.append(real_render(*args, **kwargs))
        return bodies[-1]

    monkeypatch.setattr(note_editor, "render_body_html", recording_render)

    editor.export_pdf()

    assert pdf_path.exists()
    assert bodies == ["<p>Raw data and Gone</p>"]


# ---------------------------------------------------------------------------------------------- clicking


def test_clicking_a_rendered_link_opens_the_item_through_the_tab_open_request(qtbot, make_editor, opened):
    editor = make_editor(f"Outliers in {LINK} today.")
    editor.set_mode("preview")
    inside = point_inside_text(editor.preview, "Raw data")
    assert editor.preview.anchorAt(inside) == "pandaplot://item/ds-1"

    qtbot.mouseClick(editor.preview.viewport(), Qt.MouseButton.LeftButton, pos=inside)

    assert opened == [("ds-1", "Raw data")]
    assert "Outliers in Raw data today." in editor.preview.toPlainText()


def test_activating_a_link_to_a_deleted_item_does_not_raise_and_shows_it_as_broken(qtbot, ctx, make_editor, opened):
    _app_context, project = ctx
    editor = make_editor(LINK)
    editor.set_mode("preview")
    # Deleted without an event, so the preview still shows the link when it is clicked.
    project.remove_item(project.find_item("ds-1"))

    qtbot.mouseClick(editor.preview.viewport(), Qt.MouseButton.LeftButton, pos=point_inside_text(editor.preview, "Raw data"))

    assert opened == []
    assert editor.status_label.text() == "The linked item no longer exists"
    qtbot.waitUntil(lambda: _is_broken_link(editor, "Raw data"))


def test_other_links_keep_their_behaviour_and_malformed_item_links_are_never_handed_to_the_system(qtbot, make_editor, opened, monkeypatch):
    editor = make_editor("[site](https://example.com)")
    editor.set_mode("preview")
    system_urls: list[str] = []
    monkeypatch.setattr(note_editor.QDesktopServices, "openUrl", lambda url: system_urls.append(url.toString()) or True)

    for url in ("https://example.com", "mailto:a@example.com", "pandaplot://item/a%20b", "pandaplot://other/ds-1"):
        editor.preview.anchorClicked.emit(QUrl(url))

    assert system_urls == ["https://example.com", "mailto:a@example.com"]
    assert opened == []


def test_open_linked_item_opens_an_images_gallery_and_ignores_folders(ctx, opened):
    app_context, project = ctx
    gallery = ImageGallery(id="gal-1", name="Photos")
    project.add_item(gallery)
    project.add_item(Image(id="img-1", name="Photo"), parent_id=gallery.id)

    assert open_linked_item(app_context, "img-1")
    assert not open_linked_item(app_context, "folder-1")
    assert not open_linked_item(app_context, "missing")

    assert opened == [("gal-1", "Photos")]
