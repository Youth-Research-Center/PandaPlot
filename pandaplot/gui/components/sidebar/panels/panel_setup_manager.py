import logging
from collections.abc import Callable

from PySide6.QtWidgets import QWidget

from pandaplot.gui.components.sidebar import CollapsibleSidebar
from pandaplot.gui.components.sidebar.analysis.analysis_panel import AnalysisPanel
from pandaplot.gui.components.sidebar.chart.chart_properties_panel import (
    ChartPropertiesPanel,
)
from pandaplot.gui.components.sidebar.chart_analysis.chart_analysis_panel import (
    ChartAnalysisPanel,
)
from pandaplot.gui.components.sidebar.chart_signal.chart_signal_analysis_panel import (
    ChartSignalAnalysisPanel,
)
from pandaplot.gui.components.sidebar.chart_transform.chart_transform_panel import (
    ChartTransformPanel,
)
from pandaplot.gui.components.sidebar.fit.fit_panel import FitPanel
from pandaplot.gui.components.sidebar.panels.conditional_panel_manager import (
    ConditionalPanelManager,
)
from pandaplot.gui.components.sidebar.panels.panel_conditions import (
    is_chart_tab_active,
    is_dataset_tab_active,
)
from pandaplot.gui.components.sidebar.prediction.prediction_panel import PredictionPanel
from pandaplot.gui.components.sidebar.preprocessing.preprocessing_panel import PreprocessingPanel
from pandaplot.gui.components.sidebar.project.project_view_panel import ProjectViewPanel
from pandaplot.gui.components.sidebar.search.search_panel import SearchPanel
from pandaplot.gui.components.sidebar.signal.signal_panel import SignalPanel
from pandaplot.gui.components.sidebar.statistics.descriptive_panel import DescriptiveStatsPanel
from pandaplot.gui.components.sidebar.statistics.statistics_panel import StatisticsPanel
from pandaplot.gui.components.sidebar.transform.transform_panel import TransformPanel
from pandaplot.models.state.app_context import AppContext


class PanelSetupManager:
    def __init__(self, app_context: AppContext):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.app_context = app_context
        self.panels: list[dict] = []

    def register_default_panels(self):
        # TODO(#216): this should happen differently as it ideally should be driven
        # by app registration and support plugin architecture with
        # distributed panel registration
        self.register_panel(ProjectViewPanel(app_context=self.app_context), "explorer", lambda _: True)
        self.register_panel(SearchPanel(app_context=self.app_context), "search", lambda _: True)
        self.register_panel(TransformPanel(self.app_context), "transform", is_dataset_tab_active)
        self.register_panel(PreprocessingPanel(self.app_context), "preprocessing", is_dataset_tab_active)

        self.register_panel(AnalysisPanel(self.app_context), "analysis", is_dataset_tab_active)
        self.register_panel(DescriptiveStatsPanel(self.app_context), "descriptive", is_dataset_tab_active)
        self.register_panel(StatisticsPanel(self.app_context), "statistics", is_dataset_tab_active)
        self.register_panel(SignalPanel(self.app_context), "signal", is_dataset_tab_active)
        self.register_panel(PredictionPanel(self.app_context), "prediction", is_dataset_tab_active)
        self.register_panel(ChartPropertiesPanel(self.app_context), "chart_properties", is_chart_tab_active)
        self.register_panel(FitPanel(self.app_context), "fit", is_chart_tab_active)
        self.register_panel(ChartAnalysisPanel(self.app_context), "chart_analysis", is_chart_tab_active)
        self.register_panel(ChartSignalAnalysisPanel(self.app_context), "chart_signal", is_chart_tab_active)
        self.register_panel(ChartTransformPanel(self.app_context), "chart_transform", is_chart_tab_active)

    def register_panel(self, panel: QWidget, name: str, visibility_condition: Callable[[QWidget | None], bool]) -> None:
        """Register a panel for the sidebar; its icon comes from the panel's `ICON_NAME`.

        Args:
            panel: The panel widget; it must define a non-empty `ICON_NAME`.
            name: Unique panel identifier.
            visibility_condition: Callable deciding when the panel is visible.

        Raises:
            ValueError: If the panel does not define a non-empty `ICON_NAME`.
        """
        icon_name = getattr(panel, "ICON_NAME", None)
        if not icon_name:
            raise ValueError(f"Panel '{name}' ({type(panel).__name__}) does not define ICON_NAME")
        self.logger.info("Registered panel: %s", name)
        self.panels.append({
            "panel": panel,
            "name": name,
            "icon_name": icon_name,
            "visibility_condition": visibility_condition
        })

    def add_panels(self, sidebar: CollapsibleSidebar, panel_manager:ConditionalPanelManager):
        for priority, panel_info in enumerate(self.panels):
            sidebar.add_panel(panel_info["name"], panel_info["panel"], icon_name=panel_info["icon_name"])
            panel_manager.register_conditional_panel(panel_info["name"], panel_info["visibility_condition"], priority)
        panel_manager.evaluate_panel_visibility()
