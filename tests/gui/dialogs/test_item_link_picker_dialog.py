"""The item link picker: listing, filtering and choosing with the keyboard (#615)."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from pandaplot.app import build_app_context
from pandaplot.gui.dialogs.note.item_link_picker_dialog import ItemLinkPickerDialog
from pandaplot.models.project.items import Chart, Dataset, Folder, Image, ImageGallery, Note, Sketch
from pandaplot.models.project.project import Project


@pytest.fixture
def project() -> Project:
    project = Project(name="Lab")
    for folder in (Folder(id="w1", name="Week 1"), Folder(id="w2", name="Week 2"), ImageGallery(id="gal", name="Photos")):
        project.add_item(folder)
    project.add_item(Dataset(id="d1", name="Raw"), parent_id="w1")
    project.add_item(Dataset(id="d2", name="Raw"), parent_id="w2")
    project.add_item(Chart(id="c1", name="Pendulum fit"))
    project.add_item(Note(id="n1", name="This note"))
    project.add_item(Note(id="n2", name="Glossary"))
    project.add_item(Sketch(id="s1", name="Setup"))
    project.add_item(Image(id="i1", name="Apparatus"), parent_id="gal")
    return project


def _dialog(qtbot, project: Project | None, **kwargs) -> ItemLinkPickerDialog:
    dialog = ItemLinkPickerDialog(build_app_context(), project, **kwargs)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    return dialog


def _visible_labels(dialog: ItemLinkPickerDialog) -> list[str]:
    items = (dialog.item_list.item(row) for row in range(dialog.item_list.count()))
    return [item.text() for item in items if not item.isHidden()]


def test_lists_linkable_items_by_kind_with_icons_and_disambiguated_names(qtbot, project):
    dialog = _dialog(qtbot, project, exclude_item_id="n1")

    assert _visible_labels(dialog) == ["Raw  (Week 1)", "Raw  (Week 2)", "Pendulum fit", "Glossary", "Setup", "Photos", "Apparatus"]
    first = dialog.item_list.item(0)
    assert not first.icon().isNull()
    assert first.data(Qt.ItemDataRole.AccessibleTextRole) == "Raw  (Week 1), dataset"
    assert first.toolTip() == "Dataset: Raw  (Week 1)"
    assert dialog.item_list.currentItem() is first
    assert dialog.insert_button.isEnabled()
    assert dialog.filter_edit.accessibleName() == "Filter items"
    assert dialog.item_list.accessibleName() == "Project items"
    assert not dialog.cancel_button.autoDefault()


def test_typing_filters_arrow_keys_move_and_enter_chooses_without_leaving_the_filter(qtbot, project):
    dialog = _dialog(qtbot, project)
    dialog.filter_edit.setFocus()

    qtbot.keyClicks(dialog.filter_edit, "RAW")
    assert _visible_labels(dialog) == ["Raw  (Week 1)", "Raw  (Week 2)"]
    assert dialog.item_list.currentItem().text() == "Raw  (Week 1)"

    qtbot.keyClick(dialog.filter_edit, Qt.Key.Key_Down)
    assert dialog.item_list.currentItem().text() == "Raw  (Week 2)"
    assert dialog.filter_edit.text() == "RAW"

    qtbot.keyClick(dialog.filter_edit, Qt.Key.Key_Return)

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selected_target is not None
    assert (dialog.selected_target.item_id, dialog.selected_target.name, dialog.selected_target.item_type) == ("d2", "Raw", "dataset")


def test_no_match_disables_insert_and_explains_why(qtbot, project):
    dialog = _dialog(qtbot, project)

    qtbot.keyClicks(dialog.filter_edit, "zzz")

    assert _visible_labels(dialog) == []
    assert not dialog.insert_button.isEnabled()
    assert dialog.empty_label.isVisible()
    assert dialog.empty_label.text() == "No items match the filter."
    qtbot.keyClick(dialog.filter_edit, Qt.Key.Key_Return)
    assert dialog.isVisible()
    assert dialog.selected_target is None


def test_an_empty_project_says_there_is_nothing_to_link_to(qtbot):
    dialog = _dialog(qtbot, Project(name="Empty"))

    assert dialog.empty_label.isVisible()
    assert dialog.empty_label.text() == "This project has no datasets, charts, notes, sketches or images to link to."
    assert not dialog.item_list.isVisible()
    assert not dialog.insert_button.isEnabled()


def test_double_click_chooses_and_escape_cancels(qtbot, project):
    dialog = _dialog(qtbot, project)
    item = dialog.item_list.item(2)
    center = dialog.item_list.visualItemRect(item).center()

    # A double-click starts with a press and release, which select the item.
    qtbot.mouseClick(dialog.item_list.viewport(), Qt.MouseButton.LeftButton, pos=center)
    qtbot.mouseDClick(dialog.item_list.viewport(), Qt.MouseButton.LeftButton, pos=center)

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selected_target is not None
    assert dialog.selected_target.item_id == "c1"

    cancelled = _dialog(qtbot, project)
    qtbot.keyClick(cancelled.filter_edit, Qt.Key.Key_Escape)
    assert cancelled.result() == QDialog.DialogCode.Rejected
    assert cancelled.selected_target is None
