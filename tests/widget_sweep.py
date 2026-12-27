"""Delete the windows a test leaves behind, so they do not pile up on the xdist worker.

Every leaked window is visited by each later application-wide style call, which is slow and widens the window for the
crash described in ``docs/design/gui-test-isolation.md``. ``tests/conftest.py`` imports the autouse fixture; the sweep
only cleans up and never fails a test.
"""

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest


def _application_widgets() -> list:
    """Return the live top-level widgets, without importing PySide6 when the test run has not loaded it."""
    widgets = sys.modules.get("PySide6.QtWidgets")
    # instance() also returns a plain QCoreApplication, which has no widgets to ask for.
    if widgets is None or not isinstance(widgets.QApplication.instance(), widgets.QApplication):
        return []
    return widgets.QApplication.topLevelWidgets()


def top_level_widget_addresses() -> set[int]:
    """Identify the live top-level widgets by C++ address, without keeping their Python wrappers alive."""
    widgets = _application_widgets()
    if not widgets:
        return set()
    import shiboken6

    return {shiboken6.getCppPointer(widget)[0] for widget in widgets}


def sweep_new_windows(before: set[int]) -> None:
    """Delete the top-level widgets without a parent that are not in ``before``.

    A top-level window with a parent (combo box popup, menu) belongs to another widget and is left to its owner. Qt does
    the deletion, through ``deleteLater()``; there is deliberately no ``gc.collect()``, which would free leaked widget
    trees in arbitrary order.

    Args:
        before: Result of ``top_level_widget_addresses()`` taken before the test.
    """
    widgets = _application_widgets()
    if not widgets:
        return
    import shiboken6
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication

    new_widgets = [widget for widget in widgets if shiboken6.isValid(widget) and shiboken6.getCppPointer(widget)[0] not in before]
    if not new_widgets:
        return
    for widget in new_widgets:
        if shiboken6.isValid(widget) and widget.parent() is None:
            widget.deleteLater()
    # Drop our references before Qt runs the deletions, as in the measured prototype.
    widget = None
    del new_widgets, widgets
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture(autouse=True)
def sweep_leaked_windows(isolated_home: Path) -> Iterator[None]:
    """Sweep the windows each test leaves behind.

    Autouse function fixtures are set up after module-scoped ones and before ``qtbot`` and ``app_window``, so shared
    widgets are recorded as existing and the sweep runs after those fixtures' own teardown. Requesting
    ``isolated_home`` keeps the redirected home in place while widgets are destroyed.
    """
    before = top_level_widget_addresses()
    yield
    sweep_new_windows(before)
