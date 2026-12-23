"""An analysis result is applied only if its source columns are unchanged when it arrives."""

import pandas as pd
import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.project.dataset.analysis_command import AnalysisCommand
from pandaplot.models.project import Project
from pandaplot.models.project.items import Dataset


class HeldScheduler:
    """Runs a task only when told to, so data can change while it is pending."""

    def run_task(self, task, task_arguments, on_result, on_error=None, on_finished=None, **_kwargs):
        def finish():
            on_result(task(None, **task_arguments))
            if on_finished is not None:
                on_finished()

        self.finish = finish


@pytest.fixture
def pending(qapp, monkeypatch):
    app_context = build_app_context()
    project = Project("P")
    app_context.get_app_state().load_project(project)
    dataset = Dataset(name="D", data=pd.DataFrame({"x": [0.0, 1.0, 2.0], "y": [0.0, 1.0, 2.0], "other": [1, 2, 3]}))
    project.add_item(dataset)
    warnings, finished = [], []
    monkeypatch.setattr(app_context.get_ui_controller(), "show_warning_message", lambda title, message: warnings.append(title))
    config = {"analysis_type": "derivative", "x_column": "x", "y_column": "y", "new_column_name": "dy"}
    command = AnalysisCommand(app_context, dataset.id, config, on_complete=finished.append)
    command.task_scheduler = HeldScheduler()
    assert command.execute() is CommandResult.SUCCESS
    return dataset, command.task_scheduler.finish, warnings, finished


@pytest.mark.parametrize(
    "change",
    [
        lambda data: data.assign(y=[0.0, 1.0, 50.0]),
        lambda data: data.iloc[:2],
        lambda data: data.drop(columns="y"),
    ],
    ids=["edited", "row deleted", "column deleted"],
)
def test_result_is_discarded_when_the_source_changed(pending, change):
    dataset, finish, warnings, finished = pending
    dataset.set_data(change(dataset.data))

    finish()

    assert "dy" not in dataset.data.columns
    assert warnings == ["Analysis Cancelled"]
    assert finished == [CommandResult.FAILURE]


def test_result_is_applied_when_only_another_column_changed(pending):
    dataset, finish, warnings, finished = pending
    dataset.set_data(dataset.data.assign(other=[7, 8, 9]))

    finish()

    assert dataset.data["dy"].tolist() == [1.0, 1.0, 1.0]
    assert (warnings, finished) == ([], [CommandResult.SUCCESS])
