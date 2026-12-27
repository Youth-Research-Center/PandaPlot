"""Tests for the item added/removed event payloads."""

import pytest

from pandaplot.models.events.event_data import (
    ChartCreatedData,
    DatasetCreatedData,
    DatasetDeletedData,
    ProjectItemAddedData,
    ProjectItemRemovedData,
)
from pandaplot.models.project.items import Folder, Note
from pandaplot.models.project.project import Project

ADDED = (ProjectItemAddedData, DatasetCreatedData, ChartCreatedData)
REMOVED = (ProjectItemRemovedData, DatasetDeletedData)


@pytest.fixture
def project_and_note():
    project = Project(name="P")
    folder = Folder(id="folder", name="Data")
    project.add_item(folder)
    note = Note(id="note", name="Lab note")
    project.add_item(note, parent_id=folder.id)
    return project, note


@pytest.mark.parametrize("cls", ADDED + REMOVED)
def test_to_dict_keeps_live_objects_and_round_trips(project_and_note, cls):
    project, note = project_and_note
    data = cls.for_item(project, note)

    payload = data.to_dict()

    assert payload["project"] is project
    assert (payload["item_id"], payload["item_type"], payload["item_name"], payload["parent_id"]) == ("note", "note", "Lab note", "folder")
    if cls in ADDED:
        assert payload["item"] is note
    else:
        assert payload["item_data"] is None
    assert cls.from_dict(payload) == data


@pytest.mark.parametrize(("cls", "alias"), [(DatasetCreatedData, "dataset_id"), (DatasetDeletedData, "dataset_id"), (ChartCreatedData, "chart_id")])
def test_id_alias(project_and_note, cls, alias):
    project, note = project_and_note

    assert cls.for_item(project, note).to_dict()[alias] == note.id


def test_top_level_item_reports_the_root_as_parent():
    project = Project(name="P")
    note = Note(name="n")
    project.add_item(note)

    assert ProjectItemAddedData.for_item(project, note).parent_id == project.root.id
