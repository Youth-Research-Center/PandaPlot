"""A one-line label that shortens its text to the space it has instead of widening its container."""

from typing import override

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import QLabel, QWidget

_MINIMUM_CHARACTERS = 6


class ElidedLabel(QLabel):
    """A plain-text label that draws its text shortened with an ellipsis when it does not fit.

    Only the drawing is shortened: `text()` stays complete, so assistive technology reads all of it,
    and the tooltip shows it.
    """

    def __init__(
        self, text: str = "", parent: QWidget | None = None, *, elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight
    ) -> None:
        super().__init__(parent)
        self._elide_mode = elide_mode
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setText(text)

    @override
    def setText(self, text: str) -> None:
        """Show `text`, and offer all of it as the tooltip."""
        super().setText(text)
        self.setToolTip(text)

    def displayed_text(self) -> str:
        """The text as drawn: complete when it fits, otherwise shortened."""
        metrics = self.fontMetrics()
        width = self.contentsRect().width()
        # Checked explicitly: elidedText() also elides text exactly `width` wide.
        if metrics.horizontalAdvance(self.text()) <= width:
            return self.text()
        return metrics.elidedText(self.text(), self._elide_mode, width)

    @override
    def minimumSizeHint(self) -> QSize:
        """Room for a few characters, whatever the text is, so a long text never widens the container."""
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), self.fontMetrics().averageCharWidth() * _MINIMUM_CHARACTERS), hint.height())

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the frame and the text as it fits."""
        painter = QPainter(self)
        self.drawFrame(painter)
        self.style().drawItemText(
            painter, self.contentsRect(), int(self.alignment()), self.palette(), self.isEnabled(), self.displayed_text(), self.foregroundRole()
        )
