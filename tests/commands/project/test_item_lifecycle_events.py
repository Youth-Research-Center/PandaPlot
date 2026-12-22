"""Every command that adds or removes items announces each one with the same payload, on execute, undo and redo."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from PySide6.QtGui import QImage

from pandaplot.analysis import AnalysisType, SignalAnalysisResult, SignalAnalysisType
from pandaplot.analysis.stats_types import StatTestType
from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.chart.analyze_chart_series_command import AnalyzeChartSeriesCommand
from pandaplot.commands.project.chart.apply_fit_command import ApplyFitCommand
from pandaplot.commands.project.chart.create_chart_command import CreateChartCommand
from pandaplot.commands.project.chart.transform_chart_series_command import TransformChartSeriesCommand
from pandaplot.commands.project.dataset.add_imported_datasets_command import AddImportedDatasetsCommand
from pandaplot.commands.project.dataset.analyze_measurements_command import AnalyzeMeasurementsCommand
from pandaplot.commands.project.dataset.apply_signal_analysis_result_command import ApplySignalAnalysisResultCommand
from pandaplot.commands.project.dataset.create_empty_dataset_command import CreateEmptyDatasetCommand
from pandaplot.commands.project.dataset.descriptive_stats_command import DescriptiveStatsCommand
from pandaplot.commands.project.dataset.statistical_test_command import StatisticalTestCommand
from pandaplot.commands.project.folder.create_folder_command import CreateFolderCommand
from pandaplot.commands.project.image.copy_images_command import CopyImagesCommand
from pandaplot.commands.project.image.create_image_from_bytes_command import CreateImageFromBytesCommand
from pandaplot.commands.project.image.create_image_gallery_command import CreateImageGalleryCommand
from pandaplot.commands.project.image.import_images_command import ImportImagesCommand
from pandaplot.commands.project.item.delete_item_command import DeleteItemCommand
from pandaplot.commands.project.note.create_note_command import CreateNoteCommand
from pandaplot.commands.project.sketch.create_sketch_command import CreateSketchCommand
from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.events.event_types import ProjectEvents
from pandaplot.models.project.items import Chart, ColumnRole, Dataset, Folder, Image, ImageGallery, Note
from pandaplot.models.project.project import Project
from pandaplot.models.state import AppState

ADDED = ProjectEvents.PROJECT_ITEM_ADDED
REMOVED = ProjectEvents.PROJECT_ITEM_REMOVED


@dataclass
class Env:
    context: Mock
    project: Project
    folder_id: str | None
    tmp_path: Path


@pytest.fixture(params=["folder", "root"])
def env(request, tmp_path, qapp) -> Env:
    bus = EventBus()
    app_state = AppState(bus)
    project = Project(name="P")
    app_state.load_project(project)
    context = Mock()
    context.event_bus = bus
    context.get_app_state.return_value = app_state

    folder_id = None
    if request.param == "folder":
        project.add_item(Folder(id="folder", name="Folder"))
        folder_id = "folder"
    return Env(context, project, folder_id, tmp_path)


def _source(env: Env) -> Dataset:
    dataset = Dataset(id="source", name="Source", data=pd.DataFrame({"x": [1.0, 2.0, 3.0, 4.0], "y": [2.0, 4.0, 5.0, 9.0]}))
    env.project.add_item(dataset, parent_id=env.folder_id)
    return dataset


def _column_id(dataset: Dataset, name: str) -> str:
    column_id = dataset.column_id(name)
    assert column_id is not None
    return column_id


def _chart(env: Env) -> Chart:
    source = _source(env)
    chart = Chart(id="chart", name="Chart")
    chart.add_data_series(dataset_id=source.id, x_column_id=_column_id(source, "x"), y_column_id=_column_id(source, "y"),
                          x_column="x", y_column="y", label="y")
    env.project.add_item(chart, parent_id=env.folder_id)
    return chart


def _gallery(env: Env, gallery_id: str = "gallery") -> ImageGallery:
    gallery = ImageGallery(id=gallery_id, name=gallery_id)
    env.project.add_item(gallery, parent_id=env.folder_id)
    return gallery


def _image_bytes(env: Env) -> Command:
    _gallery(env)
    return CreateImageFromBytesCommand(env.context, "gallery", "plot", b"png", 4, 4)


def _import_images(env: Env) -> Command:
    _gallery(env)
    paths = []
    for name in ("first", "second"):
        path = env.tmp_path / f"{name}.png"
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(0)
        assert image.save(str(path))
        paths.append(str(path))
    return ImportImagesCommand(env.context, "gallery", paths)


def _copy_images(env: Env) -> Command:
    source = _gallery(env, "source-gallery")
    image = Image(id="image", name="image", storage_mode="external")
    env.project.add_item(image, parent_id=source.id)
    _gallery(env)
    return CopyImagesCommand(env.context, ["image"], "gallery")


def _apply_fit(env: Env) -> Command:
    chart = _chart(env)
    x = np.array([1.0, 2.0, 3.0])
    results = Mock(
        fit_type="linear", equation="y = 2*x", x_fit=x, y_fit=2 * x, x_data=x, param_names=["slope"], params={"slope": 2.0},
        errors=np.array([0.1]), r_squared=0.99, confidence_lower=None, confidence_upper=None,
    )
    return ApplyFitCommand(env.context, chart.id, results, "source", "x_id", "y_id")


def _measurements(env: Env) -> Command:
    source = _source(env)
    roles = {_column_id(source, "x"): ColumnRole.CONTROLLED, _column_id(source, "y"): ColumnRole.MEASURED}
    return AnalyzeMeasurementsCommand(env.context, source.id, roles, folder_id=env.folder_id)


def _signal(env: Env) -> Command:
    result = SignalAnalysisResult(
        analysis_type=SignalAnalysisType.FFT, analysis_name="FFT", source_columns=["y"], data=pd.DataFrame({"f": [0.0, 1.0]}),
    )
    return ApplySignalAnalysisResultCommand(env.context, None, env.folder_id, result)


def _descriptive(env: Env) -> Command:
    _source(env)
    return DescriptiveStatsCommand(env.context, "source", ["x", "y"], folder_id=env.folder_id)


def _statistical(env: Env) -> Command:
    _source(env)
    return StatisticalTestCommand(env.context, "source", StatTestType.PAIRED_T, ["x", "y"], folder_id=env.folder_id)


def _analyze_series(env: Env) -> Command:
    _chart(env)
    return AnalyzeChartSeriesCommand(env.context, "chart", 0, AnalysisType.DERIVATIVE, folder_id=env.folder_id)


def _transform_series(env: Env) -> Command:
    _chart(env)
    return TransformChartSeriesCommand(env.context, "chart", 0, "y", "y * 2", folder_id=env.folder_id)


CREATIONS: dict[str, Callable[[Env], Command]] = {
    "note": lambda env: CreateNoteCommand(env.context, folder_id=env.folder_id),
    "folder": lambda env: CreateFolderCommand(env.context, "New", env.folder_id),
    "image gallery": lambda env: CreateImageGalleryCommand(env.context, "New", env.folder_id),
    "image from bytes": _image_bytes,
    "imported images": _import_images,
    "copied images": _copy_images,
    "sketch": lambda env: CreateSketchCommand(env.context, folder_id=env.folder_id),
    "chart": lambda env: CreateChartCommand(env.context, Chart(name="C"), env.folder_id),
    "chart analysis": _analyze_series,
    "chart transform": _transform_series,
    "measurement analysis": _measurements,
    "fit report": _apply_fit,
    "imported datasets": lambda env: AddImportedDatasetsCommand(env.context, [Dataset(name="a"), Dataset(name="b")], env.folder_id),
    "empty dataset": lambda env: CreateEmptyDatasetCommand(env.context, env.folder_id, "Empty"),
    "statistical test": _statistical,
    "signal result": _signal,
    "descriptive statistics": _descriptive,
}


def _snapshot(project: Project) -> dict[str, tuple[str, str, str | None]]:
    return {item.id: (type(item).__name__.lower(), item.name, item.parent_id) for item in project.get_all_items()}


def _run(env: Env, operation: Callable[[], CommandResult], expected_event: str) -> list[dict]:
    """Run `operation` and check it announces exactly the items it added or removed."""
    events: list[tuple[str, dict]] = []
    handlers = {name: (lambda data, name=name: events.append((name, data))) for name in (ADDED, REMOVED)}
    for name, handler in handlers.items():
        env.context.event_bus.subscribe(name, handler)
    before = _snapshot(env.project)
    assert operation() is CommandResult.SUCCESS
    after = _snapshot(env.project)
    for name, handler in handlers.items():
        env.context.event_bus.unsubscribe(name, handler)

    changed = after.keys() - before.keys() if expected_event == ADDED else before.keys() - after.keys()
    assert changed
    assert [name for name, _ in events] == [expected_event] * len(changed)
    assert sorted(data["item_id"] for _, data in events) == sorted(changed)
    state = after if expected_event == ADDED else before
    for _, data in events:
        assert (data["item_type"], data["item_name"], data["parent_id"]) == state[data["item_id"]]
        assert data["project"] is env.project
        if data["item_type"] == "dataset" and "dataset_id" in data:
            assert data["dataset_id"] == data["item_id"]
        if expected_event == ADDED:
            assert data["item"] is env.project.find_item(data["item_id"])
    return [data for _, data in events]


@pytest.mark.parametrize("name", CREATIONS)
def test_creation_announces_each_item(env: Env, name: str) -> None:
    command = CREATIONS[name](env)

    executed = _run(env, command.execute, ADDED)
    _run(env, command.undo, REMOVED)
    redone = _run(env, command.redo, ADDED)

    assert [set(data) for data in redone] == [set(data) for data in executed]


def test_delete_announces_each_descendant_with_its_snapshot(env: Env) -> None:
    env.project.add_item(Folder(id="doomed", name="Doomed"), parent_id=env.folder_id)
    env.project.add_item(Folder(id="inner", name="Inner"), parent_id="doomed")
    env.project.add_item(Note(id="deep", name="Deep"), parent_id="inner")
    command = DeleteItemCommand(env.context, "doomed", confirm=False)

    executed = _run(env, command.execute, REMOVED)
    assert [data["item_id"] for data in executed] == ["deep", "inner", "doomed"]
    assert all(data["item_data"]["id"] == data["item_id"] for data in executed)

    # Undo restores the subtree in one step and announces its top item only.
    added: list[dict] = []
    env.context.event_bus.subscribe(ADDED, added.append)
    assert command.undo() is CommandResult.SUCCESS
    env.context.event_bus.unsubscribe(ADDED, added.append)
    assert [(data["item_id"], data["item_type"], data["parent_id"]) for data in added] == [
        ("doomed", "folder", env.folder_id or env.project.root.id),
    ]

    redone = _run(env, command.redo, REMOVED)
    assert [set(data) for data in redone] == [set(data) for data in executed]


@pytest.mark.parametrize("name", ["imported images", "copied images", "imported datasets", "empty dataset"])
def test_undo_of_an_already_removed_item_announces_nothing(env: Env, name: str) -> None:
    before = set(_snapshot(env.project))
    command = CREATIONS[name](env)
    setup = set(_snapshot(env.project))
    assert command.execute() is CommandResult.SUCCESS
    for item_id in set(_snapshot(env.project)) - setup - before:
        env.project.remove_item_by_id(item_id)
    removed: list[dict] = []
    env.context.event_bus.subscribe(REMOVED, removed.append)

    assert command.undo() is CommandResult.SUCCESS
    assert removed == []
