"""The Settings dialog's text editor options, and applying them to a text editor widget (#544)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit

from pandaplot.models.state.config import ApplicationConfig
from pandaplot.services.config.config_manager import ConfigManager

if TYPE_CHECKING:
    from pandaplot.models.state.app_context import AppContext


@dataclass(frozen=True, slots=True)
class EditorSettings:
    """Editor font size (points), word wrap, line numbers and tab size (in spaces), from the application config."""

    font_size: int
    word_wrap: bool
    line_numbers: bool
    tab_size: int

    @classmethod
    def from_config(cls, config: object) -> EditorSettings:
        """Read the settings from ``config``; anything that is not an `ApplicationConfig` gives the defaults."""
        if not isinstance(config, ApplicationConfig):
            config = ApplicationConfig.default()
        return cls(
            font_size=config.appearance.editor_font_size,
            word_wrap=config.editor.word_wrap,
            line_numbers=config.editor.line_numbers,
            tab_size=config.editor.tab_size,
        )

    @classmethod
    def from_app_context(cls, app_context: AppContext) -> EditorSettings:
        """Read the settings from the context's `ConfigManager`, or return the defaults when it has none."""
        try:
            config_manager = app_context.get_manager(ConfigManager)
        except (KeyError, RuntimeError):
            return cls.from_config(None)
        return cls.from_config(getattr(config_manager, "config", None))


def tab_stop_distance(font: QFont, tab_size: int) -> float:
    """Width in pixels of ``tab_size`` spaces in ``font``."""
    return tab_size * QFontMetricsF(font).horizontalAdvance(" ")


def apply_editor_settings(editor: QTextEdit | QPlainTextEdit, settings: EditorSettings, *, font_family: str | None = None) -> None:
    """Apply the font size, word wrap and tab size of ``settings`` to ``editor``.

    Line numbers need a gutter, so editors that have one (`LineNumberTextEdit`) apply that setting themselves.

    Args:
        editor: The text editor.
        settings: The settings to apply.
        font_family: Font family for the editor; None keeps the family it inherits from its parent.
    """
    font = QFont()
    if font_family is not None:
        font.setFamily(font_family)
    font.setPointSize(settings.font_size)
    editor.setFont(font)
    if isinstance(editor, QPlainTextEdit):
        plain_wrap = QPlainTextEdit.LineWrapMode.WidgetWidth if settings.word_wrap else QPlainTextEdit.LineWrapMode.NoWrap
        editor.setLineWrapMode(plain_wrap)
    else:
        rich_wrap = QTextEdit.LineWrapMode.WidgetWidth if settings.word_wrap else QTextEdit.LineWrapMode.NoWrap
        editor.setLineWrapMode(rich_wrap)
    # Tab stops are measured in pixels, so they follow the font size.
    editor.setTabStopDistance(tab_stop_distance(editor.font(), settings.tab_size))
