"""Undo and redo through the real executor and project, across commands that affect each other (#796)."""
import pandas as pd
import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.app.change_settings_command import ChangeSettingsCommand
from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.chart.add_series_command import AddSeriesCommand
from pandaplot.commands.project.chart.edit_chart_command import EditChartCommand
from pandaplot.commands.project.dataset.add_rows_columns_command import AddRowsColumnsCommand
from pandaplot.commands.project.dataset.apply_analysis_result_command import ApplyAnalysisResultCommand
from pandaplot.commands.project.dataset.delete_columns_command import DeleteColumnsCommand
from pandaplot.commands.project.dataset.delete_rows_command import DeleteRowsCommand
from pandaplot.commands.project.dataset.edit_batch_command import EditBatchCommand
from pandaplot.commands.project.dataset.preprocess_column_command import PreprocessColumnCommand
from pandaplot.commands.project.item import DeleteItemCommand
from pandaplot.commands.project.note.edit_note_command import EditNoteCommand
from pandaplot.commands.project.sketch import (
    AddSketchElementCommand,
    AddSketchLayerCommand,
    DeleteSketchElementsCommand,
    DeleteSketchLayerCommand,
    RenameSketchLayerCommand,
    ReorderSketchLayerCommand,
    SetSketchLayerPropertiesCommand,
    TransformSketchElementsCommand,
    UpdateSketchElementStyleCommand,
)
from pandaplot.models.project.items import Chart, Dataset, Folder, Note
from pandaplot.models.project.items.chart import DataSeries, snapshot_chart_state
from pandaplot.models.project.items.formula_column import FormulaColumnSpec
from pandaplot.models.project.items.sketch import LineElement, RectangleElement, Sketch, SketchLayer
from pandaplot.models.project.project import Project


@pytest.fixture
def ctx(qtbot):
    app_context = build_app_context()
    app_context.app_state.load_project(Project(name="P"))
    return app_context


@pytest.fixture
def project(ctx) -> Project:
    return ctx.app_state.current_project


@pytest.fixture
def executor(ctx):
    return ctx.get_command_executor()


def _delete_and_restore(ctx, item_id: str) -> None:
    """Delete an item and undo that, which puts a copy of it in the project."""
    executor = ctx.get_command_executor()
    assert executor.execute_command(DeleteItemCommand(ctx, item_id, confirm=False))
    assert executor.undo()
    executor.redo_stack.clear()


def _sketch_state(project: Project) -> dict:
    state = project.find_item("s").to_dict()
    state.pop("modified_at")
    return state


SKETCH_COMMANDS = {
    "add_element": lambda c, s: AddSketchElementCommand(c, s, "a", LineElement(id="new")),
    "delete_elements": lambda c, s: DeleteSketchElementsCommand(c, s, ["a1"]),
    "transform": lambda c, s: TransformSketchElementsCommand(c, s, {"a1": {"x": 5.0}}),
    "style": lambda c, s: UpdateSketchElementStyleCommand(c, s, ["a1"], {"stroke_color": "#00FF00"}),
    "add_layer": lambda c, s: AddSketchLayerCommand(c, s),
    "delete_layer": lambda c, s: DeleteSketchLayerCommand(c, s, "b"),
    "rename_layer": lambda c, s: RenameSketchLayerCommand(c, s, "a", "Renamed"),
    "reorder_layer": lambda c, s: ReorderSketchLayerCommand(c, s, "a", 1),
    "layer_properties": lambda c, s: SetSketchLayerPropertiesCommand(c, s, "a", opacity=0.5),
}


