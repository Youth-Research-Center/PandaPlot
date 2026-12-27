"""The Project Info box of the Project Explorer: name, file, item count and last-saved time.

Every change goes through the real commands, EventBus and project files; only dialogs are replaced.
"""

import os
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QAccessible, QColor, QImage
from PySide6.QtWidgets import QLabel

from pandaplot.app import build_app_context, offer_recovered_untitled_project
from pandaplot.commands.project.dataset import CreateEmptyDatasetCommand
from pandaplot.commands.project.dataset.add_imported_datasets_command import AddImportedDatasetsCommand
from pandaplot.commands.project.folder import CreateFolderCommand
from pandaplot.commands.project.image import CreateImageGalleryCommand, ImportImagesCommand
from pandaplot.commands.project.item import DeleteItemCommand
from pandaplot.commands.project.note import CreateNoteCommand
from pandaplot.commands.project.note.edit_note_command import EditNoteCommand
from pandaplot.commands.project.project import RenameProjectCommand
from pandaplot.commands.project.project.close_project_command import CloseProjectCommand
from pandaplot.commands.project.project.load_project_command import LoadProjectCommand
from pandaplot.commands.project.project.save_project_command import SaveProjectAsCommand, SaveProjectCommand
from pandaplot.gui.components.sidebar.project.project_view_panel import ProjectViewPanel
from pandaplot.models.events.event_types import ThemeEvents
from pandaplot.models.project import Project
from pandaplot.models.project.items import Dataset, Folder, ImageGallery, Note
from pandaplot.models.state.config import Theme
from pandaplot.services.autosave import AutoSaveManager
from pandaplot.services.autosave.recovery import recovery_dir, session_recovery_path
from pandaplot.services.data_managers.project_manager import ProjectManager
from pandaplot.services.theme import ThemeManager
from pandaplot.utils.datetime import format_local_timestamp
from pandaplot.utils.examples import discover_example_projects
from tests.gui.theme_testing import theme_manager_for

OLD = 1_600_000_000.0
OLDER = 1_500_000_000.0


class _Box:
    """The panel under test with shortcuts for driving the application around it."""

    def __init__(self, panel: ProjectViewPanel, app_context, qtbot, monkeypatch: pytest.MonkeyPatch) -> None:
        self.panel = panel
        self.context = app_context
        self.state = app_context.get_app_state()
        self.qtbot = qtbot
        self._monkeypatch = monkeypatch

    def lines(self) -> list[str]:
        """The lines a user sees in the box, top to bottom."""
        return [label.text() for label in self.panel.title_frame.findChildren(QLabel) if label.isVisible()]

    def run(self, command) -> None:
        self.context.get_command_executor().execute_command(command)

    def undo(self) -> None:
        self.context.get_command_executor().undo()

    def redo(self) -> None:
        self.context.get_command_executor().redo()

    def choose_save_path(self, path: Path) -> None:
        self._monkeypatch.setattr(self.context.get_ui_controller(), "show_save_project_dialog", lambda **_kwargs: str(path))

    def save(self, command_type: type[SaveProjectCommand] = SaveProjectCommand) -> None:
        self.run(command_type(self.context))
        self.qtbot.waitUntil(lambda: not self.state.is_saving, timeout=10000)

    def open(self, path: Path, *, as_untitled_copy: bool = False) -> None:
        ended: list[bool] = []
        self.run(LoadProjectCommand(self.context, str(path), as_untitled_copy=as_untitled_copy, on_finished=lambda: ended.append(True)))
        self.qtbot.waitUntil(lambda: bool(ended), timeout=10000)

    def write_project(self, project: Project, path: Path, modified: float) -> Path:
        self.context.get_manager(ProjectManager).save_project(project, str(path))
        os.utime(path, (modified, modified))
        return path


@pytest.fixture
def box(qtbot, monkeypatch):
    app_context = build_app_context()
    controller = app_context.get_ui_controller()
    for name in ("show_info_message", "show_warning_message", "show_error_message"):
        monkeypatch.setattr(controller, name, lambda *_args, **_kwargs: None)
    monkeypatch.setattr(controller, "show_question", lambda *_args, **_kwargs: True)
    panel = ProjectViewPanel(app_context=app_context)
    qtbot.addWidget(panel)
    panel.resize(300, 500)
    panel.show()
    qtbot.waitExposed(panel)
    yield _Box(panel, app_context, qtbot, monkeypatch)
    app_context.task_scheduler.threadpool.waitForDone(5000)


