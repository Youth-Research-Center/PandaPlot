"""``Worker`` code on a ``QThreadPool`` thread must be visible to the registered tracer."""

import threading
from types import FrameType

from PySide6.QtCore import QThreadPool

from pandaplot.services.qtasks.worker import Worker
from tests.qt_thread_tracing import traced_worker_threads


def test_the_registered_tracer_sees_code_run_by_a_worker_on_a_qt_thread() -> None:
    called: list[str] = []

    def tracer(frame: FrameType, event: str, arg: object) -> None:
        called.append(frame.f_code.co_name)

    def task_on_qt_thread(progress_callback: object) -> None:
        pass

    previous = threading.gettrace()
    threading.settrace(tracer)
    try:
        with traced_worker_threads():
            pool = QThreadPool()  # A pool of its own, so the thread is new and ends with it.
            pool.start(Worker(task_on_qt_thread))
            assert pool.waitForDone(10_000)
    finally:
        threading.settrace(previous)

    assert "task_on_qt_thread" in called


def test_without_a_tracer_worker_is_left_alone() -> None:
    previous, run = threading.gettrace(), Worker.run
    threading.settrace(None)
    try:
        with traced_worker_threads():
            assert Worker.run is run
    finally:
        threading.settrace(previous)
