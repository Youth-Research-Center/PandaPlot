# PandaPlot

PandaPlot is an open-source, Python-based desktop application for scientific data visualization and analysis. It is designed to be an educational tool for learning and applying data analysis concepts.

## Features

- Hierarchical project management for datasets, charts, and notes
- Interactive charting with live-updating graphs, area fills, and a graph creation wizard
- Dataset import, including an Excel multi-sheet import wizard
- Mathematical analysis: derivatives, integrals, smoothing, interpolation, and curve fitting
- Descriptive statistics and guided statistical testing
- Signal analysis tools
- Rich notes with LaTeX rendering, PDF export, and full-text search
- Tab splitting and floating windows for flexible layouts
- Light/dark theming throughout the UI

The documentation is at [youth-research-center.github.io/PandaPlot](https://youth-research-center.github.io/PandaPlot/): see the [user guide](https://youth-research-center.github.io/PandaPlot/USER_GUIDE/) for usage details and the [architecture overview](https://youth-research-center.github.io/PandaPlot/ARCHITECTURE/) for how the code is organised.

## Installation

> The first PyPI release is being prepared ([#663](https://github.com/Youth-Research-Center/PandaPlot/issues/663)). Until it is out, use an installer or run PandaPlot from source (see Development).

PandaPlot needs Python 3.12 or newer. Install it as an application with [pipx](https://pipx.pypa.io/) or [uv](https://docs.astral.sh/uv/):

```bash
pipx install pandaplot
```

```bash
uv tool install pandaplot
```

or into an environment of your own with `pip install pandaplot`. Then start it:

```bash
pandaplot
```

`pandaplot --version` prints the installed version. Without Python, use an installer from the [releases page](https://github.com/Youth-Research-Center/PandaPlot/releases).

On a minimal Linux system, Qt also needs a few system libraries. On Debian and Ubuntu:

```bash
sudo apt-get install libegl1 libopengl0 libxkbcommon0 libdbus-1-3 libxcb-cursor0
```

## Development

We use [uv](https://docs.astral.sh/uv/getting-started/installation/) to manage our Python environment. To set up the project, run the following command in a clone of the repository:

```bash
uv sync
```

Then run the application (`uv run python -m pandaplot.app` does the same):

```bash
uv run pandaplot
```

## Packaging and Deployment
The Python package on PyPI and the installers on the releases page are published from GitHub Actions. [RELEASING.md](https://github.com/Youth-Research-Center/PandaPlot/blob/main/RELEASING.md) describes the one-time setup and every step of a release.

To build the Python package locally (into `dist/`):
```bash
uv build
```

PandaPlot uses `pyside6-deploy` (and Nuitka) to create standalone executables/installers.

To test the deployment configuration without compiling:
```bash
uv run python scripts/build_installer.py --dry-run
```

To build the executable installer locally:
```bash
uv run python scripts/build_installer.py
```

On Windows, the packaged executable runs without a console window (`--windows-console-mode=disable` in `pysidedeploy.spec`); logs still go to `~/.pandaplot/application.log` for debugging (set `PANDAPLOT_DEBUG=1` for verbose file logging).

### Installer Workflow
Installers are built by hand in GitHub Actions under the **Actions** tab -> **Build Release Installer** workflow (`workflow_dispatch`), with two inputs:
- `dry_run`: inspect the deploy commands without compiling (skips the release step entirely)
- `version`: the tag to publish under (e.g. `v1.0.0`), which must be `v` plus the version in `pyproject.toml`; required unless `dry_run` is set

The workflow compiles installers across Linux, Windows, and macOS, then adds them all to the [GitHub Release](https://github.com/Youth-Research-Center/PandaPlot/releases) of that tag, with SHA256 checksums for every installer listed in the release notes. It creates the release, with the version's [CHANGELOG.md](https://github.com/Youth-Research-Center/PandaPlot/blob/main/CHANGELOG.md) section as its notes, when it does not exist yet.

### Troubleshooting Notes
- **`dumpbin` Warning (Windows)**: You may see `RuntimeWarning: [DEPLOY] Unable to find dumpbin...`. `dumpbin.exe` is a Visual Studio C++ tool used by `pyside6-deploy` to automatically scan binary dependencies. On developer environments without MSVC in PATH, `pyside6-deploy` falls back to the Qt modules listed in `pysidedeploy.spec` (`modules = Core,Gui,Widgets`), which works as intended. In GitHub Actions, the `ilammy/msvc-dev-cmd` action initializes the MSVC toolchain (including `dumpbin`).

## Running Tests
```bash
uv run pytest
uv run pytest --verbose
uv run pytest --cov
uv run pytest --cov=pandaplot --cov-report=html
```

## Component Storybook

`pandaplot_storybook/` is a standalone sub-project for previewing shared PySide6 widgets (e.g. `PButton`) in isolation, with light/dark theme switching. See [pandaplot_storybook/README.md](https://github.com/Youth-Research-Center/PandaPlot/blob/main/pandaplot_storybook/README.md) for setup and usage.

## Linting and Static Analysis

```bash
uv run ruff check .
uv run bandit -r pandaplot
uv run pip-audit
uv run vulture pandaplot
```

## Contributing

Please read [CONTRIBUTING.md](https://github.com/Youth-Research-Center/PandaPlot/blob/main/CONTRIBUTING.md) for details on how to contribute to this project.


## License

PandaPlot is licensed under the [MIT License](https://github.com/Youth-Research-Center/PandaPlot/blob/main/LICENSE). It bundles icons from open-source libraries; their licences and copyright notices are listed in [THIRD_PARTY_NOTICES.md](https://github.com/Youth-Research-Center/PandaPlot/blob/main/THIRD_PARTY_NOTICES.md).