def _saved_at(timestamp: float) -> str:
    return f"Last saved: {format_local_timestamp(timestamp)}"


def _project(*items, name: str = "Demo") -> Project:
    project = Project(name=name)
    for item in items:
        project.add_item(item)
    return project


def _folder_with_two_notes() -> Folder:
    folder = Folder(id="folder", name="Data")
    folder.add_item(Note(id="note-1", name="One"))
    folder.add_item(Note(id="note-2", name="Two"))
    return folder


# File and last-saved time


def test_without_a_project_the_box_says_only_that(box) -> None:
    assert box.lines() == ["No project loaded"]


def test_closing_the_project_leaves_no_details_behind(box, tmp_path) -> None:
    box.open(box.write_project(_project(Note(name="N")), tmp_path / "demo.pplot", OLD))

    box.run(CloseProjectCommand(box.context))

    assert box.lines() == ["No project loaded"]


def test_a_new_project_says_it_was_never_saved(box) -> None:
    box.state.load_project(_project())

    assert box.lines() == ["Demo", "Unsaved project", "0 items", "Not saved yet"]


def test_an_opened_project_shows_its_file_and_when_that_was_written(box, tmp_path) -> None:
    path = box.write_project(_project(Note(name="N")), tmp_path / "demo.pplot", OLD)

    box.open(path)

    assert box.lines() == ["Demo", f"File: {path}", "1 item", _saved_at(OLD)]


def test_undo_and_redo_of_opening_a_project_show_the_open_projects_file(box, tmp_path) -> None:
    first = box.write_project(_project(name="First"), tmp_path / "first.pplot", OLDER)
    second = box.write_project(_project(Note(name="N"), name="Second"), tmp_path / "second.pplot", OLD)
    box.open(first)
    box.open(second)

    box.undo()
    assert box.lines() == ["First", f"File: {first}", "0 items", _saved_at(OLDER)]
    box.redo()
    assert box.lines() == ["Second", f"File: {second}", "1 item", _saved_at(OLD)]


def test_the_first_save_of_an_untitled_project_shows_the_new_file(box, tmp_path) -> None:
    box.state.load_project(_project())
    path = tmp_path / "first.pplot"
    box.choose_save_path(path)

    box.save()

    assert box.lines() == ["Demo", f"File: {path}", "0 items", _saved_at(path.stat().st_mtime)]


def test_save_as_shows_the_new_file(box, tmp_path) -> None:
    box.open(box.write_project(_project(), tmp_path / "old.pplot", OLD))
    path = tmp_path / "new.pplot"
    box.choose_save_path(path)

    box.save(SaveProjectAsCommand)

    assert box.lines() == ["Demo", f"File: {path}", "0 items", _saved_at(path.stat().st_mtime)]


def test_an_ordinary_save_updates_the_time(box, tmp_path) -> None:
    path = box.write_project(_project(), tmp_path / "demo.pplot", OLD)
    box.open(path)

    box.save()

    assert path.stat().st_mtime > OLD
    assert box.lines()[3] == _saved_at(path.stat().st_mtime)


def test_save_as_from_the_unsaved_changes_question_shows_the_new_file(box, tmp_path, monkeypatch) -> None:
    """This save runs without SaveProjectCommand, so it announces itself with PROJECT_SAVED only."""
    from pandaplot.commands.project.project.unsaved_changes import confirm_discard_unsaved_changes

    box.state.load_project(_project())
    box.state.mark_modified()
    path = tmp_path / "kept.pplot"
    box.choose_save_path(path)
    monkeypatch.setattr(box.context.get_ui_controller(), "show_save_as_discard_cancel", lambda *_args: "save_as")

    assert confirm_discard_unsaved_changes(box.context)

    assert box.lines() == ["Demo", f"File: {path}", "0 items", _saved_at(path.stat().st_mtime)]


def test_a_failed_save_as_keeps_the_old_file_and_time(box, tmp_path) -> None:
    path = box.write_project(_project(), tmp_path / "demo.pplot", OLD)
    box.open(path)
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    box.choose_save_path(blocker / "new.pplot")

    box.save(SaveProjectAsCommand)

    assert box.lines() == ["Demo", f"File: {path}", "0 items", _saved_at(OLD)]


