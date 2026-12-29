# Test tiers

Status: approved. Milestone: **12. Test Suite Health**, epic #760. Covers #551, #761, #762, #763, #764, #765 and #768.

## 1. Goal

Run the tests a change needs at each stage, and the full suite where a regression has to be caught. Tiers decide
which tests run, never whether tests are written.

| When | What runs |
|---|---|
| While developing | Tests affected by the change plus the `smoke` tier |
| Before opening or updating a PR | The full suite, locally |
| CI on a pull request | `smoke` + affected tests with diff coverage; the `startup` tests |
| CI on `main`, nightly, or on demand | The full suite and the `startup` tests |
| CI on a PR labelled `run-full-tests` | The full suite, in addition to the pull request checks |
| Before a release | The same full run; a failure blocks build and publish |

Out of scope: the overall coverage threshold (#560), e2e fixture cost (#552), and the flaky-test issues.

## 2. Markers (#551, #761)

- `pyproject.toml` registers `smoke` and `startup` and turns on strict markers.
- **`startup`**: tests that start a fresh interpreter to check import cost or startup wiring. Excluded by default
  through `-m "not startup"` in `addopts`; run with `uv run pytest -m startup -n 0`. A later `-m` on the command
  line replaces the default, so no test may carry both markers.
- This includes the fresh-interpreter test in `tests/services/theme/test_caret_icon.py` and the
  `pyside6-deploy` dry run in `tests/test_deploy_spec.py`; the other tests in those files stay in the default run.
- Mark individual tests, not whole files, when a file also has in-process tests. A test that only happens to use a
  subprocess (the xdist crash tests) stays in the default run.
- `tests/test_import_warmup.py`: merge the overlapping warm-up tests. The merged test keeps both contracts: the three
  modules are loaded through the real `create_qt_application` path, and stderr has no "Signal source has been
  deleted". Replace the 15 s limit with a generous finite one below the 120 s pytest timeout; every other
  subprocess call in a `startup` test also has a finite `timeout=`.
- **`smoke`** qualifies a test when it covers a core path most changes go through, is fast and is deterministic. Edge
  cases and single-widget styling do not qualify, and a smoke test never starts a fresh interpreter. It covers:
  `CommandExecutor` execute/undo/redo and history slots; `EventBus` delivery and `EventHierarchy` propagation;
  `build_app_context()`; a project save/load round trip through the real storage path; CSV import; one render each for
  line, scatter and bar; config load/validate/reset; and the e2e workflows `test_create_import_save_and_reopen_project`,
  `test_create_chart_from_imported_data` and `test_undo_redo_import_through_edit_menu`.
- Mark existing tests. Write a new one only where a listed path has none.
- Budget: `uv run pytest -m smoke` finishes in under 60 s with xdist.

## 3. Affected-test selector (#762)

`scripts/tests/run_affected.py [--base REF] [--list] [--smoke] [--summary FILE] [pytest args...]`

- Changed files are the diff between the merge base of `HEAD` and the base (default `origin/main`) and the working
  tree, plus untracked files. Renames count as a delete and an add. An unresolvable base is a clear error with a
  non-zero exit code, never an empty selection.
- `--list` prints each selected file with its reason and runs nothing. `--summary` appends the same as Markdown.
- `--smoke` runs the union of all tests in the affected files and the smoke-marked tests elsewhere, in **one** pytest
  run. It must work under xdist.
- Without a selection, `--smoke` runs only the smoke tier; without `--smoke` the script says so and exits 0.
- The exit code is pytest's. Unknown arguments go to pytest unchanged, except that an argument naming an existing
  file or directory (also with `::node`) is an error: pytest paths replace `testpaths`, which would silently drop
  the selection. Run pytest directly for chosen tests, and write `--option=value` when an option value is a path.

### 3.1 Import graph

Static, built with `ast` over `pandaplot/`, `tests/` and `scripts/` (with `scripts/icons`, `scripts/release` and
`scripts/smoke` as extra import roots, as in `pythonpath`). It includes relative, function-level and `TYPE_CHECKING`
imports. Only `tests/**/test_*.py` files are selected.

- Every test file also depends on each `conftest.py` above it, so a module that only a `conftest.py` imports is not
  missed.
- Tests that load a script by path are invisible to the graph, so the selector maps them explicitly
  (`scripts/build_installer.py`, the icon bundle scripts). A script or test helper with no dependents and no entry
  selects the full suite.

Package `__init__` files need care. Treating every parent package as a full dependency makes re-exporting packages
hubs: on recent PRs it selected 48-87% of the test files, against 15-47% (one PR at 75%) with these rules:

- `from pkg import Name` depends on the module that defines `Name`, following re-exports, and on `pkg/__init__.py`
  itself.
- Importing `a.b.c` also depends on `a/__init__.py` and `a/b/__init__.py` themselves, but not on what they import.
- `import pkg`, `from pkg import *` and a name that cannot be resolved depend on everything `pkg` imports.

In tests, a string constant that names a `pandaplot` module or a member of one (`patch("pandaplot.x.y")`, code for a
child process) counts as an import.

Accepted limit: a module that breaks at import time can break an unrelated importer of its package. The smoke tier and
the full run on `main` catch that.

### 3.2 Rules by path

| Changed path | Selects |
|---|---|
| `tests/**/test_*.py` | that file |
| Python in `pandaplot/`, `scripts/`, test helpers | test files that import it, directly or transitively |
| any `pandaplot/**/*.py` | also the tests that scan the source tree or build module names at run time |
| a `conftest.py` below `tests/` | every test file under its directory |
| other files below `tests/` (goldens, data) | every test file under the nearest parent directory that has any |
| `pandaplot/examples/` | `tests/examples/` and the tests that depend on the example loader; a generator script also follows the rule for Python in `pandaplot/` |
| `docs/`, `mkdocs.yml` | `tests/test_docs_site.py` |
| `CHANGELOG.md`, `RELEASING.md`, `THIRD_PARTY_NOTICES.md` | the test that reads the file |
| other `*.md` outside `pandaplot/`, `pandaplot_storybook/` | nothing |
| `pyproject.toml`, `uv.lock`, `.python-version`, `tests/conftest.py`, `tests/xdist_crash_safe.py`, the test workflows, the selector, non-Python files in `pandaplot/` outside `pandaplot/examples/` | the full suite |
| anything without a rule | the full suite |

- The source-scanning tests are an explicit list in the selector. A unit test finds test files that scan the package or
  import computed module names, and fails when one is missing from the list. Any change to a Python file under
  `tests/` also selects that unit test. A listed file that does not exist selects the full suite.
- Unit tests also fail when a test reads a documentation file that is not listed in the selector, and when the
  selector's import roots differ from `pythonpath`.
- A selection above 60% of the test files becomes the full suite.
- Unit tests build small temporary repositories, and cover transitive, lazy and re-exported imports, string references,
  conftest scope, every full-suite trigger, docs-only changes, deleted and renamed files, untracked files, a bad base
  and the smoke union.

### 3.3 Why not pytest-testmon

It selects from recorded coverage, which is more precise, but it needs a database that is current for the base of every
branch, locally and in CI. A missing or stale database means a full run or a wrong selection. A static graph needs no
state, gives the same answer everywhere and can explain each selected file.

## 4. CI (#763, #764, #768)

- **`startup_tests.yml`** (`workflow_call`): `-m startup -n 0`, without coverage.
- **`full_tests.yml`** (`workflow_dispatch`, `workflow_call`, no inputs): today's full-suite job, and the startup job.
- **`tests.yml`**: triggers on push to `main`, nightly, and `pull_request` (`opened`, `synchronize`, `reopened`,
  `labeled`), and `workflow_call`, because `publish_pypi.yml` runs it on the released commit, which gives the full run.
  - Not a PR, or a PR with the `run-full-tests` label: call `full_tests.yml`.
  - Every PR, labelled or not: a job that runs `run_affected.py --smoke` with branch coverage, then `diff-cover` at 80%
    against the base branch. Checkout uses `fetch-depth: 0`. The selection and the diff-coverage report go to the job
    summary. The label adds the full run and never replaces this check.
  - A PR without the label also calls the startup job; with the label, `full_tests.yml` already runs it.
  - The `Required checks` job runs on every PR and succeeds only when the affected job and either the full run or the
    startup job succeeded. It is the one check to require, because the other names depend on the label.
  - Coverage includes folders without `__init__.py` (`include_namespace_packages`), and a session fixture in
    `tests/conftest.py` traces the `QThreadPool` threads that run `Worker`. The example generator scripts are left
    out of coverage.
  - Known limit: startup tests run in child processes without coverage, so code that only they run counts as
    uncovered in diff coverage.
  - Adding any other label simply runs the checks again. Skipping them would report "skipped" over an earlier failure.
  - `concurrency` cancels superseded runs of the same PR only; runs on `main` are never cancelled.
- **`release_installer.yml`**: a `validate` job rejects a real release without a `version` or whose tag already exists
  on another commit, then a `tests` job calls `full_tests.yml`, and `build` needs both. `skip_tests` is honoured only
  with `dry_run`. The `release` job repeats the tag check right before it publishes. A new release tag is created on
  the tested commit (`--target "$GITHUB_SHA"`). Every build step gets `inputs.dry_run` through `env:`. The release job
  downloads only the installer artifacts, so test results from the same run are never published.
- Every test job keeps `--durations=25` and the JUnit upload, with artifact names that do not collide within a run.
- No `${{ github.event.* }}` or `${{ inputs.* }}` inside shell source; `permissions: contents: read` by default; never
  `pull_request_target`.

Accepted trade-off: a PR can merge with a failing test that was not selected. The local full run and the run on `main`
are the safety net, and a failure on `main` is fixed or reverted first.

## 5. Documentation (#765)

- `AGENTS.md`: the tiers with exact commands, the smoke criteria, the startup marker, how to request a full run (label,
  Actions tab) and that releases are gated on it. Update "Before pushing" to match.
- `CLAUDE.md`: update "Before declaring work done".
- `.github/pull_request_template.md`: short, with the checkboxes "Full test suite passed locally" and "New or changed
  behaviour has tests".
- No `CHANGELOG.md` entry, because nothing changes for users.

## 6. Acceptance

- The default run starts no `startup` test. An eager heavy import still fails the startup tests.
- The smoke tier meets its budget and coverage list.
- For five recent merged PRs the selector picks every test file that PR changed or added; file counts are reported.
- An untested new branch in `pandaplot/` fails the diff-coverage check, and passes once tested (shown locally).
- Workflows pass `actionlint`. What only GitHub can show (label, nightly, release gate) is listed as unverified in the PR.
