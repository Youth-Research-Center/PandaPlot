from copy import deepcopy
from unittest.mock import Mock

import pandas as pd
import pytest

from pandaplot.commands import CommandExecutor
from pandaplot.commands.base_command import CommandResult, CommandStateCorruptedError
from pandaplot.commands.project.item import DeleteItemCommand
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_types import ProjectEvents
from pandaplot.models.project import Project
from pandaplot.models.project.items import Chart, Dataset, Folder, Image, ImageGallery, Note
from pandaplot.models.state import AppContext, AppState


def test_collection_undo_restores_nested_payloads_and_index():
    collection_type = Folder
    ctx = Mock(spec=AppContext)
    state = Mock(spec=AppState)
    ctx.get_app_state.return_value = state
    ctx.get_ui_controller.return_value = Mock(spec=UIController)
    ctx.event_bus = Mock()
    state.event_bus = Mock()
    project = Project("Test")
    parent = Folder(id="parent")
    collection = collection_type(id="collection")
    nested = Folder(id="nested")
    note = Note(id="note", content="Keep me", tags=["tag"])
    dataset = Dataset(id="data", data=pd.DataFrame({"x": [1, 2]}))
    image = Image(id="image")
    image.set_bytes(b"image payload")
    project.add_item(parent)
    project.add_item(collection, parent.id)
    project.add_item(note, collection.id)
    project.add_item(nested, collection.id)
    project.add_item(dataset, nested.id)
    project.add_item(image, nested.id)
    chart = Chart(id="chart")
    chart.add_data_series(dataset.id, label="s1")
    project.add_item(chart)
    state.has_project = True
    state.current_project = project
    column_ids = dict(dataset.column_ids)
    command = DeleteItemCommand(ctx, collection.id, confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    assert project.find_item("data") is None
    assert not chart.data_series
    for _ in range(2):
        assert command.undo() is CommandResult.SUCCESS
        restored = project.find_item("collection")
        assert isinstance(restored, collection_type)
        assert restored.parent_id == parent.id
        assert [i.id for i in restored.get_items()] == ["note", "nested"]
        assert project.find_item("note").content == "Keep me"
        assert project.find_item("note").tags == ["tag"]
        assert project.find_item("nested").parent_id == collection.id
        assert project.find_item("data").parent_id == nested.id
        pd.testing.assert_frame_equal(project.find_item("data").data, dataset.data)
        assert dict(project.find_item("data").column_ids) == column_ids
        assert project.find_item("image").get_bytes() == b"image payload"
        assert [s.dataset_id for s in chart.data_series] == ["data"]
        assert project.find_item("note") is not note
        assert command.redo() is CommandResult.SUCCESS
        assert all(project.find_item(i) is None for i in ["collection", "note", "nested", "data", "image"])
        assert not chart.data_series


def test_gallery_undo_restores_nested_album_images_and_index():
    ctx, _, project = _make_delete_setup()
    parent = Folder(id="parent")
    gallery = ImageGallery(id="gallery")
    album = ImageGallery(id="album")
    first = Image(id="first")
    first.set_bytes(b"first payload")
    second = Image(id="second")
    second.set_bytes(b"second payload")
    project.add_item(parent)
    project.add_item(gallery, parent.id)
    project.add_item(first, gallery.id)
    project.add_item(album, gallery.id)
    project.add_item(second, album.id)
    command = DeleteItemCommand(ctx, gallery.id, confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    for _ in range(2):
        assert command.undo() is CommandResult.SUCCESS
        restored = project.find_item("gallery")
        assert isinstance(restored, ImageGallery)
        assert restored.parent_id == parent.id
        assert [i.id for i in restored.get_items()] == ["first", "album"]
        assert isinstance(project.find_item("album"), ImageGallery)
        assert project.find_item("second").parent_id == "album"
        assert project.find_item("first").get_bytes() == b"first payload"
        assert project.find_item("second").get_bytes() == b"second payload"
        assert command.redo() is CommandResult.SUCCESS
        assert all(project.find_item(i) is None for i in ["gallery", "first", "album", "second"])


def test_adding_populated_collection_indexes_descendants():
    project = Project("Test")
    folder = Folder(id="folder")
    nested = Folder(id="nested")
    note = Note(id="note")
    nested.add_item(note)
    folder.add_item(nested)
    project.add_item(folder)
    assert project.find_item("nested") is nested
    assert project.find_item("note") is note


def test_add_item_rejects_descendant_id_collision_without_attaching():
    project = Project("Test")
    existing = Note(id="dup")
    project.add_item(existing)
    folder = Folder(id="folder")
    folder.add_item(Note(id="dup"))
    with pytest.raises(ValueError, match="dup"):
        project.add_item(folder)
    assert project.find_item("dup") is existing
    assert project.find_item("folder") is None
    assert folder not in project.root.get_items()


def test_add_item_rejects_descendant_with_wrong_parent_reference():
    project = Project("Test")
    folder = Folder(id="folder")
    note = Note(id="note")
    folder.add_item(note)
    note.parent_id = "elsewhere"
    with pytest.raises(ValueError, match="note"):
        project.add_item(folder)
    assert project.find_item("folder") is None
    assert project.find_item("note") is None


def _make_delete_setup():
    ctx = Mock(spec=AppContext)
    state = Mock(spec=AppState)
    ctx.get_app_state.return_value = state
    ui = Mock(spec=UIController)
    ctx.get_ui_controller.return_value = ui
    ctx.event_bus = Mock()
    state.event_bus = Mock()
    project = Project("Test")
    state.has_project = True
    state.current_project = project
    return ctx, ui, project


def test_declined_confirmation_retains_no_snapshot():
    ctx, ui, project = _make_delete_setup()
    ui.show_question.return_value = False
    folder = Folder(id="folder")
    project.add_item(folder)
    command = DeleteItemCommand(ctx, folder.id)
    assert command.execute() is CommandResult.FAILURE
    assert command._deleted_snapshot is None
    assert command.deleted_item_data is None
    assert project.find_item("folder") is folder


def test_failed_remove_retains_no_snapshot(monkeypatch):
    ctx, _, project = _make_delete_setup()
    folder = Folder(id="folder")
    project.add_item(folder)
    monkeypatch.setattr(project, "remove_item", Mock(side_effect=RuntimeError("boom")))
    command = DeleteItemCommand(ctx, folder.id, confirm=False)
    assert command.execute() is CommandResult.FAILURE
    assert command._deleted_snapshot is None
    assert command.deleted_item_data is None


def test_undo_after_redo_restores_state_at_redo_time():
    ctx, _, project = _make_delete_setup()
    folder = Folder(id="folder")
    note = Note(id="note", content="old")
    project.add_item(folder)
    project.add_item(note, folder.id)
    command = DeleteItemCommand(ctx, folder.id, confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    assert command.undo() is CommandResult.SUCCESS
    project.find_item("note").content = "edited"
    assert command.redo() is CommandResult.SUCCESS
    assert command.undo() is CommandResult.SUCCESS
    assert project.find_item("note").content == "edited"


def test_undo_after_redo_restores_standalone_item_edited_before_redo():
    ctx, _, project = _make_delete_setup()
    note = Note(id="note", content="old")
    project.add_item(note)
    command = DeleteItemCommand(ctx, note.id, confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    assert command.undo() is CommandResult.SUCCESS
    project.find_item("note").content = "edited"
    assert command.redo() is CommandResult.SUCCESS
    assert command.undo() is CommandResult.SUCCESS
    assert project.find_item("note").content == "edited"


@pytest.mark.parametrize("parent_in_folder", [False, True])
def test_undo_restores_original_sibling_position(parent_in_folder):
    ctx, _, project = _make_delete_setup()
    holder = Folder(id="holder")
    project.add_item(holder)
    parent_id = holder.id if parent_in_folder else None
    for item_id in ["a", "b", "c"]:
        project.add_item(Folder(id=item_id), parent_id)
    siblings = holder if parent_in_folder else project.root
    command = DeleteItemCommand(ctx, "b", confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    for _ in range(2):
        assert command.undo() is CommandResult.SUCCESS
        assert [i.id for i in siblings.get_items() if i.id in "abc"] == ["a", "b", "c"]
        assert command.redo() is CommandResult.SUCCESS


def _chart_referencing_dataset(project):
    dataset = Dataset(id="data", data=pd.DataFrame({"x": [1, 2]}))
    chart = Chart(id="chart")
    chart.add_data_series(dataset.id, label="s1")
    project.add_item(dataset)
    project.add_item(chart)
    return dataset, chart


def test_failed_remove_in_execute_restores_cascaded_dependents(monkeypatch):
    ctx, _, project = _make_delete_setup()
    dataset, chart = _chart_referencing_dataset(project)
    monkeypatch.setattr(project, "remove_item", Mock(side_effect=RuntimeError("boom")))
    command = DeleteItemCommand(ctx, dataset.id, confirm=False)
    assert command.execute() is CommandResult.FAILURE
    assert [s.dataset_id for s in chart.data_series] == ["data"]


def test_failed_remove_in_redo_restores_cascaded_dependents(monkeypatch):
    ctx, _, project = _make_delete_setup()
    dataset, chart = _chart_referencing_dataset(project)
    command = DeleteItemCommand(ctx, dataset.id, confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    assert command.undo() is CommandResult.SUCCESS
    monkeypatch.setattr(project, "remove_item", Mock(side_effect=RuntimeError("boom")))
    live_dataset = project.find_item("data")
    assert command.redo() is CommandResult.ABORTED
    assert project.find_item("data") is live_dataset
    assert [s.dataset_id for s in chart.data_series] == ["data"]


def test_aborted_redo_leaves_collection_untouched(monkeypatch):
    ctx, _, project = _make_delete_setup()
    folder = Folder(id="folder")
    note = Note(id="note", content="keep")
    project.add_item(folder)
    project.add_item(note, folder.id)
    command = DeleteItemCommand(ctx, folder.id, confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    assert command.undo() is CommandResult.SUCCESS
    live_folder = project.find_item("folder")
    live_note = project.find_item("note")
    monkeypatch.setattr(project, "remove_item", Mock(side_effect=RuntimeError("boom")))
    assert command.redo() is CommandResult.ABORTED
    assert project.find_item("folder") is live_folder
    assert project.find_item("note") is live_note


def _folder_failing_halfway(project, monkeypatch):
    """A folder whose removal drops its first note and then raises on the second."""
    folder = Folder(id="folder")
    project.add_item(folder)
    project.add_item(Note(id="gone"), folder.id)
    project.add_item(Note(id="stuck"), folder.id)

    def fail_on_stuck():
        original = project.remove_item

        def remove_item(item):
            if item.id == "stuck":
                raise RuntimeError("boom")
            original(item)

        monkeypatch.setattr(project, "remove_item", remove_item)

    return fail_on_stuck


def _failing_restore(monkeypatch, project):
    monkeypatch.setattr(project, "remove_item", Mock(side_effect=RuntimeError("boom")))
    monkeypatch.setattr(DeleteItemCommand, "_put_dependents_back", Mock(side_effect=RuntimeError("restore failed")))


def test_execute_raises_corrupted_when_only_part_of_the_folder_was_removed(monkeypatch):
    ctx, _, project = _make_delete_setup()
    fail_on_stuck = _folder_failing_halfway(project, monkeypatch)
    fail_on_stuck()

    with pytest.raises(CommandStateCorruptedError) as raised:
        DeleteItemCommand(ctx, "folder", confirm=False).execute()

    assert str(raised.value.__cause__) == "boom"
    assert list(project.root.items) == ["folder"]
    assert list(project.root.items["folder"].items) == ["stuck"]


def test_redo_raises_corrupted_when_only_part_of_the_folder_was_removed(monkeypatch):
    ctx, _, project = _make_delete_setup()
    fail_on_stuck = _folder_failing_halfway(project, monkeypatch)
    command = DeleteItemCommand(ctx, "folder", confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    assert command.undo() is CommandResult.SUCCESS
    fail_on_stuck()

    with pytest.raises(CommandStateCorruptedError) as raised:
        command.redo()

    assert str(raised.value.__cause__) == "boom"
    assert list(project.root.items["folder"].items) == ["stuck"]


def test_execute_raises_corrupted_when_dependents_cannot_be_restored(monkeypatch):
    ctx, _, project = _make_delete_setup()
    dataset, chart = _chart_referencing_dataset(project)
    _failing_restore(monkeypatch, project)

    with pytest.raises(CommandStateCorruptedError) as raised:
        DeleteItemCommand(ctx, dataset.id, confirm=False).execute()

    assert str(raised.value.__cause__) == "restore failed"
    assert chart.data_series == []  # stripped although the dataset is still there
    assert set(project.root.items) == {"data", "chart"}


def test_redo_raises_corrupted_when_dependents_cannot_be_restored(monkeypatch):
    ctx, _, project = _make_delete_setup()
    dataset, chart = _chart_referencing_dataset(project)
    command = DeleteItemCommand(ctx, dataset.id, confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    assert command.undo() is CommandResult.SUCCESS
    _failing_restore(monkeypatch, project)

    with pytest.raises(CommandStateCorruptedError) as raised:
        command.redo()

    assert str(raised.value.__cause__) == "restore failed"
    assert chart.data_series == []


@pytest.fixture
def two_charts():
    """Notes "a" and "b" around a folder holding a dataset that two charts use."""
    ctx, _, project = _make_delete_setup()
    project.add_item(Note(id="a"))
    folder = Folder(id="folder")
    project.add_item(folder)
    project.add_item(Dataset(id="data", data=pd.DataFrame({"x": [1, 2]})), folder.id)
    project.add_item(Note(id="b"))
    charts = [Chart(id=chart_id) for chart_id in ("chart1", "chart2")]
    for chart in charts:
        chart.add_data_series("data", label="s1")
        chart.add_data_series("other", label="s2")
        project.add_item(chart)
    executor = CommandExecutor(on_project_modified=Mock(), on_undo_redo_error=Mock())
    return ctx, project, charts, executor


def _project_state(project):
    """Everything a reversed delete or undo must leave as it was."""
    return deepcopy({
        "root": project.root.to_dict(),
        "index": list(project.items_index),
        "folder": list(project.find_item("folder").items) if project.find_item("folder") else None,
    })


def _raise_on_second_chart(monkeypatch, hook):
    """Let `hook` change the second chart and then raise, i.e. fail halfway."""
    original = getattr(Chart, hook)

    def failing(self, argument):
        result = original(self, argument)
        if self.id == "chart2":
            raise RuntimeError("hook failed")
        return result

    monkeypatch.setattr(Chart, hook, failing)


@pytest.mark.parametrize("item_id", ["data", "folder"])
def test_execute_reverses_a_cascade_that_fails_halfway(two_charts, monkeypatch, item_id):
    ctx, project, _charts, executor = two_charts
    before = _project_state(project)

    with monkeypatch.context() as patch:
        _raise_on_second_chart(patch, "on_items_removed")
        command = DeleteItemCommand(ctx, item_id, confirm=False)
        assert command.execute() is CommandResult.FAILURE
    assert _project_state(project) == before
    assert command._snapshots == {}

    assert executor.execute_command(DeleteItemCommand(ctx, item_id, confirm=False)) is True


@pytest.mark.parametrize("item_id", ["data", "folder"])
def test_redo_reverses_a_cascade_that_fails_halfway_and_can_be_retried(two_charts, monkeypatch, item_id):
    ctx, project, charts, executor = two_charts
    command = DeleteItemCommand(ctx, item_id, confirm=False)
    assert executor.execute_command(command) is True
    assert executor.undo() is True
    before = _project_state(project)

    with monkeypatch.context() as patch:
        _raise_on_second_chart(patch, "on_items_removed")
        assert executor.redo() is False
    assert executor.redo_stack == [command]
    assert _project_state(project) == before

    assert executor.redo() is True
    assert project.find_item("data") is None
    assert [[s.label for s in chart.data_series] for chart in charts] == [["s2"], ["s2"]]


@pytest.mark.parametrize("item_id", ["data", "folder"])
def test_undo_is_reversed_when_relinking_fails_halfway_and_can_be_retried(two_charts, monkeypatch, item_id):
    ctx, project, charts, executor = two_charts
    before_delete = _project_state(project)
    command = DeleteItemCommand(ctx, item_id, confirm=False)
    assert executor.execute_command(command) is True
    deleted = _project_state(project)
    ctx.get_app_state().event_bus.emit.reset_mock()
    executor.on_project_modified.reset_mock()

    with monkeypatch.context() as patch:
        _raise_on_second_chart(patch, "restore_removed_items_snapshot")
        assert executor.undo() is False
    assert executor.undo_stack == [command]
    assert executor.redo_stack == []
    assert _project_state(project) == deleted
    executor.on_project_modified.assert_not_called()
    executor.on_undo_redo_error.assert_not_called()
    ctx.get_app_state().event_bus.emit.assert_not_called()  # no PROJECT_ITEM_ADDED

    assert executor.undo() is True
    restored = _project_state(project)
    assert [child["id"] for child in restored["root"]["items"]] == [child["id"] for child in before_delete["root"]["items"]]
    assert set(restored["index"]) == set(before_delete["index"])
    assert restored["folder"] == ["data"]
    assert project.find_item("data").data["x"].tolist() == [1, 2]
    assert [[s.label for s in chart.data_series] for chart in charts] == [["s1", "s2"], ["s1", "s2"]]
    assert executor.redo() is True
    assert project.find_item("data") is None


def test_undo_aborts_when_the_item_cannot_be_added_again(two_charts, monkeypatch):
    ctx, project, _charts, executor = two_charts
    command = DeleteItemCommand(ctx, "folder", confirm=False)
    assert executor.execute_command(command) is True
    deleted = _project_state(project)

    with monkeypatch.context() as patch:
        patch.setattr(project, "add_item", Mock(side_effect=RuntimeError("boom")))
        assert executor.undo() is False
    assert executor.undo_stack == [command]
    assert _project_state(project) == deleted
    assert executor.undo() is True


def test_undo_raises_corrupted_when_it_cannot_be_reversed(two_charts, monkeypatch):
    ctx, project, _charts, executor = two_charts
    assert executor.execute_command(DeleteItemCommand(ctx, "folder", confirm=False)) is True
    executor.on_project_modified.reset_mock()
    _raise_on_second_chart(monkeypatch, "restore_removed_items_snapshot")
    monkeypatch.setattr(project, "take_out_item", Mock(side_effect=RuntimeError("boom")), raising=False)

    assert executor.undo() is False

    assert "folder" in project.root.items
    assert executor.undo_stack == []
    assert executor.redo_stack == []
    executor.on_project_modified.assert_called_once_with()
    executor.on_undo_redo_error.assert_called_once_with("Delete item", "undo")


def test_add_item_rejects_descendant_using_project_root_id():
    project = Project("Test")
    folder = Folder(id="folder")
    folder.add_item(Note(id=project.root.id))
    with pytest.raises(ValueError, match="root"):
        project.add_item(folder)
    assert project.find_item("folder") is None


def _removed_ids(state):
    return [
        call.args[1]["item_id"]
        for call in state.event_bus.emit.call_args_list
        if call.args[0] == ProjectEvents.PROJECT_ITEM_REMOVED
    ]


def test_deleting_collection_emits_removed_event_for_every_descendant():
    ctx, _, project = _make_delete_setup()
    state = ctx.get_app_state()
    folder = Folder(id="folder")
    nested = Folder(id="nested")
    project.add_item(folder)
    project.add_item(Note(id="note"), folder.id)
    project.add_item(nested, folder.id)
    project.add_item(Note(id="deep"), nested.id)
    command = DeleteItemCommand(ctx, folder.id, confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    assert sorted(_removed_ids(state)) == ["deep", "folder", "nested", "note"]
    assert _removed_ids(state)[-1] == "folder"
    state.event_bus.emit.reset_mock()
    assert command.undo() is CommandResult.SUCCESS
    state.event_bus.emit.reset_mock()
    assert command.redo() is CommandResult.SUCCESS
    assert sorted(_removed_ids(state)) == ["deep", "folder", "nested", "note"]
    assert _removed_ids(state)[-1] == "folder"


def test_standalone_dataset_undo_restores_data_across_redo():
    ctx, _, project = _make_delete_setup()
    original = pd.DataFrame({"x": [1.0, 2.0, 3.0], "y": [4.0, 5.0, 6.0]})
    dataset = Dataset(id="data", name="Data", data=original.copy())
    project.add_item(dataset)
    column_ids = dict(dataset.column_ids)
    command = DeleteItemCommand(ctx, dataset.id, confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    for _ in range(2):
        assert command.undo() is CommandResult.SUCCESS
        restored = project.find_item("data")
        assert isinstance(restored, Dataset)
        assert restored.data is not None
        pd.testing.assert_frame_equal(restored.data, original)
        assert dict(restored.column_ids) == column_ids
        assert command.redo() is CommandResult.SUCCESS
        assert project.find_item("data") is None


def test_standalone_image_undo_restores_bytes():
    ctx, _, project = _make_delete_setup()
    image = Image(id="image")
    image.set_bytes(b"image payload")
    project.add_item(image)
    command = DeleteItemCommand(ctx, image.id, confirm=False)
    assert command.execute() is CommandResult.SUCCESS
    for _ in range(2):
        assert command.undo() is CommandResult.SUCCESS
        assert project.find_item("image").get_bytes() == b"image payload"
        assert command.redo() is CommandResult.SUCCESS
        assert project.find_item("image") is None
