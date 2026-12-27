
from typing import Literal

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QFileDialog, QInputDialog, QMessageBox, QWidget

from pandaplot.utils.error_messages import ErrorDescription, describe_error

# TODO(#220): ui controller should be a facade for all UI-related interactions
# This allows us to keep UI logic separate from business logic in the MVC pattern.
# It can handle dialogs, notifications, and other user interactions.


def build_error_box(parent: QWidget | None, title: str, message: str, description: ErrorDescription) -> QMessageBox:
    """Build (without showing) an error box with the reason, next step and technical details.

    Args:
        parent: Parent widget of the box.
        title: Window title.
        message: What failed, as a short plain sentence.
        description: The reason, next step and details to show.

    Returns:
        The configured message box; the caller runs ``exec()``.
    """
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Critical)
    box.setWindowTitle(title)
    box.setText(message)
    box.setInformativeText(description.text)
    if description.details:
        box.setDetailedText(description.details)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    # Show Details changes Qt's implicit default choice, so name Ok as default and escape.
    box.setDefaultButton(QMessageBox.StandardButton.Ok)
    box.setEscapeButton(QMessageBox.StandardButton.Ok)
    return box


class UIController:
    """
    UI Controller that handles user interface interactions like dialogs.
    This separates UI logic from business logic in the MVC pattern.
    """
    
    def __init__(self, parent_widget: QWidget | None = None) -> None:
        self.parent_widget = parent_widget

    def _parent_or_default(self, parent: QWidget | None) -> QWidget | None:
        """`parent` if the caller gave one, else the main window."""
        return parent if parent is not None else self.parent_widget
    
    def show_open_project_dialog(self) -> str | None:
        """
        Show file dialog to open a project file.
        
        Returns:
            str: Selected file path, or None if cancelled
        """
        file_path, _ = QFileDialog.getOpenFileName(
            self.parent_widget,
            "Open Project",
            "",
            "Project files (*.pplot);;JSON files (*.json);;All files (*.*)"
        )
        
        return file_path if file_path else None
    
    def show_save_project_dialog(self, default_name: str = "untitled.pplot") -> str | None:
        """
        Show file dialog to save a project file.
        
        Args:
            default_name (str): Default filename
            
        Returns:
            str: Selected file path, or None if cancelled
        """
        file_path, _ = QFileDialog.getSaveFileName(
            self.parent_widget,
            "Save Project",
            default_name,
            "Project files (*.pplot);;JSON files (*.json);;All files (*.*)"
        )
        
        return file_path if file_path else None
    
    def show_new_project_dialog(self, default_name: str = "New Project") -> str | None:
        """
        Prompt for a name for a brand-new project.

        Args:
            default_name (str): Name pre-filled in the input field.

        Returns:
            str: The entered name (whitespace-trimmed), or None if the user
                cancelled or entered a blank name.
        """
        name, ok = QInputDialog.getText(
            self.parent_widget,
            "New Project",
            "Project name:",
            text=default_name,
        )
        name = name.strip() if name else ""
        return name if ok and name else None

    def show_import_data_dialog(self) -> str | None:
        """
        Show file dialog to import a data file (CSV/TSV or single-sheet Excel workbook).

        Returns:
            str: Selected file path, or None if cancelled
        """
        file_path, _ = QFileDialog.getOpenFileName(
            self.parent_widget,
            "Import Data File",
            "",
            "Data files (*.csv *.txt *.tsv *.xlsx *.xls);;"
            "CSV files (*.csv *.txt *.tsv);;"
            "Excel files (*.xlsx *.xls);;"
            "All files (*.*)"
        )

        return file_path if file_path else None

    def show_error_message(
        self, title: str, message: str, *, error: BaseException | ErrorDescription | None = None, parent: QWidget | None = None,
    ) -> None:
        """
        Show an error message dialog.

        Caller convention: ``message`` is a short "Couldn't <do X>." with no exception text,
        the cause is passed as ``error`` (the exception, or an ErrorDescription from a
        background task), and the handler logs the failure itself (``logger.exception``);
        this method does not log. Without ``error`` the message is shown as given.

        Args:
            title (str): Dialog title
            message (str): Error message
            error: The cause. The dialog then adds a plain-language reason and next step, and
                the technical text under Show Details.
            parent: Widget to show the box over, such as the open dialog that reports the error.
                Defaults to the main window.
        """
        if error is None:
            QMessageBox.critical(self._parent_or_default(parent), title, message)
            return
        description = error if isinstance(error, ErrorDescription) else describe_error(error)
        box = build_error_box(self._parent_or_default(parent), title, message, description)
        try:
            box.exec()
        finally:
            # exec() only closes the box; it stays a child of the parent window until deleted.
            box.deleteLater()

    def show_warning_message(self, title: str, message: str, *, parent: QWidget | None = None) -> None:
        """
        Show a warning message dialog.
        
        Args:
            title (str): Dialog title
            message (str): Warning message
            parent: Widget to show the box over, such as an open dialog. Defaults to the main window.
        """
        QMessageBox.warning(self._parent_or_default(parent), title, message)
    
    def show_info_message(self, title: str, message: str) -> None:
        """
        Show an information message dialog.
        
        Args:
            title (str): Dialog title
            message (str): Information message
        """
        QMessageBox.information(self.parent_widget, title, message)
    
    def show_question(self, title: str, message: str, *, parent: QWidget | None = None) -> bool:
        """
        Show a yes/no question dialog. No is the default button, so Enter and Esc never confirm.
        
        Args:
            title (str): Dialog title
            message (str): Question message
            parent: Widget to show the box over, such as an open dialog. Defaults to the main window.
            
        Returns:
            bool: True if user clicked Yes, False if No
        """
        reply = QMessageBox.question(
            self._parent_or_default(parent),
            title,
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        return reply == QMessageBox.StandardButton.Yes
    
    def show_confirmation(self, title: str, message: str, details: str|None = None) -> bool:
        """
        Show a confirmation dialog with optional details.
        
        Args:
            title (str): Dialog title
            message (str): Main message
            details (str, optional): Detailed information
            
        Returns:
            bool: True if user confirmed, False otherwise
        """
        msg_box = QMessageBox(self.parent_widget)
        msg_box.setWindowTitle(title)
        msg_box.setText(message)
        
        if details:
            msg_box.setDetailedText(details)
        
        msg_box.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        msg_box.setDefaultButton(QMessageBox.StandardButton.Ok)
        
        reply = msg_box.exec()
        return reply == QMessageBox.StandardButton.Ok

    def show_action_or_cancel(self, title: str, message: str, action_label: str) -> bool:
        """
        Show a warning-style dialog with one custom action button plus Cancel.

        Args:
            title (str): Dialog title
            message (str): Message explaining what the action would do
            action_label (str): Label for the custom action button

        Returns:
            bool: True if the action button was clicked, False for Cancel
                (or the dialog being dismissed via Esc/titlebar).
        """
        box = QMessageBox(QMessageBox.Icon.Warning, title, message, parent=self.parent_widget)
        action_button = box.addButton(action_label, QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        return box.clickedButton() is action_button

    def show_save_discard_cancel(self, title: str, message: str) -> Literal["save", "discard", "cancel"]:
        """
        Show a three-way dialog offering to save, discard, or cancel.

        Args:
            title (str): Dialog title
            message (str): Message explaining what is at stake

        Returns:
            Literal["save", "discard", "cancel"]: The user's choice (also "cancel" if the
                dialog is dismissed via Esc/titlebar).
        """
        box = QMessageBox(QMessageBox.Icon.Warning, title, message, parent=self.parent_widget)
        save_button = box.addButton("Save and Close", QMessageBox.ButtonRole.AcceptRole)
        discard_button = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()

        clicked = box.clickedButton()
        if clicked is save_button:
            return "save"
        if clicked is discard_button:
            return "discard"
        return "cancel"

    def show_choice(self, title: str, message: str, accept_label: str, reject_label: str, *, dismiss_label: str = "Not Now") -> bool | None:
        """
        Show a question with an accept, a reject and a dismiss button.

        The dismiss button is the escape button, so Esc and the title-bar close count as dismissing.
        Without it Qt would make the reject button the escape button and a dismissal would reject.

        Args:
            title (str): Dialog title
            message (str): Question message
            accept_label (str): Label of the button that returns True (the default button)
            reject_label (str): Label of the (destructive) button that returns False
            dismiss_label (str): Label of the button that returns None

        Returns:
            bool | None: True if the accept button was clicked, False if the reject button was
                clicked, None if the dialog was dismissed (the dismiss button, Esc or the
                title-bar close), so callers can tell a deliberate rejection from a dismissal.
        """
        box = QMessageBox(QMessageBox.Icon.Question, title, message, parent=self.parent_widget)
        accept_button = box.addButton(accept_label, QMessageBox.ButtonRole.AcceptRole)
        reject_button = box.addButton(reject_label, QMessageBox.ButtonRole.DestructiveRole)
        dismiss_button = box.addButton(dismiss_label, QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(accept_button)
        box.setEscapeButton(dismiss_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is accept_button:
            return True
        if clicked is reject_button:
            return False
        return None

    def show_save_as_discard_cancel(self, title: str, message: str) -> Literal["save_as", "discard", "cancel"]:
        """
        Show a three-way dialog offering Save As..., Discard, or Cancel.

        Args:
            title (str): Dialog title
            message (str): Message explaining what is at stake

        Returns:
            Literal["save_as", "discard", "cancel"]: The user's choice (also "cancel" if the
                dialog is dismissed via Esc/titlebar).
        """
        box = QMessageBox(QMessageBox.Icon.Warning, title, message, parent=self.parent_widget)
        save_as_button = box.addButton("Save As...", QMessageBox.ButtonRole.AcceptRole)
        discard_button = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(save_as_button)
        box.exec()

        clicked = box.clickedButton()
        if clicked is save_as_button:
            return "save_as"
        if clicked is discard_button:
            return "discard"
        return "cancel"

    def get_text_input(self, title: str, message: str, default_text: str = "") -> str | None:
        """
        Show a text input dialog.
        
        Args:
            title (str): Dialog title
            message (str): Input prompt message
            default_text (str): Default text to show in input field
            
        Returns:
            str: User input text, or None if cancelled
        """
        text, ok = QInputDialog.getText(self.parent_widget, title, message, text=default_text)
        return text if ok else None

    def get_color(self, title: str, initial: str, *, with_alpha: bool = False) -> str | None:
        """
        Show a colour picker.

        Args:
            title (str): Dialog title
            initial (str): Colour selected when the dialog opens (`#RRGGBB` or `#AARRGGBB`)
            with_alpha (bool): Also let the user pick the colour's opacity

        Returns:
            str: The chosen colour as `#RRGGBB`, or `#AARRGGBB` when it is not
            fully opaque; None if cancelled
        """
        options = QColorDialog.ColorDialogOption.ShowAlphaChannel if with_alpha else QColorDialog.ColorDialogOption(0)
        color = QColorDialog.getColor(QColor(initial), self.parent_widget, title, options)
        if not color.isValid():
            return None
        return color.name(QColor.NameFormat.HexArgb if color.alpha() < 255 else QColor.NameFormat.HexRgb)
    

    def get_save_file_path(self, title: str, default_name: str, name_filter: str, extension: str) -> str | None:
        """
        Show a save-file dialog for one file type.

        Args:
            title (str): Dialog title
            default_name (str): File name suggested in the dialog
            name_filter (str): File type filter, e.g. "PNG image (*.png)"
            extension (str): Extension added when the chosen name lacks it, e.g. ".png"

        Returns:
            str: The chosen path, ending in `extension`; None if cancelled
        """
        file_path, _selected_filter = QFileDialog.getSaveFileName(self.parent_widget, title, default_name, name_filter)
        if not file_path:
            return None
        if not file_path.lower().endswith(extension.lower()):
            file_path += extension
        return file_path

    def show_export_dataset_dialog(self, dataset_name: str) -> tuple[str, str] | None:
        """
        Show file dialog to export dataset with format selection.
        
        Args:
            dataset_name (str): Name of the dataset being exported
            
        Returns:
            tuple[str, str]: (file_path, selected_format) or None if cancelled
        """
        # Define supported formats with their filters
        formats = {
            "CSV (Comma Separated Values) (*.csv)": ("CSV (Comma Separated Values)", ".csv"),
            "TSV (Tab Separated Values) (*.tsv)": ("TSV (Tab Separated Values)", ".tsv"),
            "Excel Workbook (*.xlsx)": ("Excel Workbook", ".xlsx"),
            "JSON (Records format) (*.json)": ("JSON (Records format)", ".json"),
            "Parquet (*.parquet)": ("Parquet", ".parquet"),
            "HTML Table (*.html)": ("HTML Table", ".html"),
            "Pickle (pandas format) (*.pkl)": ("Pickle (pandas format)", ".pkl")
        }
        
        # Create filter string
        filter_parts = list(formats.keys())
        all_filters = ";;".join(filter_parts)
        
        # Show save file dialog
        file_path, selected_filter = QFileDialog.getSaveFileName(
            self.parent_widget,
            f"Export {dataset_name}",
            f"{dataset_name}.csv",  # Default to CSV
            all_filters
        )
        
        if file_path and selected_filter:
            # Get the format name from the selected filter
            format_name, extension = formats.get(selected_filter, ("CSV (Comma Separated Values)", ".csv"))
            
            # Ensure the file has the correct extension
            if not file_path.lower().endswith(extension.lower()):
                file_path += extension
                
            return file_path, format_name
        
        return None

    def set_parent_widget(self, parent_widget: QWidget) -> None:
        """Set the parent widget for dialogs."""
        self.parent_widget = parent_widget