class TestSketchCommandsAfterDeleteAndRestore:
    @pytest.fixture(autouse=True)
    def sketch(self, project) -> Sketch:
        sketch = Sketch(id="s", layers=[
            SketchLayer(id="a", elements=[RectangleElement(id="a1", width=10.0, height=10.0)]), SketchLayer(id="b"),
        ])
        project.add_item(sketch)
        return sketch

    @pytest.mark.parametrize("make", SKETCH_COMMANDS.values(), ids=SKETCH_COMMANDS)
    def test_undo_and_redo_change_the_restored_sketch(self, ctx, project, executor, sketch, make):
        before = _sketch_state(project)
        assert executor.execute_command(make(ctx, sketch))
        after = _sketch_state(project)
        assert after != before
        _delete_and_restore(ctx, "s")

        assert executor.undo()
        assert _sketch_state(project) == before
        assert executor.redo()
        assert _sketch_state(project) == after

    @pytest.mark.parametrize("make", SKETCH_COMMANDS.values(), ids=SKETCH_COMMANDS)
    def test_undo_and_redo_abort_when_the_sketch_is_gone(self, ctx, project, sketch, make):
        command = make(ctx, sketch)
        assert command.execute() is CommandResult.SUCCESS
        project.remove_item(sketch)

        assert command.undo() is CommandResult.ABORTED
        assert command.redo() is CommandResult.ABORTED

    @pytest.mark.parametrize("draw", [
        lambda c, s: [AddSketchElementCommand(c, s, "a", LineElement(id="new")),
                      UpdateSketchElementStyleCommand(c, s, ["new"], {"stroke_color": "#00FF00"})],
        lambda c, s: [AddSketchLayerCommand(c, s, name="Extra")],
    ], ids=["element", "layer"])
    def test_redo_of_an_add_does_not_bring_back_undone_changes(self, ctx, project, executor, sketch, draw):
        """The added object is the one the deleted sketch held; the undos changed its copy."""
        states = [_sketch_state(project)]
        commands = draw(ctx, sketch)
        for command in commands:
            assert executor.execute_command(command)
            states.append(_sketch_state(project))
        if isinstance(commands[0], AddSketchLayerCommand):
            assert executor.execute_command(RenameSketchLayerCommand(ctx, sketch, commands[0].layer.id, "Other"))
            states.append(_sketch_state(project))
        _delete_and_restore(ctx, "s")

        for state in reversed(states[:-1]):
            assert executor.undo()
            assert _sketch_state(project) == state
        for state in states[1:]:
            assert executor.redo()
            assert _sketch_state(project) == state


STRUCTURE_COMMANDS = {
    "delete_columns": lambda c: DeleteColumnsCommand(c, "d", [1]),
    "delete_rows": lambda c: DeleteRowsCommand(c, "d", [2]),
    "add_rows_columns": lambda c: AddRowsColumnsCommand(c, "d", target_rows=5, target_columns=3),
}


@pytest.mark.parametrize("make", STRUCTURE_COMMANDS.values(), ids=STRUCTURE_COMMANDS)
def test_pasted_values_survive_repeated_undo_and_redo(ctx, project, executor, make):
    """Undoing the paste must not change the frame the other command restores on undo.

    The paste grows the table, so redoing it builds a new frame instead of repairing a shared one.
    """
    project.add_item(Dataset(id="d", data=pd.DataFrame({"a": [1.0, 2.0, 3.0], "b": [4.0, 5.0, 6.0]})))
    original = project.find_item("d").data.copy()
    assert executor.execute_command(EditBatchCommand(ctx, "d", 2, 0, [[10.0], [20.0]]))
    pasted = project.find_item("d").data.copy()
    assert executor.execute_command(make(ctx))
    changed = project.find_item("d").data.copy()

    for _ in range(2):
        for step, expected in [(executor.undo, pasted), (executor.undo, original), (executor.redo, pasted), (executor.redo, changed)]:
            assert step()
            pd.testing.assert_frame_equal(project.find_item("d").data, expected)


