"""Opening and creating projects: what the undo history and the stored session hold afterwards (#796)."""
from unittest.mock import Mock

import pytest

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.commands.project.project.load_project_command import LoadProjectCommand
from pandaplot.commands.project.project.new_project_command import NewProjectCommand
from pandaplot.commands.project.project.open_project_command import OpenProjectCommand
from pandaplot.models.project.project import Project


class _Edit(Command):
    def execute(self) -> CommandResult:
        return CommandResult.SUCCESS

    def undo(self) -> CommandResult:
        return CommandResult.SUCCESS

    def redo(self) -> CommandResult:
        return CommandResult.SUCCESS


@pytest.fixture
def executor(disk_env) -> CommandExecutor:
    executor = CommandExecutor(on_project_modified=disk_env.app_state.mark_modified)
    disk_env.app_context.get_command_executor.return_value = executor
    disk_env.app_context.ui_controller = disk_env.ui_controller
    disk_env.ui_controller.show_question.return_value = True
    return executor


@pytest.fixture
def previous(disk_env) -> Project:
    project = Project(name="Previous")
    project.project_file_path = "/p/previous.pplot"
    disk_env.app_state.load_project(project)
    return project


@pytest.fixture
def saved_path(disk_env, tmp_path) -> str:
    path = str(tmp_path / "saved.pplot")
    disk_env.project_manager.save_project(Project(name="Saved"), path)
    return path


def test_a_file_that_fails_to_open_leaves_the_history_alone(disk_env, executor, previous, tmp_path):
    executor.execute_command(_Edit())
    executor.execute_command(_Edit())
    executor.undo()
    broken = tmp_path / "broken.pplot"
    broken.write_bytes(b"not a project")

    executor.execute_command(LoadProjectCommand(disk_env.app_context, str(broken)))

    assert disk_env.app_state.current_project is previous
    assert disk_env.app_state.is_modified is True
    assert (len(executor.undo_stack), len(executor.redo_stack)) == (1, 1)


def test_an_opened_file_is_one_undo_step_and_clears_redo(disk_env, executor, previous, saved_path):
    executor.execute_command(_Edit())
    executor.undo()

    executor.execute_command(LoadProjectCommand(disk_env.app_context, saved_path))

    assert disk_env.app_state.current_project.name == "Saved"
    assert (len(executor.undo_stack), len(executor.redo_stack)) == (1, 0)
    assert executor.undo()
    assert disk_env.app_state.current_project is previous
    assert executor.redo()
    assert disk_env.app_state.current_project.name == "Saved"
    assert (len(executor.undo_stack), len(executor.redo_stack)) == (1, 0)


def test_file_open_is_one_undo_step(disk_env, executor, previous, saved_path):
    disk_env.ui_controller.show_open_project_dialog.return_value = saved_path

    executor.execute_command(OpenProjectCommand(disk_env.app_context))

    assert disk_env.app_state.current_project.name == "Saved"
    assert [command.display_name() for command in executor.undo_stack] == ["Open project"]
    assert executor.undo()
    assert disk_env.app_state.current_project is previous


def test_undo_reports_edits_made_while_the_file_was_loading_as_unsaved(disk_env, executor, previous, saved_path):
    scheduler = Mock()
    disk_env.app_context.get_task_scheduler.return_value = scheduler
    command = LoadProjectCommand(disk_env.app_context, saved_path)
    executor.execute_command(command)
    edit = _Edit()
    executor.execute_command(edit)

    command._on_load_result(command._load_project_task(lambda _progress: None))

    assert executor.undo_stack == [edit, command]
    assert executor.undo()
    assert disk_env.app_state.current_project is previous
    assert disk_env.app_state.is_modified is True


@pytest.mark.parametrize("has_previous", [True, False])
def test_undoing_new_project_stores_the_project_to_reopen(disk_env, executor, request, has_previous):
    expected = request.getfixturevalue("previous").project_file_path if has_previous else None
    disk_env.ui_controller.show_new_project_dialog.return_value = "New"
    executor.execute_command(NewProjectCommand(disk_env.app_context))
    disk_env.session.update_project.reset_mock()

    assert executor.undo()

    disk_env.session.update_project.assert_called_once_with(expected)
