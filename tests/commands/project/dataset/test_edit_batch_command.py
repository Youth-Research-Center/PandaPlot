"""Tests for EditBatchCommand: refused edits and their warnings, pastes that
grow the dataset, and rolling back a step that fails halfway."""

import logging
from typing import Any
from unittest.mock import Mock

import pandas as pd
import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableView

from pandaplot.commands.base_command import CommandResult, CommandStateCorruptedError
from pandaplot.commands.command_executor import CommandExecutor
from pandaplot.commands.project.dataset.add_columns_command import AddColumnsCommand
from pandaplot.commands.project.dataset.edit_batch_command import EditBatchCommand
from pandaplot.gui.components.tabs.dataset.pandas_table_model import PandasTableModel
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.events.event_types import DatasetEvents, DatasetOperationEvents
from pandaplot.models.project.items.column_role import ColumnRole
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.items.formula_column import FormulaColumnSpec
from pandaplot.models.state.app_context import AppContext


@pytest.fixture
def mock_app_context():
    app_context = Mock(spec=AppContext)
    app_context.app_state = Mock()
    app_context.get_app_state.return_value = app_context.app_state
    app_context.get_ui_controller.return_value = Mock(spec=UIController)
    app_context.event_bus = Mock()
    app_context.event_bus.emit = Mock()
    return app_context


@pytest.fixture
def sample_project():
    project = Mock()
    project.find_item = Mock()
    return project


def test_execute_logs_warning_when_no_project(mock_app_context, caplog):
    mock_app_context.app_state.has_project = False
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1]])

    with caplog.at_level(logging.WARNING):
        assert command.execute() is CommandResult.FAILURE
    assert "no project" in caplog.text.lower()


def test_execute_logs_warning_when_current_project_none(mock_app_context, caplog):
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = None
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1]])

    with caplog.at_level(logging.WARNING):
        assert command.execute() is CommandResult.FAILURE
    assert "current_project is None" in caplog.text


def test_execute_logs_warning_when_dataset_not_found(mock_app_context, sample_project, caplog):
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    sample_project.find_item.return_value = None
    command = EditBatchCommand(mock_app_context, "missing-ds", 0, 0, [[1]])

    with caplog.at_level(logging.WARNING):
        assert command.execute() is CommandResult.FAILURE
    assert "missing-ds" in caplog.text


def test_execute_logs_warning_when_item_not_a_dataset(mock_app_context, sample_project, caplog):
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    sample_project.find_item.return_value = object()
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1]])

    with caplog.at_level(logging.WARNING):
        assert command.execute() is CommandResult.FAILURE
    assert "ds-1" in caplog.text and "not a Dataset" in caplog.text


def test_execute_logs_warning_when_dataset_has_no_structure(mock_app_context, sample_project, caplog):
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    dataset = Dataset(id="ds-1", name="Test", data=pd.DataFrame({"a": [1]}))
    dataset.data = None  # simulate a dataset without structure
    sample_project.find_item.return_value = dataset
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1]])

    with caplog.at_level(logging.WARNING):
        assert command.execute() is CommandResult.FAILURE
    assert "ds-1" in caplog.text and "no structure" in caplog.text.lower()


def test_execute_logs_warning_when_no_new_data(mock_app_context, sample_project, caplog):
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    dataset = Dataset(id="ds-1", name="Test", data=pd.DataFrame({"a": [1, 2]}))
    sample_project.find_item.return_value = dataset
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [])

    with caplog.at_level(logging.WARNING):
        assert command.execute() is CommandResult.FAILURE
    assert "no data provided" in caplog.text.lower()


def test_execute_logs_warning_when_row_lengths_mismatch(mock_app_context, sample_project, caplog):
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    dataset = Dataset(id="ds-1", name="Test", data=pd.DataFrame({"a": [1, 2], "b": [3, 4]}))
    sample_project.find_item.return_value = dataset
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1, 2], [3]])

    with caplog.at_level(logging.WARNING):
        assert command.execute() is CommandResult.FAILURE
    assert "row 1" in caplog.text.lower()


def test_execute_logs_warning_when_add_rows_fails(mock_app_context, sample_project, caplog):
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    dataset = Dataset(id="ds-1", name="Test", data=pd.DataFrame({"a": [1], "b": [2]}))
    sample_project.find_item.return_value = dataset
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1, 2], [3, 4]])

    with caplog.at_level(logging.WARNING), pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "pandaplot.commands.project.dataset.edit_batch_command.AddRowsCommand.execute",
            lambda self: CommandResult.FAILURE,
        )
        assert command.execute() is CommandResult.FAILURE
    assert "failed to add" in caplog.text.lower() and "rows" in caplog.text.lower()


def test_undo_logs_warning_when_nothing_to_undo(mock_app_context, caplog):
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1]])

    with caplog.at_level(logging.WARNING):
        command.undo()
    assert "ds-1" in caplog.text


