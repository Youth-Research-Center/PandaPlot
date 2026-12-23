"""Tests for the platform-independent parts of scripts/build_windows_packages.py.

The packages themselves are built and installed by .github/workflows/windows_packages.yml.
"""

import importlib.util
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PIL import Image

_SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "build_windows_packages.py"
_NS = {"f": "http://schemas.microsoft.com/appx/manifest/foundation/windows10"}


@pytest.fixture
def packages(monkeypatch):
    spec = importlib.util.spec_from_file_location("build_windows_packages", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)  # dataclasses looks the module up by name
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("tag", "display", "numeric"),
    [("v1.2.3", "1.2.3", "1.2.3.0"), ("0.0.2", "0.0.2", "0.0.2.0"), ("v1.2.0-rc1", "1.2.0-rc1", "1.2.0.0")],
)
def test_version_forms(packages, tag: str, display: str, numeric: str) -> None:
    version = packages.ReleaseVersion.parse(tag)

    assert (version.display, version.numeric) == (display, numeric)


@pytest.mark.parametrize("tag", ["", "v1.2", "1.2.3.4", "latest", "v1.2.3 /DX", "v1.70000.0"])
def test_check_version_rejects_tags_windows_cannot_use(packages, tag: str, capsys) -> None:
    assert packages.main(["check-version", "--version", tag]) == 1
    assert "Error: Version" in capsys.readouterr().err


def test_prepare_app_dir_replaces_the_executable_of_an_earlier_build(packages, tmp_path: Path) -> None:
    (tmp_path / "app.exe").write_text("new")
    (tmp_path / "PandaPlot.exe").write_text("old")

    packages.prepare_app_dir(tmp_path)

    assert [path.name for path in tmp_path.iterdir()] == ["PandaPlot.exe"]
    assert (tmp_path / "PandaPlot.exe").read_text() == "new"


def test_missing_app_folder_is_reported(packages, tmp_path: Path, capsys) -> None:
    assert packages.main(["setup", "--version", "v1.0.0", "--app-dir", str(tmp_path)]) == 1
    assert "build_installer.py --standalone" in capsys.readouterr().err


def test_msix_requires_the_partner_center_identity(packages, tmp_path: Path, capsys) -> None:
    (tmp_path / "app.exe").touch()

    assert packages.main(["msix", "--version", "v1.0.0", "--app-dir", str(tmp_path), "--output-dir", str(tmp_path / "out")]) == 1
    assert "--identity-name" in capsys.readouterr().err


def test_manifest_holds_the_escaped_identity_and_version(packages) -> None:
    identity = packages.StoreIdentity("1234.PandaPlot", 'CN="A & B"', "A & B")

    root = ET.fromstring(packages.render_manifest(packages.ReleaseVersion.parse("v1.2.3"), identity).encode())

    element = root.find("f:Identity", _NS)
    assert element is not None
    assert (element.get("Name"), element.get("Publisher"), element.get("Version")) == ("1234.PandaPlot", 'CN="A & B"', "1.2.3.0")
    assert root.findtext("f:Properties/f:PublisherDisplayName", namespaces=_NS) == "A & B"


def test_store_package_rejects_major_version_zero(packages) -> None:
    with pytest.raises(packages.PackagingError, match="1.0.0 or newer"):
        packages.render_manifest(packages.ReleaseVersion.parse("v0.9.0"), packages.StoreIdentity("a", "CN=a", "a"))


def test_logos_named_in_the_manifest_are_written(packages, tmp_path: Path) -> None:
    packages.write_logos(tmp_path)

    manifest = (packages.PACKAGING_DIR / "AppxManifest.template.xml").read_text(encoding="utf-8")
    for name, size in packages.MSIX_LOGO_SIZES.items():
        assert f"Assets\\{name}" in manifest
        with Image.open(tmp_path / name) as logo:
            assert logo.size == (size, size)
