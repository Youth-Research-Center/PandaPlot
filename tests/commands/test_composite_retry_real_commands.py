"""Undoing or redoing several real commands as one step can be retried after a failure (#817)."""
from unittest.mock import Mock

import pandas as pd
import pytest

from pandaplot.analysis import AnalysisType
from pandaplot.app import build_app_context
from pandaplot.commands import Command, CompositeCommand
from pandaplot.commands.project.chart.add_analysis_series_command import AddAnalysisSeriesCommand
from pandaplot.commands.project.chart.add_series_command import AddSeriesCommand
from pandaplot.commands.project.chart.analyze_chart_series_command import AnalyzeChartSeriesCommand
from pandaplot.commands.project.chart.create_chart_command import CreateChartCommand
from pandaplot.commands.project.chart.create_chart_with_analysis_series_command import CreateChartWithAnalysisSeriesCommand
from pandaplot.commands.project.dataset.apply_signal_analysis_result_command import ApplySignalAnalysisResultCommand
from pandaplot.commands.project.image.create_image_from_bytes_command import CreateImageFromBytesCommand
from pandaplot.commands.project.image.create_image_gallery_command import CreateImageGalleryCommand
from pandaplot.commands.project.item import DeleteItemCommand, MoveItemCommand, RenameItemCommand
from pandaplot.commands.project.note.edit_note_command import EditNoteCommand
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_types import AppEvents
from pandaplot.models.project import Project
from pandaplot.models.project.items import Chart, Dataset, Folder, Image, ImageGallery, Note
from pandaplot.models.project.items.chart import DataSeries
from pandaplot.models.state import AppContext


@pytest.fixture
def ctx(qtbot) -> AppContext:
    app_context = build_app_context()
    app_context.app_state.load_project(Project(name="P"))
    return app_context


@pytest.fixture
def project(ctx) -> Project:
    return ctx.app_state.current_project


@pytest.fixture
def executor(ctx):
    return ctx.get_command_executor()


@pytest.fixture
def dialogs(ctx, monkeypatch) -> list[tuple[str, str]]:
    """The (title, message) of every error or warning dialog shown."""
    shown: list[tuple[str, str]] = []
    ui_controller = ctx.get_manager(UIController)
    for name in ("show_error_message", "show_warning_message"):
        monkeypatch.setattr(ui_controller, name, lambda title, message, **_: shown.append((title, message)))
    return shown


@pytest.fixture
def history_changed(ctx) -> Mock:
    callback = Mock()
    ctx.event_bus.subscribe(AppEvents.HISTORY_CHANGED, callback)
    return callback


def _refuse(monkeypatch, project: Project, method: str, item_id: str) -> None:
    """Make `project.add_item` or `project.remove_item` raise for one item."""
    original = getattr(project, method)

    def refusing(item, *args, **kwargs):
        if item.id == item_id:
            raise OSError("boom")
        return original(item, *args, **kwargs)

    monkeypatch.setattr(project, method, refusing)


def _tree(project: Project) -> list[tuple]:
    """Every item with its content, parents before children and siblings in order."""
    rows: list[tuple] = []

    def visit(items) -> None:
        for item in items:
            content = None
            if isinstance(item, Image):
                content = item.get_bytes()
            elif isinstance(item, Note):
                content = item.content
            elif isinstance(item, Dataset):
                content = item.data.to_dict("list")
            elif isinstance(item, Chart):
                content = [(series.dataset_id, series.x_column_id, series.y_column_id) for series in item.data_series]
            rows.append((item.id, type(item).__name__, item.name, item.parent_id, content))
            if isinstance(item, Folder | ImageGallery):
                visit(item.get_items())

    visit(project.get_root_items())
    assert {row[0] for row in rows} == set(project.items_index)
    return rows


IMAGES = {"a": b"first", "b": b"second", "c": b"third", "keep": b"kept"}