class TestReplacingAFormulaColumn:
    @pytest.fixture
    def dataset(self, project) -> Dataset:
        dataset = Dataset(id="d", data=pd.DataFrame({"a": [1.0, 2.0, 3.0], "f": [2.0, 4.0, 6.0]}))
        project.add_item(dataset)
        dataset.set_formula_column(dataset.column_id("f"), FormulaColumnSpec("value * 2", "column", (dataset.column_id("a"),)))
        return dataset

    @staticmethod
    def _command(ctx, kind: str) -> Command:
        if kind == "preprocess":
            return PreprocessColumnCommand(ctx, "d", {"method": "center", "source_columns": ["f"], "replace_existing": True})
        return ApplyAnalysisResultCommand(
            ctx, "d", "f", pd.Series([7.0, 8.0, 9.0]), column_existed_before=True, original_data=pd.Series([2.0, 4.0, 6.0]),
        )

    @pytest.mark.parametrize("kind", ["preprocess", "analysis"])
    def test_drops_the_formula_and_undo_brings_it_back(self, ctx, executor, dataset, kind):
        formula = dataset.formula_column_by_name("f")

        assert executor.execute_command(self._command(ctx, kind))
        assert dataset.formula_column_by_name("f") is None
        assert executor.undo()
        assert dataset.formula_column_by_name("f") == formula
        assert dataset.data["f"].tolist() == [2.0, 4.0, 6.0]
        assert executor.redo()
        assert dataset.formula_column_by_name("f") is None

    def test_a_new_result_column_keeps_other_formulas(self, ctx, executor, dataset):
        command = PreprocessColumnCommand(ctx, "d", {"method": "center", "source_columns": ["f"]})

        assert executor.execute_command(command)

        assert dataset.formula_column_by_name("f") is not None


def test_saving_an_unchanged_note_adds_no_undo_step(ctx, project, executor):
    project.add_item(Note(id="n", content="text"))
    assert executor.execute_command(EditNoteCommand(ctx, "n", "edited"))
    modified_at = project.find_item("n").modified_at
    unchanged = EditNoteCommand(ctx, "n", "edited")

    assert executor.execute_command(unchanged) is False

    assert unchanged.unchanged is True
    assert len(executor.undo_stack) == 1
    assert project.find_item("n").modified_at == modified_at
    assert executor.undo()
    assert project.find_item("n").content == "text"


class TestAddSeries:
    @pytest.fixture
    def chart(self, project) -> Chart:
        chart = Chart(id="c")
        chart.add_data_series("d", label="first")
        project.add_item(chart)
        return chart

    def test_undo_and_redo_keep_a_fill_that_targets_the_added_series(self, ctx, executor, chart):
        assert executor.execute_command(AddSeriesCommand(ctx, "c", DataSeries(dataset_id="d", label="second")))
        chart.data_series[0].style.fill_to_index = 1

        assert executor.undo()
        assert chart.data_series[0].style.fill_to_index == -1
        assert executor.redo()

        assert [s.label for s in chart.data_series] == ["first", "second"]
        assert chart.data_series[0].style.fill_to_index == 1

    def test_redo_adds_the_series_without_changes_undone_after_a_delete(self, ctx, project, executor, chart):
        series = DataSeries(dataset_id="d", label="second")
        assert executor.execute_command(AddSeriesCommand(ctx, "c", series))
        before = snapshot_chart_state(chart)
        chart.data_series[1].label = "renamed"
        assert executor.execute_command(EditChartCommand(ctx, "c", before=before, after=snapshot_chart_state(chart)))
        _delete_and_restore(ctx, "c")

        assert executor.undo()
        assert executor.undo()
        assert executor.redo()

        assert [s.label for s in project.find_item("c").data_series] == ["first", "second"]


def test_changing_a_setting_keeps_undone_project_edits_redoable(ctx, project, executor):
    project.add_item(Note(id="n", content="text"))
    executor.execute_command(EditNoteCommand(ctx, "n", "edited"))
    executor.undo()

    assert executor.execute_command(ChangeSettingsCommand(ctx, {"appearance": {"theme": "dark"}}))

    assert executor.redo()
    assert project.find_item("n").content == "edited"


@pytest.mark.parametrize("in_folder", [True, False])
def test_undoing_a_delete_restores_the_parents_modified_date(ctx, project, executor, in_folder):
    folder = Folder(id="f")
    project.add_item(folder)
    project.add_item(Note(id="n"), parent_id="f" if in_folder else None)
    parent = folder if in_folder else project.root
    parent.modified_at = "2020-01-01T00:00:00"

    executor.execute_command(DeleteItemCommand(ctx, "n", confirm=False))
    for _ in range(2):
        assert parent.modified_at != "2020-01-01T00:00:00"
        assert executor.undo()
        assert parent.modified_at == "2020-01-01T00:00:00"
        assert executor.redo()
