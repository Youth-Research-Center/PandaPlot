"""Undo and redo of commands made before a Chart Properties edit (#332).

Undoing an applied edit puts copies of the series back on the chart, so an earlier command must not
rely on the objects it saw when it ran. These tests use the real panel, commands and event bus.
"""

import copy
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd
import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.project.chart.convert_series_to_fit_command import ConvertSeriesToFitCommand
from pandaplot.commands.project.dataset.delete_columns_command import DeleteColumnsCommand
from pandaplot.commands.project.item.delete_item_command import DeleteItemCommand
from pandaplot.commands.project.item.rename_item_command import RenameItemCommand
from pandaplot.gui.components.sidebar.chart.chart_properties_panel import ChartPropertiesPanel
from pandaplot.models.chart.fit_style import FitStyle
from pandaplot.models.project.items import Chart, Dataset
from pandaplot.models.project.project import Project


class Env:
    """A project with one dataset and one chart that is loaded in the Chart Properties panel."""

    def __init__(self, qtbot, chart_type: str = "line"):
        self.context = build_app_context()
        ui_controller: Any = self.context.get_ui_controller()
        ui_controller.show_confirmation = lambda *args, **kwargs: True
        self.executor = self.context.get_command_executor()
        self.project = Project(name="p")
        self.dataset = Dataset(name="d", data=pd.DataFrame({c: np.arange(4.0) + i + 1 for i, c in enumerate("abcdef")}))
        self.chart = Chart(name="Old name", chart_type=chart_type)
        self.project.add_item(self.dataset)
        self.project.add_item(self.chart)
        self.chart.add_data_series(self.dataset.id, self.column("a"), self.column("b"), label="S1")
        self.chart.add_data_series(self.dataset.id, self.column("a"), self.column("c"), label="S2")
        self.context.app_state.load_project(self.project)
        self.panel = ChartPropertiesPanel(app_context=self.context)
        qtbot.addWidget(self.panel)
        self.panel.show()
        self.panel.set_project(self.project)

    def column(self, name: str) -> str:
        column_id = self.dataset.column_id(name)
        assert column_id
        return column_id

    def style(self, index: int) -> Any:
        return self.chart.data_series[index].style

    def load(self) -> None:
        self.panel.load_chart_object(self.chart)

    def apply_title(self, title: str) -> None:
        self.panel.chart_tab.title_edit.setText(title)
        self.panel._on_apply()

    def state(self) -> dict:
        data = copy.deepcopy(self.chart.to_dict())
        return {key: data[key] for key in ("name", "chart_type", "config", "style", "data_series")}

    def assert_history_replays(self, states: list[dict]) -> None:
        """Undo everything, redo everything and undo again; `states` has the state before each step and the last one."""
        for _ in range(2):
            for expected in reversed(states[:-1]):
                assert self.executor.undo()
                assert self.state() == expected
            for expected in states[1:]:
                assert self.executor.redo()
                assert self.state() == expected
        for expected in reversed(states[:-1]):
            assert self.executor.undo()
            assert self.state() == expected


def _error_bar(field: str) -> Callable[[Env], None]:
    return lambda env: setattr(env.style(1).error_bars, field, env.column("e"))


def _style_column(field: str) -> Callable[[Env], None]:
    return lambda env: setattr(env.style(1), field, env.column("e"))


def _add_fit(env: Env, *, x: str = "a", y: str = "b", lower: str = "", upper: str = "") -> None:
    env.chart.add_fit_series(
        env.dataset.id, np.arange(3.0), np.arange(3.0), "Fit",
        FitStyle(
            is_manual=True,
            confidence_lower_column_id=env.column(lower) if lower else "", confidence_upper_column_id=env.column(upper) if upper else "",
            confidence_lower=np.arange(3.0) - 1 if lower else None, confidence_upper=np.arange(3.0) + 1 if upper else None,
        ),
        source_x_column_id=env.column(x), source_y_column_id=env.column(y),
    )


def _remove_series_and_fit(env: Env) -> None:
    env.chart.data_series[0].y_column_id = env.column("e")
    env.style(1).fill_to_index = 0
    _add_fit(env, y="e")


def _vector_columns(env: Env) -> None:
    for index in range(2):
        env.style(index).u_column_id = env.column("c")
        env.style(index).v_column_id = env.column("d")
    env.style(1).magnitude_column_id = env.column("e")