class TestDeletingSeveralImages:
    @pytest.fixture
    def composite(self, ctx, project, executor):
        project.add_item(ImageGallery(id="gallery", name="Gallery"))
        for image_id, payload in IMAGES.items():
            image = Image(id=image_id, name=image_id)
            image.set_bytes(payload)
            project.add_item(image, parent_id="gallery")
        return CompositeCommand(
            [DeleteItemCommand(ctx, item_id=image_id, confirm=False) for image_id in "abc"], display_name="Delete selected items",
        )

    def test_undo_can_be_retried(self, ctx, project, executor, dialogs, history_changed, composite, monkeypatch):
        before = _tree(project)
        assert executor.execute_command(composite) is True
        deleted = _tree(project)
        assert [row[0] for row in deleted] == ["gallery", "keep"]
        ctx.app_state.mark_saved()
        history_changed.reset_mock()

        with monkeypatch.context() as patch:
            _refuse(patch, project, "add_item", "a")
            assert executor.undo() is False

        assert _tree(project) == deleted
        assert executor.undo_stack == [composite]
        assert executor.redo_stack == []
        assert ctx.app_state.is_modified is False
        history_changed.assert_called_once()
        assert dialogs == [("Undo Error", "Couldn't undo delete item.")]

        assert executor.undo() is True
        assert _tree(project) == before
        assert ctx.app_state.is_modified is True
        assert executor.redo() is True
        assert _tree(project) == deleted


class TestInsertingAChartSnapshot:
    """The steps that inserting a chart image into a note runs; these commands report FAILURE."""

    @pytest.fixture
    def composite(self, ctx, project, executor):
        project.add_item(Note(id="note", name="Note", content="old"))
        return CompositeCommand([
            CreateImageGalleryCommand(ctx, gallery_name="Chart Snapshots", gallery_id="gallery"),
            CreateImageFromBytesCommand(ctx, gallery_id="gallery", name="Chart", png_bytes=b"png", width=2, height=1, image_id="image"),
            EditNoteCommand(ctx, "note", "new"),
        ])

    @pytest.mark.parametrize("item_id", ["image", "gallery"])
    def test_undo_can_be_retried(self, ctx, project, executor, dialogs, composite, monkeypatch, item_id):
        before = _tree(project)
        assert executor.execute_command(composite) is True
        inserted = _tree(project)
        ctx.app_state.mark_saved()

        with monkeypatch.context() as patch:
            _refuse(patch, project, "remove_item", item_id)
            assert executor.undo() is False

        assert _tree(project) == inserted
        assert executor.undo_stack == [composite]
        assert ctx.app_state.is_modified is False
        assert len(dialogs) == 1

        assert executor.undo() is True
        assert _tree(project) == before

    def test_redo_can_be_retried(self, ctx, project, executor, dialogs, composite, monkeypatch):
        before = _tree(project)
        assert executor.execute_command(composite) is True
        inserted = _tree(project)
        assert executor.undo() is True
        ctx.app_state.mark_saved()

        with monkeypatch.context() as patch:
            _refuse(patch, project, "add_item", "image")
            assert executor.redo() is False

        assert _tree(project) == before
        assert executor.redo_stack == [composite]
        assert ctx.app_state.is_modified is False
        assert dialogs == [("Redo Error", "Couldn't redo inserting the chart image.")]

        assert executor.redo() is True
        assert _tree(project) == inserted


class TestPlottingAnAnalysisOnANewChart:
    """Plotting on a new chart runs a composite inside another command inside the outer composite."""

    @pytest.fixture
    def commands(self, ctx, project):
        project.add_item(Dataset(id="source", name="Source", data=pd.DataFrame({"x": [1.0, 2.0], "y": [3.0, 4.0]})))
        result = Mock(data=pd.DataFrame({"f": [0.0, 1.0], "p": [5.0, 6.0]}), analysis_type=None)
        apply_command = ApplySignalAnalysisResultCommand(ctx, "Result", None, result)
        return apply_command, CreateChartWithAnalysisSeriesCommand(ctx, folder_id=None, dataset_command=apply_command)

    @pytest.mark.parametrize("failing", ["dataset", "chart"])
    @pytest.mark.parametrize("operation", ["undo", "redo"])
    def test_can_be_retried(self, ctx, project, executor, dialogs, commands, monkeypatch, failing, operation):
        apply_command, plot_command = commands
        composite = CompositeCommand(list(commands))
        before = _tree(project)
        assert executor.execute_command(composite) is True
        plotted = _tree(project)
        assert len(plotted) == 3
        assert len(plotted[2][4]) == 1  # the chart has the one series
        if operation == "redo":
            assert executor.undo() is True
        start, end = (plotted, before) if operation == "undo" else (before, plotted)
        ctx.app_state.mark_saved()
        item_id = apply_command.result_dataset_id if failing == "dataset" else plot_command.created_chart_id

        with monkeypatch.context() as patch:
            _refuse(patch, project, "remove_item" if operation == "undo" else "add_item", item_id)
            assert getattr(executor, operation)() is False

        assert _tree(project) == start
        assert ctx.app_state.is_modified is False
        assert len(dialogs) == 1

        assert getattr(executor, operation)() is True
        assert _tree(project) == end


