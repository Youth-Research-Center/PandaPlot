"""The chart panel's Revert and Apply baseline follows a dataset delete, which removes series (#796)."""
import pandas as pd
import pytest

from pandaplot.app import build_app_context
from pandaplot.commands.project.item import DeleteItemCommand
from pandaplot.gui.components.sidebar.chart.chart_properties_panel import ChartPropertiesPanel
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.items.chart import Chart
from pandaplot.models.project.project import Project


@pytest.fixture
def panel_and_chart(qtbot):
    app_context = build_app_context()
    project = Project(name="P")
    chart = Chart(id="c", chart_type="line")
    for dataset_id in ("kept", "deleted"):
        dataset = Dataset(id=dataset_id, name=dataset_id, data=pd.DataFrame({"x": [0, 1], "y": [0, 1]}))
        project.add_item(dataset)
        chart.add_data_series(dataset_id, x_column_id=dataset.column_id("x"), y_column_id=dataset.column_id("y"))
    project.add_item(chart)
    app_context.app_state.load_project(project)
    panel = ChartPropertiesPanel(app_context)
    qtbot.addWidget(panel)
    panel.show()
    panel.set_project(project)
    panel.load_chart_object(chart)
    return app_context, panel, chart


def _ids(chart: Chart) -> list[str]:
    return [series.dataset_id for series in chart.data_series]


@pytest.mark.parametrize("bring_back", ["undo_apply", "revert"])
def test_series_of_a_deleted_dataset_do_not_come_back(panel_and_chart, bring_back):
    app_context, panel, chart = panel_and_chart
    executor = app_context.get_command_executor()
    assert executor.execute_command(DeleteItemCommand(app_context, "deleted", confirm=False))
    assert _ids(chart) == ["kept"]

    if bring_back == "undo_apply":
        panel._on_apply()
        assert executor.undo()
    else:
        panel._on_reset()

    assert _ids(chart) == ["kept"]


def test_undoing_the_delete_restores_the_series_in_chart_and_baseline(panel_and_chart):
    app_context, panel, chart = panel_and_chart
    executor = app_context.get_command_executor()
    executor.execute_command(DeleteItemCommand(app_context, "deleted", confirm=False))

    assert executor.undo()
    panel._on_reset()

    assert _ids(chart) == ["kept", "deleted"]
