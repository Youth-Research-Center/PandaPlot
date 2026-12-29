"""Resolving item links against a project: renames, moves, deletes and their undo (#615)."""

import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.project.item.delete_item_command import DeleteItemCommand
from pandaplot.commands.project.item.move_item_command import MoveItemCommand
from pandaplot.commands.project.item.rename_item_command import RenameItemCommand
from pandaplot.models.project.items import Chart, Dataset, Folder, Image, ImageGallery, Note, Sketch
from pandaplot.models.project.project import Project
from pandaplot.services.note_links.item_link_targets import (
    item_link_options,
    item_to_open,
    link_target_for_item,
    project_link_resolver,
    resolve_item_link,
)
from pandaplot.services.note_links.item_links import BROKEN_ITEM_LINK_TOOLTIP, ItemLinkTarget
from pandaplot.services.note_render.latex_markdown_renderer import render_body_html

NOTE_SOURCE = "Outliers in [Raw data](pandaplot://item/ds-1), fit on [Fit](pandaplot://item/ch-1)."


@pytest.fixture
def ctx():
    app_context = build_app_context()
    project = Project(name="Lab")
    folder = Folder(id="folder-1", name="Week 1")
    project.add_item(folder)
    project.add_item(Dataset(id="ds-1", name="Raw data"), parent_id=folder.id)
    project.add_item(Chart(id="ch-1", name="Fit"))
    project.add_item(Folder(id="folder-2", name="Archive"))
    app_context.app_state.load_project(project)
    return app_context, project


def _render(project: Project) -> str:
    return render_body_html(NOTE_SOURCE, resolve_item_link=project_link_resolver(project), interactive_item_links=True)


def _execute(app_context, command) -> None:
    assert app_context.get_command_executor().execute_command(command)


def test_every_linkable_kind_resolves_and_folders_do_not():
    project = Project(name="Kinds")
    gallery = ImageGallery(id="gal-1", name="Photos")
    project.add_item(gallery)
    items = [Dataset(id="d", name="D"), Chart(id="c", name="C"), Note(id="n", name="N"), Sketch(id="s", name="S")]
    for item in items:
        project.add_item(item)
    project.add_item(Image(id="img-1", name="Photo"), parent_id=gallery.id)
    project.add_item(Folder(id="f", name="F"))

    resolved = {item_id: resolve_item_link(project, item_id) for item_id in ("d", "c", "n", "s", "gal-1", "img-1")}

    assert {item_id: (t.item_type, t.kind_label, t.name) for item_id, t in resolved.items() if t is not None} == {
        "d": ("dataset", "Dataset", "D"),
        "c": ("chart", "Chart", "C"),
        "n": ("note", "Note", "N"),
        "s": ("sketch", "Sketch", "S"),
        "gal-1": ("imagegallery", "Image gallery", "Photos"),
        "img-1": ("image", "Image", "Photo"),
    }
    assert resolve_item_link(project, "f") is None
    assert resolve_item_link(project, project.root.id) is None
    assert resolve_item_link(project, "missing") is None
    assert resolve_item_link(None, "d") is None
    assert link_target_for_item(None) is None


def test_rename_and_undo_change_the_shown_name(ctx):
    app_context, project = ctx

    _execute(app_context, RenameItemCommand(app_context, "ds-1", "Cleaned data"))

    html = _render(project)
    assert '<a class="item-link" href="pandaplot://item/ds-1" title="Dataset: Cleaned data">Cleaned data</a>' in html
    assert "Raw data" not in html

    app_context.get_command_executor().undo()
    assert '<a class="item-link" href="pandaplot://item/ds-1" title="Dataset: Raw data">Raw data</a>' in _render(project)


def test_moving_the_target_keeps_the_link_working(ctx):
    app_context, project = ctx

    _execute(app_context, MoveItemCommand(app_context, item_id="ds-1", item_type="dataset", source_folder_id="folder-1", target_folder_id="folder-2"))

    assert project.find_item("ds-1").parent_id == "folder-2"
    assert '<a class="item-link" href="pandaplot://item/ds-1" title="Dataset: Raw data">Raw data</a>' in _render(project)