def test_redo_logs_warning_when_dataset_missing(mock_app_context, caplog):
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1]])
    # redo() only reaches the dataset check after a prior successful execute()
    # set `self.dataset`; simulate that attribute existing but cleared.
    command.dataset = None

    with caplog.at_level(logging.WARNING):
        command.redo()
    assert "ds-1" in caplog.text


def test_cleanup_releases_the_old_data_snapshot():
    app_context = Mock(spec=AppContext)
    app_context.app_state = Mock()
    app_context.get_ui_controller.return_value = Mock()

    command = EditBatchCommand(app_context, "ds-1", 0, 0, [[1, 2], [3, 4]])
    command.old_data = pd.DataFrame({"a": [1, 2, 3]})

    command.cleanup()

    assert command.old_data is None


def test_cleanup_cascades_to_sub_commands():
    """EditBatchCommand accumulates AddRowsCommand/AddColumnsCommand instances
    in `executed_commands` -- these hold their own undo snapshots and are never
    pushed onto CommandExecutor's stacks themselves, so nothing else would ever
    call their cleanup(). EditBatchCommand.cleanup() must do it for them."""
    app_context = Mock(spec=AppContext)
    app_context.app_state = Mock()
    app_context.get_ui_controller.return_value = Mock()

    command = EditBatchCommand(app_context, "ds-1", 0, 0, [[1, 2], [3, 4]])
    command.old_data = pd.DataFrame({"a": [1, 2, 3]})
    sub_command_1 = Mock()
    sub_command_2 = Mock()
    command.executed_commands = [sub_command_1, sub_command_2]

    command.cleanup()

    assert command.old_data is None
    sub_command_1.cleanup.assert_called_once_with()
    sub_command_2.cleanup.assert_called_once_with()
    assert command.executed_commands == []


def test_redo_returns_failure_when_called_before_execute(mock_app_context, caplog):
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1]])

    with caplog.at_level(logging.WARNING):
        assert command.redo() is CommandResult.FAILURE
    assert "ds-1" in caplog.text


def test_redo_returns_failure_when_execute_failed_after_assigning_dataset(mock_app_context, sample_project, caplog):
    """execute() assigns self.dataset before validating the new_data shape,
    so a validation failure (mismatched row lengths) would leave self.dataset
    set without old_data/new_data ever having been consistently applied,
    unless execute() resets it on that failure path (it does). redo() must
    not treat this as a valid prior execution -- otherwise it would silently
    reapply a malformed, partial batch."""
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    dataset = Dataset(id="ds-1", name="Test", data=pd.DataFrame({"a": [1, 2], "b": [3, 4]}))
    sample_project.find_item.return_value = dataset
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1, 2], [3]])

    assert command.execute() is CommandResult.FAILURE

    with caplog.at_level(logging.WARNING):
        assert command.redo() is CommandResult.FAILURE
    assert "ds-1" in caplog.text
    assert dataset.data["a"].tolist() == [1, 2]
    assert dataset.data["b"].tolist() == [3, 4]


def test_redo_does_not_replay_expansion_commands_when_dataset_is_unset(mock_app_context):
    """redo() must not blindly replay recorded expansion sub-commands before
    confirming this command actually executed successfully. Otherwise a
    stray redo() call after a failed execute() (e.g. row expansion
    succeeded but column expansion then failed, leaving dataset cleared but
    executed_commands non-empty) would silently re-apply the recorded
    row/column additions a second time before finally reporting FAILURE."""
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1]])
    sub_command = Mock()
    command.executed_commands = [sub_command]
    command.dataset = None  # as if execute() failed and cleared it

    assert command.redo() is CommandResult.FAILURE
    sub_command.redo.assert_not_called()


def test_cleanup_isolates_a_raising_sub_command():
    """If one sub-command's cleanup() raises, the remaining sub-commands must
    still get cleaned up, executed_commands must still be cleared, and the
    exception must not propagate out of EditBatchCommand.cleanup()."""
    app_context = Mock(spec=AppContext)
    app_context.app_state = Mock()
    app_context.get_ui_controller.return_value = Mock()

    command = EditBatchCommand(app_context, "ds-1", 0, 0, [[1, 2], [3, 4]])
    command.old_data = pd.DataFrame({"a": [1, 2, 3]})
    raising_sub_command = Mock()
    raising_sub_command.cleanup.side_effect = RuntimeError("boom")
    ok_sub_command = Mock()
    command.executed_commands = [raising_sub_command, ok_sub_command]

    command.cleanup()  # must not raise

    ok_sub_command.cleanup.assert_called_once_with()
    assert command.executed_commands == []


