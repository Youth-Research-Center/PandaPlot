"""Shared tab/chart-context tracking for chart-series sidebar panels.

Used by ChartAnalysisPanel, ChartSignalAnalysisPanel, and ChartTransformPanel
to centralize current-chart and selected-source event handling (see #284).
"""


from PySide6.QtWidgets import QComboBox

from pandaplot.gui.components.common.number_input import IntegerInput
from pandaplot.gui.components.sidebar.chart.series_source_picker import (
    find_series_fit_combo_index,
    populate_series_fit_sources,
    retint_combo_icons,
    series_source_key,
)
from pandaplot.models.events import ChartEvents, ProjectEvents, UIEvents
from pandaplot.models.project.items.chart import Chart, DataSeries
from pandaplot.models.state.app_context import AppContext


class ChartSeriesContextMixin:
    """Mixin providing current_chart/current_chart_id tracking plus the
    TAB_CHANGED/CHART_UPDATED/SERIES_SELECTED/PROJECT_ITEM_* handlers shared
    by every sidebar panel scoped to a chart tab's current chart and
    selected series/fit source.

    Subclasses must, before `_initialize()` runs:
    - set `self.current_chart: Optional[Chart] = None`
    - set `self.current_chart_id: Optional[str] = None`
    - have `self.source_combo` (a QComboBox populated via
      series_source_picker.populate_series_fit_sources) constructed
    - call `self.setup_chart_series_context_subscriptions()` from their own
      `setup_event_subscriptions()`
    - implement `_populate_sources()` -- called whenever current_chart/
      current_chart_id are (re)established (tab switch, or this chart's
      own CHART_UPDATED). It fills `source_combo` with `_fill_source_combo()`

    Subclasses may override `_on_source_data_changed()` -- called after a
    CHART_UPDATED that made the selected source plot other data, to drop
    output that was computed from the earlier data. Default is a no-op.

    Subclasses may override `_refresh_chart_references()` -- called when a
    *different* chart's metadata changes (PROJECT_ITEM_ADDED/REMOVED/
    RENAMED/MOVED, or another chart's own CHART_UPDATED) in a way that
    could affect a chart reference this panel shows elsewhere (e.g. a
    "plot result on" destination combo). Default is a no-op.
    """

    app_context: AppContext
    source_combo: QComboBox
    current_chart: Chart | None
    current_chart_id: str | None

    # The chart's series, and what each of them plotted, when source_combo was last filled.
    _listed_chart_id: str | None = None
    _listed_series: tuple[tuple[DataSeries, tuple[str, str, str]], ...] = ()
    # Whether the last fill left the same source selected, still plotting the same data.
    _source_unchanged: bool = False

    def setup_chart_series_context_subscriptions(self) -> None:
        self.subscribe_to_event(UIEvents.TAB_CHANGED, self._on_tab_changed)
        self.subscribe_to_event(ChartEvents.CHART_UPDATED, self._on_chart_updated)
        self.subscribe_to_event(ChartEvents.SERIES_SELECTED, self._on_series_selected_event)
        self.subscribe_to_event(ProjectEvents.PROJECT_ITEM_ADDED, self._on_chart_list_changed)
        self.subscribe_to_event(ProjectEvents.PROJECT_ITEM_REMOVED, self._on_chart_list_changed)
        self.subscribe_to_event(ProjectEvents.PROJECT_ITEM_RENAMED, self._on_chart_list_changed)
        self.subscribe_to_event(ProjectEvents.PROJECT_ITEM_MOVED, self._on_chart_list_changed)

    def _populate_sources(self) -> None:
        raise NotImplementedError

    def _refresh_chart_references(self) -> None:
        pass

    def _on_source_data_changed(self) -> None:
        pass

    def _fill_source_combo(self) -> tuple[bool, bool]:
        """(Re)fill `source_combo` with the current chart's series and fits, keeping the selected one selected.

        Returns:
            What `populate_series_fit_sources()` returned.
        """
        series = self.current_chart.data_series if self.current_chart is not None else []
        selected = self.source_combo.currentData()
        kept, key = None, None
        if self._listed_chart_id == self.current_chart_id and selected is not None and selected < len(self._listed_series):
            listed, key = self._listed_series[selected]
            kept = next((index for index, candidate in enumerate(series) if candidate is listed), None)
            if kept is None and len(series) == len(self._listed_series):
                kept = selected  # An undo replaced the series objects by copies, in the same order.
        outcome = populate_series_fit_sources(self.source_combo, self.current_chart, app_context=self.app_context)
        row = find_series_fit_combo_index(self.source_combo, kept) if kept is not None else -1
        if row > 0:
            self.source_combo.blockSignals(True)  # noqa: FBT003 - Qt method rejects keyword args
            self.source_combo.setCurrentIndex(row)
            self.source_combo.blockSignals(False)  # noqa: FBT003 - Qt method rejects keyword args
        self._listed_chart_id = self.current_chart_id
        self._listed_series = tuple((item, series_source_key(item)) for item in series)
        self._source_unchanged = row >= 0 and kept is not None and self._listed_series[kept][1] == key
        return outcome

    def _refresh_source_range(self, start: IntegerInput, end: IntegerInput) -> None:
        """Run `_on_source_changed()`, which selects the whole source, but keep the chosen points of an unchanged source."""
        chosen = (start.value(), end.value(), end.maximum())
        self._on_source_changed()
        if self._source_unchanged and end.maximum() == chosen[2]:
            start.setValue(chosen[0])
            end.setValue(chosen[1])

    def _on_source_changed(self) -> None:
        pass

    def _retint_source_combos(self) -> None:
        """Re-render the combo item icons for the current theme, for call from the panel's `_apply_theme`.

        Covers `source_combo` and, on panels that have one, `plot_target_combo`. Selections are left untouched.
        """
        retint_combo_icons(self.source_combo, self.app_context)
        plot_target_combo = getattr(self, "plot_target_combo", None)
        if plot_target_combo is not None:
            retint_combo_icons(plot_target_combo, self.app_context)

    def _resolve_updated_chart(self, event_data: dict) -> Chart | None:
        """Resolve the chart a CHART_UPDATED event refers to, or None if it
        doesn't resolve to a real Chart. Some emitters (e.g.
        ChartPropertiesPanel's live-edit publish, which fires on every
        properties-tab change including a chart-type retype) only send
        chart_id, not the Chart object itself -- resolve it from the
        project so callers still react to those."""
        chart = event_data.get("chart")
        if chart is not None:
            return chart if isinstance(chart, Chart) else None
        chart_id = event_data.get("chart_id")
        if not chart_id:
            return None
        project = self.app_context.get_app_state().current_project
        found = project.find_item(chart_id) if project else None
        return found if isinstance(found, Chart) else None

    def _on_series_selected_event(self, event_data: dict) -> None:
        """Clicking a series/fit on the chart canvas or its legend also
        selects it here, so switching from "look at it" to acting on it
        doesn't require re-finding the same entry in this combo."""
        chart_id = event_data.get("chart_id")
        if self.current_chart_id is None or chart_id != self.current_chart_id:
            return
        index = event_data.get("index")
        if index is None:
            return
        combo_index = find_series_fit_combo_index(self.source_combo, index)
        if combo_index >= 0:
            self.source_combo.setCurrentIndex(combo_index)

    def _on_tab_changed(self, event_data: dict) -> None:
        if event_data.get("tab_type") == "chart":
            chart_id = event_data.get("tab_id")
            self.current_chart_id = chart_id
            project = self.app_context.get_app_state().current_project
            chart = project.find_item(chart_id) if project and chart_id else None
            self.current_chart = chart if isinstance(chart, Chart) else None
        else:
            self.current_chart = None
            self.current_chart_id = None
        self._populate_sources()

    def _on_chart_updated(self, event_data: dict) -> None:
        chart = self._resolve_updated_chart(event_data)
        if not chart or (self.current_chart_id and chart.id != self.current_chart_id):
            # A different chart's own update (rename/retype/etc.) doesn't
            # change this panel's context, but can change a chart
            # reference shown elsewhere in the panel -- refresh that
            # without disturbing the current chart/source selection.
            if chart is not None:
                self._refresh_chart_references()
            return
        self._apply_chart_update(chart, event_data)

    def _apply_chart_update(self, chart: Chart, event_data: dict) -> None:
        """Hook for _on_chart_updated(), called once `chart` has resolved
        to this panel's own current chart (or is about to become it).
        Default: adopt it and repopulate. Override to interpose extra
        logic (e.g. deferring while a background dispatch is in flight)
        before calling super()."""
        had_source = self.current_chart_id == chart.id and self.source_combo.currentData() is not None
        self.current_chart = chart
        self.current_chart_id = chart.id
        self._populate_sources()
        if had_source and not self._source_unchanged:
            self._on_source_data_changed()

    def _on_chart_list_changed(self, event_data: dict) -> None:
        """A chart added/renamed/removed/moved anywhere in the project can
        change a chart reference shown elsewhere in the panel -- refresh
        without disturbing the current chart/source selection."""
        self._refresh_chart_references()