def test_an_edit_during_a_first_save_does_not_announce_the_unfinished_file(box, tmp_path, monkeypatch) -> None:
    """The save sets the project's path on the worker thread before the file exists."""
    box.state.load_project(_project())
    manager = box.context.get_manager(ProjectManager)
    path = tmp_path / "slow.pplot"
    box.choose_save_path(path)
    started, release = threading.Event(), threading.Event()
    real_save = manager.save_project

    def slow_save(project: Project, file_path: str) -> bool:
        started.set()
        assert release.wait(10)
        return real_save(project, file_path)

    monkeypatch.setattr(manager, "save_project", slow_save)
    try:
        box.run(SaveProjectCommand(box.context))
        assert started.wait(10)
        box.run(RenameProjectCommand(box.context, "Renamed"))
        assert box.lines() == ["Renamed", "Unsaved project", "0 items", "Not saved yet"]
    finally:
        release.set()
    box.qtbot.waitUntil(lambda: not box.state.is_saving, timeout=10000)

    assert box.lines() == ["Renamed", f"File: {path}", "0 items", _saved_at(path.stat().st_mtime)]


def test_an_example_opens_as_a_project_that_was_never_saved(box) -> None:
    box.open(Path(discover_example_projects()[0].path))

    lines = box.lines()
    assert lines[1] == "Unsaved project"
    assert lines[3] == "Not saved yet"


def test_writing_a_recovery_copy_is_not_a_save(box) -> None:
    manager = box.context.get_manager(AutoSaveManager)
    box.state.load_project(_project())
    box.state.mark_modified()

    manager._on_timer()
    box.qtbot.waitUntil(lambda: not manager._recovery_write_in_flight, timeout=10000)

    assert session_recovery_path().is_file()
    assert box.lines()[1::2] == ["Unsaved project", "Not saved yet"]


def test_a_restored_recovery_copy_was_never_saved(box, monkeypatch) -> None:
    recovery_dir().mkdir(parents=True)
    box.write_project(_project(Note(name="N")), recovery_dir() / "untitled-crashed.pplot", OLD)
    monkeypatch.setattr(box.context.get_ui_controller(), "show_choice", lambda *_args: True)

    offer_recovered_untitled_project(box.context)
    box.qtbot.waitUntil(lambda: box.state.has_project, timeout=10000)

    assert box.lines() == ["Demo", "Unsaved project", "1 item", "Not saved yet"]


def test_a_project_whose_file_is_gone_does_not_invent_a_time(box, tmp_path) -> None:
    project = _project()
    project.project_file_path = str(tmp_path / "missing.pplot")

    box.state.load_project(project)

    assert box.lines()[3] == "Last saved: unknown"


# Name and item count


def test_renaming_the_project_updates_the_name_with_undo_and_redo(box) -> None:
    box.state.load_project(_project())

    box.run(RenameProjectCommand(box.context, "Renamed"))
    assert box.lines()[0] == "Renamed"
    box.undo()
    assert box.lines()[0] == "Demo"
    box.redo()
    assert box.lines()[0] == "Renamed"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (lambda context: CreateNoteCommand(context), "1 item"),
        (lambda context: CreateEmptyDatasetCommand(context, dataset_name="Data"), "1 item"),
        (lambda context: CreateImageGalleryCommand(context), "1 item"),
        (lambda context: CreateFolderCommand(context), "0 items, 1 folder"),
    ],
    ids=["note", "dataset", "gallery", "folder"],
)
def test_creating_an_item_updates_the_count_with_undo_and_redo(box, command: Callable, expected: str) -> None:
    box.state.load_project(_project())
    assert box.lines()[2] == "0 items"

    box.run(command(box.context))
    assert box.lines()[2] == expected
    box.undo()
    assert box.lines()[2] == "0 items"
    box.redo()
    assert box.lines()[2] == expected


def test_deleting_a_folder_counts_its_children_too_with_undo_and_redo(box) -> None:
    box.state.load_project(_project(_folder_with_two_notes(), Note(id="top", name="Top")))
    assert box.lines()[2] == "3 items, 1 folder"

    box.run(DeleteItemCommand(box.context, "folder"))
    assert box.lines()[2] == "1 item"
    box.undo()
    assert box.lines()[2] == "3 items, 1 folder"
    box.redo()
    assert box.lines()[2] == "1 item"