def test_edit_batch_command_updates_modified_at_on_execute_undo_redo(mock_app_context, sample_project):
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    dataset = Dataset(id="ds-1", name="Test", data=pd.DataFrame({"a": [1, 2]}))
    dataset.modified_at = "2020-01-01T00:00:00.000000"
    sample_project.find_item.return_value = dataset

    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[10]])

    assert command.execute() is CommandResult.SUCCESS
    assert dataset.modified_at != "2020-01-01T00:00:00.000000"

    dataset.modified_at = "2020-01-01T00:00:00.000000"
    assert command.undo() is CommandResult.SUCCESS
    assert dataset.modified_at != "2020-01-01T00:00:00.000000"

    dataset.modified_at = "2020-01-01T00:00:00.000000"
    assert command.redo() is CommandResult.SUCCESS
    assert dataset.modified_at != "2020-01-01T00:00:00.000000"


def _dataset_with_live_column() -> Dataset:
    """a and c are plain; b is a live formula column over a."""
    dataset = Dataset(id="ds-1", name="Test", data=pd.DataFrame({
        "a": [1.0, 2.0, 3.0], "b": [2.0, 4.0, 6.0], "c": [7.0, 8.0, 9.0],
    }))
    dataset.set_formula_column(dataset.column_id("b"), FormulaColumnSpec(
        expression="x * 2", source_column_ids=[dataset.column_id("a")], live=True,
    ))
    return dataset


def test_a_batch_overlapping_a_live_formula_column_is_refused_untouched(mock_app_context, sample_project):
    """Pasting over a derived column is rejected as a whole -- including the
    rows the paste would have appended -- rather than half-applied."""
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    dataset = _dataset_with_live_column()
    before = dataset.data.copy()
    sample_project.find_item.return_value = dataset
    # Two columns starting at "a" reach into "b", and five rows overrun the three that exist.
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[9.0, 9.0]] * 5)

    assert command.execute() is CommandResult.FAILURE

    pd.testing.assert_frame_equal(dataset.data, before)
    mock_app_context.get_ui_controller().show_warning_message.assert_called_once()
    message = mock_app_context.get_ui_controller().show_warning_message.call_args.args[1]
    assert "'b'" in message
    mock_app_context.event_bus.emit.assert_not_called()


def test_a_batch_that_skips_the_live_column_is_allowed(mock_app_context, sample_project):
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    dataset = _dataset_with_live_column()
    sample_project.find_item.return_value = dataset
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 2, [[70.0], [80.0]])

    assert command.execute() is CommandResult.SUCCESS
    assert dataset.data["c"].tolist() == [70.0, 80.0, 9.0]
    assert dataset.data["b"].tolist() == [2.0, 4.0, 6.0]


def test_a_batch_on_the_source_column_is_allowed(mock_app_context, sample_project):
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    dataset = _dataset_with_live_column()
    sample_project.find_item.return_value = dataset
    command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[10.0], [20.0]])

    assert command.execute() is CommandResult.SUCCESS
    assert dataset.data["a"].tolist() == [10.0, 20.0, 3.0]


@pytest.fixture
def project_with_dataset(mock_app_context, sample_project):
    """A 2x2 dataset reachable through the current project."""
    mock_app_context.app_state.has_project = True
    mock_app_context.app_state.current_project = sample_project
    dataset = Dataset(id="ds-1", name="Test", data=pd.DataFrame({"a": [1.0, 2.0], "b": [3.0, 4.0]}))
    sample_project.find_item.return_value = dataset
    return dataset


def _data_changed_payloads(app_context):
    return [c.args[1] for c in app_context.event_bus.emit.call_args_list if c.args[0] == DatasetEvents.DATASET_DATA_CHANGED]


