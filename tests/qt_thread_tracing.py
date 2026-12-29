"""Trace ``Worker`` runs on ``QThreadPool`` threads, so that coverage sees them.

Coverage installs its tracer in threads started by ``threading``; Qt's threads are not, so
without this everything a ``Worker`` runs is reported as uncovered.
"""

import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import pytest


@contextmanager
def traced_worker_threads() -> Iterator[None]:
    """Give ``Worker.run`` the tracer registered for new threads, if there is one."""
    if threading.gettrace() is None:
        yield
        return

    from pandaplot.services.qtasks.worker import Worker

    run = Worker.run

    def traced_run(worker: Worker) -> None:
        if sys.gettrace() is None:
            sys.settrace(threading.gettrace())
        run(worker)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Worker, "run", traced_run)
        yield
