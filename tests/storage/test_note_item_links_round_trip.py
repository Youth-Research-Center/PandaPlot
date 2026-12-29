"""Item links in notes and in the project notes field survive saving and loading a project (#615)."""

import zipfile

import pandas as pd

from pandaplot.app import create_project_data_manager
from pandaplot.models.project.items import Chart, Dataset, Folder, Note
from pandaplot.models.project.project import Project
from pandaplot.services.note_links.item_link_targets import project_link_resolver
from pandaplot.services.note_render.latex_markdown_renderer import render_body_html

NOTE_CONTENT = "😀 Outliers in [Raw data](pandaplot://item/ds-1) (see [Fit](pandaplot://item/ch-1)), gone: [Old](pandaplot://item/gone-1)\r\n"
DESCRIPTION = "Start with [Raw data](pandaplot://item/ds-1).\n\n`[code](pandaplot://item/ds-1)`"


def _project() -> Project:
    project = Project(name="Links", description=DESCRIPTION)
    project.add_item(Folder(id="folder-1", name="Week 1"))
    project.add_item(Dataset(id="ds-1", name="Raw data", data=pd.DataFrame({"x": [1, 2]})), parent_id="folder-1")
    project.add_item(Chart(id="ch-1", name="Pendulum fit"))
    project.add_item(Note(id="note-1", name="Findings", content=NOTE_CONTENT))
    return project


def test_links_round_trip_byte_for_byte_and_still_resolve(tmp_path):
    manager = create_project_data_manager()
    path = str(tmp_path / "links.pplot")

    manager.save(_project(), path)
    loaded = manager.load(path)

    note = loaded.find_item("note-1")
    assert isinstance(note, Note)
    assert note.content.encode("utf-8") == NOTE_CONTENT.encode("utf-8")
    assert loaded.description.encode("utf-8") == DESCRIPTION.encode("utf-8")
    html = render_body_html(note.content, resolve_item_link=project_link_resolver(loaded), interactive_item_links=True)
    assert '<a class="item-link" href="pandaplot://item/ds-1" title="Dataset: Raw data">Raw data</a>' in html
    assert '<a class="item-link" href="pandaplot://item/ch-1" title="Chart: Pendulum fit">Pendulum fit</a>' in html
    assert '<s class="item-link-broken"' in html


def test_the_saved_markdown_keeps_the_link_syntax(tmp_path):
    path = tmp_path / "links.pplot"

    create_project_data_manager().save(_project(), str(path))

    with zipfile.ZipFile(path) as archive:
        markdown_files = [name for name in archive.namelist() if name.endswith(".md")]
        assert len(markdown_files) == 1
        assert archive.read(markdown_files[0]).decode("utf-8") == NOTE_CONTENT
