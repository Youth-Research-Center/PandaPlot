"""Run the tests affected by the changes since a base ref. See ``docs/design/test-tiers.md``.

Usage: ``run_affected.py [--base REF] [--list] [--smoke] [--summary FILE] [pytest args...]``

The selection comes from a static import graph. Whenever it cannot be trusted (a file
that does not parse, a path without a rule) the full suite runs, and a git failure is an
error: the script must never silently select too little.
"""

import argparse
import ast
import os
import re
import subprocess
import sys
import tempfile
import warnings
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path, PurePosixPath

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SELECTOR_DIR = Path(__file__).resolve().parent

GRAPH_ROOTS = ("pandaplot", "tests", "scripts")
# Directories that are on ``sys.path`` themselves (``pythonpath`` in pyproject.toml).
IMPORT_ROOTS = ("scripts/icons/", "scripts/release/", "scripts/smoke/")
MAX_SELECTED_SHARE = 0.6

FULL_SUITE_FILES = frozenset({
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "tests/conftest.py",
    "tests/xdist_crash_safe.py",
    ".github/workflows/tests.yml",
    ".github/workflows/full_tests.yml",
    ".github/workflows/startup_tests.yml",
})

# Tests that scan the source tree or build module names at run time, so no import edge leads to them.
# ``tests/scripts/test_run_affected.py`` fails when a scanning test is missing here.
SOURCE_SCANNERS = (
    "tests/gui/common/test_combo_box_style.py",
    "tests/gui/common/test_number_input.py",
    "tests/gui/sidebar/test_panel_titles.py",
    "tests/services/help/test_catalog_integrity.py",
)

# Scripts that tests load or run by path instead of importing: path prefix -> test file.
PATH_LOADED_SCRIPTS = {
    "scripts/build_installer.py": "tests/test_build_installer.py",
    "scripts/icons/build_icon_bundle.py": "tests/scripts/icons/test_cli.py",
    "scripts/icons/icon_bundle/": "tests/scripts/icons/test_cli.py",
}

# Documentation that a test reads: path or directory prefix -> test file.
READ_BY_TESTS = {
    "THIRD_PARTY_NOTICES.md": "tests/test_icon_bundle.py",
    "CHANGELOG.md": "tests/scripts/release/test_changelog_section.py",
    "RELEASING.md": "tests/scripts/release/test_publish_workflow.py",
    "mkdocs.yml": "tests/test_docs_site.py",
    "docs/": "tests/test_docs_site.py",
}

# Checks the lists above against the files under ``tests/``, so it runs with every Python change there.
SELECTOR_TEST = "tests/scripts/test_run_affected.py"

EXAMPLES_DIR = "pandaplot/examples/"
EXAMPLE_LOADER = "pandaplot/utils/examples.py"
_MODULE_IN_STRING = re.compile(r"\bpandaplot(?:\.\w+)+")


class SelectorError(Exception):
    """The changed files cannot be determined."""


class GraphError(Exception):
    """The import graph cannot be built, so no selection can be trusted."""


@dataclass(frozen=True)
class Selection:
    """What to run.

    Attributes:
        files: Selected test files (repo-relative, posix), each with the reason it was picked.
        total: Number of test files in the repository.
        full_reason: Set when the full suite has to run instead of ``files``.
    """

    files: dict[str, str] = field(default_factory=dict)
    total: int = 0
    full_reason: str | None = None


def is_test_file(path: str) -> bool:
    """Return whether the repo-relative ``path`` is a test module pytest collects."""
    name = PurePosixPath(path).name
    return path.startswith("tests/") and name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _mapped_tests(path: str, table: dict[str, str]) -> list[str]:
    """Return the tests ``table`` maps ``path`` to; a key that ends with ``/`` covers the directory."""
    return [test for prefix, test in table.items() if path == prefix or (prefix.endswith("/") and path.startswith(prefix))]


