# Releasing PandaPlot

This guide is for a maintainer who has never released the project. A release has two parts: the Python package on PyPI and the
installers on the GitHub release page. They are made by these GitHub Actions workflows:

- `.github/workflows/tests.yml` runs the full test suite and the startup tests on the released commit;
- `.github/workflows/package.yml` builds the wheel and the sdist, checks their contents and smoke tests them;
- `.github/workflows/publish_pypi.yml` calls both, waits for a reviewer's approval, publishes the distributions with a PyPI trusted
  publisher (no token), installs the published files on Linux, Windows and macOS, runs `scripts/smoke/smoke_check.py` on them, and for
  a tag creates the GitHub release;
- `.github/workflows/release_installer.yml` (**Build Release Installer**) is started by hand after that. It runs the same tests first,
  refuses a tag that points at another commit, builds the installers and adds them and their checksums to the GitHub release.

The version is written in one place, `version` in `pyproject.toml`; the About dialog and `pandaplot --version` read it from there. Both
workflows refuse a tag that is not `v` plus that version.

Which index a run publishes to is decided by `scripts/release/release_target.py`:

| Trigger | Publishes to | GitHub environment |
| --- | --- | --- |
| Actions → Publish to PyPI → Run workflow (a manual run, on any ref) | TestPyPI | `testpypi` |
| Pushing a tag `v*` | PyPI | `pypi` |

For a tag, the script fails the run unless the tag is `v` plus the version in `pyproject.toml` (`v0.1.0rc1` for `0.1.0rc1`) and the
tagged commit is on `main` or a `release/*` branch. The message names both values.

A release candidate goes to both indexes: first to TestPyPI as a dry run, then to PyPI by its tag, which claims the name and exercises
the whole PyPI path. pip ignores a pre-release unless asked (`--pre`), so a candidate on PyPI does not reach users by accident. A final
release goes to PyPI only.

**Every version change is followed by `uv lock`.** CI runs `uv sync --locked`, which fails when `uv.lock` still has the old version.

## One-time setup

Done once by the repository owner, before the first release.

### PyPI accounts

pypi.org and test.pypi.org are separate sites with separate accounts. On each:

1. Create an account and verify its e-mail address.
2. Turn on two-factor authentication (Account settings → Two factor authentication).
3. Open Your account → Publishing, and add a **pending trusted publisher** (the project does not exist yet, so it is "pending"):

   | Field | pypi.org | test.pypi.org |
   | --- | --- | --- |
   | PyPI project name | `pandaplot` | `pandaplot` |
   | Owner | `Youth-Research-Center` | `Youth-Research-Center` |
   | Repository name | `PandaPlot` | `PandaPlot` |
   | Workflow name | `publish_pypi.yml` | `publish_pypi.yml` |
   | Environment name | `pypi` | `testpypi` |

The first upload from the workflow creates the project and turns the pending publisher into a normal one.

### GitHub environments

Repository settings → Environments → New environment. The names are the ones `release_target.py` writes in `INDEXES`.

- **`testpypi`:**
  - Required reviewers: the owner (so a TestPyPI upload also waits for approval);
  - Deployment branches and tags: **Selected branches and tags**, with two rules: branch `main` and branch `release/*`.
- **`pypi`:**
  - Required reviewers: the owner;
  - Deployment branches and tags: **Selected branches and tags**, with one rule: Ref type **Tag**, pattern `v*`.

The required reviewers are the only thing that stops a release whose checks failed: the publish job asks for approval whether or not the
tests and smoke tests passed. Without them, such a release is uploaded without asking.

### Documentation site

Settings → Pages → Build and deployment → Source: **GitHub Actions**. `.github/workflows/docs.yml` then publishes the site to
<https://youth-research-center.github.io/PandaPlot/> on every push to `main` that changes it, or when it is run by hand on `main`.

### Recommended

- Settings → Rules → Rulesets: a tag ruleset on `v*`, so that only maintainers can create release tags.
- Do not make the `package.yml` and `docs.yml` jobs required status checks on `main`: the workflows have a paths filter, and a required check that does not
  run blocks the pull request.

