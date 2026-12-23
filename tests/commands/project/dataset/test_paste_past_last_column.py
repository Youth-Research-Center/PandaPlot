"""Pasting values that need new columns (#798, #789)."""
import pandas as pd
import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.project.dataset.edit_batch_command import EditBatchCommand
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.project import Project


@pytest.fixture
def ctx(qtbot, monkeypatch):
    app_context = build_app_context()
    app_context.app_state.load_project(Project(name="P"))
    # A failed paste must fail the test, not wait for someone to close a dialog.
    for dialog in ("show_error_message", "show_warning_message"):
        monkeypatch.setattr(app_context.get_ui_controller(), dialog, lambda *_args, **_kwargs: None)
    return app_context


def _paste(ctx, data: pd.DataFrame, row: int, column: int, cells: list[list]) -> Dataset:
    dataset = Dataset(id="d", data=data)
    ctx.app_state.current_project.add_item(dataset)
    assert ctx.get_command_executor().execute_command(EditBatchCommand(ctx, "d", row, column, cells))
    return dataset


@pytest.mark.parametrize("cells, expected", [
    ([["5"], ["6"]], [5, 6, 0]),
    ([["5"], ["1.5"]], [5.0, 1.5, 0.0]),
    ([["5"], [""]], [5.0, float("nan"), 0.0]),
    ([["5"], ["x"]], ["5", "x", ""]),
    ([[""], [""]], ["", "", ""]),
    ([[1.5], [2]], [1.5, 2.0, 0.0]),
])
def test_a_new_column_gets_the_type_of_the_pasted_values(ctx, cells, expected):
    data = pd.DataFrame({"a": [1, 2, 3]})
    dataset = _paste(ctx, data.copy(), 0, 1, cells)
    executor = ctx.get_command_executor()
    pasted = pd.DataFrame({"a": [1, 2, 3], "Column_1": expected})

    pd.testing.assert_frame_equal(dataset.data, pasted)
    for _ in range(2):
        assert executor.undo()
        pd.testing.assert_frame_equal(dataset.data, data)
        assert executor.redo()
        pd.testing.assert_frame_equal(dataset.data, pasted)


def test_new_columns_and_rows_get_unused_names(ctx):
    dataset = _paste(ctx, pd.DataFrame({"Column_2": [1], "Column_3": [2]}), 0, 1, [[7, "8", "9"], [7, "x", "10"]])

    assert dataset.data.to_dict("list") == {"Column_2": [1, 0], "Column_3": [7, 7], "Column_4": ["8", "x"], "Column_5": [9, 10]}


def test_the_pasted_list_is_not_changed(ctx):
    cells = [["5"]]

    _paste(ctx, pd.DataFrame({"a": [1]}), 0, 1, cells)

    assert cells == [["5"]]