def _module_names(path: str) -> list[str]:
    """Return the dotted names ``path`` can be imported as, the preferred one first."""
    names = []
    for root in (*IMPORT_ROOTS, ""):
        if path.startswith(root):
            parts = list(PurePosixPath(path[len(root) :]).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            names.append(".".join(parts))
    return names


class ImportGraph:
    """Static import graph over the Python files under ``GRAPH_ROOTS``.

    A dependency is either full (the file and whatever it depends on) or file-only, which is
    how parent packages are treated so that re-exporting ``__init__`` files do not become hubs.
    """

    def __init__(self, root: Path, *, deleted: Iterable[str] = ()) -> None:
        """Parse the files and resolve their imports.

        Args:
            root: Repository root.
            deleted: Deleted Python files. They stay in the graph as empty modules, so that
                whatever still imports them is found.

        Raises:
            GraphError: If a file cannot be read or parsed.
        """
        self._trees: dict[str, ast.Module] = {}
        for top in GRAPH_ROOTS:
            for file in sorted((root / top).rglob("*.py")):
                if file.is_file():
                    path = file.relative_to(root).as_posix()
                    self._trees[path] = self._parse(file, path)
        for path in deleted:
            if path.endswith(".py") and path.split("/")[0] in GRAPH_ROOTS:
                self._trees.setdefault(path, ast.Module(body=[], type_ignores=[]))

        self._modules = {name: path for path in self._trees for name in _module_names(path)}
        self.test_files = sorted(path for path in self._trees if is_test_file(path) and (root / path).is_file())
        self._full_importers: defaultdict[str, set[str]] = defaultdict(set)
        self._file_importers: defaultdict[str, set[str]] = defaultdict(set)
        for path in self._trees:
            for target, is_full in self._dependencies(path):
                if target != path:
                    (self._full_importers if is_full else self._file_importers)[target].add(path)

    @staticmethod
    def _parse(file: Path, path: str) -> ast.Module:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                return ast.parse(file.read_bytes(), filename=path)
        except (OSError, SyntaxError, ValueError) as error:
            raise GraphError(f"cannot parse {path}: {error}") from error

    def dependents(self, path: str) -> set[str]:
        """Return the test files that depend on ``path``, including ``path`` itself if it is one."""
        seen = {path} | self._file_importers.get(path, set())
        pending = list(seen)
        while pending:
            for importer in self._full_importers.get(pending.pop(), ()):
                if importer not in seen:
                    seen.add(importer)
                    pending.append(importer)
        return seen.intersection(self.test_files)

    def _dependencies(self, path: str) -> Iterator[tuple[str, bool]]:
        """Yield ``(target, is_full)`` for everything ``path`` depends on directly."""
        tree = self._trees[path]
        imports = list(self._imports(tree, path))
        if path.startswith("tests/"):
            for string in self._strings(tree):
                imports.extend(self._string_imports(string, path))
        for module, name in imports:
            yield from self._resolve(module, name, set())

        if path in self.test_files:
            # pytest imports these before the test module, without an import statement in it.
            for directory in PurePosixPath(path).parents:
                for implicit in (f"{directory}/conftest.py", f"{directory}/__init__.py"):
                    if implicit in self._trees:
                        yield implicit, True

    def _imports(self, tree: ast.Module, path: str) -> Iterator[tuple[str, str | None]]:
        """Yield ``(module, imported name or None)`` for every import statement, at any depth."""
        parts = _module_names(path)[0].split(".")
        package = parts if path.endswith("__init__.py") else parts[:-1]
        # pytest and ``python script.py`` put the file's directory on ``sys.path``.
        sibling = ".".join(package) if path.startswith(("tests/", "scripts/")) else ""
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield self._absolute(alias.name, sibling), None
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = package[: len(package) - node.level + 1]
                    module = ".".join([*base, node.module] if node.module else base)
                else:
                    module = self._absolute(node.module or "", sibling)
                for alias in node.names:
                    yield module, alias.name

    def _absolute(self, module: str, sibling: str) -> str:
        """Return ``module``, or its sibling-directory name if only that one exists."""
        local = f"{sibling}.{module}"
        return local if sibling and module not in self._modules and local in self._modules else module

    @staticmethod
    def _strings(tree: ast.Module) -> Iterator[str]:
        """Yield the string constants of ``tree`` except docstrings and other bare strings."""
        bare = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in bare:
                yield node.value

    def _string_imports(self, string: str, path: str) -> Iterator[tuple[str, str | None]]:
        """Yield the imports a string implies: dotted ``pandaplot`` names and code for a child process."""
        for match in _MODULE_IN_STRING.finditer(string):
            parts = match.group().split(".")
            length = len(parts)
            while length > 1 and ".".join(parts[:length]) not in self._modules:
                length -= 1
            yield ".".join(parts[:length]), parts[length] if length < len(parts) else None
        if "import" in string and "pandaplot" in string:
            try:
                code = ast.parse(string)
            except (SyntaxError, ValueError):
                return  # Prose, not code; the dotted names above still count.
            yield from self._imports(code, path)

    def _resolve(self, module: str, name: str | None, visited: set[tuple[str, str | None]]) -> Iterator[tuple[str, bool]]:
        """Yield the dependencies of ``import module`` or ``from module import name``."""
        if (module, name) in visited:
            return
        visited.add((module, name))
        parts = module.split(".")
        for length in range(1, len(parts)):
            parent = self._modules.get(".".join(parts[:length]))
            if parent:
                yield parent, False

        path = self._modules.get(module)
        submodule = self._modules.get(f"{module}.{name}")
        if submodule:
            yield submodule, True
        if path is None:
            if not submodule:
                # Unknown module: depend on the closest package that does exist.
                prefix = next((p for n in range(len(parts) - 1, 0, -1) if (p := self._modules.get(".".join(parts[:n])))), None)
                if prefix:
                    yield prefix, True
            return

        re_exports: list[tuple[str, str]] = []
        if name and name != "*" and path.endswith("__init__.py"):
            for node in ast.walk(self._trees[path]):
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if (alias.asname or alias.name) == name:
                            package = module.split(".")
                            base = package[: len(package) - node.level + 1] if node.level else []
                            source = ".".join([*base, node.module] if node.module else base)
                            re_exports.append((source, alias.name))
        if re_exports or submodule:
            yield path, False
            for source, original in re_exports:
                yield from self._resolve(source, original, visited)
        else:
            yield path, True


class Selector:
    """Apply the path rules of the design document to a list of changes."""

    def __init__(self, root: Path, changes: list[tuple[str, str]]) -> None:
        """Store the changes.

        Args:
            root: Repository root.
            changes: ``(git status letter, repo-relative posix path)`` per changed file.
        """
        self.root = root
        self.changes = changes
        self.files: dict[str, str] = {}

    @cached_property
    def graph(self) -> ImportGraph:
        """The import graph, built when a rule first needs it."""
        return ImportGraph(self.root, deleted=[path for status, path in self.changes if status == "D"])

    def select(self) -> Selection:
        """Return the selection for all changes."""
        try:
            for _, path in self.changes:
                reason = self._add(path)
                if reason:
                    return Selection(total=len(self.graph.test_files), full_reason=reason)
            total = len(self.graph.test_files)
        except GraphError as error:
            return Selection(full_reason=str(error))
        if len(self.files) > MAX_SELECTED_SHARE * total:
            reason = f"{len(self.files)} of {total} test files are affected (more than {MAX_SELECTED_SHARE:.0%})"
            return Selection(total=total, full_reason=reason)
        return Selection(files=dict(sorted(self.files.items())), total=total)

    def _pick(self, tests: Iterable[str], reason: str) -> None:
        for test in tests:
            self.files.setdefault(test, reason)

    def _under(self, directory: str) -> list[str]:
        return [test for test in self.graph.test_files if test.startswith(f"{directory}/")]

    def _add(self, path: str) -> str | None:
        """Select the tests for one changed file.

        Returns:
            Why the full suite is needed, or None.
        """
        pure = PurePosixPath(path)
        top = pure.parts[0]
        is_python = pure.suffix == ".py"
        is_example = path.startswith(EXAMPLES_DIR)
        if path in FULL_SUITE_FILES or path.startswith("scripts/tests/") or (top == "pandaplot" and not is_python and not is_example):
            return f"{path} changed"
        documents = _mapped_tests(path, READ_BY_TESTS)
        if documents:
            return self._add_mapped(path, documents[0])
        if is_example:
            reason = self._add_example(path)
            if reason or not is_python:
                return reason
        if top == "tests":
            return self._add_test_tree(path)
        if top == "pandaplot_storybook" or (pure.suffix == ".md" and top != "pandaplot"):
            return None
        if is_python and top == "pandaplot":
            self._pick(self.graph.dependents(path), f"imports {path}")
            for test in SOURCE_SCANNERS:
                reason = self._add_mapped(path, test, "scans the source tree")
                if reason:
                    return reason
            return None
        if is_python and top == "scripts":
            tests = self.graph.dependents(path)
            self._pick(tests, f"imports {path}")
            mapped = _mapped_tests(path, PATH_LOADED_SCRIPTS)
            for test in mapped:
                reason = self._add_mapped(path, test)
                if reason:
                    return reason
            return None if tests or mapped else f"no test is known to cover {path}"
        return f"no rule for {path}"

    def _add_mapped(self, path: str, test: str, why: str | None = None) -> str | None:
        if test not in self.graph.test_files:
            return f"{test}, which covers {path}, does not exist"
        self._pick([test], why or f"reads or loads {path}")
        return None

    def _add_example(self, path: str) -> str | None:
        example_tests = self._under("tests/examples")
        if not example_tests or not (self.root / EXAMPLE_LOADER).is_file():
            return f"{path} changed, and tests/examples or {EXAMPLE_LOADER} is missing"
        self._pick(example_tests, f"{path} changed")
        self._pick(self.graph.dependents(EXAMPLE_LOADER), f"loads the examples ({path} changed)")
        return None

    def _add_test_tree(self, path: str) -> str | None:
        pure = PurePosixPath(path)
        if pure.suffix == ".py" and SELECTOR_TEST in self.graph.test_files:
            self._pick([SELECTOR_TEST], f"checks the selector's lists ({path} changed)")
        if is_test_file(path):
            # A deleted test file has nothing to run, but others may still import it.
            self._pick([path] if path in self.graph.test_files else [], "changed")
            self._pick(self.graph.dependents(path), f"imports {path}")
        elif pure.name == "conftest.py":
            self._pick(self._under(str(pure.parent)), f"under {path}")
            self._pick(self.graph.dependents(path), f"imports {path}")
        elif pure.suffix == ".py":
            tests = self.graph.dependents(path)
            if not tests:
                return f"no test is known to import {path}"
            self._pick(tests, f"imports {path}")
        else:
            for directory in pure.parents:
                tests = self._under(str(directory))
                if tests:
                    self._pick(tests, f"next to {path}")
                    break
        return None


def _git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True)
    except OSError as error:
        raise SelectorError(f"cannot run git: {error}") from error
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode(errors="replace").strip() or f"exit code {error.returncode}"
        raise SelectorError(f"git {' '.join(args)} failed: {detail}") from error
    return result.stdout.decode("utf-8", errors="surrogateescape")


