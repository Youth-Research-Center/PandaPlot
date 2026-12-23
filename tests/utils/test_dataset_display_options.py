"""Tests for dataset_display_options -- the folder-path disambiguation used
by dataset-selection combo boxes when two datasets share a name (issue #114).
"""

from pandaplot.models.project import Project
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.items.folder import Folder
from pandaplot.utils.item_display_options import dataset_display_options


def test_unique_names_are_left_plain():
    project = Project(name="Test Project")
    a = Dataset(name="Sensor A")
    b = Dataset(name="Sensor B")
    project.add_item(a)
    project.add_item(b)

    options = dict(dataset_display_options(project))

    assert options[a.id] == "Sensor A"
    assert options[b.id] == "Sensor B"


def test_duplicate_names_are_suffixed_with_folder_path():
    project = Project(name="Test Project")
    runs = Folder(name="Runs")
    trial2 = Folder(name="Trial 2")
    project.add_item(runs)
    project.add_item(trial2, runs.id)

    root_dataset = Dataset(name="Sensor A")
    nested_dataset = Dataset(name="Sensor A")
    project.add_item(root_dataset)
    project.add_item(nested_dataset, trial2.id)

    options = dict(dataset_display_options(project))

    assert options[root_dataset.id] == "Sensor A  (project root)"
    assert options[nested_dataset.id] == "Sensor A  (Runs / Trial 2)"


def test_options_preserve_get_all_items_order():
    project = Project(name="Test Project")
    a = Dataset(name="Sensor A")
    b = Dataset(name="Sensor B")
    project.add_item(a)
    project.add_item(b)

    ids = [item_id for item_id, _ in dataset_display_options(project)]

    assert ids == [a.id, b.id]


def test_non_dataset_items_are_excluded():
    project = Project(name="Test Project")
    folder = Folder(name="Runs")
    dataset = Dataset(name="Sensor A")
    project.add_item(folder)
    project.add_item(dataset, folder.id)

    options = dataset_display_options(project)

    assert [item_id for item_id, _ in options] == [dataset.id]


def test_duplicates_in_the_same_folder_are_numbered():
    project = Project(name="Test Project")
    runs = Folder(name="Runs")
    project.add_item(runs)
    first, second, root_dataset = (Dataset(name="Data") for _ in range(3))
    project.add_item(first, runs.id)
    project.add_item(second, runs.id)
    project.add_item(root_dataset)

    options = dict(dataset_display_options(project))

    assert options == {first.id: "Data  (Runs) #1", second.id: "Data  (Runs) #2", root_dataset.id: "Data  (project root)"}


def test_a_name_that_looks_like_a_suffixed_label_stays_plain_and_unique():
    project = Project(name="Test Project")
    runs = Folder(name="Runs")
    project.add_item(runs)
    nested, root_dataset = Dataset(name="Data"), Dataset(name="Data")
    project.add_item(nested, runs.id)
    project.add_item(root_dataset)
    lookalike, numbered_lookalike = Dataset(name="Data  (Runs)"), Dataset(name="Data  (Runs) #1")
    project.add_item(lookalike)
    project.add_item(numbered_lookalike)

    options = dict(dataset_display_options(project))

    assert options == {
        nested.id: "Data  (Runs) #2",
        root_dataset.id: "Data  (project root)",
        lookalike.id: "Data  (Runs)",
        numbered_lookalike.id: "Data  (Runs) #1",
    }
