"""Tests for icon_bundle.cli and the build_icon_bundle.py launcher."""

import io
import json
import re
import subprocess
import sys
from urllib.error import URLError

import pytest
from icon_bundle import cli
from icon_bundle.cli import REPO_ROOT, main, run

from tests.scripts.icons.conftest import FOLDER_SVG, LUCIDE_TAR, PHOSPHOR_LICENSE, PHOSPHOR_TAR, fake_fetch, write_manifest

_LAUNCHER = REPO_ROOT / "scripts" / "icons" / "build_icon_bundle.py"


def test_run_writes_outputs_and_check_detects_drift(tmp_path):
    manifest_path = write_manifest(tmp_path)
    icons_dir = tmp_path / "icons"
    notices = tmp_path / "NOTICES.md"
    kwargs = {"icons_dir": icons_dir, "notices_path": notices, "fetch": fake_fetch}

    assert run(manifest_path, check=False, **kwargs) == 0
    assert (icons_dir / "icon_bundle.json").is_file()
    assert (icons_dir / "licenses" / "phosphor-LICENSE.txt").read_text(encoding="utf-8") == PHOSPHOR_LICENSE
    assert notices.is_file()
    assert run(manifest_path, check=True, **kwargs) == 0

    (icons_dir / "icon_bundle.json").write_text("{}", encoding="utf-8")
    assert run(manifest_path, check=True, **kwargs) == 1


def test_run_removes_licence_files_of_sources_no_longer_used(tmp_path):
    manifest_path = write_manifest(tmp_path)
    icons_dir = tmp_path / "icons"
    (icons_dir / "licenses").mkdir(parents=True)
    stale = icons_dir / "licenses" / "lucide-LICENSE.txt"
    stale.write_text("old", encoding="utf-8")
    kwargs = {"icons_dir": icons_dir, "notices_path": tmp_path / "N.md", "fetch": fake_fetch}

    assert run(manifest_path, check=True, **kwargs) == 1
    assert run(manifest_path, check=False, **kwargs) == 0

    assert not stale.exists()


def test_repo_root_resolves_to_the_repository_root():
    assert (REPO_ROOT / "pyproject.toml").is_file()
    assert (REPO_ROOT / "scripts" / "icons" / "icon_bundle").is_dir()


