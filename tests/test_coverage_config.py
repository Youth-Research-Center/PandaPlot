"""The coverage settings CI's diff coverage relies on."""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _measured_files(root: Path, package: str) -> set[str]:
    """Run ``root/main.py`` under the repository's coverage settings and return the reported files."""
    # Leave out the settings pytest-cov hands to child processes of the outer run.
    env = {key: value for key, value in os.environ.items() if not key.startswith(("COV_", "COVERAGE_"))}
    coverage = [sys.executable, "-m", "coverage"]
    config = f"--rcfile={REPO_ROOT / 'pyproject.toml'}"
    for arguments in (["run", config, f"--source={package}", "main.py"], ["json", config, "-o", "report.json"]):
        subprocess.run([*coverage, *arguments], cwd=root, env=env, check=True, capture_output=True, timeout=60)
    report = json.loads((root / "report.json").read_text(encoding="utf-8"))
    return {Path(name).as_posix() for name in report["files"]}


def test_an_unimported_file_in_a_folder_without_init_is_reported(tmp_path: Path) -> None:
    """``pandaplot/gui/core`` has no ``__init__.py``; its untested files must still count as uncovered."""
    (tmp_path / "pkg" / "namespace").mkdir(parents=True)
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "namespace" / "untested.py").write_text("value = 1\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("import pkg\n", encoding="utf-8")

    assert "pkg/namespace/untested.py" in _measured_files(tmp_path, "pkg")


def test_the_example_generator_scripts_are_not_measured(tmp_path: Path) -> None:
    """They are not shipped and most are only run by hand, so a change to one must not fail diff coverage."""
    (tmp_path / "pandaplot" / "examples" / "topic").mkdir(parents=True)
    for path in ("__init__.py", "module.py", "examples/__init__.py", "examples/topic/create_topic.py"):
        (tmp_path / "pandaplot" / path).write_text("value = 1\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("import pandaplot\n", encoding="utf-8")

    assert _measured_files(tmp_path, "pandaplot") == {"pandaplot/__init__.py", "pandaplot/module.py"}
