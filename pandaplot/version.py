"""Application version and metadata, with ``[project]`` in pyproject.toml as the single source.

Read from the metadata of the installed ``pandaplot`` distribution (a wheel, the
editable install ``uv sync`` makes, or an installer build that includes it), and
from pyproject.toml itself when running from a checkout that is not installed.
"""

import tomllib
from importlib.metadata import PackageNotFoundError, metadata
from pathlib import Path

FALLBACK_VERSION = "0+unknown"
FALLBACK_DESCRIPTION = (
    "PandaPlot is an educational scientific visualization and analysis application "
    "built with Python. The project is open source and welcomes contributions."
)
_PYPROJECT_PATH = Path(__file__).resolve().parent.parent / "pyproject.toml"


def _load_project_metadata(pyproject_path: Path = _PYPROJECT_PATH) -> tuple[str, str]:
    """Return the application's version and description.

    Args:
        pyproject_path: The file to read when the distribution is not installed.

    Returns:
        The version and the description; the fallback constants when neither source is available.
    """
    try:
        installed = metadata("pandaplot")
        return installed["Version"], installed["Summary"]
    except PackageNotFoundError:
        pass
    try:
        with open(pyproject_path, "rb") as f:
            project = tomllib.load(f)["project"]
        return project["version"], project["description"]
    except (OSError, tomllib.TOMLDecodeError, KeyError):
        return FALLBACK_VERSION, FALLBACK_DESCRIPTION


__version__, __description__ = _load_project_metadata()
__app_name__ = "PandaPlot"
