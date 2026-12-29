"""Tests for the affected-test selector in ``scripts/tests/run_affected.py``."""

import ast
import importlib.util
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("run_affected", REPO_ROOT / "scripts" / "tests" / "run_affected.py")
assert _spec is not None and _spec.loader is not None
run_affected = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = run_affected  # dataclasses look their module up here
_spec.loader.exec_module(run_affected)

_TEST = "def test_it():\n    pass\n"


def _importing(statement: str) -> str:
    return f"{statement}\n\n{_TEST}"


PADDING = [f"tests/pad/test_pad{n}.py" for n in range(40)]

FILES = {
    "pytest.ini": "[pytest]\npythonpath = scripts/icons scripts/release\nmarkers =\n    smoke: core paths\n",
    ".gitignore": "__pycache__/\n.pytest_cache/\n",
    "README.md": "readme\n",
    "THIRD_PARTY_NOTICES.md": "notices\n",
    "pandaplot/__init__.py": "",
    "pandaplot/core.py": "thing = 1\n",
    "pandaplot/pkg/__init__.py": "from pandaplot.pkg.a import A\nfrom .b import B as Bee\n",
    "pandaplot/pkg/a.py": "import pandaplot.core\n\n\nclass A:\n    pass\n",
    "pandaplot/pkg/b.py": "class B:\n    pass\n",
    "pandaplot/lazy.py": "",
    "pandaplot/typed.py": "",
    "pandaplot/user.py": (
        "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from . import typed\n\n\ndef load():\n    from pandaplot import lazy\n"
    ),
    "pandaplot/unused.py": "",
    "pandaplot/style.qss": "",
    "pandaplot/utils/__init__.py": "",
    "pandaplot/utils/examples.py": "",
    "pandaplot/examples/__init__.py": "",
    "pandaplot/examples/make.py": "",
    "pandaplot/examples/data.pplot": "",
    "scripts/orphan.py": "",
    "scripts/build_installer.py": "",
    "scripts/icons/build_icon_bundle.py": "from icon_bundle import cli\n",
    "scripts/icons/icon_bundle/__init__.py": "",
    "scripts/icons/icon_bundle/cli.py": "from .render import draw\n",
    "scripts/icons/icon_bundle/render.py": "def draw():\n    pass\n",
    "tests/__init__.py": "",
    "tests/conftest.py": "",
    "tests/helper.py": "from pandaplot import core\n",
    "tests/orphan_helper.py": "",
    "tests/test_a.py": _importing("from pandaplot.pkg import A"),
    "tests/test_b.py": _importing("from pandaplot.pkg import Bee"),
    "tests/test_pkg.py": _importing("import pandaplot.pkg"),
    "tests/test_user.py": _importing("import pandaplot.user"),
    "tests/test_string.py": _importing('TARGET = "pandaplot.core.thing"'),
    "tests/test_child.py": _importing('CODE = "from pandaplot.pkg import b; print(b)"'),
    "tests/test_prose.py": '"""Mentions pandaplot.core in a docstring only."""\n' + _TEST,
    "tests/test_helper.py": _importing("from tests.helper import core"),
    "tests/test_icons.py": _importing("from icon_bundle.cli import draw"),
    "tests/test_build_installer.py": _TEST,
    "tests/test_icon_bundle.py": _TEST,
    "tests/test_loader.py": _importing("from pandaplot.utils import examples"),
    "tests/examples/test_make.py": _importing("from pandaplot.examples import make"),
    "tests/scripts/icons/test_cli.py": _TEST,
    "tests/sub/conftest.py": "from pandaplot import lazy\n",
    "tests/sub/test_sub.py": _TEST,
    "tests/sub/golden/panel.txt": "golden\n",
    "tests/gui/common/test_number_input.py": _TEST,
    "CHANGELOG.md": "changes\n",
    "RELEASING.md": "guide\n",
    "mkdocs.yml": "nav:\n",
    "docs/index.md": "docs\n",
    "scripts/release/target.py": "",
    "tests/test_docs_site.py": _TEST,
    "tests/scripts/release/test_changelog_section.py": _TEST,
    "tests/scripts/release/test_publish_workflow.py": _TEST,
    "tests/scripts/release/test_target.py": _importing("import target"),
    **dict.fromkeys(PADDING, _TEST),
}

