"""The publish workflow must stay gated, token-free and in step with RELEASING.md and release_target.py."""

import re
from pathlib import Path

import pytest
import release_target
import yaml

_ROOT = Path(__file__).resolve().parents[3]
_WORKFLOWS = _ROOT / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((_WORKFLOWS / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def publish() -> dict:
    return _load("publish_pypi.yml")


@pytest.mark.parametrize("name", ["package.yml", "publish_pypi.yml"])
def test_no_run_step_interpolates_the_event_or_the_inputs(name: str) -> None:
    for job in _load(name)["jobs"].values():
        for step in job.get("steps", []):
            assert "${{ github.event" not in step.get("run", ""), step
            assert "${{ inputs." not in step.get("run", ""), step


def test_only_the_publish_job_can_request_an_id_token_and_only_the_release_job_can_write(publish: dict) -> None:
    permissions = {job_id: job["permissions"] for job_id, job in publish["jobs"].items() if "permissions" in job}

    assert publish["permissions"] == {"contents": "read"}
    assert permissions == {"publish": {"id-token": "write"}, "github-release": {"contents": "write"}}


def test_publishing_waits_for_the_tests_and_the_smoke_tests(publish: dict) -> None:
    called = {job["uses"]: job_id for job_id, job in publish["jobs"].items() if "uses" in job}

    assert set(called) == {"./.github/workflows/tests.yml", "./.github/workflows/package.yml"}
    assert set(called.values()) <= set(publish["jobs"]["publish"]["needs"])
    for path in called:
        # PyYAML reads the bare key `on` as the boolean True.
        assert "workflow_call" in _load(Path(path).name)[True], path


def test_a_failed_check_leaves_the_decision_to_the_reviewer(publish: dict) -> None:
    jobs = publish["jobs"]

    assert jobs["publish"]["if"] == "${{ !cancelled() && needs.target.result == 'success' }}"
    assert jobs["publish"]["environment"]["name"]
    # The upload uses the artifact that package.yml uploads only after its build checks, so a failed build publishes nothing.
    download = jobs["publish"]["steps"][0]
    assert download["uses"].startswith("actions/download-artifact@")
    assert download["with"]["name"] == "dist"
    assert "continue-on-error" not in download
    build_steps = _load("package.yml")["jobs"]["build"]["steps"]
    assert build_steps[-1]["with"]["name"] == "dist"
    assert not any("if" in step or "continue-on-error" in step for step in build_steps)


@pytest.mark.parametrize("job_id", ["verify", "github-release"])
def test_the_jobs_after_publishing_run_only_when_it_succeeded(publish: dict, job_id: str) -> None:
    job = publish["jobs"][job_id]

    assert "publish" in job["needs"]
    assert "!cancelled()" in job["if"]
    assert "needs.publish.result == 'success'" in job["if"]


def test_only_a_tag_creates_a_github_release(publish: dict) -> None:
    assert "github.ref_type == 'tag'" in publish["jobs"]["github-release"]["if"]


def test_publishing_uses_a_trusted_publisher_without_a_password(publish: dict) -> None:
    (step,) = [step for step in publish["jobs"]["publish"]["steps"] if step.get("uses", "").startswith("pypa/gh-action-pypi-publish@")]

    assert "password" not in step["with"]


def test_the_guide_names_existing_files_and_the_workflow_s_environments(publish: dict) -> None:
    guide = (_ROOT / "RELEASING.md").read_text(encoding="utf-8")
    paths = set(re.findall(r"(?:\.github/workflows|scripts/[a-z]+)/[A-Za-z0-9_.-]+\.(?:yml|py)", guide))

    assert {".github/workflows/publish_pypi.yml", "scripts/release/release_target.py"} <= paths
    assert [path for path in paths if not (_ROOT / path).is_file()] == []
    assert publish["jobs"]["publish"]["environment"]["name"] == "${{ needs.target.outputs.repository }}"
    assert set(re.findall(r"^- \*\*`([a-z]+)`:\*\*", guide, flags=re.MULTILINE)) == set(release_target.INDEXES)
    assert "| Workflow name | `publish_pypi.yml` | `publish_pypi.yml` |" in guide
