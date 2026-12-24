# Installation

## Installers

Installers for Windows, macOS and Linux are on the [releases page](https://github.com/Youth-Research-Center/PandaPlot/releases), with
SHA256 checksums. They do not need Python.

## With Python

!!! note "Not on PyPI yet"
    The first PyPI release is being prepared ([#663](https://github.com/Youth-Research-Center/PandaPlot/issues/663)). Until it is out, use
    an installer or [run PandaPlot from source](#from-source).

PandaPlot needs Python 3.12 or newer. Install it as an application with [pipx](https://pipx.pypa.io/):

```bash
pipx install pandaplot
```

or with [uv](https://docs.astral.sh/uv/):

```bash
uv tool install pandaplot
```

or into an environment of your own with `pip install pandaplot`. Then start it:

```bash
pandaplot
```

`pandaplot --version` prints the installed version.

## Linux system libraries

On a minimal Linux system, Qt also needs a few system libraries. On Debian and Ubuntu:

```bash
sudo apt-get install libegl1 libopengl0 libxkbcommon0 libdbus-1-3 libxcb-cursor0
```

## From source

With [Git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/getting-started/installation/) installed:

```bash
git clone https://github.com/Youth-Research-Center/PandaPlot.git
```

```bash
cd PandaPlot
```

```bash
uv sync
```

```bash
uv run pandaplot
```

## First steps

Create a project on the Welcome tab, import a file with **Data > Import Data...**, and choose **Create Chart**. Or open one of the
[example projects](examples.md) and look around. The [user guide](USER_GUIDE.md) covers the rest.
