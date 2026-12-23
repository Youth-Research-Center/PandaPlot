"""The version comes from the installed distribution's metadata, or from pyproject.toml in a checkout that is not installed."""

import tomllib
from email.message import Message
from importlib.metadata import PackageNotFoundError
from pathlib import Path

import pytest

from pandaplot import app, version

_PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _not_installed(name: str) -> Message:
    raise PackageNotFoundError(name)


def test_the_version_and_description_come_from_the_installed_metadata(monkeypatch, tmp_path):
    installed = Message()
    installed["Version"] = "9.8.7"
    installed["Summary"] = "Installed summary."
    monkeypatch.setattr(version, "metadata", lambda name: {"pandaplot": installed}[name])

    assert version._load_project_metadata(tmp_path / "missing.toml") == ("9.8.7", "Installed summary.")


def test_a_checkout_that_is_not_installed_reads_pyproject(monkeypatch):
    monkeypatch.setattr(version, "metadata", _not_installed)
    project = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))["project"]

    assert version._load_project_metadata() == (project["version"], project["description"])


@pytest.mark.parametrize("content", [None, "not toml [", "[tool.other]\n"])
def test_without_metadata_and_a_usable_pyproject_the_version_is_unknown(monkeypatch, tmp_path, content):
    monkeypatch.setattr(version, "metadata", _not_installed)
    pyproject = tmp_path / "pyproject.toml"
    if content is not None:
        pyproject.write_text(content, encoding="utf-8")

    assert version._load_project_metadata(pyproject) == (version.FALLBACK_VERSION, version.FALLBACK_DESCRIPTION)


def test_the_version_option_prints_the_version_without_starting_the_application(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["pandaplot", "--version"])
    monkeypatch.setattr(app, "build_app_context", lambda: pytest.fail("the application was started"))

    with pytest.raises(SystemExit) as exit_info:
        app.main()

    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"PandaPlot {version.__version__}"


def test_qt_options_are_left_for_qt():
    app._parse_args(["-platform", "offscreen", "-style", "fusion"])
