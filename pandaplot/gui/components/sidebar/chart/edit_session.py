"""What makes edits in the Chart Properties panel one undo step, and how they are undone from a text field."""

from collections.abc import Callable
from typing import override

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget
from shiboken6 import isValid

from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.number_input import NumberInput
from pandaplot.gui.components.common.slider_with_spinbox import SliderWithSpinbox

ContinuousControl = QLineEdit | NumberInput | SliderWithSpinbox | DropDownComboBox

_CONTROL = Qt.KeyboardModifier.ControlModifier
_SHIFT = Qt.KeyboardModifier.ShiftModifier


def changing_control(tab: QObject | None) -> ContinuousControl | None:
    """The control whose signal `tab` is handling, if its changes belong to a longer edit.

    That is a text field, a number or a slider, which change with every
    keystroke or mouse move, and a drop-down list stepped through with the
    wheel or the arrow keys. Every other change is complete by itself.

    Args:
        tab: The tab that is running a slot of one of its controls.

    Returns:
        The control, or None for a change that is complete by itself.
    """
    focused = QApplication.focusWidget()
    if isinstance(focused, DropDownComboBox) and focused.is_stepping():
        return focused
    control = tab.sender() if tab is not None else None
    return control if isinstance(control, QLineEdit | NumberInput | SliderWithSpinbox) else None


class EditSession(QObject):
    """Tells which consecutive changes are one edit, and so one undo step.

    A session lasts while the same control changes the same series. It ends
    when that control reports `editingFinished` (Enter, focus loss, slider
    release), when another control or series is edited, or on `end()`.
    """

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._control: ContinuousControl | None = None
        self._target: object | None = None
        self._token: object | None = None

    def token_for(self, control: ContinuousControl | None, target: object | None) -> object | None:
        """The identity of the session a change belongs to, starting a new one if needed.

        Args:
            control: What `changing_control()` returned for the change.
            target: The series being edited.

        Returns:
            The same object for every change of one session, or None for a change that is a step of its own.
        """
        if self._token is not None and control is self._control and target is self._target:
            return self._token
        self.end()
        if control is not None:
            self._control, self._target, self._token = control, target, object()
            control.editingFinished.connect(self.end)
        return self._token

    def end(self) -> None:
        """Make the next change start a new session."""
        if self._control is not None and isValid(self._control):
            self._control.editingFinished.disconnect(self.end)
        self._control = self._target = self._token = None


def discard_pending_text(field: QWidget | None) -> bool:
    """Make a number field show its value again if its text is not that value.

    That text is not part of the chart, so it must not get into it when an undo
    or a reload of the controls takes the focus away from the field.

    Args:
        field: The text field, which can be the inner one of a NumberInput.

    Returns:
        Whether there was such text.
    """
    number = field.parent() if isinstance(field, QLineEdit) else None
    return isinstance(number, NumberInput) and number.discard_pending_text()


class UndoKeysFilter(QObject):
    """Makes the undo and redo keys act on the application's history in the text fields of `container`.

    A QLineEdit otherwise takes these keys for its own text undo, although each
    of its changes is already part of the application's history. Only text that
    is not in the history, in a number field that cannot use it, is undone by
    itself first. The filter covers fields that are created later too, because
    it is installed on focus.
    """

    def __init__(self, container: QWidget, undo: Callable[[], object], redo: Callable[[], object]):
        super().__init__(container)
        self._container = container
        self._undo = undo
        self._redo = redo
        app = QApplication.instance()
        assert isinstance(app, QApplication)
        app.focusChanged.connect(self._on_focus_changed)

    def _on_focus_changed(self, _old: QWidget | None, new: QWidget | None) -> None:
        if isinstance(new, QLineEdit) and self._container.isAncestorOf(new):
            new.installEventFilter(self)

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress) and isinstance(event, QKeyEvent):
            action = self._action_for(event)
            if action is not None:
                # Accepting ShortcutOverride makes Qt send the key here instead of to the menu's
                # shortcut, so that all three keys work whichever ones the platform puts in the menu.
                event.accept()
                if event.type() == QEvent.Type.KeyPress:
                    discarded = isinstance(watched, QLineEdit) and discard_pending_text(watched)
                    if not discarded or action is self._redo:
                        action()
                return True
        return super().eventFilter(watched, event)

    def _action_for(self, event: QKeyEvent) -> Callable[[], object] | None:
        pressed = (event.modifiers(), event.key())
        if event.matches(QKeySequence.StandardKey.Undo) or pressed == (_CONTROL, Qt.Key.Key_Z):
            return self._undo
        if event.matches(QKeySequence.StandardKey.Redo) or pressed in ((_CONTROL | _SHIFT, Qt.Key.Key_Z), (_CONTROL, Qt.Key.Key_Y)):
            return self._redo
        return None
