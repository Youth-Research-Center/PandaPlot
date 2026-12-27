"""``restored_app_style`` puts the application style back and pauses the GC for every call that changes it."""

import gc

import pytest
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from tests.gui.app_style import restored_app_style


class RecordingApplication:
    """A stand-in that records each style call and whether the automatic GC was enabled during it."""

    def __init__(self) -> None:
        self.stylesheet, self.palette_value, self.font_value = "original", QPalette(), QFont()
        self.gc_enabled_during: list[tuple[str, bool]] = []

    def styleSheet(self) -> str:
        return self.stylesheet

    def palette(self) -> QPalette:
        return self.palette_value

    def font(self) -> QFont:
        return self.font_value

    def setStyleSheet(self, stylesheet: str) -> None:
        self.gc_enabled_during.append(("setStyleSheet", gc.isenabled()))
        self.stylesheet = stylesheet

    def setPalette(self, palette: QPalette) -> None:
        self.gc_enabled_during.append(("setPalette", gc.isenabled()))
        self.palette_value = palette

    def setFont(self, font: QFont) -> None:
        self.gc_enabled_during.append(("setFont", gc.isenabled()))
        self.font_value = font


@pytest.mark.parametrize("fail", [False, True], ids=["success", "exception"])
def test_all_three_are_restored_with_the_gc_paused_for_every_call(qapp: QApplication, *, fail: bool) -> None:
    app = RecordingApplication()
    original = (app.stylesheet, app.palette_value, app.font_value)
    palette = QPalette(QColor("#123456"))
    font = QFont()
    font.setPointSize(31)
    assert gc.isenabled()

    def change() -> None:
        with restored_app_style(app) as style:
            style.set_stylesheet("changed")
            style.set_palette(palette)
            style.set_font(font)
            assert (app.stylesheet, app.palette_value, app.font_value) == ("changed", palette, font)
            if fail:
                raise RuntimeError("boom")

    if fail:
        with pytest.raises(RuntimeError, match="boom"):
            change()
    else:
        change()

    assert (app.stylesheet, app.palette_value, app.font_value) == original
    assert [name for name, _ in app.gc_enabled_during] == ["setStyleSheet", "setPalette", "setFont"] * 2
    assert not any(enabled for _, enabled in app.gc_enabled_during)
    assert gc.isenabled()


def test_the_real_application_is_restored(qapp: QApplication) -> None:
    original = (qapp.styleSheet(), qapp.palette(), qapp.font())
    font = qapp.font()
    font.setPointSize(original[2].pointSize() + 7)

    with restored_app_style(qapp) as style:
        style.set_stylesheet("QWidget { color: #123456; }")
        style.set_palette(QPalette(QColor("#123456")))
        style.set_font(font)

    assert (qapp.styleSheet(), qapp.palette(), qapp.font()) == original