def changed_files(root: Path, base: str) -> list[tuple[str, str]]:
    """List what differs between the merge base with ``base`` and the working tree.

    Args:
        root: Repository root.
        base: Git ref to compare with.

    Returns:
        ``(status letter, path)`` pairs, including untracked files; a rename is a delete and an add.

    Raises:
        SelectorError: If git fails, for example because ``base`` does not exist.
    """
    merge_base = _git(root, "merge-base", base, "HEAD").strip()
    fields = _git(root, "diff", "--name-status", "--no-renames", "-z", merge_base, "--").split("\0")
    changes = list(zip(fields[0::2], fields[1::2], strict=False))
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
    return changes + [("A", path) for path in untracked if path]


def _names_a_path(argument: str, root: Path) -> bool:
    """Return whether a pytest argument is an existing file or directory, with or without ``::node``."""
    if argument.startswith("-"):
        return False
    path = argument.split("::", 1)[0]
    # Relative to ``root``, where pytest runs, and to the directory the user typed it in.
    return bool(path) and (os.path.exists(os.path.join(root, path)) or os.path.exists(path))


def describe(selection: Selection, *, smoke: bool) -> list[str]:
    """Return the report lines for ``selection``: a headline, then one line per selected file."""
    if selection.full_reason:
        return [f"Full suite: {selection.full_reason}"]
    headline = f"{len(selection.files)} of {selection.total} test files affected"
    if smoke:
        headline += ", plus the smoke tier"
    return [headline, *(f"{path}  ({reason})" for path, reason in selection.files.items())]


