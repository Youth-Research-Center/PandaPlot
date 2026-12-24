# Contributing to PandaPlot

Contributions are welcome! If you would like to contribute to PandaPlot, please follow these steps:

1.  Fork the repository.
2.  Create a new branch for your feature or bug fix.
3.  Set up your environment with [uv](https://docs.astral.sh/uv/getting-started/installation/) (requires Python 3.12+):
    ```bash
    uv sync
    ```
4.  Make your changes.
5.  Run the tests to ensure everything is working correctly:
    ```bash
    QT_QPA_PLATFORM=offscreen uv run pytest
    ```
6.  Run linting and static analysis checks:
    ```bash
    uv run ruff check .
    uv run bandit -r pandaplot
    uv run pip-audit
    uv run vulture pandaplot
    ```
7.  If your change is user-facing, add an entry under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md).
8.  If you change `docs/`, preview the site at http://localhost:8000:
    ```bash
    uvx --from "zensical>=0.1.3,<0.2" zensical serve
    ```
9.  Submit a pull request and request a review from at least one of the maintainers: Domagoj Pluscec ([@dpluscec](https://github.com/dpluscec)), Klara Mlinaric ([@KlaraMlinaric](https://github.com/KlaraMlinaric)) or Elena Lukacevic ([@elenalukacevic](https://github.com/elenalukacevic)). They can tell you whether someone has already worked on the area you are changing. If you're unsure, feel free to ask them before you start.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for an overview of the codebase, and [pandaplot_storybook/README.md](pandaplot_storybook/README.md) if you're working on shared PySide6 widgets.

Maintainers: [RELEASING.md](RELEASING.md) describes how a release is made.

## Coding conventions

- Prefer keyword arguments for boolean parameters. `ruff`'s `FBT` (flake8-boolean-trap) rules are enabled to catch positional booleans in both function definitions and call sites — make boolean parameters keyword-only (`def f(x, *, enabled: bool = True)`) unless the function overrides a Qt virtual method or is invoked positionally by a Qt signal connection, in which case add a `# noqa: FBT00x` with a short comment explaining why.
- More generally, prefer keyword arguments at a call site once it passes 2+ positional arguments of the same or similar type (e.g. several `str`/`int`/`float` in a row) — a type checker won't catch an accidental swap the way it would for mismatched types. There's no lint rule for this (unlike the boolean case above), so it's a code-review judgment call rather than an enforced convention. `scripts/audit_positional_args.py` is a standalone dev tool that flags function/method *definitions* with 3+ consecutive same-typed positional parameters — run it (`uv run python scripts/audit_positional_args.py`) to spot-check call sites for functions likely to have this problem; it isn't wired into CI or pre-commit, and its output is meant to be skimmed, not treated as a hard gate.