def test_deleting_the_target_breaks_only_its_link_and_undo_restores_it(ctx):
    app_context, project = ctx
    executor = app_context.get_command_executor()

    _execute(app_context, DeleteItemCommand(app_context, "ch-1", confirm=False))

    html = _render(project)
    assert f'<s class="item-link-broken" title="{BROKEN_ITEM_LINK_TOOLTIP}">Fit</s>' in html
    assert 'href="pandaplot://item/ch-1"' not in html
    assert 'href="pandaplot://item/ds-1"' in html

    executor.undo()
    assert '<a class="item-link" href="pandaplot://item/ch-1" title="Chart: Fit">Fit</a>' in _render(project)

    executor.redo()
    assert f'<s class="item-link-broken" title="{BROKEN_ITEM_LINK_TOOLTIP}">Fit</s>' in _render(project)


def test_deleting_the_folder_holding_the_target_breaks_the_link_and_undo_restores_the_same_id(ctx):
    app_context, project = ctx

    _execute(app_context, DeleteItemCommand(app_context, "folder-1", confirm=False))

    assert project.find_item("ds-1") is None
    assert f'<s class="item-link-broken" title="{BROKEN_ITEM_LINK_TOOLTIP}">Raw data</s>' in _render(project)

    app_context.get_command_executor().undo()
    restored = project.find_item("ds-1")
    assert isinstance(restored, Dataset)
    assert restored.parent_id == "folder-1"
    assert '<a class="item-link" href="pandaplot://item/ds-1" title="Dataset: Raw data">Raw data</a>' in _render(project)


def test_the_resolver_reads_the_project_when_each_link_is_rendered(ctx):
    app_context, project = ctx
    resolve = project_link_resolver(project)

    _execute(app_context, RenameItemCommand(app_context, "ch-1", "Renamed fit"))

    assert resolve("ch-1") == ItemLinkTarget(item_id="ch-1", name="Renamed fit", item_type="chart", kind_label="Chart")


def test_item_to_open_is_the_item_or_an_images_gallery():
    project = Project(name="Open")
    gallery = ImageGallery(id="gal-1", name="Photos")
    album = ImageGallery(id="alb-1", name="Album")
    project.add_item(gallery)
    project.add_item(album, parent_id=gallery.id)
    project.add_item(Image(id="img-1", name="Photo"), parent_id=album.id)
    project.add_item(Dataset(id="ds-1", name="D"))
    project.add_item(Folder(id="f", name="F"))

    assert item_to_open(project, "ds-1") is project.find_item("ds-1")
    assert item_to_open(project, "gal-1") is gallery
    assert item_to_open(project, "img-1") is album
    assert item_to_open(project, "f") is None
    assert item_to_open(project, "missing") is None
    assert item_to_open(None, "ds-1") is None


def test_options_list_every_linkable_item_by_kind_with_duplicate_names_disambiguated():
    project = Project(name="Options")
    week1, week2 = Folder(id="w1", name="Week 1"), Folder(id="w2", name="Week 2")
    gallery = ImageGallery(id="gal", name="Photos")
    for folder in (week1, week2, gallery):
        project.add_item(folder)
    project.add_item(Dataset(id="d1", name="Raw"), parent_id=week1.id)
    project.add_item(Dataset(id="d2", name="Raw"), parent_id=week2.id)
    project.add_item(Dataset(id="d3", name="Averages"))
    project.add_item(Chart(id="c1", name="Raw"))
    project.add_item(Note(id="n1", name="This note"))
    project.add_item(Note(id="n2", name=""))
    project.add_item(Sketch(id="s1", name="Setup"))
    project.add_item(Image(id="i1", name="Photo"), parent_id=gallery.id)

    options = item_link_options(project, exclude_item_id="n1")

    assert [(option.target.item_id, option.target.item_type, option.label) for option in options] == [
        ("d3", "dataset", "Averages"),
        ("d1", "dataset", "Raw  (Week 1)"),
        ("d2", "dataset", "Raw  (Week 2)"),
        ("c1", "chart", "Raw"),
        ("n2", "note", "Untitled note"),
        ("s1", "sketch", "Setup"),
        ("gal", "imagegallery", "Photos"),
        ("i1", "image", "Photo"),
    ]
    assert item_link_options(None) == []
