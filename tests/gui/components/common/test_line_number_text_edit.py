"""LineNumberTextEdit numbers each paragraph of a QTextEdit in a gutter painted from design tokens (#544)."""

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QWheelEvent
from PySide6.QtWidgets import QApplication

from pandaplot.gui.components.common.line_number_text_edit import LineNumberTextEdit
from pandaplot.models.state.config import Theme
from pandaplot.services.theme.contrast import contrast_ratio
from tests.gui.theme_testing import design_tokens


@pytest.fixture
def edit(qtbot) -> LineNumberTextEdit:
    widget = LineNumberTextEdit()
    qtbot.addWidget(widget)
    widget.resize(400, 300)
    widget.show()
    return widget


def _distance(first: QColor, second: QColor) -> int:
    return abs(first.red() - second.red()) + abs(first.green() - second.green()) + abs(first.blue() - second.blue())


def _ink(image: QImage, background: QColor, *, rows: int) -> QColor:
    """The pixel of the top ``rows`` rows (border column excluded) that differs most from ``background``."""
    pixels = (image.pixelColor(x, y) for x in range(image.width() - 1) for y in range(min(rows, image.height())))
    return max(pixels, key=lambda pixel: _distance(pixel, background))


def test_line_numbers_are_hidden_by_default(edit):
    assert edit.line_numbers_visible() is False
    assert edit.line_number_area.isHidden()
    assert edit.viewportMargins().left() == 0


def test_showing_line_numbers_reserves_a_gutter_left_of_the_text(edit):
    edit.set_line_numbers_visible(visible=True)

    width = edit.line_number_area_width()
    area = edit.line_number_area.geometry()
    viewport = edit.viewport().geometry()
    assert width > 0
    assert edit.viewportMargins().left() == width
    assert edit.line_number_area.isVisible()
    assert area.width() == width
    assert area.right() + 1 == viewport.left()
    assert (area.top(), area.height()) == (viewport.top(), viewport.height())

    edit.set_line_numbers_visible(visible=False)

    assert edit.viewportMargins().left() == 0
    assert edit.line_number_area.isHidden()


def test_a_wrapped_paragraph_gets_one_number(edit):
    edit.set_line_numbers_visible(visible=True)
    edit.setPlainText("short\n" + "wrapped " * 100 + "\nlast")

    numbers = edit.visible_line_numbers()

    assert [number for number, _ in numbers] == [1, 2, 3]
    line_spacing = QFontMetricsF(edit.font()).lineSpacing()
    tops = [top for _, top in numbers]
    assert tops[1] - tops[0] == pytest.approx(line_spacing, abs=2)
    assert tops[2] - tops[1] > 2 * line_spacing


def test_numbers_follow_scrolling(edit, qtbot):
    edit.set_line_numbers_visible(visible=True)
    edit.setPlainText("\n".join(f"line {index}" for index in range(1, 501)))
    bar = edit.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0)

    bar.setValue(bar.maximum())

    numbers = [number for number, _ in edit.visible_line_numbers()]
    assert numbers[0] > 1
    assert numbers == list(range(numbers[0], 501))


def test_the_mouse_wheel_over_the_gutter_scrolls_the_text(edit, qtbot):
    edit.set_line_numbers_visible(visible=True)
    edit.setPlainText("\n".join(f"line {index}" for index in range(1, 501)))
    bar = edit.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0)
    area = edit.line_number_area
    position = QPointF(5, 50)
    wheel = QWheelEvent(
        position, area.mapToGlobal(position), QPoint(0, 0), QPoint(0, -120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,  # noqa: FBT003 - Qt constructor
    )

    QApplication.sendEvent(area, wheel)

    assert bar.value() > 0
    first_number, _ = edit.visible_line_numbers()[0]
    assert first_number > 1


def test_gutter_grows_with_the_number_of_digits(edit):
    edit.set_line_numbers_visible(visible=True)
    edit.setPlainText("\n".join("x" for _ in range(9)))
    narrow = edit.line_number_area_width()

    edit.setPlainText("\n".join("x" for _ in range(1000)))

    assert edit.line_number_area_width() > narrow
    assert edit.viewportMargins().left() == edit.line_number_area_width()
    assert edit.line_number_area.width() == edit.line_number_area_width()


def test_gutter_follows_the_font_size(edit):
    edit.set_line_numbers_visible(visible=True)
    narrow = edit.line_number_area_width()
    font = QFont(edit.font())
    font.setPointSize(30)

    edit.setFont(font)

    assert edit.line_number_area_width() > narrow
    assert edit.viewportMargins().left() == edit.line_number_area_width()


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_gutter_paints_with_theme_tokens(edit, theme):
    tokens = design_tokens(theme)
    edit.set_tokens(tokens)
    edit.set_line_numbers_visible(visible=True)
    edit.setPlainText("one")

    image = edit.line_number_area.grab().toImage()
    background = QColor(tokens["surface_inset"])
    bottom = image.height() - 2
    assert image.pixelColor(1, bottom).name().upper() == tokens["surface_inset"]
    assert image.pixelColor(image.width() - 1, bottom).name().upper() == tokens["border_panel"]
    ink = _ink(image, background, rows=int(QFontMetricsF(edit.font()).lineSpacing()) + 8)
    assert _distance(ink, QColor(tokens["text_muted"])) < _distance(ink, background)


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_line_numbers_are_readable_on_the_gutter(theme):
    tokens = design_tokens(theme)

    assert contrast_ratio(QColor(tokens["text_muted"]), QColor(tokens["surface_inset"])) >= 4.5