SCANNER = "tests/gui/common/test_number_input.py"


def _git(root: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(root), *identity, *args], check=True, capture_output=True, timeout=60)


def _write(root: Path, path: str, content: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A committed miniature repository."""
    # The real list names many files; the miniature repository has one scanning test.
    monkeypatch.setattr(run_affected, "SOURCE_SCANNERS", (SCANNER,))
    for path, content in FILES.items():
        _write(tmp_path, path, content)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _select(root: Path) -> "run_affected.Selection":
    return run_affected.Selector(root, run_affected.changed_files(root, "HEAD")).select()


def _change(root: Path, path: str) -> None:
    _write(root, path, (root / path).read_text(encoding="utf-8") + "# changed\n")


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        # Transitive, through a re-exporting package, a string and a helper (and the package name in test_child's string).
        ("pandaplot/core.py", {"tests/test_a.py", "tests/test_pkg.py", "tests/test_string.py", "tests/test_helper.py", "tests/test_child.py", SCANNER}),
        # `from pkg import A` does not depend on the siblings that `pkg` re-exports.
        ("pandaplot/pkg/b.py", {"tests/test_b.py", "tests/test_pkg.py", "tests/test_child.py", SCANNER}),
        # The package itself runs for everything imported from it.
        ("pandaplot/pkg/__init__.py", {"tests/test_a.py", "tests/test_b.py", "tests/test_pkg.py", "tests/test_child.py", SCANNER}),
        # Function-level and conftest imports.
        ("pandaplot/lazy.py", {"tests/test_user.py", "tests/sub/test_sub.py", SCANNER}),
        ("pandaplot/typed.py", {"tests/test_user.py", SCANNER}),
        ("pandaplot/unused.py", {SCANNER}),
        ("tests/helper.py", {"tests/test_helper.py"}),
        ("tests/test_a.py", {"tests/test_a.py"}),
        ("tests/sub/conftest.py", {"tests/sub/test_sub.py"}),
        ("tests/sub/golden/panel.txt", {"tests/sub/test_sub.py"}),
        ("scripts/icons/icon_bundle/render.py", {"tests/test_icons.py", "tests/scripts/icons/test_cli.py"}),
        ("scripts/icons/build_icon_bundle.py", {"tests/scripts/icons/test_cli.py"}),
        ("scripts/build_installer.py", {"tests/test_build_installer.py"}),
        ("THIRD_PARTY_NOTICES.md", {"tests/test_icon_bundle.py"}),
        ("pandaplot/examples/data.pplot", {"tests/examples/test_make.py", "tests/test_loader.py"}),
        # A generator script is also an ordinary module of the package.
        ("pandaplot/examples/make.py", {"tests/examples/test_make.py", "tests/test_loader.py", SCANNER}),
        ("scripts/release/target.py", {"tests/scripts/release/test_target.py"}),
        ("docs/index.md", {"tests/test_docs_site.py"}),
        ("mkdocs.yml", {"tests/test_docs_site.py"}),
        ("CHANGELOG.md", {"tests/scripts/release/test_changelog_section.py"}),
        ("RELEASING.md", {"tests/scripts/release/test_publish_workflow.py"}),
        ("README.md", set()),
    ],
)
def test_selection_by_changed_path(repo: Path, changed: str, expected: set[str]) -> None:
    _change(repo, changed)

    selection = _select(repo)

    assert selection.full_reason is None
    assert set(selection.files) == expected


@pytest.mark.parametrize(
    "changed",
    [
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        "tests/conftest.py",
        "tests/xdist_crash_safe.py",
        ".github/workflows/tests.yml",
        ".github/workflows/full_tests.yml",
        ".github/workflows/startup_tests.yml",
        ".github/workflows/release_installer.yml",
        "scripts/tests/run_affected.py",
        "pandaplot/style.qss",
        "pysidedeploy.spec",
        "setup.py",
        "scripts/orphan.py",
        "scripts/settings.json",
        "tests/orphan_helper.py",
    ],
)
def test_full_suite_triggers(repo: Path, changed: str) -> None:
    _write(repo, changed, "# changed\n")

    assert _select(repo).full_reason is not None


def test_a_file_that_does_not_parse_means_full_suite(repo: Path) -> None:
    _write(repo, "pandaplot/core.py", "def broken(:\n")

    assert "cannot parse pandaplot/core.py" in _select(repo).full_reason


def test_large_selection_becomes_the_full_suite(repo: Path) -> None:
    for path in PADDING:  # Most of the test files.
        _change(repo, path)

    assert "more than 60%" in _select(repo).full_reason


@pytest.mark.parametrize(
    ("deleted", "expected"),
    [
        # Still imported by name, through the re-export, and by the package.
        ("pandaplot/pkg/b.py", {"tests/test_b.py", "tests/test_pkg.py", "tests/test_child.py", SCANNER}),
        ("pandaplot/core.py", {"tests/test_a.py", "tests/test_pkg.py", "tests/test_string.py", "tests/test_helper.py", "tests/test_child.py", SCANNER}),
        ("tests/test_a.py", set()),
        ("tests/sub/conftest.py", {"tests/sub/test_sub.py"}),
    ],
)
def test_deleted_files(repo: Path, deleted: str, expected: set[str]) -> None:
    (repo / deleted).unlink()

    selection = _select(repo)

    assert selection.full_reason is None
    assert set(selection.files) == expected


def test_renamed_file_counts_as_delete_and_add(repo: Path) -> None:
    _git(repo, "mv", "pandaplot/lazy.py", "pandaplot/idle.py")

    changes = run_affected.changed_files(repo, "HEAD")

    assert sorted(changes) == [("A", "pandaplot/idle.py"), ("D", "pandaplot/lazy.py")]
    assert {"tests/test_user.py", "tests/sub/test_sub.py"} <= set(_select(repo).files)


def test_untracked_and_committed_changes_are_compared_with_the_merge_base(repo: Path) -> None:
    _git(repo, "branch", "start")
    _change(repo, "pandaplot/lazy.py")
    _git(repo, "commit", "-q", "-am", "change")
    _write(repo, "tests/test_new.py", _TEST)

    changes = run_affected.changed_files(repo, "start")

    assert sorted(changes) == [("A", "tests/test_new.py"), ("M", "pandaplot/lazy.py")]


def test_bad_base_is_an_error(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_affected.main(["--base", "no/such/ref"], root=repo) != 0
    assert "no/such/ref" in capsys.readouterr().err


def test_list_and_summary_explain_the_selection_without_running(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _change(repo, "pandaplot/typed.py")
    summary = repo.parent / f"{repo.name}-summary.md"

    assert run_affected.main(["--base", "HEAD", "--list", "--summary", str(summary)], root=repo) == 0

    out = capsys.readouterr().out
    assert "tests/test_user.py  (imports pandaplot/typed.py)" in out
    assert "- tests/test_user.py  (imports pandaplot/typed.py)" in summary.read_text(encoding="utf-8")


def _run(repo: Path, *args: str) -> tuple[int, set[str]]:
    """Run the selector for real under xdist and return the exit code and the files that had tests run."""
    report = repo.parent / f"{repo.name}-report.xml"
    report.unlink(missing_ok=True)
    code = run_affected.main(["--base", "HEAD", *args, "-n", "2", f"--junitxml={report}"], root=repo)
    if not report.exists():
        return code, set()
    return code, {f"{case.get('classname', '').replace('.', '/')}.py::{case.get('name')}" for case in ET.parse(report).iter("testcase")}


def test_smoke_union_runs_affected_files_and_smoke_tests_in_one_run(repo: Path) -> None:
    smoke = "import pytest\n\n\n@pytest.mark.smoke\ndef test_smoke():\n    pass\n\n\ndef test_other():\n    pass\n"
    _write(repo, "tests/pad/test_pad0.py", smoke)
    _git(repo, "commit", "-q", "-am", "smoke")

    assert _run(repo, "--smoke") == (0, {"tests/pad/test_pad0.py::test_smoke"})

    _write(repo, "tests/test_a.py", "def test_one():\n    pass\n\n\ndef test_two():\n    pass\n")
    assert _run(repo, "--smoke") == (0, {"tests/pad/test_pad0.py::test_smoke", "tests/test_a.py::test_one", "tests/test_a.py::test_two"})


def test_without_smoke_only_the_selection_runs_and_pytest_exit_code_is_returned(repo: Path) -> None:
    _write(repo, "tests/test_a.py", "def test_fails():\n    assert False\n")

    assert _run(repo) == (1, {"tests/test_a.py::test_fails"})


def test_nothing_affected_runs_nothing(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _change(repo, "README.md")

    assert _run(repo) == (0, set())
    assert "nothing to run" in capsys.readouterr().out


@pytest.mark.parametrize("extra", ["tests/test_a.py", "tests/sub", "tests/test_a.py::test_it", "."])
@pytest.mark.parametrize("mode", [["--smoke"], [], ["--list"]])
def test_a_path_argument_is_rejected_before_anything_runs(repo: Path, capsys: pytest.CaptureFixture[str], mode: list[str], extra: str) -> None:
    _change(repo, "pandaplot/typed.py")

    assert _run(repo, *mode, extra) == (2, set())

    captured = capsys.readouterr()
    assert "use `uv run pytest` directly" in captured.err
    assert "--option=value" in captured.err
    assert captured.out == ""


def test_option_values_are_not_taken_for_paths(repo: Path) -> None:
    _write(repo, "tests/test_a.py", "def test_one():\n    pass\n\n\ndef test_two():\n    pass\n")

    assert _run(repo, "-k", "one", "--rootdir=.") == (0, {"tests/test_a.py::test_one"})


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        ("tests/test_a.py", {"tests/test_a.py"}),
        ("tests/helper.py", {"tests/test_helper.py"}),
        ("tests/sub/conftest.py", {"tests/sub/test_sub.py"}),
        ("tests/sub/golden/panel.txt", None),
        ("pandaplot/typed.py", None),
    ],
)
def test_a_python_change_under_tests_also_runs_the_selector_test(repo: Path, changed: str, expected: set[str] | None) -> None:
    _write(repo, run_affected.SELECTOR_TEST, _TEST)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "guard")
    _change(repo, changed)

    files = set(_select(repo).files)

    if expected is None:
        assert run_affected.SELECTOR_TEST not in files
    else:
        assert files == expected | {run_affected.SELECTOR_TEST}


def test_a_listed_scanner_that_is_missing_means_full_suite(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_affected, "SOURCE_SCANNERS", (SCANNER, "tests/test_gone.py"))
    _change(repo, "pandaplot/typed.py")

    assert "tests/test_gone.py" in _select(repo).full_reason


def _scans_the_package(source: str) -> bool:
    """Return whether ``source`` globs the package or imports computed module names."""
    scanning_calls = {"rglob", "glob", "iterdir", "walk", "walk_packages", "iter_modules"}
    nodes = list(ast.walk(ast.parse(source)))
    package_names = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            package_names.update(a.asname or "pandaplot" for a in node.names if a.name.split(".")[0] == "pandaplot")
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "pandaplot":
            package_names.update(a.asname or a.name for a in node.names)

    def root_name(node: ast.expr) -> str | None:
        while isinstance(node, ast.Attribute):
            node = node.value
        return node.id if isinstance(node, ast.Name) else None

    names_package = any(
        (isinstance(node, ast.Constant) and node.value == "pandaplot")
        or (isinstance(node, ast.Attribute) and node.attr in {"__file__", "__path__"} and root_name(node) in package_names)
        for node in nodes
    )
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
        if name in {"import_module", "__import__"} and node.args and not isinstance(node.args[0], ast.Constant):
            return True
        pattern = node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) else None
        if name in {"glob", "rglob"} and isinstance(pattern, str) and Path(pattern).suffix not in {"", ".py", ".*"}:
            continue  # Looks for data files, not for source.
        if names_package and name in scanning_calls:
            return True
    return False


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('Path("pandaplot").rglob("*.py")', True),
        ('import pandaplot\nPath(pandaplot.__file__).parent.rglob("*.py")', True),
        ("import pandaplot as pp\nos.walk(os.path.dirname(pp.__file__))", True),
        ("from pandaplot import gui\npkgutil.walk_packages(gui.__path__)", True),
        ("importlib.import_module(name)", True),
        ('import pandaplot\ntmp_path.glob("*.json")', False),
        ('Path(__file__).parent.glob("*.json")', False),
        ('import pandaplot\nPath(pandaplot.__file__).parent.rglob("*.pplot")', False),
    ],
)
def test_scanning_tests_are_recognised(source: str, expected: bool) -> None:  # noqa: FBT001 (parametrized value)
    assert _scans_the_package(source) is expected


def test_every_source_scanning_test_is_listed() -> None:
    """A test that globs the package or imports computed names has no import edge to find it by."""
    flagged = {
        file.relative_to(REPO_ROOT).as_posix()
        for file in (REPO_ROOT / "tests").rglob("*.py")
        if file != Path(__file__).resolve() and _scans_the_package(file.read_text(encoding="utf-8"))
    }

    assert flagged <= set(run_affected.SOURCE_SCANNERS)


def _documents_read(source: str) -> set[str]:
    """Return the root ``*.md`` files and ``docs/`` when ``source`` builds a path to them outside a temporary directory."""
    documents = {file.name for file in REPO_ROOT.glob("*.md")} | {"docs"}
    read = set()
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and isinstance(node.right, ast.Constant)):
            continue
        if node.right.value in documents and not any(isinstance(name, ast.Name) and name.id.startswith("tmp") for name in ast.walk(node.left)):
            read.add("docs/" if node.right.value == "docs" else node.right.value)
    return read


def test_every_test_that_reads_documentation_is_listed() -> None:
    """A documentation change selects nothing unless the test that reads the file is listed."""
    found = {
        (document, file.relative_to(REPO_ROOT).as_posix())
        for file in (REPO_ROOT / "tests").rglob("*.py")
        if file != Path(__file__).resolve()
        for document in _documents_read(file.read_text(encoding="utf-8"))
    }

    assert ("docs/", "tests/test_docs_site.py") in found
    assert found <= set(run_affected.READ_BY_TESTS.items())


def test_the_import_roots_match_the_pytest_configuration() -> None:
    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert {f"{path}/" for path in config["tool"]["pytest"]["ini_options"]["pythonpath"]} == set(run_affected.IMPORT_ROOTS)


def test_the_files_named_by_the_rules_exist() -> None:
    named = [
        *run_affected.SOURCE_SCANNERS,
        *run_affected.PATH_LOADED_SCRIPTS,
        *run_affected.PATH_LOADED_SCRIPTS.values(),
        *run_affected.READ_BY_TESTS,
        *run_affected.READ_BY_TESTS.values(),
        run_affected.EXAMPLE_LOADER,
        run_affected.EXAMPLES_DIR,
    ]

    assert [path for path in named if not (REPO_ROOT / path).exists()] == []
