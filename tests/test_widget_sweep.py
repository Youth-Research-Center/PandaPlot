"""The per-test sweep deletes leaked windows and leaves owned and shared widgets alone."""

import sys
from collections.abc import Iterator

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from tests.widget_sweep import sweep_new_windows, top_level_widget_addresses


def test_an_unowned_window_is_deleted(qapp: QApplication) -> None:
    before = top_level_widget_addresses()
    window = QWidget()

    sweep_new_windows(before)

    assert not shiboken6.isValid(window)


def test_a_window_with_a_parent_is_left_to_its_owner(qapp: QApplication) -> None:
    owner = QWidget()
    before = top_level_widget_addresses()
    popup = QWidget(owner, Qt.WindowType.Popup)
    assert popup.isWindow() and popup in QApplication.topLevelWidgets()

    sweep_new_windows(before)

    assert shiboken6.isValid(popup)
    assert popup.parent() is owner


def test_a_window_that_existed_before_survives(qapp: QApplication) -> None:
    window = QWidget()

    sweep_new_windows(top_level_widget_addresses())

    assert shiboken6.isValid(window)


def test_a_widget_already_deleted_in_cpp_is_skipped(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    before = top_level_widget_addresses()
    deleted, leaked = QWidget(), QWidget()
    shiboken6.delete(deleted)
    with monkeypatch.context() as patch:
        patch.setattr("tests.widget_sweep._application_widgets", lambda: [deleted, leaked])
        sweep_new_windows(before)

    assert not shiboken6.isValid(leaked)


def test_without_qtwidgets_loaded_nothing_happens(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    window = QWidget()
    with monkeypatch.context() as patch:
        patch.delitem(sys.modules, "PySide6.QtWidgets")
        assert top_level_widget_addresses() == set()
        sweep_new_windows(set())

    assert shiboken6.isValid(window)


def test_without_a_qapplication_nothing_happens(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    window = QWidget()
    with monkeypatch.context() as patch:
        patch.setattr(QApplication, "instance", staticmethod(lambda: None))
        assert top_level_widget_addresses() == set()
        sweep_new_windows(set())

    assert shiboken6.isValid(window)


# The fixtures below check the autouse sweep itself. Module teardown runs after every function teardown, so the
# assertion there holds whichever of these tests ran, in any order.


@pytest.fixture(scope="module")
def shared_window(qapp: QApplication) -> Iterator[QWidget]:
    window = QWidget()
    yield window
    window.deleteLater()


@pytest.fixture(scope="module")
def leaked_windows() -> Iterator[list[QWidget]]:
    leaked: list[QWidget] = []
    yield leaked
    assert leaked
    assert not any(shiboken6.isValid(window) for window in leaked)


@pytest.mark.parametrize("run", [1, 2])
def test_the_fixture_sweeps_leaks_and_keeps_module_scoped_windows(
    qapp: QApplication, shared_window: QWidget, leaked_windows: list[QWidget], run: int
) -> None:
    assert shiboken6.isValid(shared_window)
    assert not any(shiboken6.isValid(window) for window in leaked_windows)
    leaked_windows.append(QWidget())
