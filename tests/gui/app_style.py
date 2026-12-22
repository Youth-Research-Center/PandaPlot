"""The one place tests change the application-wide stylesheet, palette or font.

``QApplication.setStyleSheet``, ``setPalette`` and ``setFont`` visit every live widget and run Python callbacks while
doing so; an automatic GC pass in one of them can crash the worker (issue #648). ``restored_app_style`` makes every such
call with the collector paused and puts the previous values back afterwards, so the next test on the worker starts from
them. ``test_app_style_usage.py`` rejects direct calls elsewhere under ``tests/``.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from PySide6.QtGui import QFont, QPalette
from PySide6.QtWidgets import QApplication

from pandaplot.utils.garbage_collection import paused_garbage_collection


class AppStyle:
    """Applies application-wide style changes with the automatic GC paused."""

    def __init__(self, app: QApplication) -> None:
        self._app = app

    def set_stylesheet(self, stylesheet: str) -> None:
        with paused_garbage_collection():
            self._app.setStyleSheet(stylesheet)

    def set_palette(self, palette: QPalette) -> None:
        with paused_garbage_collection():
            self._app.setPalette(palette)

    def set_font(self, font: QFont) -> None:
        with paused_garbage_collection():
            self._app.setFont(font)


@contextmanager
def restored_app_style(app: QApplication) -> Iterator[AppStyle]:
    """Restore the application's stylesheet, palette and font when the block ends, even if it raises.

    Use it around anything that changes them, including ``ThemeManager`` applying a theme to the real application.

    Args:
        app: The application whose style to save and restore.

    Yields:
        The setters to use for changes made inside the block.
    """
    stylesheet, palette, font = app.styleSheet(), app.palette(), app.font()
    style = AppStyle(app)
    try:
        yield style
    finally:
        style.set_stylesheet(stylesheet)
        style.set_palette(palette)
        style.set_font(font)
