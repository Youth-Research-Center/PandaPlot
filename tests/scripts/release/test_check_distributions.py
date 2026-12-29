import io
import tarfile
import zipfile
from pathlib import Path

import check_distributions
import pytest

_WHEEL_FILES = [*check_distributions.REQUIRED_FILES, "pandaplot-1.2.0.dist-info/METADATA"]
_SDIST_FILES = [*check_distributions.REQUIRED_FILES, *check_distributions.SDIST_ROOT_FILES]


def _write_distributions(dist: Path, *, wheel_files: list[str], sdist_files: list[str]) -> None:
    with zipfile.ZipFile(dist / "pandaplot-1.2.0-py3-none-any.whl", "w") as archive:
        for name in wheel_files:
            archive.writestr(name, "")
    with tarfile.open(dist / "pandaplot-1.2.0.tar.gz", "w:gz") as archive:
        for name in sdist_files:
            archive.addfile(tarfile.TarInfo(f"pandaplot-1.2.0/{name}"), io.BytesIO())


def test_complete_distributions_pass(tmp_path: Path) -> None:
    _write_distributions(tmp_path, wheel_files=_WHEEL_FILES, sdist_files=_SDIST_FILES)
    (tmp_path / ".gitignore").write_text("*", encoding="utf-8")

    assert check_distributions.check(tmp_path, "1.2.0") == []


def test_a_missing_example_and_a_stray_file_are_reported_for_the_right_distribution(tmp_path: Path) -> None:
    example = "pandaplot/examples/functions/Functions.pplot"
    _write_distributions(
        tmp_path, wheel_files=[name for name in _WHEEL_FILES if name != example], sdist_files=[*_SDIST_FILES, "tests/conftest.py"]
    )

    assert check_distributions.check(tmp_path, "1.2.0") == [f"wheel: {example} is missing", "sdist: tests/conftest.py is unexpected"]


@pytest.mark.parametrize("name", ["tests/test_a.py", "pandaplot_storybook/app.py", "README.md", "pandaplot/examples/functions/create.py"])
def test_files_that_do_not_belong_in_a_wheel_are_reported(name: str) -> None:
    (problem,) = check_distributions.content_problems([*_WHEEL_FILES, name])

    assert problem.startswith(f"{name} is unexpected")


def test_distributions_of_another_version_are_rejected(tmp_path: Path) -> None:
    _write_distributions(tmp_path, wheel_files=_WHEEL_FILES, sdist_files=_SDIST_FILES)

    (problem,) = check_distributions.check(tmp_path, "1.3.0")

    assert "pandaplot-1.3.0-py3-none-any.whl" in problem
    assert "pandaplot-1.2.0-py3-none-any.whl" in problem
