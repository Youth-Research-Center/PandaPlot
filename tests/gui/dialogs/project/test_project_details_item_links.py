"""Links to project items in the project notes field ("About this project") of Project Details (#615)."""

from typing import Any

import pytest
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QDialog

from pandaplot.app import build_app_context
from pandaplot.gui.dialogs.project.project_details_dialog import ProjectDetailsDialog, edit_project_details
from pandaplot.models.events.event_types import UIEvents
from pandaplot.models.project import Project
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.note_links.item_links import BROKEN_ITEM_LINK_TOOLTIP
from tests.gui.item_link_testing import drive_item_link_picker, point_inside_text, type_filter_and_press_enter

DESCRIPTION = "Findings in [Old name](pandaplot://item/ds-1) and [Gone](pandaplot://item/gone-1)."


@pytest.fixture
def ctx() -> tuple[AppContext, Project, list[str]]:
    app_context = build_app_context()
    project = Project("Pendulum", description=DESCRIPTION)
    project.add_item(Dataset(id="ds-1", name="Raw data"))
    project.add_item(Chart(id="ch-1", name="Period"))
    app_context.app_state.load_project(project)
    opened: list[str] = []
    app_context.event_bus.subscribe(UIEvents.TAB_OPEN_REQUESTED, lambda event_data: opened.append(event_data["item_id"]))
    return app_context, project, opened


def _dialog(qtbot, app_context: AppContext, project: Project) -> ProjectDetailsDialog:
    dialog = ProjectDetailsDialog(app_context, project)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    return dialog


def _char_format(dialog: ProjectDetailsDialog, text: str) -> Any:
    found = dialog.preview_browser.document().find(text)
    assert not found.isNull(), f"{text!r} is not in the preview"
    cursor = QTextCursor(dialog.preview_browser.document())
    cursor.setPosition(found.selectionStart() + 1)
    return cursor.charFormat()


def test_preview_shows_current_names_and_broken_links(qtbot, ctx):
    app_context, project, _opened = ctx
    dialog = _dialog(qtbot, app_context, project)

    dialog.preview_button.setChecked(True)

    assert dialog.preview_browser.toPlainText() == "Findings in Raw data and Gone."
    live = _char_format(dialog, "Raw data")
    assert live.isAnchor() and live.anchorHref() == "pandaplot://item/ds-1"
    broken = _char_format(dialog, "Gone")
    assert not broken.isAnchor() and broken.fontStrikeOut() and broken.toolTip() == BROKEN_ITEM_LINK_TOOLTIP


def test_clicking_an_item_link_accepts_the_dialog_with_the_item_to_open(qtbot, ctx):
    app_context, project, opened = ctx
    dialog = _dialog(qtbot, app_context, project)
    dialog.description_edit.setFocus()
    dialog.description_edit.moveCursor(QTextCursor.MoveOperation.End)
    qtbot.keyClicks(dialog.description_edit, " More.")
    dialog.preview_button.setChecked(True)

    qtbot.mouseClick(dialog.preview_browser.viewport(), Qt.MouseButton.LeftButton, pos=point_inside_text(dialog.preview_browser, "Raw data"))

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.linked_item_to_open == "ds-1"
    # The typed text is part of the result, so nothing is lost by following the link.
    assert dialog.get_result().description == DESCRIPTION + " More."
    # The dialog itself opens nothing: its caller does once the changes are applied.
    assert opened == []


def test_an_item_link_does_not_close_a_dialog_that_cannot_be_accepted(qtbot, ctx):
    app_context, project, _opened = ctx
    dialog = _dialog(qtbot, app_context, project)
    dialog.name_edit.clear()
    dialog.preview_button.setChecked(True)

    dialog.preview_browser.anchorClicked.emit(QUrl("pandaplot://item/ds-1"))

    assert dialog.isVisible()
    assert dialog.linked_item_to_open is None


@pytest.mark.parametrize("url", ["pandaplot://item/gone-1", "pandaplot://item/a%20b"])
def test_a_broken_or_malformed_item_link_is_ignored(qtbot, ctx, url):
    app_context, project, _opened = ctx
    dialog = _dialog(qtbot, app_context, project)
    dialog.preview_button.setChecked(True)

    dialog.preview_browser.anchorClicked.emit(QUrl(url))

    assert dialog.isVisible()
    assert dialog.linked_item_to_open is None


def test_insert_link_button_and_typed_brackets_insert_links_into_the_notes(qtbot, ctx):
    app_context, project, _opened = ctx
    dialog = _dialog(qtbot, app_context, project)
    # QTest cannot type characters outside the Basic Multilingual Plane, so the emoji is already in the notes.
    dialog.description_edit.setPlainText("😀 ")
    dialog.description_edit.setFocus()
    dialog.description_edit.moveCursor(QTextCursor.MoveOperation.End)
    qtbot.keyClicks(dialog.description_edit, "See ")

    timer, errors = drive_item_link_picker(type_filter_and_press_enter(qtbot, "period"))
    qtbot.mouseClick(dialog.insert_link_button, Qt.MouseButton.LeftButton)
    timer.stop()
    assert not errors
    assert dialog.description_edit.toPlainText() == "😀 See [Period](pandaplot://item/ch-1)"

    timer, errors = drive_item_link_picker(type_filter_and_press_enter(qtbot, "raw"))
    qtbot.keyClicks(dialog.description_edit, " and [[")
    qtbot.waitUntil(lambda: "ds-1" in dialog.description_edit.toPlainText(), timeout=5000)
    timer.stop()

    assert not errors
    assert dialog.description_edit.toPlainText() == "😀 See [Period](pandaplot://item/ch-1) and [Raw data](pandaplot://item/ds-1)"
    assert dialog.insert_link_button.accessibleName() == "Insert link"


def test_edit_project_details_applies_the_changes_then_opens_the_clicked_item(qtbot, ctx):
    app_context, project, opened = ctx
    errors: list[BaseException] = []

    def follow_link() -> None:
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, ProjectDetailsDialog):
            return
        timer.stop()
        try:
            dialog.name_edit.selectAll()
            qtbot.keyClicks(dialog.name_edit, "Renamed")
            dialog.preview_button.setChecked(True)
            qtbot.mouseClick(dialog.preview_browser.viewport(), Qt.MouseButton.LeftButton, pos=point_inside_text(dialog.preview_browser, "Raw data"))
        except Exception as error:  # noqa: BLE001 - returned to the test
            errors.append(error)
            dialog.reject()

    timer = QTimer()
    timer.timeout.connect(follow_link)
    timer.start(10)
    try:
        changed = edit_project_details(app_context)
    finally:
        timer.stop()

    assert not errors
    assert changed
    assert project.name == "Renamed"
    assert opened == ["ds-1"]
