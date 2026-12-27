import logging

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
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.gui.components.sidebar.preprocessing.preprocessing_panel import PreprocessingPanel
from pandaplot.gui.components.sidebar.project.project_view_panel import ProjectViewPanel
from pandaplot.gui.components.sidebar.search.search_panel import SearchPanel
from pandaplot.gui.components.sidebar.signal.signal_panel import SignalPanel
from pandaplot.gui.components.sidebar.statistics.descriptive_panel import DescriptiveStatsPanel
from pandaplot.gui.components.sidebar.statistics.statistics_panel import StatisticsPanel
from pandaplot.gui.components.sidebar.transform.transform_panel import TransformPanel
from pandaplot.models.state.app_context import AppContext

# In icon bar order. Each panel's name, icon and visibility are defined on its class.
DEFAULT_PANELS: tuple[type[SidebarPanel], ...] = (
    ProjectViewPanel,
    SearchPanel,
    TransformPanel,
    PreprocessingPanel,
    AnalysisPanel,
    DescriptiveStatsPanel,
    StatisticsPanel,
    SignalPanel,
    ChartPropertiesPanel,
    FitPanel,
    ChartAnalysisPanel,
    ChartSignalAnalysisPanel,
    ChartTransformPanel,
)


class PanelSetupManager:
    def __init__(self, app_context: AppContext):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.app_context = app_context
        self.panels: list[dict] = []

    def register_default_panels(self):
        for panel_class in DEFAULT_PANELS:
            self.register_panel(panel_class(self.app_context))

    def register_panel(self, panel: SidebarPanel) -> None:
        """Register a panel for the sidebar, as described by its class attributes.

        Args:
            panel: The panel widget. Its class must define a non-empty
                `PANEL_NAME` and `ICON_NAME`; `VISIBLE_WHEN` is optional.

        Raises:
            ValueError: If `PANEL_NAME` or `ICON_NAME` is missing or empty.
        """
        panel_class = type(panel)
        for attribute in ("PANEL_NAME", "ICON_NAME"):
            if not getattr(panel_class, attribute):
                raise ValueError(f"Panel {panel_class.__name__} does not define {attribute}")
        self.logger.info("Registered panel: %s", panel_class.PANEL_NAME)
        self.panels.append({
            "panel": panel,
            "name": panel_class.PANEL_NAME,
            "icon_name": panel_class.ICON_NAME,
            # Read from the class: through the instance, the function would become a bound method.
            "visibility_condition": panel_class.VISIBLE_WHEN,
        })

    def add_panels(self, sidebar: CollapsibleSidebar, panel_manager: ConditionalPanelManager):
        for priority, panel_info in enumerate(self.panels):
            sidebar.add_panel(panel_info["name"], panel_info["panel"], icon_name=panel_info["icon_name"])
            panel_manager.register_conditional_panel(panel_info["name"], panel_info["visibility_condition"], priority)
        panel_manager.evaluate_panel_visibility()
