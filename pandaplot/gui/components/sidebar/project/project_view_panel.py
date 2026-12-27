import os
from typing import override

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGroupBox,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from pandaplot.commands.project.item import RenameItemCommand
from pandaplot.gui.components.common.elided_label import ElidedLabel
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.gui.components.sidebar.project.project_command_manager import ProjectPanelCommandManager
from pandaplot.gui.components.sidebar.project.project_context_manager import ProjectViewPanelContextManager
from pandaplot.gui.components.sidebar.project.project_tree import ProjectTreeWidget
from pandaplot.gui.components.sidebar.project.project_tree_manager import ACTIONS_COLUMN, ProjectTreeManager
from pandaplot.gui.resources.item_icons import SELECTED_ROW_FOREGROUND
from pandaplot.models.events.event_types import ProjectEvents
from pandaplot.models.project import Project
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.theme.theme_manager import ThemeManager
from pandaplot.utils.datetime import format_local_timestamp


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _item_count_text(project: Project) -> str:
    """The number of items and, separately, of folders (left out when there are none)."""
    items, folders = project.count_items()
    text = _count(items, "item")
    return f"{text}, {_count(folders, 'folder')}" if folders else text


def _last_saved_text(file_path: str | None) -> str:
    """When the project file was last written, which also holds for a project saved in an earlier session."""
    if not file_path:
        return "Not saved yet"
    try:
        return f"Last saved: {format_local_timestamp(os.path.getmtime(file_path))}"
    except (OSError, OverflowError, ValueError):
        return "Last saved: unknown"


