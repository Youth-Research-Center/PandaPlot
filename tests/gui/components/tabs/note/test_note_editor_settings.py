"""The note editor follows the Settings dialog's editor options (#544).

Editor font size, word wrap, line numbers and tab size were saved by the Settings dialog, but no editor read them.
"""

from collections.abc import Callable, Iterator
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetricsF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox, QTextEdit

from pandaplot.app import build_app_context
from pandaplot.gui.components.common.number_input import NumberInput
from pandaplot.gui.components.tabs.note.note_editor import NoteEditorWidget
from pandaplot.gui.dialogs.settings_dialog import SettingsDialog
from pandaplot.models.events.event_types import ThemeEvents
from pandaplot.models.project.items import Note
from pandaplot.models.project.project import Project
from pandaplot.models.state.app_context import AppContext
from pandaplot.models.state.config import Theme
from pandaplot.services.config.config_manager import ConfigManager
from pandaplot.services.theme.theme_manager import ThemeManager
from tests.gui.theme_testing import design_tokens

NON_DEFAULT_SETTINGS = {
    "appearance": {"editor_font_size": 18},
    "editor": {"word_wrap": False, "line_numbers": True, "tab_size": 8},
}


@pytest.fixture
def app_context(qapp) -> AppContext:
    return build_app_context()


@pytest.fixture
def config_manager(app_context: AppContext) -> ConfigManager:
    return app_context.get_manager(ConfigManager)


@pytest.fixture
def make_editor(app_context: AppContext) -> Iterator[Callable[..., NoteEditorWidget]]:
    created: list[NoteEditorWidget] = []

    def _make(content: str = "first line\nsecond line") -> NoteEditorWidget:
        project = Project(name="Test Project")
        note = Note(name="My Note", content=content)
        project.add_item(note)
        app_context.app_state.load_project(project)
        editor = NoteEditorWidget(app_context=app_context, note=note, parent=None)
        created.append(editor)
        return editor

    yield _make
    for editor in created:
        editor.close()
        editor.deleteLater()


@pytest.fixture
def settings_dialog(app_context: AppContext) -> Iterator[SettingsDialog]:
    dialog = SettingsDialog(app_context)
    yield dialog
    dialog.deleteLater()


def _type_value(number_input: NumberInput, value: int) -> None:
    number_input._edit.selectAll()
    QTest.keyClicks(number_input._edit, str(value))
    QTest.keyClick(number_input._edit, Qt.Key.Key_Return)


def _assert_editor_settings(editor: NoteEditorWidget, *, font_size: int, word_wrap: bool, line_numbers: bool, tab_size: int) -> None:
    text_edit = editor.text_edit
    assert text_edit.font().pointSize() == font_size
    assert text_edit.font().family() == "Segoe UI"
    expected_wrap = QTextEdit.LineWrapMode.WidgetWidth if word_wrap else QTextEdit.LineWrapMode.NoWrap
    assert text_edit.lineWrapMode() == expected_wrap
    assert text_edit.line_numbers_visible() is line_numbers
    assert text_edit.viewportMargins().left() == (text_edit.line_number_area_width() if line_numbers else 0)
    space = QFontMetricsF(text_edit.font()).horizontalAdvance(" ")
    assert text_edit.tabStopDistance() == pytest.approx(tab_size * space)


def _assert_default_settings(editor: NoteEditorWidget) -> None:
    _assert_editor_settings(editor, font_size=12, word_wrap=True, line_numbers=False, tab_size=4)


def _assert_non_default_settings(editor: NoteEditorWidget) -> None:
    _assert_editor_settings(editor, font_size=18, word_wrap=False, line_numbers=True, tab_size=8)


def test_new_editor_uses_default_settings(make_editor):
    _assert_default_settings(make_editor())


def test_new_editor_uses_saved_settings(make_editor, config_manager):
    config_manager.update(NON_DEFAULT_SETTINGS, save=False)

    _assert_non_default_settings(make_editor())


