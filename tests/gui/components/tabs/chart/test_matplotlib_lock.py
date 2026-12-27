"""Matplotlib shares one mathtext parser between threads, so chart renders on worker threads and Matplotlib work on
the GUI thread must not parse at the same time (#523)."""
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager

import numpy as np
import pandas as pd
import pytest
from matplotlib import _mathtext

from pandaplot.gui.components.tabs.chart.chart_canvas import ChartCanvas
from pandaplot.gui.components.tabs.chart.chart_editor import (
    ChartSizeDefaults,
    render_chart,
    render_chart_to_png,
    resolve_chart_series_data,
)
from pandaplot.gui.dialogs.chart.wizard_preview import draw_chart_type_sample
from pandaplot.models.chart.chart_type import ChartType
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.project import Project
from pandaplot.services.note_render import latex_markdown_renderer
from pandaplot.services.note_render.latex_markdown_renderer import render_equation
from pandaplot.utils.matplotlib_lock import MATPLOTLIB_LOCK

SIZE_DEFAULTS = ChartSizeDefaults(default_width_cm=8.0, default_height_cm=6.0, dpi=72)
# How long the parked thread gives another one to break in. With the lock in place it always waits this long.
OVERLAP_WAIT_SECONDS = 0.3
DEADLINE_SECONDS = 20


@pytest.fixture(autouse=True)
def empty_equation_cache(monkeypatch):
    monkeypatch.setattr(latex_markdown_renderer, "_equation_cache", {})


def _render_worker_chart() -> bytes | None:
    chart = Chart(name="Worker chart", chart_type="line")
    chart.config.title = r"$\alpha_{523}$"
    return render_chart_to_png(chart, [], SIZE_DEFAULTS)


def _render_equation():
    return render_equation(r"\frac{a_{523}}{b}", color="#000000", fontsize=11, display=False)


@contextmanager
def _worker_render(started: threading.Event, results: list):
    """Render a chart on a worker thread; enter the block once `started` is set, and join the thread on the way out."""
    worker = threading.Thread(target=lambda: results.append(_render_worker_chart()), daemon=True)
    worker.start()
    try:
        assert started.wait(DEADLINE_SECONDS), "the worker render never reached the mathtext parser"
        yield
    finally:
        worker.join(DEADLINE_SECONDS)
    assert not worker.is_alive()


def _second_action(kind: str, canvas: ChartCanvas, tmp_path) -> Callable[[], object]:
    return {
        "worker_render": _render_worker_chart,
        "equation": _render_equation,
        "canvas_draw": canvas.draw,
        "canvas_resize": lambda: canvas.set_size(5, 4),
        "toolbar_save": lambda: canvas.fig.savefig(tmp_path / "chart.png"),
    }[kind]


@pytest.mark.parametrize("kind", ["worker_render", "equation", "canvas_draw", "canvas_resize", "toolbar_save"])
def test_nothing_else_parses_mathtext_during_a_worker_render(qtbot, monkeypatch, tmp_path, kind):
    canvas = ChartCanvas(width=3, height=2, dpi=72)
    qtbot.addWidget(canvas)
    canvas.axes.set_title(r"$\beta_{523}$")
    action = _second_action(kind, canvas, tmp_path)

    real_parse = _mathtext.Parser.parse
    first_thread: list[int] = []
    first_parsing, other_parsing = threading.Event(), threading.Event()
    overlaps: list[bool] = []

    def parse(self, *args):
        if not first_thread:
            first_thread.append(threading.get_ident())
            first_parsing.set()
            overlaps.append(other_parsing.wait(OVERLAP_WAIT_SECONDS))
        elif threading.get_ident() != first_thread[0]:
            other_parsing.set()
        return real_parse(self, *args)

    monkeypatch.setattr(_mathtext.Parser, "parse", parse)

    results: list[bytes | None] = []
    with _worker_render(first_parsing, results):
        action()

    assert other_parsing.is_set(), "the second action never parsed mathtext, so this test proves nothing"
    assert overlaps == [False]
    assert results[0] is not None