class ProjectViewPanel(SidebarPanel):
    """
    UI component that displays project information and listens to app state changes.
    This follows the MVC pattern by listening to events from the app state.
    """

    ICON_NAME = "folder"

    def __init__(self, app_context: AppContext, parent: QWidget | None=None):
        super().__init__(app_context=app_context, parent=parent)
        self.app_state = app_context.get_app_state()

        self._initialize()

    @override
    def setup_event_subscriptions(self):
        """Subscribe to relevant app state events."""
        self.subscribe_to_event(
            ProjectEvents.PROJECT_LOADED, self.on_project_loaded)
        self.subscribe_to_event(
            ProjectEvents.PROJECT_CLOSED, self.on_project_closed)
        self.subscribe_to_event(
            ProjectEvents.PROJECT_CHANGED, self.on_item_changed)
        self.subscribe_to_event(
            ProjectEvents.PROJECT_CREATED, self.on_item_changed)
        self.subscribe_to_event(
            ProjectEvents.PROJECT_SAVED, self.on_project_saved)

    @override
    def _init_ui(self):
        """Create the treeview widget."""
        # Main layout
        self._init_panel_layout()

        # Panel title
        self._set_title("Project Explorer")

        # Create project title display
        self.title_frame = QGroupBox("Project Info")
        self.main_layout.addWidget(self.title_frame)

        title_layout = QVBoxLayout(self.title_frame)
        title_layout.setContentsMargins(4, 4, 4, 4)
        title_layout.setSpacing(6)

        self.project_title_label = ElidedLabel()
        title_layout.addWidget(self.project_title_label)

        # The start and the file name are the telling parts of a path.
        self.project_file_label = ElidedLabel(elide_mode=Qt.TextElideMode.ElideMiddle)
        title_layout.addWidget(self.project_file_label)

        self.project_count_label = ElidedLabel()
        title_layout.addWidget(self.project_count_label)

        self.project_saved_label = ElidedLabel()
        title_layout.addWidget(self.project_saved_label)
        self._show_no_project_info()

        # Create treeview
        self.tree = ProjectTreeWidget(self)
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["Project Structure", ""])
        self.tree.header().setSectionsMovable(False)
        self.tree.headerItem().setData(ACTIONS_COLUMN, Qt.ItemDataRole.AccessibleTextRole, "Actions")

        # Enable context menu and interactions
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(
            lambda pos: self.context_menu.show_context_menu(pos))

        # Enable inline editing for item names
        self.tree.setEditTriggers(
            QTreeWidget.EditTrigger.SelectedClicked | QTreeWidget.EditTrigger.EditKeyPressed)
        self.tree.itemChanged.connect(self.on_item_name_changed)

        # Add a flag to prevent recursive updates during editing
        self._editing_in_progress = False

        # Enable drag and drop
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.tree.setDefaultDropAction(Qt.DropAction.MoveAction)

        self.main_layout.addWidget(self.tree)

        self.project_tree_manager = ProjectTreeManager(
            self.app_context, self.tree, self.on_item_name_changed,
            # The command opens the current project's details; the row's project is ignored until several projects can be open.
            on_project_details=lambda _project: self.command_manager.edit_project_details())

        self.command_manager = ProjectPanelCommandManager(
            self.app_context,
            self.project_tree_manager.get_target_folder_id,
            self.project_tree_manager.get_current_item,
            self.project_tree_manager.get_selected_item_info,
            self.project_tree_manager.start_editing,
            parent_widget=self,
        )
        self.tree.itemDoubleClicked.connect(self.command_manager.on_item_double_clicked)

        # Initially show placeholder content
        self.project_tree_manager.show_no_project_content()

        # Create context menu
        self.create_context_menu()

    def on_project_loaded(self, event_data):
        """Handle project loaded event."""
        project = event_data.get("project")

        self.logger.info(f"Project loaded - {project.name}")

        self._show_contents_info(project)
        self._show_file_info(project)

        # Update tree view with project contents
        self.project_tree_manager.update_project_tree(project)

    def on_project_closed(self, event_data):
        """Handle project closed event."""
        self.logger.info("Project closed")

        # Reset to no project state
        self._show_no_project_info()
        self.project_tree_manager.show_no_project_content()

    def on_project_saved(self, event_data):
        """Show where and when the project was saved; the tree is unaffected."""
        project = event_data.get("project")
        if project is not None and project is self.app_state.current_project:
            self._show_file_info(project)

    def _show_no_project_info(self) -> None:
        """Reduce the info box to the "No project loaded" line."""
        self.project_title_label.setText("No project loaded")
        for label in self._detail_labels():
            label.setText("")
            label.hide()

    def _show_contents_info(self, project: Project) -> None:
        """Show the project's name and item count."""
        self.project_title_label.setText(project.name)
        self.project_count_label.setText(_item_count_text(project))
        self.project_count_label.show()

    def _show_file_info(self, project: Project) -> None:
        """Show the project's file and when it was last saved.

        Only for a loaded or saved project, not on every change: a save running in the background sets the path before
        the file is written, and an edit does not change the file.
        """
        file_path = project.project_file_path
        self.project_file_label.setText(f"File: {file_path}" if file_path else "Unsaved project")
        self.project_saved_label.setText(_last_saved_text(file_path))
        self.project_file_label.show()
        self.project_saved_label.show()

    def _detail_labels(self) -> tuple[ElidedLabel, ...]:
        """The secondary lines under the project's name."""
        return (self.project_file_label, self.project_count_label, self.project_saved_label)

    def on_item_changed(self, event_data):
        """Handle item creation/modification/deletion events by refreshing the tree."""
        if self.app_state.has_project:
            project = self.app_state.current_project
            if project:
                self._show_contents_info(project)
                self.project_tree_manager.update_project_tree(project)

    def create_context_menu(self):
        """Create the right-click context menu."""
        self.context_menu = ProjectViewPanelContextManager(
            self, self.app_context,  self.command_manager, self.tree.itemAt, self.tree.mapToGlobal)

    def on_item_name_changed(self, item, column):
        """Handle when an item name is changed through inline editing."""
        if column != 0:  # Only handle name column changes
            return

        # Prevent recursive updates
        if getattr(self, "_editing_in_progress", False):
            return

        # Prevent rename operations during drag and drop
        if hasattr(self.tree, "_is_dragging") and self.tree._is_dragging:
            self.logger.debug("Skipping rename during drag operation")
            return

        item_data = item.data(0, Qt.ItemDataRole.UserRole)
        if not item_data:
            return

        item_type = item_data.get("type", "")
        item_id = item_data.get("id", "")

        # Skip project root
        if item_type == "project":
            return

        new_name = item.text(0).strip()

        # Get current name from data
        item_obj = item_data.get("data")
        current_name = item_obj.name if item_obj is not None else ""

        # Only process if name actually changed
        if new_name and new_name != current_name and new_name.strip():
            self.logger.debug(
                f"Item name changed: {current_name} -> {new_name} (type: {item_type}, id: {item_id})")

            # Set flag to prevent recursive updates
            self._editing_in_progress = True

            try:
                # Execute appropriate rename command based on item type
                command = RenameItemCommand(
                    self.app_context, item_id, new_name)
                self.app_context.get_command_executor().execute_command(command)
            finally:
                self._editing_in_progress = False
        else:
            # Revert to original name if invalid
            item.setText(0, current_name)

    @override
    def _apply_theme(self):
        """Apply theme-specific styling to the project view panel based on current theme."""

        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        tokens = theme_manager.get_design_tokens()

        # Get theme-appropriate colors
        card_bg = palette.get("card_bg", "#ffffff")
        base_fg = palette.get("base_fg", "#000000")
        secondary_fg = palette.get("secondary_fg", "#555555")
        card_border = palette.get("card_border", "#DCDCDC")
        accent = palette.get("accent", "#0078d4")
        card_hover = palette.get("card_hover", "#e5f3ff")

        # Apply theme to main widget (like other panels)
        self.setStyleSheet(f"""
            ProjectViewPanel {{
                background-color: {card_bg};
                color: {base_fg};
            }}
            QGroupBox {{
                font-weight: bold;
                font-size: {tokens['font_size_group_title']}pt;
                color: {base_fg};
                margin-top: 5px;
                padding-top: 10px;
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: 4px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
                background-color: {card_bg};
            }}
        """)

        # Style panel title (like other panels)
        self._apply_title_theme(base_fg, card_border)

        # Apply theme to the project info labels
        self.project_title_label.setStyleSheet(f"""
            QLabel {{
                font-weight: bold;
                font-size: {tokens['font_size_group_title']}pt;
                color: {base_fg};
                margin-top: 5px;
                background-color: transparent;
            }}
        """)

        for label in self._detail_labels():
            label.setStyleSheet(f"""
                QLabel {{
                    font-size: 8pt;
                    color: {secondary_fg};
                    background-color: transparent;
                }}
            """)

        # Hover on the Project Details button: a plain hover colour on a normal row; on the accent row a translucent
        # overlay that darkens a light icon (or lightens a dark one), so the icon keeps its contrast.
        icon_on_accent = QColor(tokens["text_on_accent"])
        selected_hover_overlay = "rgba(0, 0, 0, 80)" if icon_on_accent.lightness() > 128 else "rgba(255, 255, 255, 80)"
        hover_overlay = card_hover

        # Apply theme to tree widget
        self.tree.setStyleSheet(f"""
            QTreeWidget {{
                color: {base_fg};
                background-color: {card_bg};
                selection-background-color: {accent};
                selection-color: {SELECTED_ROW_FOREGROUND};
                border: 1px solid {card_border};
                border-radius: 4px;
            }}
            QTreeWidget::item:selected {{
                background-color: {accent};
                color: {SELECTED_ROW_FOREGROUND};
            }}
            QTreeWidget::item:hover {{
                background-color: {card_hover};
                color: {base_fg};
            }}
            QTreeWidget::item:selected:hover {{
                background-color: {accent};
                color: {SELECTED_ROW_FOREGROUND};
            }}
            QTreeWidget QToolButton {{
                background-color: transparent;
                border: 1px solid transparent;
                border-radius: 3px;
                padding: 0;
            }}
            QTreeWidget QToolButton:hover {{
                background-color: {hover_overlay};
            }}
            QTreeWidget QToolButton:focus {{
                border-color: {base_fg};
            }}
            QTreeWidget QToolButton[onSelectedRow="true"]:hover {{
                background-color: {selected_hover_overlay};
            }}
            QTreeWidget QToolButton[onSelectedRow="true"]:focus {{
                border-color: {SELECTED_ROW_FOREGROUND};
            }}
            QHeaderView::section {{
                background-color: {card_bg};
                color: {base_fg};
                border: none;
                border-bottom: 1px solid {card_border};
                padding: 2px 4px;
            }}
        """)

        # _apply_theme also runs from _initialize(), before the tree manager exists.
        project_tree_manager = getattr(self, "project_tree_manager", None)
        if project_tree_manager is not None:
            project_tree_manager.retint_icons()

        self.logger.debug("Applied theme.")
