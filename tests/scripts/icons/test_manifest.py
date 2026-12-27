"""Tests for icon_bundle.manifest."""

import pytest
from icon_bundle.manifest import load_manifest

from tests.scripts.icons.conftest import write_manifest


def test_load_manifest_reads_sources_icons_and_overrides(tmp_path):
    path = write_manifest(tmp_path, icons='["folder", "mountains"]', overrides='mountains = "lucide:mountain"')

    manifest = load_manifest(path)

    assert manifest.weights == ("regular",)
    assert manifest.icons == ("folder", "mountains")
    assert manifest.sources["phosphor"].package == "@phosphor-icons/core"
    assert manifest.sources["lucide"].title == "Lucide"
    assert manifest.overrides == {"mountains": ("lucide", "mountain")}


def test_load_manifest_rejects_unknown_weight(tmp_path):
    with pytest.raises(ValueError, match="weight"):
        load_manifest(write_manifest(tmp_path, weights='["regular", "chunky"]'))


def test_load_manifest_rejects_duplicate_icons(tmp_path):
    with pytest.raises(ValueError, match="Duplicate"):
        load_manifest(write_manifest(tmp_path, icons='["folder", "folder"]'))


def test_load_manifest_rejects_override_for_unlisted_icon(tmp_path):
    with pytest.raises(ValueError, match="not listed"):
        load_manifest(write_manifest(tmp_path, overrides='mountains = "lucide:mountain"'))


def test_load_manifest_rejects_override_from_undeclared_source(tmp_path):
    path = write_manifest(tmp_path, icons='["mountains"]', overrides='mountains = "feather:mountain"')

    with pytest.raises(ValueError, match="feather"):
        load_manifest(path)


@pytest.mark.parametrize("licence", ["Apache-2.0", "mit", ""])
def test_load_manifest_refuses_a_source_whose_licence_is_not_supported(tmp_path, licence):
    with pytest.raises(ValueError, match="lucide.*only MIT and ISC sources are supported"):
        load_manifest(write_manifest(tmp_path, lucide_license=licence))


def test_load_manifest_names_the_missing_fields_of_a_source(tmp_path):
    path = write_manifest(tmp_path)
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(line for line in lines if not line.startswith(("integrity", "title"))), encoding="utf-8")

    with pytest.raises(ValueError, match="phosphor.*title, integrity"):
        load_manifest(path)


def test_load_manifest_rejects_a_source_without_a_layout(tmp_path):
    path = write_manifest(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace("[sources.lucide]", "[sources.carbon]"), encoding="utf-8")

    with pytest.raises(ValueError, match="No file layout.*carbon"):
        load_manifest(path)


def test_load_manifest_requires_the_default_source(tmp_path):
    path = tmp_path / "icon_manifest.toml"
    path.write_text("icons = []\n", encoding="utf-8")

    with pytest.raises(ValueError, match="phosphor.*must be declared"):
        load_manifest(path)


def test_load_manifest_rejects_an_invalid_icon_name(tmp_path):
    with pytest.raises(ValueError, match="Invalid icon name '../evil'"):
        load_manifest(write_manifest(tmp_path, icons='["../evil"]'))
