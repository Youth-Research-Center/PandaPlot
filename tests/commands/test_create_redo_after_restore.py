"""Undoing and redoing the creation of an item after a delete of it was undone (#827).

Undoing a delete puts a copy of the item in the project, so a create command that keeps using the object it made
brings back outdated content on redo.
"""
from collections.abc import Callable
from itertools import pairwise

import pandas as pd
import pytest

from pandaplot.app import build_app_context
from pandaplot.commands import Command
from pandaplot.commands.project.dataset import AddImportedDatasetsCommand
from pandaplot.commands.project.dataset.edit_command import EditCommand
from pandaplot.commands.project.folder import CreateFolderCommand
from pandaplot.commands.project.image import CopyImagesCommand
from pandaplot.commands.project.item import DeleteItemCommand, RenameItemCommand
from pandaplot.commands.project.note import CreateNoteCommand
from pandaplot.commands.project.note.edit_note_command import EditNoteCommand
from pandaplot.commands.project.sketch import AddSketchElementCommand, CreateSketchCommand
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_types import DatasetEvents, ProjectEvents
from pandaplot.models.project import Project
from pandaplot.models.project.items import Dataset, Folder, Image, ImageGallery, Item, ItemCollection, Note, Sketch
from pandaplot.models.project.items.sketch import LineElement
from pandaplot.models.state import AppContext

KINDS = ["note", "folder", "datasets", "sketch", "images"]
SEVERAL = ["datasets", "images"]


@pytest.fixture
def ctx(qtbot) -> AppContext:
    app_context = build_app_context()
    app_context.app_state.load_project(Project(name="P"))
    return app_context


@pytest.fixture
def project(ctx) -> Project:
    project = ctx.app_state.current_project
    project.add_item(Folder(id="folder", name="Folder"))
    project.add_item(Note(id="first", name="First"), parent_id="folder")
    project.add_item(ImageGallery(id="gallery", name="Gallery"))
    for image_id in ("a", "b", "c"):
        image = Image(id=image_id, name=image_id)
        image.set_bytes(image_id.encode())
        project.add_item(image, parent_id="gallery")
    return project


@pytest.fixture
def executor(ctx):
    return ctx.get_command_executor()


@pytest.fixture(autouse=True)
def dialogs(ctx, monkeypatch) -> list[tuple[str, str]]:
    """The (title, message) of every error dialog shown."""
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(ctx.get_command_executor(), "on_undo_redo_error", lambda _, operation: shown.append(("History reset", operation)))
    monkeypatch.setattr(ctx.get_manager(UIController), "show_error_message", lambda title, message, **_: shown.append((title, message)))
    return shown


@pytest.fixture
def events(ctx) -> list[tuple[str, dict]]:
    """The type and payload of every item added or removed event."""
    received: list[tuple[str, dict]] = []
    for event in (ProjectEvents.PROJECT_ITEM_ADDED, ProjectEvents.PROJECT_ITEM_REMOVED, DatasetEvents.DATASET_DELETED):
        ctx.event_bus.subscribe(event, lambda data, event=event: received.append((event, data)))
    return received


def _make(ctx: AppContext, kind: str) -> Command:
    match kind:
        case "note":
            return CreateNoteCommand(ctx, "New", content="old", folder_id="folder")
        case "folder":
            return CreateFolderCommand(ctx, "New", parent_id="folder")
        case "datasets":
            datasets = [Dataset(id=f"data{n}", name=f"Data {n}", data=pd.DataFrame({"x": [n, 2.0], "y": [3.0, 4.0]})) for n in range(3)]
            return AddImportedDatasetsCommand(ctx, datasets, folder_id="folder")
        case "sketch":
            return CreateSketchCommand(ctx, sketch_name="New", folder_id="folder")
        case _:
            return CopyImagesCommand(ctx, ["a", "b", "c"], "gallery")


def _new_ids(project: Project, before: list[tuple]) -> list[str]:
    known = {row[0] for row in before}
    return [row[0] for row in _tree(project) if row[0] not in known]


def _edit(ctx: AppContext, project: Project, item_id: str) -> Command | None:
    """A command that changes the content of the item; None for images, which have no content edits."""
    item = project.find_item(item_id)
    if isinstance(item, Note):
        return EditNoteCommand(ctx, item_id, "new")
    if isinstance(item, Folder):
        return CreateNoteCommand(ctx, "Inside", content="inside", folder_id=item_id)
    if isinstance(item, Dataset):
        return EditCommand(ctx, item_id, (0, 0), item.data.iloc[0, 0], 99.0)
    if isinstance(item, Sketch):
        return AddSketchElementCommand(ctx, item, item.layers[0].id, LineElement(id="line"))
    return None


