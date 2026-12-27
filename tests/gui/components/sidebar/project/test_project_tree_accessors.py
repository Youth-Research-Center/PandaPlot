"""The project panel's command manager reaches the tree only through ProjectTreeManager."""

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLineEdit

from pandaplot.app import build_app_context
from pandaplot.gui.components.sidebar.project.project_view_panel import ProjectViewPanel
from pandaplot.models.project import Project
from pandaplot.models.project.items import Folder


@pytest.fixture
def panel(qtbot) -> ProjectViewPanel:
    app_context = build_app_context()
    panel = ProjectViewPanel(app_context=app_context)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitExposed(panel)
    project = Project(name="Demo")
    project.add_item(Folder(id="folder", name="Data"))
    app_context.get_app_state().load_project(project)
    return panel


def test_the_command_manager_gets_the_tree_managers_methods(panel) -> None:
    commands, tree_manager = panel.command_manager, panel.project_tree_manager

    assert commands.get_current_item == tree_manager.get_current_item
    assert commands.edit_item == tree_manager.start_editing
    assert commands.get_target_folder_id == tree_manager.get_target_folder_id
    assert commands.get_selected_item_info == tree_manager.get_selected_item_info


def test_get_current_item_follows_the_tree(panel) -> None:
    root = panel.tree.topLevelItem(0)
    for row in (root, root.child(0)):
        panel.tree.setCurrentItem(row)
        assert panel.project_tree_manager.get_current_item() is row

    panel.tree.setCurrentItem(None)
    assert panel.project_tree_manager.get_current_item() is None


def test_rename_opens_the_inline_editor_on_the_selected_row(panel) -> None:
    panel.tree.setCurrentItem(panel.tree.topLevelItem(0).child(0))

    panel.command_manager.rename_selected_item()

    editor = panel.tree.viewport().findChild(QLineEdit)
    assert editor is not None
    assert editor.text() == "Data"
    # Close the editor before the panel is torn down.
    panel.tree.closePersistentEditor(panel.tree.currentItem(), 0)
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