class TestBatchEditExpansion:
    """A paste that overruns the dataset grows it first; undo and redo replay both steps."""

    def test_paste_past_the_edges_grows_the_dataset_and_undo_redo_replay_it(self, mock_app_context, project_with_dataset):
        dataset = project_with_dataset
        before = dataset.data.copy()
        command = EditBatchCommand(mock_app_context, "ds-1", 1, 1, [[10.0, 11.0], [12.0, 13.0]])

        assert command.execute() is CommandResult.SUCCESS

        assert dataset.data.shape == (3, 3)
        assert dataset.data.iloc[1:3, 1:3].values.tolist() == [[10.0, 11.0], [12.0, 13.0]]
        assert dataset.data.iloc[0, 0] == 1.0
        after = dataset.data.copy()

        assert command.undo() is CommandResult.SUCCESS
        pd.testing.assert_frame_equal(dataset.data, before)

        assert command.redo() is CommandResult.SUCCESS
        pd.testing.assert_frame_equal(dataset.data, after)
        # execute, undo and redo all tell subscribers which dataset changed.
        assert [p["dataset_id"] for p in _data_changed_payloads(mock_app_context)] == ["ds-1", "ds-1", "ds-1"]

    def test_redo_keeps_the_ids_of_columns_the_paste_added(self, mock_app_context, project_with_dataset):
        dataset = project_with_dataset
        command = EditBatchCommand(mock_app_context, "ds-1", 0, 1, [[10.0, 11.0]])
        assert command.execute() is CommandResult.SUCCESS
        column_ids_after = dict(dataset.column_ids)

        assert command.undo() is CommandResult.SUCCESS
        assert command.redo() is CommandResult.SUCCESS

        assert dict(dataset.column_ids) == column_ids_after

    def test_redo_aborts_and_rolls_back_when_an_expansion_cannot_be_replayed(
        self, mock_app_context, project_with_dataset, monkeypatch,
    ):
        """A paste that grew rows and columns must not half-replay: if the column
        expansion cannot be redone, the rows it re-added are removed again."""
        dataset = project_with_dataset
        command = EditBatchCommand(mock_app_context, "ds-1", 1, 1, [[10.0, 11.0], [12.0, 13.0]])
        assert command.execute() is CommandResult.SUCCESS
        assert command.undo() is CommandResult.SUCCESS
        before = dataset.data.copy()
        monkeypatch.setattr(
            "pandaplot.commands.project.dataset.edit_batch_command.AddColumnsCommand.redo",
            lambda self: CommandResult.ABORTED,
        )

        assert command.redo() is CommandResult.ABORTED

        pd.testing.assert_frame_equal(dataset.data, before)

    def test_redo_blocked_by_a_column_added_since_keeps_that_column_and_its_data(self, mock_app_context, project_with_dataset):
        """A real name clash: the paste's new column name is taken after undo, so the replay aborts
        without deleting the clashing column or the cell values in it."""
        dataset = project_with_dataset
        command = EditBatchCommand(mock_app_context, "ds-1", 1, 1, [[10.0, 11.0], [12.0, 13.0]])
        assert command.execute() is CommandResult.SUCCESS
        add_columns = command.executed_commands[-1]
        assert isinstance(add_columns, AddColumnsCommand)
        added_name = add_columns.column_names[0]
        assert command.undo() is CommandResult.SUCCESS
        clashing = dataset.data.copy()
        clashing[added_name] = [7.0, 8.0]
        dataset.set_data(clashing)
        before = dataset.data.copy()
        ids_before = dict(dataset.column_ids)

        assert command.redo() is CommandResult.ABORTED

        pd.testing.assert_frame_equal(dataset.data, before)
        assert dict(dataset.column_ids) == ids_before

    def test_failed_column_expansion_rolls_back_the_rows_it_added(self, mock_app_context, project_with_dataset, monkeypatch):
        """A paste that cannot add its columns must not leave behind the rows it
        added first: execute() returns FAILURE, so nothing could undo them."""
        dataset = project_with_dataset
        before = dataset.data.copy()
        monkeypatch.setattr(
            "pandaplot.commands.project.dataset.edit_batch_command.AddColumnsCommand.execute",
            lambda self: CommandResult.FAILURE,
        )
        command = EditBatchCommand(mock_app_context, "ds-1", 1, 1, [[10.0, 11.0], [12.0, 13.0]])

        assert command.execute() is CommandResult.FAILURE

        pd.testing.assert_frame_equal(dataset.data, before)
        assert command.executed_commands == []
        assert "Failed to add 1 columns" in mock_app_context.get_ui_controller().show_error_message.call_args.args[1]

    def test_a_cell_that_cannot_be_written_rolls_back_the_whole_paste(self, mock_app_context, project_with_dataset):
        dataset = project_with_dataset
        before = dataset.data.copy()
        # The third row needs a new row; its second cell cannot be stored in a float column.
        command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[10.0, 11.0], [12.0, 13.0], [14.0, [1, 2]]])

        assert command.execute() is CommandResult.FAILURE

        pd.testing.assert_frame_equal(dataset.data, before)
        assert command.executed_commands == []
        mock_app_context.event_bus.emit.assert_not_called()
        assert mock_app_context.get_ui_controller().show_error_message.call_args.args[0] == "Batch Edit Error"

    def test_a_cell_that_cannot_be_written_restores_the_cells_already_written(self, mock_app_context, project_with_dataset):
        dataset = project_with_dataset
        before = dataset.data.copy()
        command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[10.0], [[1, 2]]])

        assert command.execute() is CommandResult.FAILURE

        pd.testing.assert_frame_equal(dataset.data, before)
        assert command.old_data is None
        assert command.undo() is CommandResult.FAILURE

    def test_dataset_with_columns_but_no_rows_cannot_grow(self, mock_app_context, project_with_dataset):
        dataset = project_with_dataset
        dataset.set_data(pd.DataFrame({"a": pd.Series([], dtype=float)}))
        command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1.0]])

        assert command.execute() is CommandResult.FAILURE

        assert dataset.data.empty
        assert command.dataset is None
        assert command.redo() is CommandResult.FAILURE

    def test_dataset_with_rows_but_no_columns_cannot_grow(self, mock_app_context, project_with_dataset):
        dataset = project_with_dataset
        dataset.set_data(pd.DataFrame(index=[0, 1]))
        command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[1.0]])

        assert command.execute() is CommandResult.FAILURE

        assert dataset.data.shape == (2, 0)
        assert command.dataset is None