## Before a release

1. CI is green on `main`.
2. The milestone's issues are closed.
3. Every user-facing change has its entry under `[Unreleased]` in `CHANGELOG.md`.

## A release candidate

For version `X.Y.Z`, the first candidate is `X.Y.Zrc1`.

1. Open a pull request that sets `version = "X.Y.Zrc1"` in `pyproject.toml`, then run:

   ```bash
   uv lock
   git add pyproject.toml uv.lock
   ```

   The changelog stays `## [Unreleased]`: a candidate has no section of its own, and the release notes of a pre-release are taken from
   `[Unreleased]`. Merge the pull request.
2. Actions → Publish to PyPI → Run workflow, on branch `main`. It runs the tests, builds and smoke tests the
   distributions, then waits for the `testpypi` environment: the Publish to PyPI run → Review deployments → approve. It then publishes to
   TestPyPI and installs the published wheel on three systems.
3. Check the TestPyPI page `https://test.pypi.org/project/pandaplot/X.Y.Zrc1/`: the README, the licence, the
   links and the classifiers.
4. On Windows, macOS and Linux, install from TestPyPI in a fresh virtual environment. Only the project's own file comes from TestPyPI;
   its dependencies come from PyPI, so a package squatted on TestPyPI is never installed:

   ```bash
   python -m venv venv
   venv/bin/python -m pip download --no-deps --only-binary :all: --index-url https://test.pypi.org/simple/ \
     --dest testpypi "pandaplot==X.Y.Zrc1"
   venv/bin/python -m pip install "testpypi/<wheel file name>"
   ```

   On Windows the interpreter is `venv\Scripts\python.exe`. Then check by hand:

   ```bash
   venv/bin/pandaplot --version
   venv/bin/pandaplot
   ```

   In the application, check that the icons show in the light and the dark theme, that **Help → About** shows the version, that the
   example projects open and that Save on an example asks for a new location, then import a CSV file and make a chart.
5. If all is well, tag the commit the TestPyPI run built (the run's page shows it, as does the release pull request's merge commit), not
   whatever `main` has moved on to since, and push the tag:

   ```bash
   git fetch origin
   git log --oneline -1 <commit>          # check that it is the release pull request's merge commit
   git tag -a vX.Y.Zrc1 -m "X.Y.Zrc1" <commit>
   git push origin vX.Y.Zrc1
   ```

   The run waits for the `pypi` environment: Actions → the Publish to PyPI run → Review deployments → approve. It then publishes to PyPI,
   verifies the install from PyPI on three systems and creates a GitHub pre-release.
6. A problem: fix it on `main` and repeat from step 1 with `X.Y.Zrc2`. A version number is used once.

## The release

1. Open a pull request that:
   - sets `version = "X.Y.Z"` in `pyproject.toml`;
   - renames `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD` in `CHANGELOG.md` and adds a new empty `## [Unreleased]` above it;
   - runs `uv lock`:

   ```bash
   uv lock
   git add pyproject.toml CHANGELOG.md uv.lock
   ```

   Merge it.
2. Tag that pull request's merge commit (shown on the pull request), not whatever `main` has moved on to since, and push the tag:

   ```bash
   git fetch origin
   git log --oneline -1 <merge commit>    # check that it is the release pull request's merge commit
   git tag -a vX.Y.Z -m "X.Y.Z" <merge commit>
   git push origin vX.Y.Z
   ```

3. Approve the `pypi` deployment (Actions → the Publish to PyPI run → Review deployments). The workflow publishes to PyPI, installs the published
   files on three systems, runs the smoke script, and creates the GitHub release with the section `## [X.Y.Z]` as its notes.
4. When the GitHub release exists, add the installers: Actions → Build Release Installer → Run workflow, with **Use workflow from** set
   to the tag `vX.Y.Z` (so the installers are built from the released commit), `version` `vX.Y.Z` and `dry_run` off. Do not run it before
   the tag is pushed: it would create the tag itself, and a tag that a workflow creates does not start the upload to PyPI.

## After the release