def test_equation_rendered_during_a_worker_render_is_valid(qapp, monkeypatch):
    """Without the lock the equation starts on the parser state the worker is using and fails, and the failure is
    cached: the note then shows the raw source of a valid equation for the rest of the session."""
    expected = _render_equation()
    assert expected.ok
    latex_markdown_renderer._equation_cache.clear()

    gui_thread = threading.get_ident()
    worker_parsing, gui_parsing = threading.Event(), threading.Event()
    real_get_state = _mathtext.Parser.get_state
    real_state = _mathtext.ParserState

    def get_state(self):
        if threading.get_ident() != gui_thread and not worker_parsing.is_set():
            worker_parsing.set()
            if gui_parsing.wait(OVERLAP_WAIT_SECONDS):
                time.sleep(0.05)  # let the GUI thread store its new state on the shared parser
        return real_get_state(self)

    def parser_state(*args):
        if threading.get_ident() == gui_thread:
            gui_parsing.set()
        return real_state(*args)

    monkeypatch.setattr(_mathtext.Parser, "get_state", get_state)
    monkeypatch.setattr(_mathtext, "ParserState", parser_state)

    results: list[bytes | None] = []
    with _worker_render(worker_parsing, results):
        equation = _render_equation()

    assert equation == expected
    assert results[0] is not None


@pytest.fixture
def unlocked_parses(monkeypatch):
    """Count mathtext parses, and record those made without holding the lock."""
    real_parse = _mathtext.Parser.parse
    parses: list[str] = []
    unlocked: list[str] = []

    def parse(self, s, *args):
        parses.append(s)
        if not MATPLOTLIB_LOCK._is_owned():  # ty: ignore[unresolved-attribute]  # the method threading.Condition relies on
            unlocked.append(s)
        return real_parse(self, s, *args)

    monkeypatch.setattr(_mathtext.Parser, "parse", parse)
    yield unlocked
    assert parses, "no mathtext was parsed, so this test proves nothing"


def _math_chart(chart_type: ChartType, legend_position: str) -> tuple[Chart, list]:
    """A chart of `chart_type` with mathtext in its title, axis labels and legend."""
    project = Project(name="Project")
    dataset = Dataset(name="Data", data=pd.DataFrame({
        "x": np.tile([1.0, 2.0, 3.0], 3), "y": np.repeat([1.0, 2.0, 3.0], 3), "z": np.arange(1.0, 10.0),
    }))
    project.add_item(dataset)
    chart = Chart(name="Chart", chart_type=chart_type.value)
    ids = {name: column_id for column_id, name in dataset.column_ids.items()}
    series = chart.add_data_series(dataset.id, x_column_id=ids["x"], y_column_id=ids["y"], label="$s_1$")
    for name in ("z_column_id", "u_column_id", "v_column_id", "w_column_id"):
        if hasattr(series.style, name):  # the extra columns this chart type needs
            setattr(series.style, name, ids["z"])
    chart.config.title = "$t_1$"
    chart.config.x.label, chart.config.y.label, chart.config.z.label = "$x_1$", "$y_1$", "$z_1$"
    chart.config.legend_position = legend_position
    project.add_item(chart)
    return chart, resolve_chart_series_data(project, chart)


@pytest.mark.parametrize("legend_position", ["best", "custom"])
@pytest.mark.parametrize("chart_type", list(ChartType))
def test_every_parse_of_a_chart_holds_the_lock(qtbot, unlocked_parses, tmp_path, chart_type, legend_position):
    chart, series_data = _math_chart(chart_type, legend_position)

    assert render_chart_to_png(chart, series_data, SIZE_DEFAULTS) is not None

    canvas = ChartCanvas(width=3, height=2, dpi=72)
    qtbot.addWidget(canvas)
    assert render_chart(chart, canvas, series_data, SIZE_DEFAULTS).series_errors == []
    canvas.set_dpi(90)
    canvas.fig.savefig(tmp_path / "chart.svg")

    assert unlocked_parses == []


def test_wizard_previews_and_equations_parse_with_the_lock(qtbot, unlocked_parses):
    canvas = ChartCanvas(width=3, height=2, dpi=72)
    qtbot.addWidget(canvas)
    draw_chart_type_sample(canvas, ChartType.LINE)
    canvas.axes.set_title(r"$\beta_{1}$")
    canvas.draw()
    assert _render_equation().ok

    assert unlocked_parses == []