ROWS = "pandaplot.commands.project.dataset.edit_batch_command.AddRowsCommand"
COLUMNS = "pandaplot.commands.project.dataset.edit_batch_command.AddColumnsCommand"
STRUCTURE_EVENTS = (
    DatasetOperationEvents.DATASET_ROW_ADDED,
    DatasetOperationEvents.DATASET_ROW_REMOVED,
    DatasetOperationEvents.DATASET_COLUMN_ADDED,
    DatasetOperationEvents.DATASET_COLUMN_REMOVED,
)


def _raising(error: Exception):
    def method(_self):
        raise error
    return method


def _state(dataset: Dataset) -> dict:
    """Everything a rolled-back undo or redo must put back, except the cells."""
    return {
        "ids": list(dataset.column_ids.items()),
        "formulas": dict(dataset.formula_columns),
        "roles": list(dataset.column_roles.items()),
        "groups": list(dataset.column_measurement_groups.items()),
        "modified_at": dataset.modified_at,
    }


class TestFailureHalfway:
    """A step that fails partway through undo, redo or execute must not leave the paste half-applied (#547)."""

    @pytest.fixture
    def shared_bus(self, mock_app_context, project_with_dataset):
        """Use one real EventBus everywhere, as the application does."""
        bus = EventBus()
        mock_app_context.event_bus = bus
        mock_app_context.app_state.event_bus = bus
        return bus

    @pytest.fixture
    def structure_events(self, shared_bus):
        """The row and column events emitted, as (event type, positions)."""
        events = []

        def record(event):
            events.append((event["event_type"], event.get("row_positions") or event.get("column_positions")))

        for event_type in STRUCTURE_EVENTS:
            shared_bus.subscribe(event_type, record)
        return events

    @pytest.fixture
    def grown(self, mock_app_context, project_with_dataset, structure_events):
        """An executed paste that added row 2 and column 2, whose new column got a role, a group and a formula."""
        command = EditBatchCommand(mock_app_context, "ds-1", 1, 1, [[10.0, 11.0], [12.0, 13.0]])
        assert command.execute() is CommandResult.SUCCESS
        dataset = project_with_dataset
        source_id, _, added_id = dataset.column_ids
        dataset.set_column_role(added_id, ColumnRole.MEASURED)
        dataset.set_column_measurement_groups({added_id: "T"})
        dataset.set_formula_column(added_id, FormulaColumnSpec(expression="x * 2", source_column_ids=[source_id], live=False))
        dataset.modified_at = "2020-01-01T00:00:00.000000"
        structure_events.clear()
        return command

    @pytest.fixture
    def break_restore(self, monkeypatch):
        """Return a function after which the dataset's modified_at can no longer be set."""
        error = RuntimeError("cannot restore")

        def arm():
            def refuse(dataset, name, value):
                if name == "modified_at":
                    raise error
                object.__setattr__(dataset, name, value)
            monkeypatch.setattr(Dataset, "__setattr__", refuse)
            return error
        return arm

    @pytest.mark.parametrize("outcome", [CommandResult.FAILURE, CommandResult.ABORTED, CommandResult.NOOP, RuntimeError("boom")])
    def test_undo_puts_everything_back_when_the_rows_cannot_be_removed(self, grown, project_with_dataset, monkeypatch, outcome):
        dataset = project_with_dataset
        data, state = dataset.data.copy(), _state(dataset)
        monkeypatch.setattr(f"{ROWS}.undo", _raising(outcome) if isinstance(outcome, Exception) else lambda self: outcome)

        assert grown.undo() is CommandResult.ABORTED

        pd.testing.assert_frame_equal(dataset.data, data)
        assert _state(dataset) == state

    def test_undo_emits_nothing_to_compensate_when_the_first_step_fails(
        self, grown, project_with_dataset, structure_events, monkeypatch,
    ):
        data = project_with_dataset.data.copy()
        monkeypatch.setattr(f"{COLUMNS}.undo", lambda self: CommandResult.FAILURE)

        assert grown.undo() is CommandResult.ABORTED

        pd.testing.assert_frame_equal(project_with_dataset.data, data)
        assert structure_events == []

    def test_undo_aborts_when_the_cells_cannot_be_written_back(self, grown, project_with_dataset, structure_events):
        """The pasted cells are gone because the rows were removed behind the command's back."""
        dataset = project_with_dataset
        dataset.set_data(dataset.data.iloc[:1].copy())
        data, state = dataset.data.copy(), _state(dataset)

        assert grown.undo() is CommandResult.ABORTED

        pd.testing.assert_frame_equal(dataset.data, data)
        assert _state(dataset) == state
        assert structure_events == []

    def test_undo_compensates_every_step_when_the_final_update_fails(
        self, grown, project_with_dataset, structure_events, monkeypatch,
    ):
        data = project_with_dataset.data.copy()
        real_set_data = Dataset.set_data
        calls = []

        def fail_third(dataset, new_data):
            calls.append(new_data)
            if len(calls) == 3:
                raise RuntimeError("boom")
            real_set_data(dataset, new_data)

        monkeypatch.setattr(Dataset, "set_data", fail_third)

        assert grown.undo() is CommandResult.ABORTED

        pd.testing.assert_frame_equal(project_with_dataset.data, data)
        assert structure_events == [
            (DatasetOperationEvents.DATASET_COLUMN_REMOVED, [2]),
            (DatasetOperationEvents.DATASET_ROW_REMOVED, [2]),
            (DatasetOperationEvents.DATASET_ROW_ADDED, [2]),
            (DatasetOperationEvents.DATASET_COLUMN_ADDED, [2]),
        ]

    def test_rolled_back_undo_keeps_the_table_view_in_step(
        self, qapp, mock_app_context, grown, project_with_dataset, structure_events, monkeypatch,
    ):
        model = PandasTableModel(mock_app_context, project_with_dataset)
        view = QTableView()
        view.setModel(model)
        monkeypatch.setattr(f"{ROWS}.undo", lambda self: CommandResult.FAILURE)
        try:
            assert grown.undo() is CommandResult.ABORTED

            assert structure_events == [
                (DatasetOperationEvents.DATASET_COLUMN_REMOVED, [2]),
                (DatasetOperationEvents.DATASET_COLUMN_ADDED, [2]),
            ]
            assert (model.rowCount(), model.columnCount()) == project_with_dataset.data.shape == (3, 3)
            # The header keeps its own section count, which only follows the model's insert/remove signals.
            assert (view.verticalHeader().count(), view.horizontalHeader().count()) == (3, 3)
            headers = [model.headerData(i, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole) for i in range(3)]
            assert ["Column_2" in header for header in headers] == [False, False, True]
        finally:
            model.unsubscribe_all()
            # Not deleteLater(): nothing runs deferred deletes here, so the view would outlive the test.
            shiboken6.delete(view)

    @pytest.mark.parametrize(("operation", "title"), [("undo", "Undo Error"), ("redo", "Redo Error")])
    def test_a_rolled_back_undo_or_redo_tells_the_user(self, grown, mock_app_context, monkeypatch, operation, title):
        """Otherwise Ctrl+Z would seem to do nothing."""
        if operation == "redo":
            assert grown.undo() is CommandResult.SUCCESS
        error = RuntimeError("boom")
        monkeypatch.setattr(f"{COLUMNS}.{operation}", _raising(error))
        show_error = mock_app_context.get_ui_controller().show_error_message
        show_error.reset_mock()

        assert getattr(grown, operation)() is CommandResult.ABORTED

        show_error.assert_called_once()
        assert show_error.call_args.args[0] == title
        assert show_error.call_args.kwargs["error"] is error

    def test_an_aborted_undo_can_be_retried_and_redone(self, grown, project_with_dataset, monkeypatch):
        dataset = project_with_dataset
        data, ids = dataset.data.copy(), dict(dataset.column_ids)
        with monkeypatch.context() as patch:
            patch.setattr(f"{ROWS}.undo", lambda self: CommandResult.FAILURE)
            assert grown.undo() is CommandResult.ABORTED

        assert grown.undo() is CommandResult.SUCCESS
        pd.testing.assert_frame_equal(dataset.data, pd.DataFrame({"a": [1.0, 2.0], "b": [3.0, 4.0]}))
        assert grown.redo() is CommandResult.SUCCESS
        pd.testing.assert_frame_equal(dataset.data, data)
        assert dict(dataset.column_ids) == ids

    def test_an_aborted_undo_stays_on_the_undo_stack(self, mock_app_context, project_with_dataset, monkeypatch):
        executor = CommandExecutor()
        command = EditBatchCommand(mock_app_context, "ds-1", 1, 1, [[10.0, 11.0], [12.0, 13.0]])
        assert executor.execute_command(command)
        executor.on_project_modified = Mock()
        monkeypatch.setattr(f"{ROWS}.undo", lambda self: CommandResult.FAILURE)

        assert executor.undo() is False

        assert executor.undo_stack == [command]
        assert executor.redo_stack == []
        executor.on_project_modified.assert_not_called()

    def test_redo_removes_the_rows_again_when_the_columns_raise(
        self, grown, project_with_dataset, structure_events, monkeypatch,
    ):
        dataset = project_with_dataset
        pasted = dataset.data.copy()
        assert grown.undo() is CommandResult.SUCCESS
        data, state = dataset.data.copy(), _state(dataset)
        structure_events.clear()
        with monkeypatch.context() as patch:
            patch.setattr(f"{COLUMNS}.redo", _raising(RuntimeError("boom")))
            assert grown.redo() is CommandResult.ABORTED

        pd.testing.assert_frame_equal(dataset.data, data)
        assert _state(dataset) == state
        assert structure_events == [
            (DatasetOperationEvents.DATASET_ROW_ADDED, [2]),
            (DatasetOperationEvents.DATASET_ROW_REMOVED, [2]),
        ]
        assert grown.redo() is CommandResult.SUCCESS
        pd.testing.assert_frame_equal(dataset.data, pasted)

    def test_redo_takes_the_expansion_back_when_a_cell_cannot_be_written(
        self, grown, project_with_dataset, structure_events,
    ):
        dataset = project_with_dataset
        assert grown.undo() is CommandResult.SUCCESS
        data, state = dataset.data.copy(), _state(dataset)
        structure_events.clear()
        grown.new_data = [[10.0, 11.0], [[1, 2], 13.0]]

        assert grown.redo() is CommandResult.ABORTED

        pd.testing.assert_frame_equal(dataset.data, data)
        assert _state(dataset) == state
        assert structure_events == [
            (DatasetOperationEvents.DATASET_ROW_ADDED, [2]),
            (DatasetOperationEvents.DATASET_COLUMN_ADDED, [2]),
            (DatasetOperationEvents.DATASET_COLUMN_REMOVED, [2]),
            (DatasetOperationEvents.DATASET_ROW_REMOVED, [2]),
        ]

    def test_redo_restores_the_cells_when_a_later_cell_cannot_be_written(self, mock_app_context, project_with_dataset):
        dataset = project_with_dataset
        command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[10.0], [12.0]])
        assert command.execute() is CommandResult.SUCCESS
        assert command.undo() is CommandResult.SUCCESS
        data, state = dataset.data.copy(), _state(dataset)
        command.new_data = [[10.0], [[1, 2]]]

        assert command.redo() is CommandResult.ABORTED

        pd.testing.assert_frame_equal(dataset.data, data)
        assert _state(dataset) == state

    @pytest.mark.parametrize("operation", ["undo", "redo"])
    def test_a_failed_restore_is_reported_as_corrupted(self, grown, monkeypatch, break_restore, operation):
        """The last sub-command of either direction fails, and so does putting the dataset back."""
        if operation == "redo":
            assert grown.undo() is CommandResult.SUCCESS
        errors = []

        def fail(_self):
            errors.append(break_restore())
            return CommandResult.FAILURE

        monkeypatch.setattr(f"{ROWS if operation == 'undo' else COLUMNS}.{operation}", fail)

        with pytest.raises(CommandStateCorruptedError) as raised:
            getattr(grown, operation)()

        assert raised.value.__cause__ is errors[0]

    @pytest.mark.parametrize("operation", ["undo", "redo"])
    def test_a_corrupted_sub_command_passes_through_undo_and_redo(
        self, grown, project_with_dataset, structure_events, monkeypatch, operation,
    ):
        if operation == "redo":
            assert grown.undo() is CommandResult.SUCCESS
        structure_events.clear()
        error = CommandStateCorruptedError("half done")
        monkeypatch.setattr(f"{ROWS if operation == 'undo' else COLUMNS}.{operation}", _raising(error))

        with pytest.raises(CommandStateCorruptedError) as raised:
            getattr(grown, operation)()

        assert raised.value is error
        # Only the step that succeeded shows: nothing was put back.
        assert project_with_dataset.data.shape == (3, 2)
        assert len(structure_events) == 1

    def test_a_corrupted_sub_command_passes_through_execute(self, mock_app_context, project_with_dataset, monkeypatch):
        error = CommandStateCorruptedError("half done")
        monkeypatch.setattr(f"{COLUMNS}.execute", _raising(error))
        rows_undo = Mock()
        monkeypatch.setattr(f"{ROWS}.undo", rows_undo)
        command = EditBatchCommand(mock_app_context, "ds-1", 1, 1, [[10.0, 11.0], [12.0, 13.0]])

        with pytest.raises(CommandStateCorruptedError) as raised:
            command.execute()

        assert raised.value is error
        rows_undo.assert_not_called()

    def test_a_corrupted_rollback_step_passes_through_execute(self, mock_app_context, project_with_dataset, monkeypatch):
        error = CommandStateCorruptedError("half done")
        monkeypatch.setattr(f"{COLUMNS}.execute", lambda self: CommandResult.FAILURE)
        monkeypatch.setattr(f"{ROWS}.undo", _raising(error))
        command = EditBatchCommand(mock_app_context, "ds-1", 1, 1, [[10.0, 11.0], [12.0, 13.0]])

        with pytest.raises(CommandStateCorruptedError) as raised:
            command.execute()

        assert raised.value is error

    @pytest.mark.parametrize("path", ["add columns", "write cells"])
    @pytest.mark.parametrize("rollback_error", [None, RuntimeError("cannot remove rows")])
    def test_execute_reports_an_expansion_it_could_not_take_back(
        self, mock_app_context, project_with_dataset, monkeypatch, path, rollback_error,
    ):
        new_data: list[list[Any]] = [[10.0, 11.0], [12.0, 13.0]]
        if path == "add columns":
            monkeypatch.setattr(f"{COLUMNS}.execute", lambda self: CommandResult.FAILURE)
        else:
            new_data[1][0] = [1, 2]
        monkeypatch.setattr(f"{ROWS}.undo", _raising(rollback_error) if rollback_error else lambda self: CommandResult.FAILURE)

        with pytest.raises(CommandStateCorruptedError) as raised:
            EditBatchCommand(mock_app_context, "ds-1", 1, 1, new_data).execute()

        if rollback_error:
            assert raised.value.__cause__ is rollback_error
        else:
            assert "AddRowsCommand" in str(raised.value.__cause__)

    @pytest.mark.parametrize("path", ["add columns", "write cells"])
    def test_executor_resets_the_history_after_an_expansion_that_stays(
        self, mock_app_context, project_with_dataset, monkeypatch, path,
    ):
        executor = CommandExecutor()
        assert executor.execute_command(EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[5.0]]))
        executor.on_project_modified = Mock()
        new_data: list[list[Any]] = [[10.0, 11.0], [12.0, 13.0]]
        if path == "add columns":
            monkeypatch.setattr(f"{COLUMNS}.execute", lambda self: CommandResult.FAILURE)
        else:
            new_data[1][0] = [1, 2]
        monkeypatch.setattr(f"{ROWS}.undo", lambda self: CommandResult.FAILURE)

        assert executor.execute_command(EditBatchCommand(mock_app_context, "ds-1", 1, 1, new_data)) is False

        executor.on_project_modified.assert_called_once_with()
        assert executor.undo_stack == []
        assert executor.redo_stack == []

    def _fail_final_update(self, monkeypatch, command: EditBatchCommand) -> None:
        """Make execute() fail after writing the cells, with saved cells that cannot be written back."""
        real_set_data = Dataset.set_data
        failed = []

        def set_data(dataset, data):
            if command.old_data is not None and not failed:
                failed.append(dataset)
                command.old_data = "not a number"
                raise RuntimeError("boom")
            real_set_data(dataset, data)

        monkeypatch.setattr(Dataset, "set_data", set_data)

    def test_execute_fails_cleanly_when_undoing_the_expansion_also_restores_the_cells(
        self, mock_app_context, project_with_dataset, monkeypatch,
    ):
        before = project_with_dataset.data.copy()
        command = EditBatchCommand(mock_app_context, "ds-1", 1, 1, [[10.0, 11.0], [12.0, 13.0]])
        self._fail_final_update(monkeypatch, command)

        assert command.execute() is CommandResult.FAILURE

        pd.testing.assert_frame_equal(project_with_dataset.data, before)

    def test_execute_reports_cells_it_could_not_put_back(self, mock_app_context, project_with_dataset, monkeypatch):
        """Without an expansion, nothing else restores the overwritten cells."""
        command = EditBatchCommand(mock_app_context, "ds-1", 0, 0, [[10.0]])
        self._fail_final_update(monkeypatch, command)

        with pytest.raises(CommandStateCorruptedError):
            command.execute()

    def test_execute_announces_columns_that_only_the_row_rollback_removed(
        self, mock_app_context, project_with_dataset, structure_events, monkeypatch,
    ):
        """Undoing the added rows restores the whole table, so a failed column undo is harmless, but views must hear of it."""
        before = project_with_dataset.data.copy()
        monkeypatch.setattr(f"{COLUMNS}.undo", lambda self: CommandResult.FAILURE)
        command = EditBatchCommand(mock_app_context, "ds-1", 1, 1, [[10.0, 11.0], [[1, 2], 13.0]])

        assert command.execute() is CommandResult.FAILURE

        pd.testing.assert_frame_equal(project_with_dataset.data, before)
        assert structure_events == [
            (DatasetOperationEvents.DATASET_ROW_ADDED, [2]),
            (DatasetOperationEvents.DATASET_COLUMN_ADDED, [2]),
            (DatasetOperationEvents.DATASET_ROW_REMOVED, [2]),
            (DatasetOperationEvents.DATASET_COLUMN_REMOVED, [2]),
        ]