1. Check the PyPI page `https://pypi.org/project/pandaplot/X.Y.Z/` and the GitHub release.
2. After the first upload only: the project belongs to the account that published it. On pypi.org, Manage → Collaborators, add a second
   owner, or create a PyPI organization and move the project to it, so that the project does not depend on one person.
3. After the first upload only: remove the note under Installation in `README.md` that says PandaPlot is not on PyPI yet.
4. Open the next development cycle with a pull request that sets `version = "X.(Y+1).0.dev0"`, keeps `## [Unreleased]` empty, and runs:

   ```bash
   uv lock
   git add pyproject.toml uv.lock
   ```

## A patch release

A patch is made on a branch `release/X.Y.x`, never from `main`: `main` may carry breaking changes of the next minor release. Fix the
bug on `main` first.

1. Create the branch from the first release's tag, if it does not exist yet, and push it:

   ```bash
   git switch -c release/X.Y.x vX.Y.0
   git push -u origin release/X.Y.x
   ```

2. Cherry-pick the fixes from `main`, set `version = "X.Y.Z"` (the next patch number), add its `## [X.Y.Z] - YYYY-MM-DD` section to
   `CHANGELOG.md` on the branch, and run:

   ```bash
   git cherry-pick <fix commit>
   uv lock
   git add pyproject.toml CHANGELOG.md uv.lock
   ```

   Open the pull request against `release/X.Y.x` and merge it. Add the same changelog section on `main` too.
3. Tag the branch's tip and push the tag. `release_target.py` accepts a commit on a `release/*` branch:

   ```bash
   git switch release/X.Y.x
   git pull --ff-only
   git tag -a vX.Y.Z -m "X.Y.Z"
   git push origin vX.Y.Z
   ```

4. Approve the `pypi` deployment. The `pypi` environment accepts the tag `v*` whatever branch it is on. Then build the installers from
   the tag, as for any release.

## A broken release

PyPI never accepts a version number twice, even after a file was deleted. So a published release is never deleted:

1. Yank the broken version on pypi.org: the project → Manage → the release → Options → Yank, and write the reason. A yanked release is
   skipped by pip unless it is pinned exactly.
2. Fix the problem and release the next patch number (see "A patch release", or the release steps above when `main` has nothing else
   in it).
3. Say what was wrong under `### Fixed` in the new section of the changelog.

## A failed run

Open the run in Actions and see which job failed. The jobs run in this order: `target`, then `checks` (the
tests) and `package` side by side, then `publish`, `verify` and `github-release`.

A failed `checks` or smoke job does not stop the run: `publish` still asks for approval. Look at every failed job before approving:

- **A macOS job with no steps** and the message "The job was not acquired by Runner": GitHub had no free macOS machine and nothing was
  tested. Approve if the other jobs passed, or reject and use Re-run failed jobs later.
- **Any other failure**: reject, unless you know the cause and it does not affect users. A version number can be uploaded only once.

What to do next depends on how far the run got:

- **Before `publish`** (`target`, `checks`, `package`): nothing is uploaded until `publish` is approved.
  - A tag that does not match the version, or a commit that is on no `main` or `release/*` branch, fails `target`. Delete the tag
    locally and on the remote (`git tag -d vX.Y.Z` and `git push origin :refs/tags/vX.Y.Z`), fix the version or the branch, and tag
    again. Or, when the candidate's version has to change, push a new candidate tag.
  - A smoke job in `package` that ran and failed is a real problem in the package: fix it on `main` and release the next candidate.
  - A failing `checks` job is the same test failure CI would show on `main`: fix it on `main` and release the next candidate.
  - Re-run the workflow (Re-run all jobs, or Run workflow again for TestPyPI) once it is fixed.
- **During `publish`:** use Re-run failed jobs. It uploads the same `dist` artifact, and PyPI accepts a file that it already has with
  the same name and content. If PyPI refuses anyway, release the next number.
- **After `publish`** (`verify`, `github-release`): the files are on the index. Use Re-run failed jobs, which runs `verify` or
  `github-release` alone. A failed `verify` job does not stop `github-release`. A `verify` failure that persists means the
  published package is broken: see "A broken release".
