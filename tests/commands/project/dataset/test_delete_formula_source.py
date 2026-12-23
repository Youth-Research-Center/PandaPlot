"""Deleting a column that a formula column reads (#797)."""
import pandas as pd
import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.project.dataset.delete_columns_command import DeleteColumnsCommand
from pandaplot.commands.project.dataset.edit_command import EditCommand
from pandaplot.commands.project.dataset.transform_column_command import TransformColumnCommand
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.project import Project


@pytest.fixture
def ctx(qtbot, monkeypatch):
    app_context = build_app_context()
    project = Project(name="P")
    project.add_item(Dataset(id="d", data=pd.DataFrame({"a": [1.0, 2.0], "b": [3.0, 4.0]})))
    app_context.app_state.load_project(project)
    for name, source in [("f", "a"), ("g", "f"), ("h", "b")]:
        assert app_context.get_command_executor().execute_command(TransformColumnCommand(app_context, "d", {
            "new_column_name": name, "transform_type": "column", "source_columns": [source],
            "expression": "value * 2", "as_formula": True, "live": True,
        }))
    app_context.questions = []
    app_context.answer = True
    monkeypatch.setattr(
        app_context.get_ui_controller(), "show_confirmation",
        lambda _title, message, details=None: app_context.questions.append(message) or app_context.answer,
    )
    return app_context


def _formulas(dataset: Dataset) -> list[str]:
    return [name for name in dataset.data.columns if dataset.formula_column_by_name(name) is not None]


def test_the_dependent_column_becomes_an_ordinary_one_after_a_warning(ctx):
    executor = ctx.get_command_executor()
    dataset = ctx.app_state.current_project.find_item("d")

    assert executor.execute_command(DeleteColumnsCommand(ctx, "d", ["a"]))

    assert len(ctx.questions) == 1 and "'f'" in ctx.questions[0] and "'h'" not in ctx.questions[0]
    assert dataset.data["f"].tolist() == [2.0, 4.0]
    assert _formulas(dataset) == ["g", "h"]
    column = list(dataset.data.columns).index("f")
    assert executor.execute_command(EditCommand(ctx, "d", (0, column), 2.0, 10.0))
    assert dataset.data["g"].tolist() == [20.0, 8.0]


def test_undo_and_redo_restore_and_drop_the_formula(ctx):
    executor = ctx.get_command_executor()
    dataset = ctx.app_state.current_project.find_item("d")
    executor.execute_command(DeleteColumnsCommand(ctx, "d", ["a"]))

    for _ in range(2):
        assert executor.undo()
        assert _formulas(dataset) == ["f", "g", "h"]
        assert executor.redo()
        assert _formulas(dataset) == ["g", "h"]


def test_declining_the_warning_changes_nothing(ctx):
    ctx.answer = False
    dataset = ctx.app_state.current_project.find_item("d")

    assert ctx.get_command_executor().execute_command(DeleteColumnsCommand(ctx, "d", ["a"])) is False

    assert list(dataset.data.columns) == ["a", "b", "f", "g", "h"]
    assert _formulas(dataset) == ["f", "g", "h"]


def test_deleting_the_formula_column_with_its_source_asks_only_about_the_rest(ctx):
    assert ctx.get_command_executor().execute_command(DeleteColumnsCommand(ctx, "d", ["a", "f", "g"]))

    assert ctx.questions == []
