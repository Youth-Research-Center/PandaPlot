"""Tests change the application's stylesheet, palette or font only through ``tests/gui/app_style.py``."""

import ast
from pathlib import Path

TESTS_ROOT = Path(__file__).resolve().parents[1]
STYLE_SETTERS = frozenset({"setStyleSheet", "setPalette", "setFont"})
APPLICATION_CLASSES = frozenset({"QApplication", "QGuiApplication", "QCoreApplication"})
APPLICATION_NAMES = frozenset({"app", "qapp", "_app", "application", "_application"})

# Path relative to tests/ -> why the file may call the setters directly.
EXCEPTIONS = {
    "gui/app_style.py": "the helper itself",
    "services/theme/test_apply_stylesheet_gc_safety.py": "RecordingApplication forwards ThemeManager's own calls and records the GC state",
}


def _last_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_application(node: ast.expr, aliases: set[str]) -> bool:
    """Whether an expression looks like the application: its class, ``instance()``, or a variable holding it."""
    if isinstance(node, ast.Call):
        function = node.func
        if isinstance(function, ast.Attribute) and function.attr == "instance":
            return _last_name(function.value) in APPLICATION_CLASSES
        return _last_name(function) in APPLICATION_CLASSES
    name = _last_name(node)
    return name is not None and (name in APPLICATION_CLASSES or name in APPLICATION_NAMES or name in aliases or name.endswith("_app"))


def find_app_style_calls(source: str) -> list[int]:
    """Return the line numbers that call a style setter on an application object."""
    tree = ast.parse(source)
    aliases = {
        target.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and _is_application(node.value, set())
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in STYLE_SETTERS
        and _is_application(node.func.value, aliases)
    )


def test_no_test_changes_the_application_style_directly() -> None:
    offenders = [
        f"tests/{relative}:{line}"
        for path in sorted(TESTS_ROOT.rglob("*.py"))
        if (relative := path.relative_to(TESTS_ROOT).as_posix()) not in EXCEPTIONS
        for line in find_app_style_calls(path.read_text(encoding="utf-8"))
    ]

    assert offenders == [], f"use restored_app_style() from tests/gui/app_style.py: {offenders}"


def test_every_exception_still_needs_to_be_one() -> None:
    stale = [relative for relative in EXCEPTIONS if not find_app_style_calls((TESTS_ROOT / relative).read_text(encoding="utf-8"))]

    assert stale == []


def test_the_scan_finds_unprotected_calls() -> None:
    sample = """
qapp.setStyleSheet("")
QApplication.instance().setPalette(palette)
QApplication.setFont(font)
self._app.setFont(font)
running = QApplication.instance()
running.setStyleSheet("")
"""

    assert find_app_style_calls(sample) == [2, 3, 4, 5, 7]


def test_the_scan_ignores_widgets_and_stub_definitions() -> None:
    sample = """
widget.setStyleSheet("")
panel.tree.setFont(font)
app_window.setFont(font)
style.set_stylesheet("")

class DummyApp:
    def setStyleSheet(self, qss): ...
"""

    assert find_app_style_calls(sample) == []
