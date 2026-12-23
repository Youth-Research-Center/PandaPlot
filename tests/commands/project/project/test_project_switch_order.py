"""A project that finishes loading late does not replace what the user chose meanwhile (#798)."""
import pytest

from pandaplot.commands.project.project.close_project_command import CloseProjectCommand
from pandaplot.commands.project.project.load_project_command import LoadProjectCommand
from pandaplot.commands.project.project.new_project_command import NewProjectCommand
from pandaplot.models.project.project import Project


class _PendingTasks:
    """Holds dispatched tasks until the test finishes them, in any order."""

    def __init__(self) -> None:
        self.tasks: list[dict] = []

    def run_task(self, **task) -> None:
        self.tasks.append(task)

    def finish(self, index: int) -> None:
        task = self.tasks[index]
        task["on_result"](task["task"](progress_callback=lambda _value: None, **task["task_arguments"]))
        task["on_finished"]()


@pytest.fixture
def pending(disk_env) -> _PendingTasks:
    tasks = _PendingTasks()
    disk_env.app_context.get_task_scheduler.return_value = tasks
    return tasks


@pytest.fixture
def files(disk_env, tmp_path) -> dict[str, str]:
    paths = {name: str(tmp_path / f"{name}.pplot") for name in ("slow", "quick")}
    for name, path in paths.items():
        disk_env.project_manager.save_project(Project(name=name), path)
    disk_env.app_state.load_project(Project(name="start"))
    return paths


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_the_last_opened_project_wins(disk_env, pending, files, order):
    for name in ("slow", "quick"):
        LoadProjectCommand(disk_env.app_context, files[name]).execute()

    for index in order:
        pending.finish(index)

    assert disk_env.app_state.current_project.name == "quick"


def test_a_new_project_is_not_replaced_by_an_earlier_load(disk_env, pending, files):
    LoadProjectCommand(disk_env.app_context, files["slow"]).execute()
    disk_env.ui_controller.show_new_project_dialog.return_value = "mine"
    NewProjectCommand(disk_env.app_context).execute()

    pending.finish(0)

    assert disk_env.app_state.current_project.name == "mine"


def test_closing_the_project_cancels_an_earlier_load(disk_env, pending, files):
    LoadProjectCommand(disk_env.app_context, files["slow"]).execute()
    CloseProjectCommand(disk_env.app_context).execute()

    pending.finish(0)

    assert disk_env.app_state.current_project is None


def test_a_single_slow_load_still_opens(disk_env, pending, files):
    LoadProjectCommand(disk_env.app_context, files["slow"]).execute()
    # What finishing Save As does: the same project is loaded again under its new path.
    disk_env.app_state.load_project(disk_env.app_state.current_project)

    pending.finish(0)

    assert disk_env.app_state.current_project.name == "slow"
