# PandaPlot

PandaPlot is an open-source desktop application for scientific data visualization and analysis. Import your measurements, plot them, fit
curves, run statistics and keep notes, all in one project file and without writing code. It is made for learning and teaching data
analysis, and it runs on Windows, macOS and Linux.

![PandaPlot with the damped pendulum example: the project tree next to a phase portrait](images/main-window-light.png#only-light)
![PandaPlot with the damped pendulum example: the project tree next to a phase portrait](images/main-window-dark.png#only-dark)

[Install PandaPlot](installation.md){ .md-button .md-button--primary }
[Read the user guide](USER_GUIDE.md){ .md-button .md-button--primary }

!!! note "Status"
    PandaPlot is in early development. The [changelog](changelog.md) lists what is new, and problems and ideas are welcome in the
    [issue tracker](https://github.com/Youth-Research-Center/PandaPlot/issues).

## What it does

- **Projects.** Datasets, charts, notes, images and sketches live in folders of one `.pplot` file, and edits can be undone.
- **Data.** Import CSV and Excel files (several sheets at once), edit them in a spreadsheet view, and add columns with formulas that can
  stay up to date.
- **Charts.** Line, scatter, bar, histogram, density, box, pie, heatmap, vector field and 3D charts, made in a three-step wizard and
  styled in a side panel.
- **Analysis.** Curve fitting, derivatives, integrals, smoothing, interpolation, descriptive statistics, statistical tests, Fourier
  transforms, peak detection and filters.
- **Notes.** Markdown with LaTeX formulas, exported to PDF.

## Fit a curve

Choose a model, or type your own function, and PandaPlot draws the fit on the chart and lists the parameters with their standard errors
and R². The user guide has a [walkthrough](USER_GUIDE.md#walkthrough-fit-a-straight-line).

![The Curve Fitting panel with the results of a straight line fitted to noisy data](images/curve-fitting.png)

## Style a chart

The Chart Properties panel changes titles, axes, colors, series and the legend while you watch the chart. See
[Plot customization & styling](USER_GUIDE.md#plot-customization--styling).

![The Chart Properties panel next to a box plot of heights in three groups](images/chart-properties.png)

## Where to go next

- [Installation](installation.md): installers, `pipx`, `uv`, and running from source.
- [User guide](USER_GUIDE.md): the window, projects, data, charts and analysis.
- [Example projects](examples.md): what each bundled example teaches.
- [Architecture](ARCHITECTURE.md): how the code is organized, for contributors.
- [Changelog](changelog.md): what changed in each release.
- [Contributing](https://github.com/Youth-Research-Center/PandaPlot/blob/main/CONTRIBUTING.md): set up, run the checks, and open a pull
  request.