def test_imports_update_the_count_with_undo_and_redo(box, tmp_path) -> None:
    box.state.load_project(_project(ImageGallery(id="gallery", name="Photos")))
    picture = QImage(4, 4, QImage.Format.Format_RGB32)
    picture.fill(QColor("red"))
    sources = [str(tmp_path / name) for name in ("a.png", "b.png")]
    assert all(picture.save(source) for source in sources)
    datasets = [Dataset(id=f"sheet-{i}", name=f"Sheet {i}", data=pd.DataFrame({"x": [i]})) for i in range(3)]

    box.run(ImportImagesCommand(box.context, "gallery", sources))
    assert box.lines()[2] == "3 items"
    box.run(AddImportedDatasetsCommand(box.context, datasets))
    assert box.lines()[2] == "6 items"
    box.undo()
    assert box.lines()[2] == "3 items"
    box.undo()
    assert box.lines()[2] == "1 item"
    box.redo()
    box.redo()
    assert box.lines()[2] == "6 items"


def test_nested_folders_are_counted_apart_from_items_and_galleries_are_items(box) -> None:
    outer = _folder_with_two_notes()
    outer.add_item(Folder(id="inner", name="Inner"))

    box.state.load_project(_project(outer, ImageGallery(id="gallery", name="Photos")))

    assert box.lines()[2] == "3 items, 2 folders"


def test_edits_and_saves_do_not_read_or_rebuild_more_than_they_change(box, tmp_path, monkeypatch) -> None:
    path = box.write_project(_project(Note(id="note", name="N")), tmp_path / "demo.pplot", OLD)
    box.open(path)
    file_reads: list[str] = []
    tree_builds: list[Project] = []
    real_getmtime = os.path.getmtime
    monkeypatch.setattr(
        "pandaplot.gui.components.sidebar.project.project_view_panel.os",
        SimpleNamespace(path=SimpleNamespace(getmtime=lambda p: file_reads.append(p) or real_getmtime(p))),
        raising=False,
    )
    monkeypatch.setattr(box.panel.project_tree_manager, "update_project_tree", tree_builds.append)

    box.run(EditNoteCommand(box.context, "note", "text"))
    assert file_reads == []
    tree_builds.clear()
    box.save()

    assert file_reads == [str(path)]
    assert tree_builds == []


# Layout, theme and accessibility


def test_a_long_path_and_name_do_not_widen_the_panel_and_stay_readable(box, tmp_path) -> None:
    box.state.load_project(_project())
    before = box.panel.minimumSizeHint().width()
    folder = tmp_path / ("a-rather-long-folder-name-" * 6)
    folder.mkdir()
    path = box.write_project(_project(name="A long project name " * 10), folder / "measurements.pplot", OLD)

    box.open(path)
    box.qtbot.wait(10)

    assert box.panel.minimumSizeHint().width() == before
    assert box.panel.width() == 300
    label = box.panel.project_file_label
    assert label.displayed_text().endswith(".pplot")
    assert "…" in label.displayed_text()
    assert label.fontMetrics().horizontalAdvance(label.displayed_text()) <= label.contentsRect().width()
    assert label.toolTip() == f"File: {path}"
    assert QAccessible.queryAccessibleInterface(label).text(QAccessible.Text.Name) == f"File: {path}"


def _strongest_text_color(label: QLabel, background: QColor) -> QColor:
    image = label.window().grab(QRect(label.mapTo(label.window(), label.rect().topLeft()), label.size())).toImage()

    def distance(color: QColor) -> int:
        return abs(color.red() - background.red()) + abs(color.green() - background.green()) + abs(color.blue() - background.blue())

    pixels = (image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height()))
    return max(pixels, key=distance)


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_every_detail_line_is_drawn_in_the_themes_secondary_color(box, monkeypatch, theme: Theme) -> None:
    box.state.load_project(_project(Note(name="N")))
    themed = theme_manager_for(theme)
    manager = box.context.get_manager(ThemeManager)
    monkeypatch.setattr(manager, "get_design_tokens", themed.get_design_tokens)
    monkeypatch.setattr(manager, "get_surface_palette", themed.get_surface_palette)
    palette = themed.get_surface_palette()

    box.context.event_bus.emit(ThemeEvents.THEME_CHANGED, {})

    labels = [label for label in box.panel.title_frame.findChildren(QLabel) if label.isVisible()][1:]
    assert len(labels) == 3
    for label in labels:
        drawn = _strongest_text_color(label, QColor(palette["card_bg"]))
        assert abs(drawn.lightness() - QColor(palette["secondary_fg"]).lightness()) < 30, (label.text(), drawn.name())
