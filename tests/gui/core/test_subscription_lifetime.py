"""Widgets, dialogs and models leave the event bus when Qt destroys them, and PDialog/PWizard dispose of themselves after exec() (#585)."""
import gc
import weakref
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import Mock

import pandas as pd
import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMainWindow, QWidget, QWizard

from pandaplot.app import build_app_context
from pandaplot.gui.components.main_menu.main_menu import MainMenu
from pandaplot.gui.components.sidebar.chart.tabs.style_tab import StyleTab
from pandaplot.gui.components.tabs.dataset.pandas_table_model import PandasTableModel
from pandaplot.gui.components.tabs.welcome_tab import WelcomeTab
from pandaplot.gui.core.widget_extension import (
    PDialog,
    PGraphicsView,
    PMainWindow,
    PMenuBar,
    PTabWidget,
    PWidget,
    PWizard,
    PWizardPage,
    unsubscribe_widget_tree,
)
from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.events.event_types import ConfigEvents, DatasetEvents, ThemeEvents
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.state.unsaved_changes_registry import UnsavedChangesRegistry

BASE_CLASSES = (PMainWindow, PWidget, PGraphicsView, PMenuBar, PTabWidget, PDialog, PWizard, PWizardPage)
MODAL_BASE_CLASSES = (PDialog, PWizard)


class _Context:
    """The parts of AppContext the base classes use, with a real event bus and registry."""

    def __init__(self) -> None:
        self.event_bus = EventBus()
        self.registry = UnsavedChangesRegistry()

    def get_manager(self, manager_type: type) -> UnsavedChangesRegistry:
        assert manager_type is UnsavedChangesRegistry
        return self.registry


@pytest.fixture(autouse=True)
def app(qapp: QApplication) -> QApplication:
    return qapp


@pytest.fixture
def context() -> _Context:
    return _Context()


@pytest.fixture
def host() -> Iterator[QWidget]:
    widget = QWidget()
    try:
        yield widget
    finally:
        if shiboken6.isValid(widget):
            widget.deleteLater()
        _flush_deferred_deletes()


def _flush_deferred_deletes() -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _subscribers(bus: EventBus) -> list[Callable]:
    return [handler for handlers in (*bus._subscribers.values(), *bus._pattern_subscribers.values()) for handler in handlers]


def _themed(base: Any, applied: list[str]) -> type:
    """A subclass of `base` that records every theme application."""

    class _Themed(base):
        def _init_ui(self) -> None:
            pass

        def _apply_theme(self) -> None:
            applied.append(type(self).__name__)

    return _Themed


def _create(base: type, context: _Context, applied: list[str], parent: QWidget) -> Any:
    widget = _themed(base, applied)(app_context=context)
    widget.setParent(parent)
    widget._initialize()
    applied.clear()
    return widget


@pytest.mark.parametrize("delete_parent", [False, True], ids=["deleted_directly", "parent_deleted"])
@pytest.mark.parametrize("base", BASE_CLASSES, ids=lambda base: base.__name__)
def test_destroyed_widget_leaves_the_event_bus(base: type, delete_parent: bool, context: _Context, host: QWidget) -> None:  # noqa: FBT001 -- pytest parameter
    applied: list[str] = []
    widget = _create(base, context, applied, host)
    context.event_bus.emit(ThemeEvents.THEME_CHANGED, {})
    assert len(applied) == 1
    applied.clear()

    (host if delete_parent else widget).deleteLater()
    _flush_deferred_deletes()
    assert not shiboken6.isValid(widget)
    context.event_bus.emit(ThemeEvents.THEME_CHANGED, {})

    assert applied == []
    assert _subscribers(context.event_bus) == []
    reference = weakref.ref(widget)
    del widget
    gc.collect()
    assert reference() is None


def test_destroyed_widget_without_python_references_leaves_the_event_bus(context: _Context, host: QWidget) -> None:
    applied: list[str] = []
    reference = weakref.ref(_create(PWidget, context, applied, host))
    assert reference() is not None

    host.deleteLater()
    _flush_deferred_deletes()

    assert _subscribers(context.event_bus) == []
    gc.collect()
    assert reference() is None


def test_dropped_widget_that_was_never_deleted_is_collectable(context: _Context) -> None:
    """The connection to `destroyed` must not keep its own widget alive."""
    reference = weakref.ref(_themed(PWidget, [])(app_context=context))
    gc.collect()
    assert reference() is None


def test_destroyed_widget_is_not_flushed_for_unsaved_changes(context: _Context, host: QWidget) -> None:
    widget = _create(PWidget, context, [], host)
    widget.has_unsaved_changes = Mock(return_value=True)
    widget.save = Mock(return_value=True)
    widget.register_unsaved_changes_source()

    host.deleteLater()
    _flush_deferred_deletes()

    assert context.registry.flush_all() is True
    widget.save.assert_not_called()


def test_destroyed_table_model_leaves_the_event_bus(context: Any, host: QWidget) -> None:
    dataset = Dataset(id="ds-1", name="Test", data=pd.DataFrame({"a": [1, 2, 3]}))
    model = PandasTableModel(context, dataset, parent=host)
    assert model.on_dataset_changed in context.event_bus._subscribers[DatasetEvents.DATASET_DATA_CHANGED]

    host.deleteLater()
    _flush_deferred_deletes()

    assert not shiboken6.isValid(model)
    assert _subscribers(context.event_bus) == []