def test_launcher_runs_in_isolated_mode_without_the_script_directory_on_sys_path():
    result = subprocess.run(
        [sys.executable, "-I", str(_LAUNCHER), "--help"], capture_output=True, text=True, timeout=60, check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout
    assert "--check" in result.stdout


class FakeRegistry:
    """Serves the in-memory tarballs through the `urlopen` shape and records the requested URLs."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.error: Exception | None = None

    def __call__(self, url: str, *, timeout: float) -> io.BytesIO:
        self.urls.append(url)
        if self.error is not None:
            raise self.error
        return io.BytesIO(LUCIDE_TAR if "lucide" in url else PHOSPHOR_TAR)


@pytest.fixture
def registry():
    return FakeRegistry()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """Point the CLI at a throw-away manifest, icons directory, notices file and cache."""
    path = write_manifest(tmp_path, icons='["folder", "mountains"]', overrides='mountains = "lucide:mountain"')
    monkeypatch.setattr(cli, "MANIFEST_PATH", path)
    monkeypatch.setattr(cli, "ICONS_DIR", tmp_path / "icons")
    monkeypatch.setattr(cli, "NOTICES_PATH", tmp_path / "NOTICES.md")
    monkeypatch.setattr(cli, "DEFAULT_CACHE_DIR", tmp_path / "cache")
    return tmp_path


def _no_network(url: str, *, timeout: float) -> io.BytesIO:
    raise AssertionError(f"unexpected download of {url}")


def test_main_generates_the_files_and_check_reuses_the_cache(repo, registry, capsys):
    assert main([], opener=registry) == 0
    assert "Wrote 2 icons from 2 source(s)" in capsys.readouterr().out
    assert len(registry.urls) == 2

    assert main(["--check"], opener=registry) == 0
    assert main(["--check", "--cache-dir", str(repo / "other")], opener=registry) == 0
    assert len(registry.urls) == 4
    assert len(list((repo / "other").iterdir())) == 2


def test_main_check_names_every_file_that_is_out_of_date(repo, registry, capsys):
    main([], opener=registry)
    (repo / "NOTICES.md").write_text("old", encoding="utf-8")
    (repo / "icons" / "licenses" / "lucide-LICENSE.txt").unlink()
    capsys.readouterr()

    assert main(["--check"], opener=registry) == 1

    errors = capsys.readouterr().err
    assert "NOTICES.md" in errors and "lucide-LICENSE.txt" in errors
    assert "icon_bundle.json" not in errors
    assert (repo / "NOTICES.md").read_text(encoding="utf-8") == "old"


def test_main_reports_a_download_failure_without_a_traceback(repo, registry, capsys):
    registry.error = URLError("no route to host")

    assert main(["--check"], opener=registry) == 2
    assert "error: " in (errors := capsys.readouterr().err) and "no route to host" in errors


def test_main_reports_a_manifest_error_and_writes_nothing(repo, registry, capsys):
    write_manifest(repo, lucide_license="Apache-2.0")

    assert main([], opener=registry) == 2
    assert "only MIT and ISC sources are supported" in capsys.readouterr().err
    assert registry.urls == [] and not (repo / "icons").exists()


def test_main_offline_requires_check(repo):
    with pytest.raises(SystemExit) as exit_info:
        main(["--offline"], opener=_no_network)

    assert exit_info.value.code == 2


def test_offline_check_accepts_the_generated_files_without_a_download_or_cache(repo, registry, capsys):
    main([], opener=registry)

    assert main(["--check", "--offline", "--cache-dir", str(repo / "empty")], opener=_no_network) == 0
    assert capsys.readouterr().err == ""


def _edit_bundle(repo, edit):
    path = repo / "icons" / "icon_bundle.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    edit(data)
    path.write_text(cli.dump_bundle(data), encoding="utf-8")


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda data: data["icons"].pop("folder"), "icons.*missing: folder"),
        (lambda data: data["icons"].update(extra=data["icons"]["folder"]), "icons.*not in the manifest: extra"),
        (lambda data: data["icons"]["folder"].update(source="lucide"), "folder.*source"),
        (lambda data: data["icons"]["folder"]["weights"].update(bold=FOLDER_SVG), "folder.*weights"),
        (lambda data: data["icons"]["folder"]["weights"].update(regular=FOLDER_SVG), "folder.*regular.*not normalised"),
        (lambda data: data["icons"]["folder"]["weights"].update(regular="<html/>"), "folder.*not an SVG"),
        (lambda data: data["sources"]["phosphor"].update(version="0.0.1"), "sources"),
        (lambda data: data.update(schema_version=99), "schema_version"),
    ],
    ids=["missing", "extra", "source", "weights", "raw-svg", "not-svg", "version", "schema"],
)
def test_offline_check_finds_a_bundle_that_does_not_match_the_manifest(repo, registry, capsys, edit, message):
    main([], opener=registry)
    _edit_bundle(repo, edit)

    assert main(["--check", "--offline"], opener=_no_network) == 1

    assert capsys.readouterr().err != ""
    problems = "\n".join(cli.offline_problems(cli.MANIFEST_PATH, icons_dir=cli.ICONS_DIR, notices_path=cli.NOTICES_PATH))
    assert re.search(message, problems), problems


def test_offline_check_finds_stale_missing_and_hand_edited_files(repo, registry, capsys):
    main([], opener=registry)
    licenses = repo / "icons" / "licenses"
    (licenses / "feather-LICENSE.txt").write_text("old", encoding="utf-8")
    (licenses / "phosphor-LICENSE.txt").unlink()
    bundle = repo / "icons" / "icon_bundle.json"
    bundle.write_text(bundle.read_text(encoding="utf-8").rstrip(), encoding="utf-8")

    assert main(["--check", "--offline"], opener=_no_network) == 1

    errors = capsys.readouterr().err
    assert "feather-LICENSE.txt" in errors and "phosphor-LICENSE.txt" in errors and "icon_bundle.json" in errors


def test_offline_check_finds_outdated_notices(repo, registry, capsys):
    main([], opener=registry)
    (repo / "NOTICES.md").write_text("old", encoding="utf-8")

    assert main(["--check", "--offline"], opener=_no_network) == 1
    assert "NOTICES.md" in capsys.readouterr().err


def test_offline_check_reports_a_missing_bundle(repo, capsys):
    assert main(["--check", "--offline"], opener=_no_network) == 2
    assert "icon_bundle.json" in capsys.readouterr().err
