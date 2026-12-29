"""Dialog for picking the project item a note link points at (#615)."""

from typing import override

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.core.widget_extension import PDialog
from pandaplot.gui.resources.item_icons import item_icon
from pandaplot.models.project.project import Project
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.note_links.item_link_targets import ItemLinkOption, item_link_options
from pandaplot.services.note_links.item_links import ItemLinkTarget

_ICON_SIZE = 20
# Keys typed in the filter field that move the selection in the list instead, so the list never needs the focus.
_LIST_NAVIGATION_KEYS = frozenset({Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown})
_NO_ITEMS_TEXT = "This project has no datasets, charts, notes, sketches or images to link to."
_NO_MATCHES_TEXT = "No items match the filter."


class ItemLinkPickerDialog(PDialog):
    """Lists the project items a note link can point at, for the user to pick one.

    Type in the filter field to narrow the list, move through it with the arrow keys and press Enter (or double-click
    an item) to choose. After the dialog is accepted, `selected_target` is the chosen item.

    Attributes:
        filter_edit: Shows only the items whose label contains the typed text (ignoring case).
        item_list: The items, each with its kind's icon; duplicate names show their folder path.
        empty_label: Explains why the list is empty, in place of the list.
        insert_button: Accepts the dialog with the selected item.
        cancel_button: Rejects the dialog.
        selected_target: The chosen item once the dialog is accepted, otherwise None.
    """

    def __init__(
        self,
        app_context: AppContext,
        project: Project | None,
        *,
        exclude_item_id: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """Create the dialog listing the items of `project`.

        Args:
            app_context: Application context.
            project: The project whose items are listed; None lists nothing.
            exclude_item_id: An item to leave out, such as the note being edited.
            parent: Parent widget.
        """
        super().__init__(app_context=app_context, parent=parent)
        self._options = item_link_options(project, exclude_item_id=exclude_item_id)
        self.selected_target: ItemLinkTarget | None = None
        self._initialize()
        self._populate()
        self._apply_filter(self.filter_edit.text())

    @override
    def _init_ui(self) -> None:
        self.setWindowTitle("Insert Link")
        self.setModal(True)
        self.resize(440, 440)
        layout = QVBoxLayout(self)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Type to filter")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setAccessibleName("Filter items")
        self.filter_edit.setAccessibleDescription("Type part of a name; the arrow keys move through the matching items")
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.filter_edit.installEventFilter(self)
        filter_label = QLabel("Link to a dataset, chart, note, sketch or image:")
        filter_label.setWordWrap(True)
        filter_label.setBuddy(self.filter_edit)
        layout.addWidget(filter_label)
        layout.addWidget(self.filter_edit)

        self.item_list = QListWidget()
        self.item_list.setAccessibleName("Project items")
        self.item_list.setIconSize(QSize(_ICON_SIZE, _ICON_SIZE))
        self.item_list.setUniformItemSizes(True)
        self.item_list.currentItemChanged.connect(self._refresh_insert_enabled)
        self.item_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        layout.addWidget(self.item_list, 1)

        self.empty_label = QLabel(_NO_ITEMS_TEXT)
        self.empty_label.setWordWrap(True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()
        layout.addWidget(self.empty_label, 1)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel_button = PButton("Cancel", role="secondary", on_click=self.reject)
        self.cancel_button.setAutoDefault(False)
        self.insert_button = PButton("Insert Link", role="primary", on_click=self._on_insert_clicked, enabled=False)
        # Enter in the filter field or the list presses this button.
        self.insert_button.setDefault(True)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.insert_button)
        layout.addLayout(buttons)

        self.filter_edit.setFocus()

    @override
    def _apply_theme(self) -> None:
        # Item icons are tinted from the theme, so they are rendered again when it changes.
        for row in range(self.item_list.count()):
            item = self.item_list.item(row)
            option = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(option, ItemLinkOption):
                item.setIcon(item_icon(self.app_context, option.target.item_type, size=_ICON_SIZE))

    def _populate(self) -> None:
        for option in self._options:
            item = QListWidgetItem(option.label)
            item.setIcon(item_icon(self.app_context, option.target.item_type, size=_ICON_SIZE))
            item.setData(Qt.ItemDataRole.UserRole, option)
            item.setToolTip(f"{option.target.kind_label}: {option.label}")
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{option.label}, {option.target.kind_label.lower()}")
            self.item_list.addItem(item)

    def _apply_filter(self, text: str) -> None:
        """Hide the items whose label does not contain `text`, and keep a visible item selected."""
        needle = text.strip().casefold()
        first_visible: QListWidgetItem | None = None
        for row in range(self.item_list.count()):
            item = self.item_list.item(row)
            visible = needle in item.text().casefold()
            item.setHidden(not visible)
            if visible and first_visible is None:
                first_visible = item
        current = self.item_list.currentItem()
        if current is None or current.isHidden():
            self.item_list.setCurrentRow(self.item_list.row(first_visible) if first_visible is not None else -1)
        if first_visible is None:
            self.empty_label.setText(_NO_MATCHES_TEXT if self._options else _NO_ITEMS_TEXT)
        self.empty_label.setVisible(first_visible is None)
        self.item_list.setVisible(first_visible is not None)
        self._refresh_insert_enabled()

    def _current_option(self) -> ItemLinkOption | None:
        item = self.item_list.currentItem()
        if item is None or item.isHidden():
            return None
        option = item.data(Qt.ItemDataRole.UserRole)
        return option if isinstance(option, ItemLinkOption) else None

    def _refresh_insert_enabled(self, *_args: object) -> None:
        self.insert_button.setEnabled(self._current_option() is not None)

    def _choose_current(self) -> None:
        option = self._current_option()
        if option is None:
            return
        self.selected_target = option.target
        self.accept()

    def _on_insert_clicked(self) -> None:
        self._choose_current()

    def _on_item_double_clicked(self, _item: QListWidgetItem) -> None:
        self._choose_current()

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.filter_edit and isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress and event.key() in _LIST_NAVIGATION_KEYS:
            QApplication.sendEvent(self.item_list, event)
            return True
        return super().eventFilter(watched, event)
