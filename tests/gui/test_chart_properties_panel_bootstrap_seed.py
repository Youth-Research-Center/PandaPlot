"""Regression test: editing an empty chart in Chart Properties never invents a series.

A chart's first series used to be created from the Data tab's combos (with a style from the
Style tab). A series now only comes from "+ Add series".
"""
import sys

import pandas as pd
import pytest
from PySide6.QtWidgets import QApplication

from pandaplot.app import build_app_context
from pandaplot.gui.components.sidebar.chart.chart_properties_panel import ChartPropertiesPanel
from pandaplot.models.project.items import Dataset
from pandaplot.models.project.items.chart import Chart
from pandaplot.models.project.project import Project


def _qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.mark.parametrize("chart_type", ["line", "vector"])
def test_editing_an_empty_chart_creates_no_series(chart_type):
    _qapp()
    app_context = build_app_context()
    project = Project(name="Edit Project")
    project.add_item(Dataset(name="ds", data=pd.DataFrame({"x": [1, 2, 3], "y": [4, 5, 6]})))
    chart = Chart(name="Chart", chart_type=chart_type)
    project.add_item(chart)

    app_context.app_state.load_project(project)
    panel = ChartPropertiesPanel(app_context=app_context)
    panel.set_project(project)
    panel.load_chart_object(chart)
    # The dataset combo is populated with signals blocked, so fire its change handler the way
    # a user picking a dataset would; the form then holds a complete dataset/x/y selection.
    panel.data_tab._on_dataset_changed()
    assert not chart.data_series

    panel.chart_tab.title_edit.setText("Edited")
    panel.style_tab.title_bold_check.click()
    panel.legend_tab.show_legend_toggle.click()

    assert (chart.config.title, chart.config.show_legend) == ("Edited", False)
    assert chart.data_series == []
