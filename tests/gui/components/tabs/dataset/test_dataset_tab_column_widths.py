"""Tests for the column widths of a DatasetTab and for how many cells it reads to choose them (#836)."""

from collections import Counter

import numpy as np
import pandas as pd
import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.project.dataset.add_columns_command import AddColumnsCommand
from pandaplot.commands.project.dataset.add_rows_command import AddRowsCommand
from pandaplot.commands.project.dataset.delete_columns_command import DeleteColumnsCommand
from pandaplot.gui.components.tabs.dataset.dataset_tab import DatasetTab
from pandaplot.gui.components.tabs.dataset.pandas_table_model import PandasTableModel
from pandaplot.models.events.event_types import DatasetOperationEvents
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.project import Project

ROWS = 2000
COLUMNS = 6
MAX_ROWS_READ = 100
MIN_WIDTH = 100
MAX_WIDTH = 300


@pytest.fixture
def app_context(qapp):
    return build_app_context()


@pytest.fixture
def cells_read(monkeypatch) -> Counter[tuple[int, int]]:
    """How often the view asked the table model for each (row, column)."""
    reads: Counter[tuple[int, int]] = Counter()
    original = PandasTableModel.data

    def counting_data(self, index, *args):
        reads[index.row(), index.column()] += 1
        return original(self, index, *args)

    monkeypatch.setattr(PandasTableModel, "data", counting_data)
    return reads


def _numbers(rows: int = ROWS, columns: int = COLUMNS) -> pd.DataFrame:
    return pd.DataFrame(np.zeros((rows, columns)), columns=[f"c{i}" for i in range(columns)])


def _make_tab(app_context, qtbot, data: pd.DataFrame, *, height: int = 600) -> DatasetTab:
    project = Project("p")
    dataset = Dataset(name="ds", data=data)
    project.add_item(dataset)
    app_context.get_app_state().load_project(project)
    tab = DatasetTab(app_context, dataset, None)  # ty: ignore[invalid-argument-type]  # top-level tab has no parent
    qtbot.addWidget(tab)
    tab.resize(1200, height)
    with qtbot.waitExposed(tab):
        tab.show()
    return tab


def _widths(tab: DatasetTab) -> list[int]:
    header = tab.table_view.horizontalHeader()
    return [header.sectionSize(i) for i in range(header.count())]


def _add_column(app_context, tab: DatasetTab, name: str, *, after: int) -> None:
    command = AddColumnsCommand(app_context, tab.dataset.id, [name], [after])
    assert app_context.get_command_executor().execute_command(command)


def _rows_read(cells_read: Counter[tuple[int, int]], column: int) -> int:
    return len({row for row, read_column in cells_read if read_column == column})


def test_opening_a_long_dataset_reads_a_bounded_number_of_rows(app_context, qtbot, cells_read):
    _make_tab(app_context, qtbot, _numbers())

    for column in range(COLUMNS):
        assert 0 < _rows_read(cells_read, column) <= MAX_ROWS_READ


def test_adding_a_column_reads_only_the_new_column(app_context, qtbot, cells_read):
    tab = _make_tab(app_context, qtbot, _numbers())
    cells_read.clear()

    # No event processing here, so repaints do not count.
    _add_column(app_context, tab, "new", after=2)

    assert {column for _, column in cells_read} == {3}
    assert _rows_read(cells_read, 3) <= MAX_ROWS_READ


def test_adding_rows_reads_a_bounded_number_of_rows(app_context, qtbot, cells_read):
    tab = _make_tab(app_context, qtbot, _numbers())
    cells_read.clear()

    assert app_context.get_command_executor().execute_command(AddRowsCommand(app_context, tab.dataset.id, [ROWS - 1]))

    for column in range(COLUMNS):
        assert _rows_read(cells_read, column) <= MAX_ROWS_READ


def test_adding_undoing_and_redoing_a_column_keeps_the_widths_set_by_hand(app_context, qtbot):
    tab = _make_tab(app_context, qtbot, _numbers(rows=5, columns=3))
    executor = app_context.get_command_executor()
    tab.table_view.setColumnWidth(0, 210)
    tab.table_view.setColumnWidth(2, 60)
    fitted = _widths(tab)[1]

    _add_column(app_context, tab, "new", after=0)
    with_new_column = _widths(tab)
    assert with_new_column[0] == 210
    assert MIN_WIDTH <= with_new_column[1] <= MAX_WIDTH
    assert with_new_column[2:] == [fitted, 60]

    assert executor.undo()
    assert _widths(tab) == [210, fitted, 60]

    assert executor.redo()
    assert _widths(tab) == with_new_column


def test_undoing_a_delete_of_separated_columns_fits_them_and_keeps_the_others(app_context, qtbot):
    data = _numbers(rows=5, columns=6)
    data["c1"] = "a fairly long text value, wider than the minimum"
    data["c3"] = "x" * 500
    tab = _make_tab(app_context, qtbot, data)
    fitted = _widths(tab)
    assert fitted[1] > MIN_WIDTH
    tab.table_view.setColumnWidth(0, 210)
    tab.table_view.setColumnWidth(5, 220)
    executor = app_context.get_command_executor()

    assert executor.execute_command(DeleteColumnsCommand(app_context, tab.dataset.id, ["c1", "c3"]))
    assert executor.undo()

    assert list(tab.dataset.data.columns) == [f"c{i}" for i in range(6)]
    assert _widths(tab) == [210, *fitted[1:5], 220]


def test_widths_stay_between_the_limits_and_fit_the_header(app_context, qtbot):
    long_name = "a column name that needs more room"
    tab = _make_tab(app_context, qtbot, pd.DataFrame({"a": [1], long_name: [1], "wide": ["x" * 500]}))

    narrow, named, wide = _widths(tab)

    assert narrow == MIN_WIDTH
    header = tab.table_view.horizontalHeader()
    assert MIN_WIDTH < named <= MAX_WIDTH
    assert named >= min(MAX_WIDTH, header.sectionSizeFromContents(1).width())
    assert wide == MAX_WIDTH


def test_a_wide_value_in_any_visible_row_of_a_tall_window_is_fitted(app_context, qtbot):
    data = _numbers(columns=2).astype(object)
    tab = _make_tab(app_context, qtbot, data, height=2160)
    view = tab.table_view
    last_visible = view.rowAt(view.viewport().height() - 1)
    assert last_visible > 50

    data.loc[last_visible, "c1"] = "x" * 500
    tab.dataset.set_data(data)
    app_context.event_bus.emit(DatasetOperationEvents.DATASET_BULK_UPDATE, {"dataset_id": tab.dataset.id})

    assert _widths(tab) == [MIN_WIDTH, MAX_WIDTH]