# Every command that can be part of a composite, except the one that wraps a composite itself.
MAKE = {
    "delete": lambda ctx: DeleteItemCommand(ctx, "note", confirm=False),
    "move": lambda ctx: MoveItemCommand(ctx, item_id="note", item_type="note", source_folder_id="root", target_folder_id="folder"),
    "gallery": lambda ctx: CreateImageGalleryCommand(ctx, gallery_name="New", gallery_id="new"),
    "image": lambda ctx: CreateImageFromBytesCommand(ctx, "gallery", "New", b"png", 1, 1, image_id="new"),
    "edit note": lambda ctx: EditNoteCommand(ctx, "note", "new"),
    "chart": lambda ctx: CreateChartCommand(ctx, Chart(id="new", name="New")),
    "signal result": lambda ctx: ApplySignalAnalysisResultCommand(ctx, "New", None, Mock(data=pd.DataFrame({"f": [1.0]}))),
    "chart analysis": lambda ctx: AnalyzeChartSeriesCommand(ctx, chart_id="chart", source_index=0, analysis_type=AnalysisType.DERIVATIVE, parameters={}),
    "series": lambda ctx: AddSeriesCommand(ctx, "chart", DataSeries(dataset_id="data", x_column="x", y_column="y")),
    "analysis series": lambda ctx: AddAnalysisSeriesCommand(ctx, "chart", Mock(result_dataset_id="data", result=None)),
}


class TestRollbackAfterADeleteWasUndone:
    """Undoing a delete puts a copy of the item in the project. A later rollback has to bring back that copy, not the
    object the command created, which still has changes that were undone since."""

    @staticmethod
    def _delete_and_restore(ctx, executor, item_id: str) -> None:
        assert executor.execute_command(DeleteItemCommand(ctx, item_id, confirm=False)) is True
        assert executor.undo() is True

    def test_plotted_chart(self, ctx, project, executor, dialogs, monkeypatch):
        result = Mock(data=pd.DataFrame({"f": [0.0, 1.0], "p": [5.0, 6.0]}), analysis_type=None)
        apply_command = ApplySignalAnalysisResultCommand(ctx, "Result", None, result)
        plot_command = CreateChartWithAnalysisSeriesCommand(ctx, folder_id=None, dataset_command=apply_command)
        assert executor.execute_command(CompositeCommand([apply_command, plot_command])) is True
        assert apply_command.result_dataset_id is not None
        assert plot_command.created_chart_id is not None
        self._delete_and_restore(ctx, executor, plot_command.created_chart_id)
        plotted = _tree(project)

        with monkeypatch.context() as patch:
            _refuse(patch, project, "remove_item", apply_command.result_dataset_id)
            assert executor.undo() is False

        assert _tree(project) == plotted  # not a second copy of the series
        assert executor.undo() is True
        assert executor.redo() is True
        assert _tree(project) == plotted

    @pytest.mark.parametrize("kind", ["gallery", "image", "signal result", "chart analysis"])
    def test_edited_item(self, ctx, project, executor, dialogs, monkeypatch, kind):
        make = MAKE[kind]
        for item in (
            ImageGallery(id="gallery", name="Gallery"),
            Dataset(id="data", name="Data", data=pd.DataFrame({"x": [1.0, 2.0, 3.0], "y": [1.0, 4.0, 9.0]})),
            Chart(id="chart", name="Chart"),
        ):
            project.add_item(item)
        project.find_item("chart").add_data_series("data", x_column="x", y_column="y", label="s")
        command = make(ctx)
        assert executor.execute_command(CompositeCommand([CreateImageGalleryCommand(ctx, "First", gallery_id="first"), command])) is True
        item_id = getattr(command, "result_dataset_id", None) or "new"
        created = _tree(project)
        assert executor.execute_command(RenameItemCommand(ctx, item_id=item_id, new_name="Renamed")) is True
        self._delete_and_restore(ctx, executor, item_id)
        assert executor.undo() is True  # the rename
        assert _tree(project) == created

        with monkeypatch.context() as patch:
            _refuse(patch, project, "remove_item", "first")
            assert executor.undo() is False

        assert _tree(project) == created  # not the renamed object


