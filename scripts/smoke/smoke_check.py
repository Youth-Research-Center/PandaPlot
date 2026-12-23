"""Check that an installed PandaPlot works, as a user would find it after ``pip install``.

Run it with ``python -I`` from an empty directory, so neither this folder nor the working directory is on ``sys.path`` and the
installed package is the one under test::

    python -I smoke_check.py 0.1.0

The script uses the standard library and the installed package only. It prints ``ok: <what>`` for every step and exits with 1 and a
message on standard error at the first failure. The home directory is redirected to a temporary folder, so the user's configuration is
never touched. ``--skip-installed-check`` turns off the first step, for running the script against a development install.
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

SUBPROCESS_TIMEOUT = 120
WINDOW_MILLISECONDS = 2000
WARMUP_TIMEOUT_MILLISECONDS = 120_000


class SmokeFailure(Exception):
    """A check failed; the message says what and why."""


def _ok(what: str) -> None:
    print(f"ok: {what}", flush=True)


def package_directory() -> Path:
    """Return the folder of the imported ``pandaplot`` package."""
    import pandaplot.version

    return Path(pandaplot.version.__file__).resolve().parent


def check_installed(package_dir: Path, purelib: Path | None = None) -> None:
    """Check that the package is imported from site-packages, not from a source tree.

    Args:
        package_dir: The folder of the imported package.
        purelib: The site-packages folder; defaults to the one of the running interpreter.

    Raises:
        SmokeFailure: If the package is somewhere else.
    """
    site_packages = Path(sysconfig.get_paths()["purelib"] if purelib is None else purelib).resolve()
    if site_packages not in package_dir.resolve().parents:
        raise SmokeFailure(f"pandaplot is imported from {package_dir}, not from {site_packages}")
    _ok(f"installed package in {site_packages}")


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT, check=False)
    except subprocess.TimeoutExpired as error:
        raise SmokeFailure(f"{command} did not finish within {SUBPROCESS_TIMEOUT} seconds") from error


def check_version(version: str) -> None:
    """Check the version in the package and on the command line, and that the ``pandaplot`` command runs.

    Args:
        version: The expected version.

    Raises:
        SmokeFailure: If a version differs, or the command is missing or fails.
    """
    from pandaplot.version import __version__

    if __version__ != version:
        raise SmokeFailure(f"pandaplot.version.__version__ is {__version__!r}, expected {version!r}")
    expected = f"PandaPlot {version}"
    module = _run([sys.executable, "-I", "-m", "pandaplot.app", "--version"])
    if module.returncode != 0 or module.stdout.strip() != expected:
        raise SmokeFailure(f"`python -m pandaplot.app --version` exited {module.returncode}, printed {module.stdout!r}:\n{module.stderr}")
    _ok(f"`python -m pandaplot.app --version` prints {expected!r}")

    launcher = Path(sysconfig.get_path("scripts")) / ("pandaplot.exe" if sys.platform == "win32" else "pandaplot")
    if not launcher.is_file():
        raise SmokeFailure(f"the command {launcher} does not exist")
    completed = _run([str(launcher), "--version"])
    # The Windows launcher is a GUI program without a console, so its output is not relied on there.
    if completed.returncode != 0 or (sys.platform != "win32" and completed.stdout.strip() != expected):
        raise SmokeFailure(f"`pandaplot --version` exited {completed.returncode}, printed {completed.stdout!r}:\n{completed.stderr}")
    _ok("the `pandaplot` command runs")


def check_application() -> None:
    """Open the main window, load every example project and run the event loop for a moment.

    Raises:
        SmokeFailure: If no example is found, one does not load, the window does not open or a heavy dependency does not import.
    """
    from PySide6.QtCore import QTimer

    from pandaplot.app import _warm_up_heavy_imports, build_app_context, create_qt_application
    from pandaplot.gui.resources.app_icon import create_app_icon
    from pandaplot.services.data_managers.project_manager import ProjectManager
    from pandaplot.services.qtasks import TaskScheduler
    from pandaplot.utils.examples import discover_example_projects

    errors: list[str] = []

    class _ErrorCollector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            errors.append(self.format(record))

    logging.getLogger().addHandler(_ErrorCollector(level=logging.ERROR))

    app_context = build_app_context()
    # Building the sidebar and the toolbars renders the bundled icons, so a missing icon bundle fails here.
    app, window = create_qt_application(app_context, argv=["pandaplot"])
    if create_app_icon().isNull() or not create_app_icon().availableSizes():
        raise SmokeFailure("the application icon does not load")

    examples = discover_example_projects()
    if not examples:
        raise SmokeFailure("no example projects are installed")
    for example in examples:
        project = app_context.get_manager(ProjectManager).load_project(example.path)
        if not project.get_all_items():
            raise SmokeFailure(f"the example {example.name!r} is empty")
    _ok(f"{len(examples)} example projects load")

    opened: list[bool] = []

    def _finish() -> None:
        # Recorded here because quitting closes the window before exec() returns.
        opened.append(window.isVisible())
        app.quit()

    window.show()
    QTimer.singleShot(WINDOW_MILLISECONDS, _finish)
    exit_code = app.exec()
    if exit_code != 0 or opened != [True]:
        raise SmokeFailure(f"the main window did not open (exit code {exit_code})")
    if not app_context.get_manager(TaskScheduler).threadpool.waitForDone(WARMUP_TIMEOUT_MILLISECONDS):
        raise SmokeFailure("the background imports did not finish")
    _warm_up_heavy_imports()
    if errors:
        raise SmokeFailure("the application logged errors:\n" + "\n".join(errors))
    _ok("the main window opens and closes")


def main(argv: list[str] | None = None) -> int:
    """Run every check. Returns the exit code."""
    parser = argparse.ArgumentParser(description="Smoke test an installed PandaPlot.")
    parser.add_argument("version", help="the version that must be installed")
    parser.add_argument("--skip-installed-check", action="store_true", help="allow a development install")
    args = parser.parse_args(argv)
    # On Windows the log file is still open at the end, which must not fail the check.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        os.environ["HOME"] = os.environ["USERPROFILE"] = home
        try:
            if not args.skip_installed_check:
                check_installed(package_directory())
            check_version(args.version)
            check_application()
        except SmokeFailure as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