@pytest.mark.parametrize("chart_type, prepare", [
    pytest.param("line", _error_bar("x_error_column_id"), id="x-error"),
    pytest.param("line", _error_bar("y_error_column_id"), id="y-error"),
    pytest.param("line", _error_bar("x_error_minus_column_id"), id="x-error-minus"),
    pytest.param("line", _error_bar("y_error_minus_column_id"), id="y-error-minus"),
    pytest.param("line", _style_column("twin_y_column_id"), id="twin-y"),
    pytest.param("pie", _style_column("label_column_id"), id="pie-labels"),
    pytest.param("vector", _vector_columns, id="vector-magnitude"),
    pytest.param("line", lambda env: _add_fit(env, lower="e", upper="f"), id="confidence-lower"),
    pytest.param("line", lambda env: _add_fit(env, lower="f", upper="e"), id="confidence-upper"),
    pytest.param("line", _remove_series_and_fit, id="removed-series-fit-and-fill-target"),
])
def test_deleted_column_references_come_back_after_a_later_edit_is_undone(qtbot, chart_type, prepare):
    env = Env(qtbot, chart_type)
    prepare(env)
    env.load()
    states = [env.state()]

    assert env.executor.execute_command(DeleteColumnsCommand(env.context, env.dataset.id, ["e"]))
    states.append(env.state())
    assert states[1]["data_series"] != states[0]["data_series"]
    env.apply_title("Edited")
    states.append(env.state())

    env.assert_history_replays(states)


def test_undoing_a_column_delete_keeps_an_unapplied_choice_of_another_error_column(qtbot):
    env = Env(qtbot)
    env.style(1).error_bars.y_error_column_id = env.column("e")
    env.load()
    assert env.executor.execute_command(DeleteColumnsCommand(env.context, env.dataset.id, ["e"]))
    env.style(1).error_bars.x_error_column_id = env.column("d")

    assert env.executor.undo()

    error_bars = env.style(1).error_bars
    assert (error_bars.x_error_column_id, error_bars.y_error_column_id) == (env.column("d"), env.column("e"))


def test_undoing_a_column_delete_survives_an_unapplied_series_type_change(qtbot):
    env = Env(qtbot)
    env.style(1).twin_y_column_id = env.column("e")
    env.load()
    assert env.executor.execute_command(DeleteColumnsCommand(env.context, env.dataset.id, ["e"]))
    env.chart.retype_series(1, "hist")

    assert env.executor.undo()

    assert "e" in env.dataset.data.columns
    assert not hasattr(env.style(1), "twin_y_column_id")


@pytest.mark.parametrize("applied", [True, False])
def test_redoing_convert_to_fit_reproduces_the_original_conversion(qtbot, applied):
    env = Env(qtbot)
    env.load()
    states = [env.state()]
    assert env.executor.execute_command(ConvertSeriesToFitCommand(env.context, env.chart.id, 0, env.column("d"), env.column("e")))
    states.append(env.state())

    env.style(0).color = "#123456"
    env.style(0).fit_params["a"] = 1.0
    env.chart.data_series[0].label = "Edited"
    if applied:
        env.panel.data_tab._expand_series(0)
        env.apply_title("Edited")
        states.append(env.state())
        assert states[2]["data_series"][0]["style"]["color"] == "#123456"
    else:
        # The panel edits the chart live, so an edit that was never applied must not leak into redo either.
        assert env.executor.undo()
        assert env.executor.redo()
        assert env.state() == states[1]

    env.assert_history_replays(states)


@pytest.mark.parametrize("edit_first", [True, False])
def test_undoing_an_edit_keeps_the_name_of_a_renamed_chart(qtbot, edit_first):
    env = Env(qtbot)
    env.load()
    states = [env.state()]
    if edit_first:
        env.panel.chart_tab.title_edit.setText("Edited")
    assert env.executor.execute_command(RenameItemCommand(env.context, env.chart.id, "New name"))
    env.panel.chart_tab.title_edit.setText("Edited")
    env.panel._on_apply()

    for _ in range(2):
        assert env.executor.undo()
        assert (env.chart.name, env.chart.config.title) == ("New name", states[0]["config"]["title"])
        assert env.executor.redo()
        assert (env.chart.name, env.chart.config.title) == ("New name", "Edited")
    assert env.executor.undo()
    assert env.executor.undo()
    assert env.state() == states[0]


def test_reverting_edits_keeps_the_name_of_a_renamed_chart(qtbot):
    env = Env(qtbot)
    env.load()
    title = env.chart.config.title
    assert env.executor.execute_command(RenameItemCommand(env.context, env.chart.id, "New name"))
    env.panel.chart_tab.title_edit.setText("Edited")

    env.panel._on_reset()

    assert (env.chart.name, env.chart.config.title) == ("New name", title)


def test_dataset_deletion_and_rename_replay_with_the_right_chart_name(qtbot):
    env = Env(qtbot)
    env.load()
    states = [env.state()]
    for command in (
        RenameItemCommand(env.context, env.chart.id, "Second"),
        DeleteItemCommand(env.context, env.dataset.id, confirm=False),
        RenameItemCommand(env.context, env.chart.id, "Third"),
    ):
        assert env.executor.execute_command(command)
        states.append(env.state())

    env.assert_history_replays(states)
