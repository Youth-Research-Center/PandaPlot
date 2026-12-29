"""Pytest plugin: run the listed test files in full, plus every ``smoke``-marked test elsewhere.

Loaded by ``run_affected.py`` with ``-p smoke_union``. xdist workers receive the same
command line, so they all deselect identically.
"""

from pathlib import Path

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add ``--smoke-union=FILE``, a file listing one rootdir-relative test path per line."""
    parser.addoption("--smoke-union", metavar="FILE", default=None, help="run these test files plus the smoke tier")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Deselect the items that are neither in a listed file nor marked ``smoke``."""
    listing = config.getoption("smoke_union")
    if listing is None:
        return
    files = set(Path(listing).read_text(encoding="utf-8").splitlines())
    kept: list[pytest.Item] = []
    dropped: list[pytest.Item] = []
    for item in items:
        path = item.path
        # An item outside the rootdir cannot be matched against the list, so it is kept.
        selected = not path.is_relative_to(config.rootpath) or path.relative_to(config.rootpath).as_posix() in files
        (kept if selected or item.get_closest_marker("smoke") else dropped).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept
