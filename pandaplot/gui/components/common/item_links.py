"""Inserting links to project items into Markdown editors, and opening the item a clicked link points at (#615).

Used by the note editor and by the project notes field in Project Details. The link syntax, rendering and
resolution live in `pandaplot.services.note_links`.
"""

import logging
from collections.abc import Callable
from typing import override

from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtGui import QKeyEvent, QTextCursor
from PySide6.QtWidgets import QDialog, QPlainTextEdit, QTextEdit
from shiboken6 import isValid

from pandaplot.models.events.event_data import TabOpenRequestedData
from pandaplot.models.events.event_types import UIEvents
from pandaplot.models.project.project import Project
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.note_links.item_link_targets import item_to_open
from pandaplot.services.note_links.item_links import item_link_markdown
from pandaplot.services.note_render.latex_markdown_renderer import code_region_spans

logger = logging.getLogger(__name__)

# Typing this opens the item link picker; accepting replaces it with the link.
LINK_TRIGGER = "[["


def open_linked_item(app_context: AppContext, item_id: str) -> bool:
    """Open, or focus if it is already open, the tab of the item a link points at.

    The tab is requested the same way the Project Explorer opens an item on double-click (`TAB_OPEN_REQUESTED`), and
    an image opens its gallery, which is the tab images are shown in.

    Args:
        app_context: Application context; the link is resolved in its current project.
        item_id: The id the link points at.

    Returns:
        False if the link is broken (no such item in the current project, or nothing to open), True otherwise.
    """
    project = app_context.get_app_state().current_project
    item = item_to_open(project, item_id)
    if item is None:
        logger.info("Not opening linked item %s: it is not in the current project", item_id)
        return False
    app_context.event_bus.emit(UIEvents.TAB_OPEN_REQUESTED, TabOpenRequestedData(item_id=item.id, item_name=item.name).to_dict())
    return True


def _text_index(text: str, cursor_position: int) -> int:
    """The Python string index in `text` of a QTextCursor position (counted in UTF-16 code units)."""
    return len(text.encode("utf-16-le")[: cursor_position * 2].decode("utf-16-le", errors="ignore"))


class ItemLinkInserter(QObject):
    """Inserts item links into a Markdown editor, from the item link picker.

    `insert_from_picker()` inserts at the editor's cursor (replacing any selection); typing ``[[`` in the editor opens
    the picker too, and accepting replaces the ``[[`` with the link, while cancelling leaves the typed text alone. The
    insertion is one edit of the editor's text, so the editor's undo removes it and the owner saves it like any other
    edit.

    Signals:
        link_inserted: Emitted after a link was inserted.
    """

    link_inserted = Signal()

    def __init__(
        self,
        app_context: AppContext,
        editor: QTextEdit | QPlainTextEdit,
        *,
        project_provider: Callable[[], Project | None],
        exclude_item_id: str | None = None,
    ) -> None:
        """Attach to `editor`, which owns this object.

        Args:
            app_context: Application context.
            editor: The Markdown editor to insert into.
            project_provider: Returns the project whose items the picker lists, when it opens.
            exclude_item_id: An item to leave out of the picker, such as the note being edited.
        """
        super().__init__(editor)
        self._app_context = app_context
        self._editor = editor
        self._project_provider = project_provider
        self._exclude_item_id = exclude_item_id
        # The bracket is only in the text once the key press has been handled, so the check runs right after it.
        self._trigger_check = QTimer(self)
        self._trigger_check.setSingleShot(True)
        self._trigger_check.setInterval(0)
        self._trigger_check.timeout.connect(self._check_for_trigger)
        editor.installEventFilter(self)

    def insert_from_picker(self) -> bool:
        """Open the picker and insert a link to the chosen item at the editor's cursor.

        Returns:
            True if a link was inserted.
        """
        return self._pick_and_insert(self._editor.textCursor(), replaces="")

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._editor and isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress and event.text() == "[":
            self._trigger_check.start()
        return super().eventFilter(watched, event)

    def _check_for_trigger(self) -> None:
        """Open the picker if the user has just typed exactly ``[[`` outside code."""
        editor = self._editor
        if not isValid(editor) or editor.isReadOnly():
            return
        cursor = editor.textCursor()
        position = cursor.position()
        if cursor.hasSelection() or position < len(LINK_TRIGGER):
            return
        trigger = QTextCursor(editor.document())
        trigger.setPosition(position - len(LINK_TRIGGER))
        trigger.setPosition(position, QTextCursor.MoveMode.KeepAnchor)
        if trigger.selectedText() != LINK_TRIGGER:
            return
        text = editor.toPlainText()
        start = _text_index(text, position - len(LINK_TRIGGER))
        # A third bracket, or an escaped one, is not the trigger: typing on after cancelling must not reopen it.
        if start > 0 and text[start - 1] in "[\\":
            return
        if any(span_start <= start < span_end for span_start, span_end in code_region_spans(text)):
            return
        self._pick_and_insert(trigger, replaces=LINK_TRIGGER)

    def _pick_and_insert(self, cursor: QTextCursor, *, replaces: str) -> bool:
        """Open the picker and, if an item is chosen, insert its link at `cursor`.

        Args:
            cursor: Where to insert; its selection is replaced.
            replaces: The text `cursor` must still select when the picker closes (the trigger), or "" to replace
                whatever it selects.
        """
        # Imported here: the note dialogs package imports the note editor, which uses this module.
        from pandaplot.gui.dialogs.note.item_link_picker_dialog import ItemLinkPickerDialog

        dialog = ItemLinkPickerDialog(self._app_context, self._project_provider(), exclude_item_id=self._exclude_item_id, parent=self._editor)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.selected_target is None:
                return False
            target = dialog.selected_target
        finally:
            dialog.deleteLater()
        if not isValid(self._editor) or (replaces and cursor.selectedText() != replaces):
            return False
        cursor.beginEditBlock()
        cursor.insertText(item_link_markdown(target))
        cursor.endEditBlock()
        self._editor.setTextCursor(cursor)
        self._editor.setFocus()
        self.link_inserted.emit()
        return True
