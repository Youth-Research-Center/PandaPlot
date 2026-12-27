"""The application-wide lock around Matplotlib work that measures, draws or saves text."""

import threading
from typing import Any

# Matplotlib shares one mathtext parser between all threads, and only Figure.draw() takes a lock of its own:
# tight_layout(), savefig(bbox_inches="tight") and MathTextParser.parse() do not. A chart rendered on a worker thread
# can therefore corrupt a `$...$` label being drawn on the GUI thread, and the other way around (#523). Every call
# that can parse mathtext must hold this lock.
#
# Rules:
# - Hold it for one phase (a layout, a draw, a save), never for a whole chart render, so the GUI thread gets its turn.
# - Never run a dialog, wait for a task or emit an EventBus event while holding it.
# - It comes before Matplotlib's own locks: do not take it in a `draw_event` handler, which runs inside Figure.draw().
MATPLOTLIB_LOCK = threading.RLock()


class LockedPrintFigureMixin:
    """Makes a Matplotlib canvas hold `MATPLOTLIB_LOCK` while it saves its figure.

    `Figure.savefig()` goes through the canvas's `print_figure()`, so this covers both a headless snapshot and the
    chart toolbar's Save button (whose file dialog has already closed by then). List it before the canvas base class.
    """

    def print_figure(self, *args: Any, **kwargs: Any) -> Any:
        """Save the figure (see `FigureCanvasBase.print_figure`) under the lock."""
        with MATPLOTLIB_LOCK:
            return super().print_figure(*args, **kwargs)  # ty: ignore[unresolved-attribute]
