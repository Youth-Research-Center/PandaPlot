"""Check the files that ``uv build`` made: one wheel and one sdist, named with the project's version, with the expected contents.

Prints ``version=<version>``, which package.yml appends to ``GITHUB_OUTPUT``. Standard library only::

    python scripts/release/check_distributions.py dist
"""

from __future__ import annotations

import sys
import tarfile
import zipfile
from collections.abc import Collection
from pathlib import Path

from release_target import read_version

_REPO_ROOT = Path(__file__).resolve().parents[2]

REQUIRED_FILES = (
    "pandaplot/app.py",
    "pandaplot/examples/basic_statistics/basic_statistics.pplot",
    "pandaplot/examples/curve_fitting/curve_fitting_examples.pplot",
    "pandaplot/examples/damped_pendulum/pendulum_simulation.pplot",
    "pandaplot/examples/functions/Functions.pplot",
    "pandaplot/examples/sample_project/sample_project.pplot",
    "pandaplot/examples/smoothing_derivatives/smoothing_derivatives.pplot",
    "pandaplot/gui/resources/icons/app_icon.png",
    "pandaplot/gui/resources/icons/icon_bundle.json",
    "pandaplot/gui/resources/icons/licenses/phosphor-LICENSE.txt",
)
SDIST_ROOT_FILES = frozenset({".gitignore", "CHANGELOG.md", "LICENSE", "PKG-INFO", "README.md", "THIRD_PARTY_NOTICES.md", "pyproject.toml"})


def content_problems(names: Collection[str], *, allowed_root_files: Collection[str] = ()) -> list[str]:
    """Return what is wrong with the files of a distribution.

    Args:
        names: The paths of the files, relative to the root of the wheel or the sdist.
        allowed_root_files: Files allowed next to the ``pandaplot`` package.

    Returns:
        One message per missing or unexpected file; empty when the contents are right.
    """
    problems = [f"{name} is missing" for name in REQUIRED_FILES if name not in names]
    for name in sorted(names):
        in_metadata = name.split("/", 1)[0].endswith(".dist-info")
        if not (name.startswith("pandaplot/") or in_metadata or name in allowed_root_files):
            problems.append(f"{name} is unexpected")
        elif name.startswith("pandaplot/examples/") and not name.endswith(".pplot"):
            problems.append(f"{name} is unexpected: only example projects are shipped")
    return problems


def check(dist: Path, version: str) -> list[str]:
    """Return what is wrong with the distributions in a folder.

    Args:
        dist: The folder that ``uv build`` wrote.
        version: The version in pyproject.toml.

    Returns:
        One message per problem; empty when the distributions are right.
    """
    wheel = dist / f"pandaplot-{version}-py3-none-any.whl"
    sdist = dist / f"pandaplot-{version}.tar.gz"
    # uv writes a .gitignore of its own next to the distributions.
    found = {path.name for path in dist.iterdir()} - {".gitignore"}
    if found != {wheel.name, sdist.name}:
        return [f"{dist} must hold exactly {wheel.name} and {sdist.name}, found: {', '.join(sorted(found)) or 'nothing'}"]
    with zipfile.ZipFile(wheel) as archive:
        problems = [f"wheel: {problem}" for problem in content_problems(archive.namelist())]
    with tarfile.open(sdist) as archive:
        names = {member.name.split("/", 1)[1] for member in archive.getmembers() if member.isfile()}
    return problems + [f"sdist: {problem}" for problem in content_problems(names, allowed_root_files=SDIST_ROOT_FILES)]


def main(argv: list[str]) -> int:
    """Check the distributions in the folder ``argv[0]``. Returns the exit code."""
    if len(argv) != 1:
        print("usage: check_distributions.py DIST", file=sys.stderr)
        return 2
    version = read_version(_REPO_ROOT / "pyproject.toml")
    problems = check(Path(argv[0]), version)
    for problem in problems:
        print(f"::error::{problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"version={version}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