class TestTheUserIsTold:
    """A composite has no dialog of its own, so each command that can be part of one says that its undo or redo failed, once."""

    @pytest.fixture
    def populated(self, project) -> Project:
        project.add_item(Folder(id="folder", name="Folder"))
        project.add_item(Note(id="note", name="Note", content="old"))
        project.add_item(ImageGallery(id="gallery", name="Gallery"))
        project.add_item(Dataset(id="data", name="Data", data=pd.DataFrame({"x": [1.0, 2.0, 3.0], "y": [1.0, 4.0, 9.0]})))
        project.add_item(Chart(id="chart", name="Chart"))
        project.find_item("chart").add_data_series("data", x_column="x", y_column="y", label="s")
        return project

    @staticmethod
    def _start(executor, command: Command, operation: str) -> None:
        """Run `command` in a composite, up to where `operation` is next."""
        assert executor.execute_command(CompositeCommand([command])) is True
        if operation == "redo":
            assert executor.undo() is True

    @pytest.mark.parametrize("name", ["delete", "move", "gallery", "image", "chart", "signal result", "chart analysis"])
    @pytest.mark.parametrize("operation", ["undo", "redo"])
    def test_when_the_project_refuses_the_change(self, ctx, populated, executor, dialogs, monkeypatch, name, operation):
        command = MAKE[name](ctx)
        self._start(executor, command, operation)
        before = _tree(populated)
        changed_id = getattr(command, "result_dataset_id", None) or ("note" if name in ("delete", "move") else "new")

        with monkeypatch.context() as patch:
            _refuse(patch, populated, "remove_item", changed_id)
            original = populated.add_item

            def add_item(item, parent_id=None, index=None):
                # A move that fails is put back where it was, at an explicit index.
                if item.id == changed_id and not (name == "move" and parent_id == put_back_to):
                    raise OSError("boom")
                return original(item, parent_id=parent_id, index=index)

            put_back_to = "folder" if operation == "undo" else None
            patch.setattr(populated, "add_item", add_item)
            assert getattr(executor, operation)() is False

        assert _tree(populated) == before
        assert len(dialogs) == 1, dialogs
        assert getattr(executor, operation)() is True

    @pytest.mark.parametrize(
        ("name", "operation", "target_id"),
        [
            ("delete", "redo", "note"),
            ("move", "undo", "note"),
            ("move", "redo", "note"),
            ("gallery", "undo", "new"),
            ("image", "undo", "new"),
            ("edit note", "undo", "note"),
            ("edit note", "redo", "note"),
            ("series", "undo", "chart"),
            ("series", "redo", "chart"),
            ("analysis series", "undo", "chart"),
            ("analysis series", "redo", "chart"),
        ],
    )
    def test_when_the_target_is_missing(self, ctx, populated, executor, dialogs, monkeypatch, name, operation, target_id):
        self._start(executor, MAKE[name](ctx), operation)
        before = _tree(populated)

        with monkeypatch.context() as patch:
            patch.delitem(populated.items_index, target_id)
            assert getattr(executor, operation)() is False
            assert len(dialogs) == 1, dialogs

        assert _tree(populated) == before
        assert getattr(executor, operation)() is True
