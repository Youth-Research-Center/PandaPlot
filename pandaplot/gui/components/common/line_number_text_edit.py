"""A QTextEdit that can show a gutter numbering its paragraphs (#544)."""

import math
from typing import override

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPaintEvent, QResizeEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QTextEdit, QWidget
from shiboken6 import isValid

# Light-theme values, used until the owner pushes its design tokens with set_tokens().
_FALLBACK_TOKENS = {"surface_inset": "#F4F5F8", "text_muted": "#69707E", "border_panel": "#E5E6EA"}
_LEFT_PADDING = 6
_RIGHT_PADDING = 8
# Room for two digits from the start, so the text does not shift when a note reaches line 10.
_MIN_DIGITS = 2


class LineNumberArea(QWidget):
    """The gutter of a `LineNumberTextEdit`: a strip left of its viewport that paints the paragraph numbers.

    Colours come from the design tokens ``surface_inset`` (background), ``text_muted`` (numbers) and
    ``border_panel`` (the line between the gutter and the text).
    """

    def __init__(self, editor: "LineNumberTextEdit") -> None:
        super().__init__(editor)
        self._editor = editor
        self._tokens: dict = {}

    def set_tokens(self, tokens: dict) -> None:
        """Repaint with the colours of ``tokens``."""
        self._tokens = tokens
        self.update()

    @override
    def sizeHint(self) -> QSize:
        return QSize(self._editor.line_number_area_width(), 0)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        rect = event.rect()
        font = self._editor.font()
        line_height = math.ceil(QFontMetricsF(font).height())
        number_width = self.width() - _RIGHT_PADDING
        painter = QPainter(self)
        try:
            painter.fillRect(rect, self._color("surface_inset"))
            painter.setPen(self._color("border_panel"))
            painter.drawLine(self.width() - 1, rect.top(), self.width() - 1, rect.bottom())
            painter.setPen(self._color("text_muted"))
            painter.setFont(font)
            for number, top in self._editor.visible_line_numbers():
                painter.drawText(
                    QRect(0, top, number_width, line_height),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                    str(number),
                )
        finally:
            painter.end()

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        # The gutter sits outside the viewport, where QAbstractScrollArea does not scroll; hand the wheel to the text.
        QApplication.sendEvent(self._editor.viewport(), event)

    def _color(self, token: str) -> QColor:
        return QColor(self._tokens.get(token, _FALLBACK_TOKENS[token]))


class LineNumberTextEdit(QTextEdit):
    """A `QTextEdit` that can number its paragraphs (text blocks) in a gutter left of the text.

    A paragraph that wraps over several screen lines gets one number, so the numbers are the lines of the
    plain text, the same lines note search reports. The gutter is hidden until
    ``set_line_numbers_visible(visible=True)``; while shown, the viewport is moved right by the gutter's width
    with viewport margins. The owner pushes design tokens with `set_tokens` from its ``_apply_theme()``.

    Attributes:
        line_number_area: The painted gutter.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._line_numbers_visible = False
        self.line_number_area = LineNumberArea(self)
        self.line_number_area.hide()
        self.document().blockCountChanged.connect(self._update_line_number_area_width)
        self.document().documentLayout().update.connect(self._repaint_line_numbers)
        self.verticalScrollBar().valueChanged.connect(self._repaint_line_numbers)

    def line_numbers_visible(self) -> bool:
        """Whether the gutter is shown (it may still be off screen while the editor itself is hidden)."""
        return self._line_numbers_visible

    def set_line_numbers_visible(self, *, visible: bool) -> None:
        """Show or hide the gutter."""
        if visible == self._line_numbers_visible:
            return
        self._line_numbers_visible = visible
        self.line_number_area.setVisible(visible)
        self._update_line_number_area_width()

    def set_tokens(self, tokens: dict) -> None:
        """Paint the gutter with the colours of ``tokens`` (see `LineNumberArea`)."""
        self.line_number_area.set_tokens(tokens)

    def line_number_area_width(self) -> int:
        """Width in pixels the gutter needs for the largest paragraph number in the current font."""
        digits = max(_MIN_DIGITS, len(str(self.document().blockCount())))
        return _LEFT_PADDING + math.ceil(QFontMetricsF(self.font()).horizontalAdvance("9") * digits) + _RIGHT_PADDING

    def visible_line_numbers(self) -> list[tuple[int, int]]:
        """Return ``(number, top)`` for each paragraph in view.

        ``number`` is 1-based and ``top`` is the y of the paragraph's first line in viewport (and gutter) coordinates.
        """
        layout = self.document().documentLayout()
        scroll = self.verticalScrollBar().value()
        bottom = self.viewport().height()
        numbers: list[tuple[int, int]] = []
        block = self.cursorForPosition(QPoint(0, 0)).block()
        while block.isValid():
            top = round(layout.blockBoundingRect(block).top()) - scroll
            if top > bottom:
                break
            if block.isVisible():
                numbers.append((block.blockNumber() + 1, top))
            block = block.next()
        return numbers

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_line_number_area_geometry()

    @override
    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._update_line_number_area_width()

    def _area(self) -> LineNumberArea | None:
        """The gutter, or None while it does not exist (font and resize events during construction, teardown)."""
        area = getattr(self, "line_number_area", None)
        return area if area is not None and isValid(area) else None

    def _update_line_number_area_width(self, *_args: object) -> None:
        if self._area() is None:
            return
        width = self.line_number_area_width() if self._line_numbers_visible else 0
        if self.viewportMargins().left() != width:
            self.setViewportMargins(width, 0, 0, 0)
        self._update_line_number_area_geometry()
        self._repaint_line_numbers()

    def _update_line_number_area_geometry(self) -> None:
        area = self._area()
        if area is None:
            return
        viewport = self.viewport().geometry()
        area.setGeometry(QRect(self.contentsRect().left(), viewport.top(), self.line_number_area_width(), viewport.height()))

    def _repaint_line_numbers(self, *_args: object) -> None:
        area = self._area()
        if area is not None and self._line_numbers_visible:
            area.update()
