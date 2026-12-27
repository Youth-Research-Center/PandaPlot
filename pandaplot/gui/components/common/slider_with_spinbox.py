from typing import override

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QSlider, QWidget

from pandaplot.gui.components.common.number_input import DecimalInput

_DEFAULT_STEPS = 100


def slider_to_value(slider_pos: int, minimum: float, maximum: float, steps: int) -> float:
    """Map an integer slider position [0, steps] onto [minimum, maximum]."""
    fraction = slider_pos / steps
    return minimum + fraction * (maximum - minimum)


def value_to_slider(value: float, minimum: float, maximum: float, steps: int) -> int:
    """Map a float value onto an integer slider position [0, steps], clamped."""
    if maximum == minimum:
        return 0
    fraction = (value - minimum) / (maximum - minimum)
    fraction = max(0.0, min(1.0, fraction))
    return round(fraction * steps)


class SliderWithSpinbox(QWidget):
    """Track+knob slider paired with a synced numeric input."""

    valueChanged = Signal(float)
    # The user released the slider, or left it or the number field (or pressed Enter there).
    editingFinished = Signal()

    def __init__(
        self, minimum: float, maximum: float, decimals: int = 1, parent: QWidget | None = None
    ):
        super().__init__(parent)
        self._minimum = minimum
        self._maximum = maximum
        self._steps = _DEFAULT_STEPS
        self._updating = False
        self._drag_cancelled = False

        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, self._steps)

        # The slider already moves the value in coarse steps, so the field
        # beside it is a plain number box without its own -/+ buttons.
        self._spinbox = DecimalInput(self, steppers=False)
        self._spinbox.setDecimals(decimals)
        self._spinbox.setRange(minimum, maximum)
        self._spinbox.setFixedWidth(72)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._slider, stretch=1)
        layout.addWidget(self._spinbox)

        self._slider.valueChanged.connect(self._on_slider_changed)
        self._spinbox.valueChanged.connect(self._on_spinbox_changed)
        self._slider.sliderReleased.connect(self._on_slider_released)
        self._slider.installEventFilter(self)
        self._spinbox.editingFinished.connect(self.editingFinished)

    def value(self) -> float:
        return self._spinbox.value()

    def setValue(self, value: float):
        self._set_value(value, emit=False)

    def cancel_drag(self) -> None:
        """Ignore the rest of a drag of the slider that is going on, until the mouse button is released.

        For when the value was changed from elsewhere, for example by an undo: the
        next mouse move would otherwise put the dragged value back.
        """
        self._drag_cancelled = self._slider.isSliderDown()

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # A click beside the knob moves the slider without ever pressing it, so there is no sliderReleased.
        if watched is self._slider and (
            event.type() == QEvent.Type.FocusOut
            or (event.type() == QEvent.Type.MouseButtonRelease and not self._slider.isSliderDown())
        ):
            self.editingFinished.emit()
        return super().eventFilter(watched, event)

    def _on_slider_released(self) -> None:
        self._drag_cancelled = False
        self.editingFinished.emit()

    def set_tokens(self, tokens: dict):
        pass  # slider/number-input colors handled by global QSS; placeholder for interface parity

    def _on_slider_changed(self, slider_pos: int):
        if self._updating:
            return
        if self._drag_cancelled:
            self._set_value(self.value(), emit=False)
            return
        value = slider_to_value(slider_pos, minimum=self._minimum, maximum=self._maximum, steps=self._steps)
        self._set_value(value, emit=True)

    def _on_spinbox_changed(self, value: float):
        if self._updating:
            return
        self._set_value(value, emit=True)

    def _set_value(self, value: float, *, emit: bool):
        self._updating = True
        try:
            self._spinbox.setValue(value)
            self._slider.setValue(
                value_to_slider(value, minimum=self._minimum, maximum=self._maximum, steps=self._steps)
            )
        finally:
            self._updating = False
        if emit:
            self.valueChanged.emit(self._spinbox.value())
