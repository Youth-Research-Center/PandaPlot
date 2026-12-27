"""ElidedLabel shortens only what it draws, so its text, tooltip and accessible name stay complete."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from pandaplot.gui.components.common.elided_label import ElidedLabel

PATH = "/home/student/" + "nested/" * 30 + "results.pplot"


def test_a_text_that_fits_is_drawn_complete_and_like_a_plain_label(qtbot):
    elided, plain = ElidedLabel("Short"), QLabel("Short")
    for label in (elided, plain):
        qtbot.addWidget(label)
        label.setStyleSheet("QLabel { color: #aa0000; font-weight: bold; }")
        label.resize(200, 30)

    assert elided.displayed_text() == "Short"
    assert elided.grab().toImage() == plain.grab().toImage()


@pytest.mark.parametrize(("mode", "end"), [(Qt.TextElideMode.ElideMiddle, ".pplot"), (Qt.TextElideMode.ElideRight, "…")])
def test_a_long_text_is_shortened_to_the_width_and_follows_a_resize(qtbot, mode, end):
    label = ElidedLabel(PATH, elide_mode=mode)
    qtbot.addWidget(label)
    label.resize(200, 20)
    narrow = label.displayed_text()

    label.resize(300, 20)

    assert narrow.endswith(end)
    assert len(narrow) < len(label.displayed_text()) < len(PATH)
    assert label.text() == label.toolTip() == PATH


def test_the_minimum_width_does_not_follow_the_text(qtbot):
    short, long = ElidedLabel("A few more words"), ElidedLabel(PATH)
    qtbot.addWidget(short)
    qtbot.addWidget(long)

    assert long.minimumSizeHint() == short.minimumSizeHint()


def test_markup_in_a_name_is_shown_as_text(qtbot):
    label = ElidedLabel("<b>Bold</b>")
    qtbot.addWidget(label)

    assert label.textFormat() == Qt.TextFormat.PlainText
