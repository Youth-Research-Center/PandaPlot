"""The dataset table follows added and deleted rows and columns, and header menus act on what was clicked (#797)."""
import pandas as pd
import pytest
from PySide6.QtCore import QItemSelectionModel, QPoint

from pandaplot.app import build_app_context
from pandaplot.commands.project.dataset.add_columns_command import AddColumnsCommand
from pandaplot.commands.project.dataset.add_rows_command import AddRowsCommand
from pandaplot.commands.project.dataset.delete_columns_command import DeleteColumnsCommand
from pandaplot.commands.project.dataset.delete_rows_command import DeleteRowsCommand
from pandaplot.gui.components.tabs.dataset import dataset_table_view
from pandaplot.gui.components.tabs.dataset.dataset_table_view import DatasetTableView
from pandaplot.gui.components.tabs.dataset.pandas_table_model import PandasTableModel
from pandaplot.models.events.event_types import DatasetOperationEvents
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.project import Project


@pytest.fixture
def ctx(qtbot):
    app_context = build_app_context()
    project = Project(name="P")
    project.add_item(Dataset(id="d", data=pd.DataFrame({name: range(8) for name in "abcdef"})))
    app_context.app_state.load_project(project)
    return app_context


@pytest.fixture
def view(ctx, qtbot):
    model = PandasTableModel(ctx, ctx.app_state.current_project.find_item("d"))
    view = DatasetTableView(ctx, model)
    qtbot.addWidget(view)
    view.resize(900, 500)
    view.show()
    for column in range(6):
        view.setColumnWidth(column, 60 + 10 * column)
    yield view
    model.unsubscribe_all()


def _widths(view) -> list[int]:
    return [view.columnWidth(column) for column in range(view.horizontalHeader().count())]


@pytest.mark.parametrize("make", [
    lambda c: DeleteRowsCommand(c, "d", [0, 3, 4, 7]),
    lambda c: DeleteRowsCommand(c, "d", [7, 0]),
    lambda c: AddRowsCommand(c, "d", reference_positions=[1, 5]),
    lambda c: AddRowsCommand(c, "d", reference_positions=[1, 2, 6], side="below"),
    lambda c: DeleteColumnsCommand(c, "d", [4, 0, 1]),
    lambda c: AddColumnsCommand(c, "d", column_names=["x", "y"], reference_positions=[0, 4]),
    lambda c: AddColumnsCommand(c, "d", column_names=["x", "y", "z"], reference_positions=[4, 0, 1], side="left"),
])
def test_headers_show_as_many_rows_and_columns_as_the_data(ctx, view, make):
    executor = ctx.get_command_executor()
    dataset = ctx.app_state.current_project.find_item("d")

    assert executor.execute_command(make(ctx))
    for step in (executor.undo, executor.redo, executor.undo):
        assert (view.verticalHeader().count(), view.horizontalHeader().count()) == dataset.data.shape
        assert step()
    assert (view.verticalHeader().count(), view.horizontalHeader().count()) == (8, 6)


def test_remaining_columns_keep_their_widths(ctx, view):
    ctx.get_command_executor().execute_command(DeleteColumnsCommand(ctx, "d", [1, 4]))

    assert _widths(view) == [60, 80, 90, 110]


@pytest.mark.parametrize("make, key, expected", [
    (lambda c: AddRowsCommand(c, "d", reference_positions=[1, 5], side="above"), "row_positions", [1, 6]),
    (lambda c: AddRowsCommand(c, "d", reference_positions=[1, 2, 6], side="below"), "row_positions", [3, 4, 9]),
    (lambda c: AddColumnsCommand(c, "d", column_names=["y", "x"], reference_positions=[4, 0], side="left"), "column_positions", [5, 0]),
])
def test_add_events_name_the_positions_in_the_new_table(ctx, make, key, expected):
    events: list[dict] = []
    for event_type in (DatasetOperationEvents.DATASET_ROW_ADDED, DatasetOperationEvents.DATASET_COLUMN_ADDED):
        ctx.event_bus.subscribe(event_type, events.append)

    ctx.get_command_executor().execute_command(make(ctx))

    assert [event[key] for event in events] == [expected]
    data = ctx.app_state.current_project.find_item("d").data
    if key == "column_positions":
        assert [data.columns[position] for position in expected] == ["y", "x"]
    else:
        assert data["a"].drop(data.index[expected]).tolist() == list(range(8))


@pytest.mark.parametrize("axis", ["column", "row"])
@pytest.mark.parametrize("selected, clicked, expected", [([1, 2], 4, [4]), ([1, 2], 2, [1, 2]), ([], 3, [3])])
def test_header_menu_acts_on_the_clicked_section(view, monkeypatch, axis, selected, clicked, expected):
    targets: list[list[int]] = []

    class _Menu:
        def __init__(self, _context, _parent, _dataset_id, indices):
            targets.append(list(indices))

        def exec(self, _position):
            pass

    monkeypatch.setattr(dataset_table_view.shiboken6, "isValid", lambda _menu: False)
    is_column = axis == "column"
    monkeypatch.setattr(dataset_table_view, "ColumnHeaderContextMenu" if is_column else "RowHeaderContextMenu", _Menu)
    header = view.horizontalHeader() if is_column else view.verticalHeader()
    flag = QItemSelectionModel.SelectionFlag.Columns if is_column else QItemSelectionModel.SelectionFlag.Rows
    for index in selected:
        cell = view.model().index(0, index) if is_column else view.model().index(index, 0)
        view.selectionModel().select(cell, QItemSelectionModel.SelectionFlag.Select | flag)
    offset = header.sectionViewportPosition(clicked) + 3

    header.customContextMenuRequested.emit(QPoint(offset, 3) if is_column else QPoint(3, offset))

    assert targets == [expected]
    now = view.selectionModel().selectedColumns() if is_column else view.selectionModel().selectedRows()
    assert sorted(index.column() if is_column else index.row() for index in now) == expected