def run_pytest(root: Path, selection: Selection, pytest_args: list[str], *, smoke: bool) -> int:
    """Run the selection in one pytest process.

    Args:
        root: Repository root, used as the working directory.
        selection: What to run.
        pytest_args: Extra arguments, passed on unchanged.
        smoke: Also run the ``smoke``-marked tests of unselected files.

    Returns:
        Pytest's exit code, or 0 when there is nothing to run.
    """
    command = [sys.executable, "-m", "pytest"]
    if selection.full_reason:
        return subprocess.run([*command, *pytest_args], cwd=root, check=False).returncode
    if not smoke:
        if not selection.files:
            print("No tests are affected; nothing to run.")
            return 0
        code = subprocess.run([*command, *selection.files, *pytest_args], cwd=root, check=False).returncode
        if code == pytest.ExitCode.NO_TESTS_COLLECTED:
            print("No tests ran: the affected files may hold only tests that are deselected by default (startup).")
        return code

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SELECTOR_DIR), env.get("PYTHONPATH")]))
    with tempfile.TemporaryDirectory() as temp:
        listing = Path(temp) / "affected.txt"
        listing.write_text("".join(f"{path}\n" for path in selection.files), encoding="utf-8")
        command += ["-p", "smoke_union", f"--smoke-union={listing}", *pytest_args]
        return subprocess.run(command, cwd=root, env=env, check=False).returncode


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    """Run the command line.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.
        root: Repository root.

    Returns:
        The process exit code.
    """
    parser = argparse.ArgumentParser(
        description="Run the tests affected by the changes since a base ref. Other arguments go to pytest.", allow_abbrev=False
    )
    parser.add_argument("--base", default="origin/main", help="ref to compare with (default: origin/main)")
    parser.add_argument("--list", action="store_true", help="print the selected files with reasons and run nothing")
    parser.add_argument("--smoke", action="store_true", help="also run the smoke-marked tests")
    parser.add_argument("--summary", type=Path, help="append the selection to this file as Markdown")
    options, pytest_args = parser.parse_known_args(argv)
    for argument in pytest_args:
        if _names_a_path(argument, root):
            print(
                f"run_affected: error: {argument!r} is a path, which would replace or widen the selection. "
                "To run chosen tests, use `uv run pytest` directly. If it is the value of an option, write `--option=value`.",
                file=sys.stderr,
            )
            return 2

    try:
        changes = changed_files(root, options.base)
    except SelectorError as error:
        print(f"run_affected: error: {error}", file=sys.stderr)
        return 1
    selection = Selector(root, changes).select()

    headline, *files = describe(selection, smoke=options.smoke)
    if options.summary:
        with options.summary.open("a", encoding="utf-8") as summary:
            summary.write("\n".join(["### Affected tests", "", headline, "", *(f"- {line}" for line in files), ""]))
    print("\n".join([headline, *files] if options.list else [headline]), flush=True)
    if options.list:
        return 0
    return run_pytest(root, selection, pytest_args, smoke=options.smoke)


if __name__ == "__main__":
    sys.exit(main())