def test_applying_the_settings_dialog_updates_an_open_editor(make_editor, settings_dialog, app_context):
    editor = make_editor()

    _type_value(settings_dialog.editor_font_size, 18)
    settings_dialog.word_wrap_check.click()
    settings_dialog.line_numbers_check.click()
    _type_value(settings_dialog.tab_size_spin, 8)
    settings_dialog.apply_btn.click()

    _assert_non_default_settings(editor)

    executor = app_context.get_command_executor()
    executor.undo()
    _assert_default_settings(editor)
    executor.redo()
    _assert_non_default_settings(editor)


def test_reset_to_defaults_restores_an_open_editor(make_editor, settings_dialog, config_manager):
    config_manager.update(NON_DEFAULT_SETTINGS, save=False)
    settings_dialog.load_current_settings()
    editor = make_editor()
    _assert_non_default_settings(editor)

    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        settings_dialog.reset_btn.click()

    _assert_default_settings(editor)


def test_config_reset_is_applied_once(make_editor, config_manager, monkeypatch):
    """CONFIG_RESET reaches CONFIG_UPDATED subscribers through EventHierarchy, so a second subscription would apply it twice."""
    calls: list[dict] = []
    original = NoteEditorWidget._on_config_updated

    def counting(self: NoteEditorWidget, event_data: dict) -> None:
        calls.append(event_data)
        original(self, event_data)

    monkeypatch.setattr(NoteEditorWidget, "_on_config_updated", counting)
    config_manager.update(NON_DEFAULT_SETTINGS, save=False)
    editor = make_editor()
    calls.clear()

    config_manager.reset(save=False)

    assert len(calls) == 1
    _assert_default_settings(editor)


def test_tab_stops_follow_a_font_size_change(make_editor, config_manager):
    editor = make_editor()
    default_tab_stop = editor.text_edit.tabStopDistance()

    config_manager.update({"appearance": {"editor_font_size": 24}}, save=False)

    _assert_editor_settings(editor, font_size=24, word_wrap=True, line_numbers=False, tab_size=4)
    assert editor.text_edit.tabStopDistance() > default_tab_stop


def test_an_unrelated_config_change_leaves_the_editor_alone(make_editor, config_manager, monkeypatch):
    """Session persistence updates the config whenever a tab opens or closes: that must not re-lay out a long note."""
    editor = make_editor()
    set_font = Mock(wraps=editor.text_edit.setFont)
    monkeypatch.setattr(editor.text_edit, "setFont", set_font)

    config_manager.update({"last_project_path": "elsewhere.pplot"}, save=False)

    set_font.assert_not_called()


def test_split_view_scroll_sync_works_without_word_wrap(make_editor, config_manager, qtbot):
    config_manager.update({"editor": {"word_wrap": False}}, save=False)
    long_line = "word " * 200
    editor = make_editor("\n".join(f"{index} {long_line}" for index in range(200)))
    editor.resize(900, 500)
    editor.show()
    editor.set_mode("split")
    editor_bar = editor.text_edit.verticalScrollBar()
    preview_bar = editor.preview.verticalScrollBar()
    qtbot.waitUntil(lambda: editor_bar.maximum() > 0 and preview_bar.maximum() > 0)
    assert editor.text_edit.horizontalScrollBar().maximum() > 0

    editor_bar.setValue(editor_bar.maximum())

    assert preview_bar.value() == preview_bar.maximum()


def test_line_number_gutter_follows_theme_changes(make_editor, config_manager, app_context, monkeypatch):
    tokens = design_tokens(Theme.LIGHT)
    monkeypatch.setattr(app_context.get_manager(ThemeManager), "get_design_tokens", lambda: dict(tokens))
    config_manager.update({"editor": {"line_numbers": True}}, save=False)
    editor = make_editor()
    editor.resize(600, 400)
    editor.show()
    area = editor.text_edit.line_number_area
    bottom_left = (1, area.height() - 2)

    assert area.grab().toImage().pixelColor(*bottom_left).name().upper() == tokens["surface_inset"]

    tokens.clear()
    tokens.update(design_tokens(Theme.DARK))
    app_context.event_bus.emit(ThemeEvents.THEME_CHANGED, {"theme": "dark"})

    assert area.grab().toImage().pixelColor(*bottom_left).name().upper() == tokens["surface_inset"]