@pytest.fixture
def style_tab(host: QWidget) -> StyleTab:
    tab = StyleTab(app_context=build_app_context(), parent=host)
    assert _config_handlers(tab) == [tab._on_config_updated]
    return tab


def _config_handlers(tab: StyleTab) -> list[Callable]:
    return [handler for handler in tab.app_context.event_bus._subscribers[ConfigEvents.CONFIG_UPDATED] if handler == tab._on_config_updated]


def test_destroyed_style_tab_leaves_the_event_bus(style_tab: StyleTab, host: QWidget) -> None:
    host.deleteLater()
    _flush_deferred_deletes()

    assert not shiboken6.isValid(style_tab)
    assert _config_handlers(style_tab) == []


def test_unsubscribe_widget_tree_reaches_the_style_tab(style_tab: StyleTab, host: QWidget) -> None:
    unsubscribe_widget_tree(host)
    assert _config_handlers(style_tab) == []

    style_tab.unsubscribe_all()  # idempotent


def _form_dialog(base: type, context: _Context, parent: QWidget, applied: list[str] | None = None) -> Any:
    dialog = _themed(base, [] if applied is None else applied)(app_context=context, parent=parent)
    dialog.name_edit = QLineEdit("typed name", dialog)
    dialog._initialize()
    return dialog


@pytest.mark.parametrize("result", [QDialog.DialogCode.Accepted, QDialog.DialogCode.Rejected], ids=lambda result: result.name)
@pytest.mark.parametrize("base", MODAL_BASE_CLASSES, ids=lambda base: base.__name__)
def test_dialog_is_disposed_after_exec(base: type, result: QDialog.DialogCode, context: _Context, host: QWidget) -> None:
    applied: list[str] = []
    dialog = _form_dialog(base, context, host, applied)
    child = _create(PWidget, context, [], dialog)
    QTimer.singleShot(0, lambda: dialog.done(result.value))

    assert dialog.exec() == result.value

    assert dialog.result() == result.value
    assert dialog.name_edit.text() == "typed name"
    applied.clear()
    context.event_bus.emit(ThemeEvents.THEME_CHANGED, {})
    assert applied == []
    assert _subscribers(context.event_bus) == []

    _flush_deferred_deletes()
    assert not shiboken6.isValid(dialog)
    assert not shiboken6.isValid(child)
    assert host.findChildren(QDialog) == []


class _FailingExecDialog(QDialog):
    def exec(self) -> int:
        super().exec()
        raise ValueError("exec failed")


class _FailingExecWizard(QWizard):
    def exec(self) -> int:
        super().exec()
        raise ValueError("exec failed")


@pytest.mark.parametrize(("base", "failing"), [(PDialog, _FailingExecDialog), (PWizard, _FailingExecWizard)], ids=["PDialog", "PWizard"])
def test_dialog_is_disposed_when_exec_raises(base: type, failing: type, context: _Context, host: QWidget) -> None:
    # `failing` follows `base` in the MRO, so it is the exec() that the base class calls.
    dialog = _form_dialog(type("_Failing", (base, failing), {}), context, host)
    QTimer.singleShot(0, dialog.reject)

    with pytest.raises(ValueError, match="exec failed"):
        dialog.exec()

    assert _subscribers(context.event_bus) == []
    _flush_deferred_deletes()
    assert host.findChildren(QDialog) == []


@pytest.mark.parametrize("base", MODAL_BASE_CLASSES, ids=lambda base: base.__name__)
def test_dialog_destroyed_while_executing_returns_rejected(base: type, context: _Context, host: QWidget) -> None:
    dialog = _form_dialog(base, context, host)
    QTimer.singleShot(0, lambda: shiboken6.delete(host))

    assert dialog.exec() == QDialog.DialogCode.Rejected.value

    assert not shiboken6.isValid(dialog)
    assert _subscribers(context.event_bus) == []


class _ShownRecorder(QObject):
    """Application event filter that closes every dialog once it is shown and records its class name."""

    def __init__(self) -> None:
        super().__init__()
        self.names: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(event, QShowEvent) and isinstance(watched, PDialog):
            self.names.append(type(watched).__name__)
            QTimer.singleShot(0, watched.reject)
        return False


@pytest.mark.parametrize(("opener", "dialog_name"), [
    (lambda menu, _welcome: menu.show_about_dialog(), "AboutDialog"),
    (lambda menu, _welcome: menu.show_settings_dialog(), "SettingsDialog"),
    (lambda menu, _welcome: menu.show_examples_dialog(), "ExamplesDialog"),
    (lambda _menu, welcome: welcome.show_examples_dialog(), "ExamplesDialog"),
], ids=["about", "settings", "examples_from_menu", "examples_from_welcome_tab"])
def test_reopening_a_dialog_leaves_none_behind(opener: Callable[[MainMenu, WelcomeTab], None], dialog_name: str, app: QApplication) -> None:
    context = build_app_context()
    window = QMainWindow()
    closer = _ShownRecorder()
    app.installEventFilter(closer)
    try:
        menu = MainMenu(parent=window, app_context=context)
        welcome = WelcomeTab(context, window)
        subscribers_before = len(_subscribers(context.event_bus))

        for _ in range(2):
            opener(menu, welcome)
        _flush_deferred_deletes()

        assert closer.names == [dialog_name] * 2
        assert window.findChildren(QDialog) == []
        assert len(_subscribers(context.event_bus)) == subscribers_before
    finally:
        app.removeEventFilter(closer)
        window.deleteLater()
        _flush_deferred_deletes()
