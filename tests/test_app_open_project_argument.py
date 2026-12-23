"""Opening the project file the app was started with, e.g. by double-clicking it in Windows Explorer."""
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock

import pytest
from pytestqt.qtbot import QtBot

from pandaplot.app import build_app_context, project_path_from_arguments, restore_last_session
from pandaplot.models.project.project import Project
from pandaplot.services.autosave import AutoSaveManager
from pandaplot.services.data_managers.project_manager import ProjectManager
from pandaplot.services.session import SessionPersistenceManager


@pytest.fixture
def context() -> Iterator:
    ctx = build_app_context()
    ctx.ui_controller.show_choice = Mock()
    ctx.ui_controller.show_info_message = Mock()
    yield ctx
    ctx.get_manager(AutoSaveManager).stop()


def _save(context, path: Path, name: str) -> str:
    context.get_manager(ProjectManager).save_project(Project(name=name), str(path))
    return str(path)


def test_only_an_existing_project_file_is_taken_from_the_arguments(tmp_path: Path, monkeypatch) -> None:
    project = tmp_path / "Mjerenje č 1.PPLOT"
    project.touch()
    (tmp_path / "data.csv").touch()
    monkeypatch.chdir(tmp_path)

    assert project_path_from_arguments(["-style", "data.csv", "missing.pplot", project.name]) == str(project)
    assert project_path_from_arguments(["data.csv", "missing.pplot"]) is None
    assert project_path_from_arguments([]) is None


def test_the_given_project_opens_instead_of_the_remembered_one(context, qtbot: QtBot, tmp_path: Path) -> None:
    remembered = _save(context, tmp_path / "remembered.pplot", "Remembered")
    given = _save(context, tmp_path / "given.pplot", "Given")
    context.get_manager(SessionPersistenceManager).update_project(remembered)
    window = Mock()

    restore_last_session(context, window, project_path=given)

    qtbot.waitUntil(lambda: context.app_state.has_project, timeout=10000)
    assert context.app_state.current_project.name == "Given"
    assert context.app_state.project_file_path == given
    window.tab_container.restore_tab_session.assert_not_called()


def test_opening_the_remembered_project_restores_its_tabs(context, qtbot: QtBot, tmp_path: Path) -> None:
    remembered = _save(context, tmp_path / "remembered.pplot", "Remembered")
    context.get_manager(SessionPersistenceManager).update_project(remembered)
    window = Mock()

    restore_last_session(context, window, project_path=remembered)

    qtbot.waitUntil(lambda: window.tab_container.restore_tab_session.called, timeout=10000)
    assert context.app_state.project_file_path == remembered


def test_a_given_project_opens_when_none_is_remembered(context, qtbot: QtBot, tmp_path: Path) -> None:
    given = _save(context, tmp_path / "given.pplot", "Given")

    restore_last_session(context, Mock(), project_path=given)

    qtbot.waitUntil(lambda: context.app_state.has_project, timeout=10000)
    assert context.app_state.current_project.name == "Given"
