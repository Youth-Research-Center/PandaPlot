"""The pull request gate and the installer release must not lose the conditions they exist for."""

from pathlib import Path

import yaml

_WORKFLOWS = Path(__file__).resolve().parents[3] / ".github" / "workflows"


def _jobs(name: str) -> dict:
    return yaml.safe_load((_WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"]


def test_the_gate_reports_on_every_pull_request_and_needs_every_other_job() -> None:
    jobs = _jobs("tests.yml")
    gate = jobs["required"]

    assert gate["name"] == "Required checks"
    # A skipped required check counts as passed, so the gate must run after a failed or skipped job too.
    assert gate["if"] == "${{ always() && github.event_name == 'pull_request' }}"
    assert set(gate["needs"]) == set(jobs) - {"required"}


def test_an_existing_tag_is_compared_with_the_commit_before_anything_is_tested_or_built() -> None:
    jobs = _jobs("release_installer.yml")
    (check,) = [step for step in jobs["validate"]["steps"] if "GITHUB_SHA" in step["run"]]

    assert check["if"] == "${{ !inputs.dry_run }}"
    assert jobs["tests"]["needs"] == "validate"
    assert "validate" in jobs["build"]["needs"]
    assert "needs.validate.result == 'success'" in jobs["build"]["if"]


def test_the_tag_is_checked_again_right_before_publishing() -> None:
    jobs = _jobs("release_installer.yml")
    (check,) = [step for step in jobs["validate"]["steps"] if "GITHUB_SHA" in step["run"]]

    assert jobs["release"]["steps"][-2] == check


def test_a_new_release_tag_is_created_on_the_tested_commit() -> None:
    (step,) = [step for step in _jobs("release_installer.yml")["release"]["steps"] if "gh release create" in step.get("run", "")]

    assert '--target "$GITHUB_SHA"' in step["run"]