def _content(item: Item) -> object:
    if isinstance(item, Image):
        return item.get_bytes()
    if isinstance(item, Note):
        return item.content
    if isinstance(item, Dataset):
        return item.data.to_dict("list")
    if isinstance(item, Sketch):
        return [(layer.id, [element.id for element in layer.elements]) for layer in item.layers]
    return None


def _tree(project: Project) -> list[tuple]:
    """Every item with its content, parents before children and siblings in order."""
    rows: list[tuple] = []

    def visit(items: list[Item]) -> None:
        for item in items:
            rows.append((item.id, type(item).__name__, item.name, item.parent_id, _content(item)))
            if isinstance(item, ItemCollection):
                visit(item.get_items())

    visit(project.get_root_items())
    assert {row[0] for row in rows} == set(project.items_index)
    return rows


def _refuse(monkeypatch, project: Project, method: str, *, call: int = 1) -> None:
    """Make call number `call` of `project.add_item` or `project.remove_item` raise."""
    original = getattr(project, method)
    calls = 0

    def refusing(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == call:
            raise OSError("boom")
        return original(*args, **kwargs)

    monkeypatch.setattr(project, method, refusing)


@pytest.mark.parametrize("kind", KINDS)
def test_every_step_is_reversed_and_replayed_exactly(ctx, project, executor, dialogs, kind):
    states = [_tree(project)]

    def run(command: Command) -> None:
        assert executor.execute_command(command) is True
        states.append(_tree(project))

    run(_make(ctx, kind))
    item_id = _new_ids(project, states[0])[0]
    edit = _edit(ctx, project, item_id)
    if edit is not None:
        run(edit)
    run(RenameItemCommand(ctx, item_id, "Renamed"))
    run(DeleteItemCommand(ctx, item_id, confirm=False))
    assert all(before != after for before, after in pairwise(states))

    for _ in range(2):
        for state in reversed(states[:-1]):
            assert executor.undo() is True
            assert _tree(project) == state
        for state in states[1:]:
            assert executor.redo() is True
            assert _tree(project) == state
    assert dialogs == []


@pytest.mark.parametrize("kind", KINDS)
def test_undo_and_redo_announce_the_items_like_execute(ctx, project, executor, events, kind):
    before = _tree(project)
    assert executor.execute_command(_make(ctx, kind)) is True
    created, new_ids = list(events), _new_ids(project, before)
    assert len(created) == len(new_ids)
    assert executor.execute_command(DeleteItemCommand(ctx, new_ids[0], confirm=False)) is True
    assert executor.undo() is True
    live = [project.find_item(item_id) for item_id in new_ids]

    events.clear()
    assert executor.undo() is True
    removed = list(events)
    assert len(removed) == len(new_ids)
    for (_, data), item in zip(removed, live, strict=True):
        assert item is not None
        assert item.id in data.values()
        announced = [value for value in data.values() if isinstance(value, Item)]
        assert all(value is item for value in announced)  # the object removed, not the one execute() made

    events.clear()
    assert executor.redo() is True
    assert [(event, set(data)) for event, data in events] == [(event, set(data)) for event, data in created]
    assert [project.find_item(item_id) for item_id in new_ids] == live
    for (_, data), item in zip(events, live, strict=True):
        assert item is not None
        assert item.id in data.values()


@pytest.mark.parametrize("kind", KINDS)
def test_undo_with_a_missing_item_changes_nothing_and_can_be_retried(ctx, project, executor, dialogs, events, monkeypatch, kind):
    before = _tree(project)
    command = _make(ctx, kind)
    assert executor.execute_command(command) is True
    created = _tree(project)
    ctx.app_state.mark_saved()
    events.clear()

    with monkeypatch.context() as patch:
        patch.delitem(project.items_index, _new_ids(project, before)[-1])
        assert executor.undo() is False

    assert _tree(project) == created
    assert executor.undo_stack == [command]
    assert executor.redo_stack == []
    assert ctx.app_state.is_modified is False
    assert events == []
    assert [title for title, _ in dialogs] == ["Undo Error"]
    assert "no longer in the project" in dialogs[0][1]

    assert executor.undo() is True
    assert _tree(project) == before


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("operation", ["undo", "redo"])
def test_a_refused_change_can_be_retried(ctx, project, executor, dialogs, events, monkeypatch, kind, operation):
    """For several items the second one is refused, so the first has to be put back where it was."""
    before = _tree(project)
    command = _make(ctx, kind)
    assert executor.execute_command(command) is True
    after = _tree(project)
    if operation == "redo":
        assert executor.undo() is True
    start, end = (after, before) if operation == "undo" else (before, after)
    parent = project.find_item("gallery" if kind == "images" else "folder")
    assert parent is not None
    modified_at = parent.modified_at
    ctx.app_state.mark_saved()
    events.clear()

    with monkeypatch.context() as patch:
        _refuse(patch, project, "remove_item" if operation == "undo" else "add_item", call=2 if kind in SEVERAL else 1)
        assert getattr(executor, operation)() is False

    assert _tree(project) == start
    assert parent.modified_at == modified_at
    assert getattr(executor, f"{operation}_stack") == [command]
    assert ctx.app_state.is_modified is False
    assert events == []
    assert [title for title, _ in dialogs] == [f"{operation.capitalize()} Error"]

    assert getattr(executor, operation)() is True
    assert _tree(project) == end


@pytest.mark.parametrize("kind", SEVERAL)
def test_a_refused_undo_restores_the_order_among_other_items(ctx, project, executor, dialogs, monkeypatch, kind):
    before = _tree(project)
    assert executor.execute_command(_make(ctx, kind)) is True
    parent_id = "gallery" if kind == "images" else "folder"
    other = Image(id="other", name="Other") if kind == "images" else Note(id="other", name="Other")
    parent = project.find_item(parent_id)
    assert isinstance(parent, ItemCollection)
    project.add_item(other, parent_id=parent_id, index=list(parent.items).index(_new_ids(project, before)[1]))
    created = _tree(project)

    with monkeypatch.context() as patch:
        _refuse(patch, project, "remove_item", call=3)
        assert executor.undo() is False

    assert _tree(project) == created


@pytest.mark.parametrize("kind", SEVERAL)
def test_a_creation_that_fails_halfway_adds_nothing(ctx, project, executor, dialogs, events, monkeypatch, kind):
    before = _tree(project)

    with monkeypatch.context() as patch:
        _refuse(patch, project, "add_item", call=3)
        assert executor.execute_command(_make(ctx, kind)) is False

    assert _tree(project) == before
    assert events == []
    assert executor.undo_stack == []


@pytest.mark.parametrize("kind", SEVERAL)
@pytest.mark.parametrize("operation", ["execute", "undo", "redo"])
def test_a_failure_that_cannot_be_reversed_resets_the_history(ctx, project, executor, dialogs, monkeypatch, kind, operation):
    command = _make(ctx, kind)
    if operation != "execute":
        assert executor.execute_command(command) is True
    if operation == "redo":
        assert executor.undo() is True
    ctx.app_state.mark_saved()
    run: Callable[[], bool] = (lambda: executor.execute_command(command)) if operation == "execute" else getattr(executor, operation)

    with monkeypatch.context() as patch:
        forward, back = ("remove_item", "add_item") if operation == "undo" else ("add_item", "remove_item")
        _refuse(patch, project, forward, call=2)
        _refuse(patch, project, back)
        assert run() is False

    assert dialogs[-1] == ("History reset", operation)
    assert executor.undo_stack == executor.redo_stack == []
    assert ctx.app_state.is_modified is True


def test_redoing_a_copy_without_its_gallery_adds_nothing(ctx, project, executor, dialogs):
    command = _make(ctx, "images")
    assert executor.execute_command(command) is True
    assert executor.undo() is True
    gallery = project.find_item("gallery")
    assert gallery is not None
    project.take_out_item(gallery)
    before = _tree(project)

    assert executor.redo() is False

    assert _tree(project) == before
    assert executor.redo_stack == [command]
    assert len(dialogs) == 1

    project.add_item(gallery)
    assert executor.redo() is True


def test_cleanup_releases_the_copied_images(ctx, project):
    command = CopyImagesCommand(ctx, ["a"], "gallery")
    command.execute()
    copy = project.find_item(command.created_image_ids[0])
    assert copy is not None
    command.undo()
    assert copy in command.created_images

    command.cleanup()

    assert command.created_images == []
