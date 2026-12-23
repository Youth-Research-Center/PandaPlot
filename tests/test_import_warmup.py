import logging
import os
import subprocess
import sys
from unittest.mock import Mock


def test_background_import_warmup_loads_heavy_deps_off_the_main_thread():
    """scipy/matplotlib/markdown are lazily imported on first real use (a fit,
    a chart tab, a note tab). Without warm-up, that first use blocks the UI
    thread for multiple seconds. After the window is shown, a background
    task should pre-import them so first use finds them already cached."""
    code = (
        "import sys\n"
        "from PySide6.QtWidgets import QApplication\n"
        "app = QApplication(sys.argv)\n"
        "from pandaplot.app import build_app_context, _schedule_import_warmup\n"
        "from pandaplot.services.qtasks import TaskScheduler\n"
        "app_context = build_app_context()\n"
        "task_scheduler = app_context.get_manager(TaskScheduler)\n"
        "_schedule_import_warmup(app_context)\n"
        "task_scheduler.threadpool.waitForDone()\n"
        "assert 'scipy.optimize' in sys.modules, 'scipy.optimize was not warmed up'\n"
        "assert 'matplotlib.backends.backend_qtagg' in sys.modules, 'matplotlib backend was not warmed up'\n"
        "assert 'markdown' in sys.modules, 'markdown was not warmed up'\n"
    )
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=15, check=False)
    assert result.returncode == 0, result.stderr


def test_warm_up_heavy_imports_accepts_the_progress_callback_kwarg_without_using_or_failing(caplog):
    """Worker always injects progress_callback as a kwarg (see Worker.__init__);
    the warm-up function must accept it even though it doesn't use it. It
    swallows import errors by logging them, so no logged failure means every
    import succeeded."""
    from pandaplot.app import _warm_up_heavy_imports

    progress_callback = Mock()

    with caplog.at_level(logging.ERROR):
        result = _warm_up_heavy_imports(progress_callback=progress_callback)

    assert result is None
    progress_callback.assert_not_called()
    assert "Background import warm-up failed" not in caplog.text


def test_create_qt_application_schedules_warmup_without_signal_errors():
    """Regression: scheduling the warm-up task before QApplication exists
    raises 'RuntimeError: Signal source has been deleted' on the worker
    thread (QObject-based signals aren't safe to use before an application
    instance exists) -- the worker swallows it internally and only prints
    to stderr, so a bare returncode check would not catch this. Verifies
    create_qt_application's real call path schedules warm-up only after
    QApplication is constructed, and that the task completes cleanly."""
    code = (
        "import sys\n"
        "from pandaplot.app import build_app_context, create_qt_application\n"
        "from pandaplot.services.qtasks import TaskScheduler\n"
        "app_context = build_app_context()\n"
        "app, main_window = create_qt_application(app_context)\n"
        "task_scheduler = app_context.get_manager(TaskScheduler)\n"
        "task_scheduler.threadpool.waitForDone()\n"
        "assert 'scipy.optimize' in sys.modules, 'scipy.optimize was not warmed up'\n"
        "assert 'matplotlib.backends.backend_qtagg' in sys.modules, 'matplotlib backend was not warmed up'\n"
        "assert 'markdown' in sys.modules, 'markdown was not warmed up'\n"
    )
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=False)
    assert result.returncode == 0, result.stderr
    assert "Signal source has been deleted" not in result.stderr, result.stderr




def test_warm_up_does_not_deadlock_with_a_matplotlib_import_on_the_main_thread():
    """Regression: building the window imports matplotlib while the warm-up runs. When the warm-up started with
    ``matplotlib.backends.backend_qt`` it held the lock of ``matplotlib.backends`` and waited for ``matplotlib``, which the main
    thread held while waiting for ``matplotlib.backends``, and the application crashed at startup with a _DeadlockError. Without the
    fix this fails on Python 3.13; the import system of 3.12 does not deadlock here.
    """
    code = """
import sys, threading, time
import markdown
from pandaplot.app import _warm_up_heavy_imports

worker = threading.Thread(target=_warm_up_heavy_imports)

class StartWorkerInsideMatplotlib:
    def find_spec(self, name, path=None, target=None):
        if name == "matplotlib" and not worker.ident:
            worker.start()
            time.sleep(1)

sys.meta_path.insert(0, StartWorkerInsideMatplotlib())
from matplotlib import font_manager
assert worker.ident, "the warm-up never ran inside the matplotlib import"
worker.join(60)
assert not worker.is_alive()
"""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False, timeout=100, env=env)

    assert result.returncode == 0, result.stderr
    # The warm-up logs its own import errors instead of raising them.
    assert "warm-up failed" not in result.stderr
