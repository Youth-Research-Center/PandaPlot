"""
Chart Signal Analysis panel.

Runs a signal analysis (FFT/STFT/PSD/Autocorrelation/Peak detection) on any
series of the active chart -- a plotted data series or a fitted curve --
optionally restricted to a segment, and stores the result as a new dataset.

Modeled on two sibling panels:
- ChartAnalysisPanel (pandaplot/gui/components/sidebar/chart_analysis/
  chart_analysis_panel.py) for the chart-context plumbing: the series/fit
  source picker and the segment (index range) section.
- SignalPanel (pandaplot/gui/components/sidebar/signal/signal_panel.py) for
  the async run/apply interaction pattern: a busy spinner, mutually
  exclusive Run/Add-to-Project dispatch, and reusing a cached preview result
  when nothing has changed since the last successful Run.
"""

import math
from typing import override

import numpy as np
import pandas as pd
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from pandaplot.analysis import SIGNAL_ANALYSES, SignalAnalysisResult, SignalAnalysisType
from pandaplot.analysis.date_axis import SECONDS_PER_DAY, elapsed_days, is_date_axis
from pandaplot.commands.base_command import CommandResult
from pandaplot.commands.composite_command import CompositeCommand
from pandaplot.commands.project.chart.chart_signal_analysis_command import (
    ChartSignalAnalysisCommand,
)
from pandaplot.commands.project.chart.create_chart_with_analysis_series_command import (
    build_quick_plot_command,
)
from pandaplot.commands.project.chart.series_xy import quick_plot_y_axis
from pandaplot.commands.project.dataset.apply_signal_analysis_result_command import (
    ApplySignalAnalysisResultCommand,
)
from pandaplot.gui.components.common.busy_spinner import BusySpinner
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.number_input import IntegerInput
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.common.status_message import StatusKind, StatusMessage
from pandaplot.gui.components.sidebar.chart.chart_series_context_mixin import (
    ChartSeriesContextMixin,
)
from pandaplot.gui.components.sidebar.chart.series_result_messages import format_series_point
from pandaplot.gui.components.sidebar.chart.series_source_picker import (
    missing_source_reason,
    populate_chart_target_combo,
    populate_series_fit_sources,
    refresh_chart_target_combo_preserving_selection,
    series_source_hint,
)
from pandaplot.gui.components.sidebar.panels.sidebar_panel import SidebarPanel
from pandaplot.gui.components.sidebar.signal.signal_panel import SignalPanel
from pandaplot.gui.components.sidebar.signal.signal_parameter_widgets import (
    RESULTS_ADDED_REASON,
    RUN_FIRST_REASON,
    build_signal_parameter_widgets,
    connect_signal_parameter_changes,
)
from pandaplot.models.events import DatasetEvents
from pandaplot.models.project.items.chart import Chart
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.help.help_types import PANEL_TOPIC_CHART_SIGNAL
from pandaplot.services.theme.theme_manager import ThemeManager
from pandaplot.utils.error_messages import describe_error


class ChartSignalAnalysisPanel(SidebarPanel, ChartSeriesContextMixin):
    """Side panel for signal analysis operations on chart data/fit series."""

    ICON_NAME = "waveform"

    def __init__(self, app_context: AppContext, parent: QWidget | None = None):
        super().__init__(app_context=app_context, parent=parent)

        self.current_chart: Chart | None = None
        self.current_chart_id: str | None = None

        self.last_result: SignalAnalysisResult | None = None
        self._last_run_params = None
        self._pending_command = None
        # Why "Add to Project" has nothing to add, besides the inputs themselves; None once a result can be added.
        self._add_blocked_reason: str | None = RUN_FIRST_REASON

        # Set while an in-flight add_results_to_project() dispatch has
        # quick-plot enabled, so _on_chart_updated() can recognize the
        # CHART_UPDATED("series_added") that dispatch's own composite
        # command (apply + AddAnalysisSeriesCommand) fires as it completes,
        # and not mistake its own result for an external, invalidating
        # chart edit. See _on_chart_updated()'s docstring.
        self._pending_quick_plot = False

        # Queued CHART_UPDATED events for the current chart that arrive
        # while _pending_quick_plot suppresses _on_chart_updated() (see
        # there), replayed in order once add_results_to_project()'s
        # on_complete has made its display decision -- mirrors
        # _deferred_tab_change below for the same underlying reason.
        self._deferred_chart_updates: list[dict] = []

        # A tab-changed event arriving while _pending_quick_plot suppresses
        # _on_tab_changed() (see there) is queued here instead of dropped,
        # and replayed once add_results_to_project()'s _on_complete has made
        # its display decision against the untouched dispatch-time context
        # -- see both sites below.
        self._deferred_tab_change: dict | None = None

        # Cache for _range_command(): a fresh ChartSignalAnalysisCommand
        # per call would re-run NaN-drop/to_numeric series resolution on
        # every call even though the underlying series hasn't changed --
        # reusing one instance per (chart, source) lets its own
        # _resolved_xy_cache actually pay off across the segment-label and
        # sampling-rate-default refreshes that both run on every spinbox tick.
        self._range_command_key = None
        self._range_command_cache: ChartSignalAnalysisCommand | None = None

        # Bumped by _populate_sources() (tab change, chart update, or a
        # backing-dataset edit) -- an in-flight preview/commit captures the
        # generation at dispatch time and discards its result if this has
        # moved on by the time it completes, since the underlying data may
        # have changed even when the dispatch parameters (chart/source/
        # method/segment/...) themselves did not.
        self._generation = 0

        self._initialize()

    @override
    def _init_ui(self):
        self._init_panel_layout()
        self._set_title("Chart Signal Analysis", help_topic=PANEL_TOPIC_CHART_SIGNAL)

        content_widget = QWidget()
        layout = QVBoxLayout(content_widget)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(8)

        self._create_source_section(layout)
        self._create_method_section(layout)
        self._create_parameters_section(layout)
        self._create_range_section(layout)
        self._create_results_section(layout)
        self._create_action_buttons(layout)
        layout.addStretch()

        self._set_content(content_widget, scrollable=True)

        self._connect_signals()
        self._on_analysis_changed()

    # -- sections -----------------------------------------------------------

    def _create_source_section(self, layout):
        group = QGroupBox("Series")
        form = QFormLayout(group)
        self.source_combo = DropDownComboBox()
        form.addRow("Analyze:", self.source_combo)
        self.source_hint = QLabel("Data series and fitted curves of this chart.")
        self.source_hint.setWordWrap(True)
        form.addRow(self.source_hint)
        layout.addWidget(group)

    def _create_method_section(self, layout):
        group = QGroupBox("Method")
        form = QFormLayout(group)

        self.analysis_combo = DropDownComboBox()
        for analysis_type, info in SIGNAL_ANALYSES.items():
            self.analysis_combo.addItem(info.label, analysis_type)
        form.addRow("Method:", self.analysis_combo)

        self.description_label = QLabel()
        self.description_label.setWordWrap(True)
        form.addRow("", self.description_label)

        layout.addWidget(group)

    def _create_parameters_section(self, layout):
        self.parameters_group = QGroupBox("Parameters")
        self.parameters_layout = QFormLayout(self.parameters_group)
        layout.addWidget(self.parameters_group)

    def _create_range_section(self, layout):
        group = QGroupBox("Segment (index range)")
        form = QFormLayout(group)

        self.start_index = IntegerInput()
        self.start_index.setMinimum(0)
        self.start_index.setMaximum(0)
        self.start_value_label = QLabel("–")
        start_row = QHBoxLayout()
        start_row.addWidget(self.start_index)
        start_row.addWidget(self.start_value_label)
        form.addRow("Start index:", start_row)

        self.end_index = IntegerInput()
        self.end_index.setMinimum(0)
        self.end_index.setMaximum(0)
        self.end_value_label = QLabel("–")
        end_row = QHBoxLayout()
        end_row.addWidget(self.end_index)
        end_row.addWidget(self.end_value_label)
        form.addRow("End index:", end_row)

        layout.addWidget(group)

    def _create_results_section(self, layout):
        group = QGroupBox("Results")
        vbox = QVBoxLayout(group)

        self.run_btn = PButton("Run", role="secondary", on_click=self.run_analysis)
        vbox.addWidget(self.run_btn)

        self.busy_spinner = BusySpinner()
        vbox.addWidget(self.busy_spinner)

        self.results_text = QTextEdit()
        self.results_text.setReadOnly(True)
        self.results_text.setPlaceholderText("Run analysis to see results...")
        self.status_message = StatusMessage(self.app_context)
        vbox.addWidget(self.status_message)
        vbox.addWidget(self.results_text)

        layout.addWidget(group)

    def _create_action_buttons(self, layout):
        self.plot_result_cb = QCheckBox("Plot result")
        self.plot_result_cb.setChecked(True)
        layout.addWidget(self.plot_result_cb)

        self.plot_target_row = QWidget()
        target_row_layout = QHBoxLayout(self.plot_target_row)
        target_row_layout.setContentsMargins(0, 0, 0, 0)
        target_row_layout.addWidget(QLabel("Plot on:"))
        self.plot_target_combo = DropDownComboBox()
        target_row_layout.addWidget(self.plot_target_combo)
        layout.addWidget(self.plot_target_row)

        row = QHBoxLayout()
        self.add_btn = PButton(
            "Add to Project", role="primary", on_click=self.add_results_to_project, enabled=False
        )
        self.clear_btn = PButton("Clear", role="secondary", on_click=self.clear)
        row.addWidget(self.add_btn)
        row.addWidget(self.clear_btn)
        layout.addLayout(row)

    def _connect_signals(self):
        self.analysis_combo.currentIndexChanged.connect(self._on_analysis_changed)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        self.start_index.valueChanged.connect(self._on_segment_changed)
        self.end_index.valueChanged.connect(self._on_segment_changed)
        self.plot_result_cb.toggled.connect(self._update_plot_target_visibility)
        self.plot_result_cb.toggled.connect(self._update_readiness)
        self.plot_target_combo.currentIndexChanged.connect(self._update_readiness)

    # -- dynamic parameters ---------------------------------------------------

    def _on_analysis_changed(self):
        analysis_type = self.analysis_combo.currentData()
        if analysis_type is None:
            return

        info = SIGNAL_ANALYSES[analysis_type]
        self.description_label.setText(info.description)

        self._build_parameter_widgets(info)
        self._refresh_sampling_rate_default()
        self._update_quick_plot_compatibility(has_sources=self.source_combo.count() > 0)
        self.clear()

    def _build_parameter_widgets(self, info):
        while self.parameters_layout.rowCount():
            self.parameters_layout.removeRow(0)

        # reset references
        self.sampling_rate = None
        self.nfft_spin = None
        self.window_combo = None
        self.nperseg_spin = None
        self.overlap_spin = None

        self.height_spin = None
        self.distance_spin = None
        self.prominence_spin = None
        self.threshold_spin = None

        widgets = build_signal_parameter_widgets(self.parameters_layout, info)
        self._restore_form_tab_order(self.parameters_group, self.parameters_layout)

        self.sampling_rate = widgets.get("sampling_rate")
        self.nfft_spin = widgets.get("nfft")
        self.window_combo = widgets.get("window")
        self.nperseg_spin = widgets.get("nperseg")
        self.overlap_spin = widgets.get("overlap")

        self.height_spin = widgets.get("height")
        self.distance_spin = widgets.get("distance")
        self.prominence_spin = widgets.get("prominence")
        self.threshold_spin = widgets.get("threshold")

        connect_signal_parameter_changes(widgets, self._update_readiness)

    # -- readiness -------------------------------------------------------------

    def _not_ready_reason(self) -> str | None:
        """Why the analysis cannot run yet, or `None` when it can.

        Checks the inputs only: whether the values of the series suit the method (dates as Y values, fewer points than
        the segment size) is known only after Run resolved them.
        """
        reason = missing_source_reason(self.current_chart, self.source_combo)
        if reason is not None:
            return reason
        # With a maximum of 0 there is no segment to choose: running explains what is wrong with the values.
        if self.end_index.maximum() > 0 and self.end_index.value() <= self.start_index.value():
            return "End index must be greater than start index."
        return None

    def _update_readiness(self) -> None:
        """Enable Run and Add to Project for the current inputs; neither can start while a Run/Add command is in flight.

        The panel text shows only why Run is not ready. What Add to Project waits for is on its tooltip, and the empty
        results area already asks for a run.
        """
        reason = self._not_ready_reason()
        self._show_readiness(reason, self.run_btn)
        add_reason = reason or self._add_blocked_reason
        self.add_btn.setToolTip(add_reason or "")
        self.add_btn.setEnabled(add_reason is None and self._pending_command is None)
        if self._pending_command is not None:
            self.run_btn.setEnabled(False)

    def _set_add_blocked(self, reason: str | None) -> None:
        """Record why there is no result to add (`None` when there is one) and update the buttons."""
        self._add_blocked_reason = reason
        self._update_readiness()

    # -- sampling-rate pre-fill ----------------------------------------------

    def _refresh_sampling_rate_default(self):
        """Recompute the sampling-rate spinbox's default value as
        ``1 / median(diff(x))`` over the currently selected segment's x
        values, whenever the source or segment range changes. The field
        stays user-editable in between -- this is only called from source/
        segment change handlers, never from the sampling-rate spinbox's own
        valueChanged, so a value the user is actively editing is never
        clobbered outside of those triggers."""
        if getattr(self, "sampling_rate", None) is None:
            return

        source = self._selected_source()
        if source is None:
            return
        command = self._range_command(source)
        if command is None:
            return

        start = self.start_index.value()
        end = self.end_index.value() + 1  # inclusive UI end -> exclusive boundary
        x_segment = command.resolve_segment_x(start, end)
        if x_segment is None or len(x_segment) < 2:
            return

        # Sampling interval is a magnitude -- np.abs() so a descending (or
        # mixed-direction) x axis still yields a usable estimate instead of
        # every diff coming back negative and getting filtered out entirely.
        if is_date_axis(x_segment):
            # The rate is in Hz, so measure date spacing in seconds.
            x_segment = elapsed_days(x_segment) * SECONDS_PER_DAY
        diffs = np.abs(np.diff(x_segment.to_numpy()))
        diffs = diffs[np.isfinite(diffs) & (diffs > 0)]
        if len(diffs) == 0:
            return

        median_diff = float(np.median(diffs))
        if median_diff <= 0:
            return

        rate = 1.0 / median_diff
        # Widely spaced samples (daily data is about 0.0000116 Hz) need more
        # than the default two decimals and a lower limit, or the rate would
        # round to zero.
        self.sampling_rate.setMinimum(min(0.001, rate))
        self.sampling_rate.setDecimals(max(2, 3 - math.floor(math.log10(rate))) if rate < 1 else 2)
        self.sampling_rate.setValue(rate)

    # -- config ---------------------------------------------------------------

    def _selected_source(self) -> int | None:
        """Return the selected series/fit's chart.data_series index, or None."""
        return self.source_combo.currentData()

    def _current_analysis_type(self) -> SignalAnalysisType | None:
        return self.analysis_combo.currentData()

    def _build_parameters(self) -> dict:
        params: dict = {
            "start_index": self.start_index.value(),
            # end_index shown in the UI is the last included point; the
            # engine takes an exclusive slice boundary.
            "end_index": self.end_index.value() + 1,
        }

        if self.nfft_spin:
            params["nfft"] = self.nfft_spin.value()
        if self.window_combo:
            params["window"] = self.window_combo.currentText()
        if self.nperseg_spin:
            params["nperseg"] = self.nperseg_spin.value()
        if self.overlap_spin:
            params["overlap"] = self.overlap_spin.value()
        if self.height_spin:
            params["height"] = self.height_spin.value()
        if self.distance_spin:
            params["distance"] = self.distance_spin.value()
        if self.prominence_spin:
            params["prominence"] = self.prominence_spin.value()
        if self.threshold_spin:
            params["threshold"] = self.threshold_spin.value()

        return params

    def _get_dispatch_params(self):
        index = self._selected_source()
        if index is None or self.current_chart_id is None:
            return None

        return (
            self.current_chart_id,
            index,
            self._current_analysis_type(),
            self.sampling_rate.value() if self.sampling_rate else None,
            self._build_parameters(),
        )

    def _build_command(self) -> ChartSignalAnalysisCommand | None:
        params = self._get_dispatch_params()
        if params is None:
            return None

        chart_id, index, analysis_type, sampling_rate, parameters = params
        folder_id = self.current_chart.parent_id if self.current_chart else None
        plot_result = self.plot_result_cb.isChecked() and self.plot_result_cb.isEnabled()
        return ChartSignalAnalysisCommand(
            self.app_context,
            chart_id=chart_id,
            source_index=index,
            analysis_type=analysis_type,
            sampling_rate=sampling_rate,
            parameters=parameters,
            folder_id=folder_id,
            plot_result=plot_result,
            plot_target_chart_id=self.plot_target_combo.currentData() if plot_result else None,
        )

    # -- async run/apply dispatch (mirrors SignalPanel) ------------------------

    def run_analysis(self):
        # Run and "Add to Project" share one busy spinner and one
        # _pending_command slot -- letting both run at once would have
        # whichever finishes first stop the spinner and clear the other's
        # still-active reference out from under it, so treat them as mutually
        # exclusive rather than tracking two independent in-flight jobs.
        if self._pending_command is not None:
            return

        command = self._build_command()
        if command is None:
            return

        # Tab/source/method/segment navigation stays enabled while a preview
        # computes in the background -- capture what was actually requested
        # so a stale completion (any of those changed mid-flight, or the
        # chart/its backing dataset changed underneath without changing the
        # dispatch parameters themselves) can be discarded instead of
        # overwriting whatever the panel now shows.
        dispatch_params = self._get_dispatch_params()
        dispatch_generation = self._generation

        self._pending_command = command  # keep alive until on_complete fires
        self._update_readiness()
        self.busy_spinner.start()

        def _on_complete(result, error):
            self.busy_spinner.stop()
            self._pending_command = None
            # Restore Run from the current source context rather than
            # unconditionally re-enabling it -- the user may have navigated
            # to a chart/tab with no eligible source while this was running.
            self._update_readiness()

            if self._generation != dispatch_generation or self._get_dispatch_params() != dispatch_params:
                self.logger.info(
                    "Discarding stale chart signal analysis preview: dispatch parameters changed."
                )
                self._set_add_blocked(RUN_FIRST_REASON)
                return

            if error is not None:
                self.last_result = None
                self._last_run_params = None
                self._set_add_blocked(RUN_FIRST_REASON)
                self._show_error(f"Analysis failed: {error}")
                return

            self.last_result = result
            self._last_run_params = dispatch_params
            try:
                self.results_text.setPlainText(SignalPanel._format_result(result))
                self.status_message.clear()
                self._set_add_blocked(None)
            except Exception as e:
                self.last_result = None
                self._last_run_params = None
                self._set_add_blocked(RUN_FIRST_REASON)
                self.logger.exception("Chart signal analysis panel failed to show the result")
                self._show_error(f"Analysis failed: {describe_error(e).inline_text}")

        try:
            command.run_analysis_async(_on_complete)
        except Exception as e:  # a failed dispatch must release the busy state, or Run stays dead
            self.logger.exception("Failed to start chart signal analysis")
            self.busy_spinner.stop()
            self._pending_command = None
            self.last_result = None
            self._last_run_params = None
            self._set_add_blocked(RUN_FIRST_REASON)
            self._show_error(f"Analysis failed: {describe_error(e).inline_text}")

    def add_results_to_project(self):
        # See the matching guard/comment in run_analysis(): Run and Add
        # share one spinner and one _pending_command slot, so they must not
        # both be in flight at once.
        if self._pending_command is not None:
            return

        current_params = self._get_dispatch_params()
        if current_params is None:
            return

        # If parameters are unchanged since the last successful Run preview,
        # commit self.last_result directly without re-computing on a
        # background thread.
        if self.last_result is not None and self._last_run_params == current_params:
            folder_id = self.current_chart.parent_id if self.current_chart else None
            apply_command = ApplySignalAnalysisResultCommand(
                app_context=self.app_context,
                result_name=None,
                folder_id=folder_id,
                result=self.last_result,
            )
            executor = self.app_context.get_command_executor()
            if self.plot_result_cb.isChecked() and self.plot_result_cb.isEnabled():
                target_chart_id = self.plot_target_combo.currentData()
                _chart_id, source_index, analysis_type, _rate, _parameters = current_params
                plot_command = build_quick_plot_command(
                    self.app_context,
                    apply_command,
                    target_chart_id=target_chart_id,
                    folder_id=folder_id,
                    y_axis=quick_plot_y_axis(self.current_chart, source_index, target_chart_id, analysis_type),
                )
                success = executor.execute_command(CompositeCommand([apply_command, plot_command], display_name="Analyze chart signal"))
            else:
                success = executor.execute_command(apply_command)

            if success:
                self._set_add_blocked(RESULTS_ADDED_REASON)
                self.status_message.set_message(StatusKind.SUCCESS, "Results added to project")
            return

        command = self._build_command()
        if command is None:
            return

        # See the matching capture/comment in run_analysis(): the commit
        # itself already happened for real (the dataset was created in the
        # project regardless of what the panel shows by the time it
        # completes), but the *display* of that outcome belongs to whatever
        # dispatch parameters are current now -- skip it if any changed.
        dispatch_generation = self._generation

        self._pending_command = command
        self._update_readiness()
        self.busy_spinner.start()
        self._pending_quick_plot = command.plot_result

        def _on_complete(result):
            self.busy_spinner.stop()
            self._pending_command = None
            # The one benign self-caused CHART_UPDATED this dispatch could
            # produce (see _on_chart_updated()) has either already arrived
            # and been queued, or -- on failure -- was never going to
            # arrive at all; either way, don't let a stale True suppress
            # invalidation for some later, unrelated series_added.
            self._pending_quick_plot = False

            if self._generation != dispatch_generation or self._get_dispatch_params() != current_params:
                self.logger.info(
                    "Not displaying chart signal analysis commit result: dispatch parameters changed."
                )
                self._set_add_blocked(RUN_FIRST_REASON)
            elif result is CommandResult.SUCCESS:
                self.last_result = command.result
                self._last_run_params = current_params
                self._set_add_blocked(RESULTS_ADDED_REASON)
                self.status_message.set_message(StatusKind.SUCCESS, "Results added to project")
            else:
                self._set_add_blocked(None)  # let the user retry

            # Chart-update replay must run before the tab-change replay:
            # both can be queued together (quick-plotting onto the current
            # chart, while the user separately switches away to a
            # non-chart tab mid-flight), and a chart-updated event replayed
            # after the tab change would rebind current_chart/
            # current_chart_id back to the chart the (now-stale) queued
            # event refers to -- overriding the tab change's more
            # authoritative, more recent signal of where the user actually
            # is now. Replaying chart updates first and the tab change last
            # lets the final tab event settle the panel's real context.
            if self._deferred_chart_updates:
                deferred_updates = self._deferred_chart_updates
                self._deferred_chart_updates = []
                for event in deferred_updates:
                    self._on_chart_updated(event)

            if self._deferred_tab_change is not None:
                deferred = self._deferred_tab_change
                self._deferred_tab_change = None
                self._on_tab_changed(deferred)

        command.on_complete = _on_complete
        executor = self.app_context.get_command_executor()
        if not executor.execute_command(command):
            # Synchronous validation failure -- on_complete never fires, so
            # it never gets a chance to clear _pending_quick_plot either;
            # do it here or a later, genuinely unrelated series_added would
            # be mistaken for this (failed, never-dispatched) commit's own
            # event and wrongly skip invalidation.
            self.busy_spinner.stop()
            self._pending_command = None
            self._set_add_blocked(None)
            self._pending_quick_plot = False
            # Same replay-ordering reason as in _on_complete above: chart
            # updates first, tab change last.
            if self._deferred_chart_updates:
                deferred_updates = self._deferred_chart_updates
                self._deferred_chart_updates = []
                for event in deferred_updates:
                    self._on_chart_updated(event)
            if self._deferred_tab_change is not None:
                deferred = self._deferred_tab_change
                self._deferred_tab_change = None
                self._on_tab_changed(deferred)

    @override
    def _status_output(self) -> QTextEdit:
        """The text area a status message replaces."""
        return self.results_text

    def clear(self):
        if hasattr(self, "results_text"):
            self.results_text.clear()
        if hasattr(self, "status_message"):
            self.status_message.clear()

        self.last_result = None
        self._last_run_params = None
        self._set_add_blocked(RUN_FIRST_REASON)
        # Don't stop the busy spinner while a Run/Add computation is still
        # in flight (this is called from the Clear button and from every
        # analysis-method change) -- it must keep reflecting that until the
        # completion callback clears _pending_command; stopping it here
        # would make the panel look idle while Run/Add still silently
        # no-op via the _pending_command guard.
        if self._pending_command is None and hasattr(self, "busy_spinner"):
            self.busy_spinner.stop()

    # -- chart context --------------------------------------------------------

    def _range_command(self, index: int) -> ChartSignalAnalysisCommand | None:
        """Return a command to resolve the selected series, reused across
        calls for the same (chart, source) so its _resolved_xy_cache
        actually amortizes the NaN-drop/to_numeric resolution work.

        Used for the segment bounds, index -> (x, y) previews, and the
        sampling-rate default, so all three stay in sync with what will
        actually be analyzed -- a data series' raw row count can be larger
        once rows with missing x/y are dropped. Any analysis_type works
        here since it's only used for source_length()/resolve_point()/
        resolve_segment_x().
        """
        if self.current_chart is None or self.current_chart_id is None:
            return None
        key = (self.current_chart_id, index)
        if self._range_command_key != key:
            self._range_command_cache = ChartSignalAnalysisCommand(
                self.app_context,
                chart_id=self.current_chart_id,
                source_index=index,
                analysis_type=SignalAnalysisType.FFT,
            )
            self._range_command_key = key
        return self._range_command_cache

    def _series_length(self, index: int) -> int:
        """Best-effort length of a source series, for the segment bounds."""
        command = self._range_command(index)
        return command.source_length() if command else 0

    def _on_source_changed(self):
        source = self._selected_source()
        if source is None:
            last = 0
        else:
            last = max(self._series_length(source) - 1, 0)
        self.start_index.setMaximum(last)
        self.end_index.setMaximum(last)
        # Default to the whole series -- start at the first point, end at
        # the last -- whenever the source changes, since a previous value
        # may no longer make sense against the new series' length.
        # setMaximum() alone only clamps an out-of-range start down to
        # `last` (not up to 0), which left a nonzero start from a longer
        # previous source retained -- or, if it exceeded the new shorter
        # source's last index, clamped to a degenerate one-point segment
        # (start == end == last) rather than actually selecting the whole
        # new series.
        self.start_index.setValue(0)
        self.end_index.setValue(last)
        self._update_range_labels()
        self._refresh_sampling_rate_default()
        self._update_readiness()

    def _on_segment_changed(self):
        self._update_range_labels()
        self._refresh_sampling_rate_default()
        self._update_readiness()

    def _format_point(self, point: tuple[float | pd.Timestamp | pd.Timedelta, float] | None) -> str:
        if point is None:
            return "–"
        return format_series_point(*point)

    def _update_range_labels(self):
        source = self._selected_source()
        command = self._range_command(source) if source is not None else None
        if command is None:
            self.start_value_label.setText("–")
            self.end_value_label.setText("–")
            return

        self.start_value_label.setText(self._format_point(command.resolve_point(self.start_index.value())))
        self.end_value_label.setText(self._format_point(command.resolve_point(self.end_index.value())))

    def _update_plot_target_visibility(self):
        self.plot_target_row.setVisible(self.plot_result_cb.isChecked() and self.plot_result_cb.isEnabled())

    def _update_quick_plot_compatibility(self, *, has_sources: bool):
        if not has_sources:
            self.plot_result_cb.setEnabled(False)
        else:
            # STFT results are 3-column (time, frequency, magnitude) -- not
            # a single (x, y) curve, so there's nothing sensible to overlay,
            # regardless of destination.
            self.plot_result_cb.setEnabled(self._current_analysis_type() != SignalAnalysisType.STFT)
        self._update_plot_target_visibility()

    def _populate_sources(self, *, invalidate: bool = True):
        # Force _range_command() to build a fresh command even if the
        # (chart, source) key is unchanged: this runs on every
        # UIEvents.TAB_CHANGED/ChartEvents.CHART_UPDATED/dataset change, and
        # those fire on chart/series-backing-dataset mutations that the
        # cached command's _resolved_xy_cache would otherwise keep serving
        # stale data for. Clearing the cached command itself (not just its
        # key) also matters when there's no longer an eligible source at all
        # (chart closed, or repopulated with nothing to analyze) --
        # _range_command() returns None without rebuilding in that case, so
        # leaving the old command object behind would otherwise keep its
        # resolved x/y series (potentially large) referenced for the rest of
        # the panel's lifetime.
        self._range_command_key = None
        self._range_command_cache = None
        if invalidate:
            # A previously computed last_result may have been resolved from
            # data that just changed underneath it (same chart/source/
            # method/segment, different underlying values) -- discard it
            # rather than let Add to Project's cached-result fast path
            # commit a stale analysis. Also bump _generation so an
            # in-flight preview/commit dispatched before this update
            # discards its result on arrival even when its own dispatch
            # parameters still compare equal. Skipped when this refresh is
            # itself the plotted result of an in-flight commit -- see
            # _on_chart_updated().
            self.last_result = None
            self._last_run_params = None
            self._generation += 1
            self._add_blocked_reason = RUN_FIRST_REASON
        has_sources, any_series_excluded = populate_series_fit_sources(self.source_combo, self.current_chart, app_context=self.app_context)
        self.source_hint.setText(
            series_source_hint(has_sources=has_sources, any_series_excluded=any_series_excluded)
        )
        project = self.app_context.get_app_state().current_project
        populate_chart_target_combo(self.plot_target_combo, project, app_context=self.app_context)
        self._update_quick_plot_compatibility(has_sources=has_sources)
        self._on_source_changed()

    @override
    def setup_event_subscriptions(self):
        self.setup_chart_series_context_subscriptions()
        # Chart series/fits read their values live from source datasets, so
        # an edit to one of those datasets (cell edits, added/removed rows
        # or columns, ...) can change the resolved x/y without emitting
        # CHART_UPDATED -- mirrors ChartTab's own subscription for the same
        # reason (see chart_tab.py). DATASET_CHANGED is the generic parent
        # of all those specific dataset events.
        self.subscribe_to_event(DatasetEvents.DATASET_CHANGED, self._on_dataset_changed)

    def _refresh_chart_references(self):
        project = self.app_context.get_app_state().current_project
        refresh_chart_target_combo_preserving_selection(self.plot_target_combo, project, app_context=self.app_context)

    def _on_tab_changed(self, event_data):
        if self._pending_quick_plot:
            # An in-flight add_results_to_project() dispatch with quick-plot
            # enabled can itself trigger this (see the "New chart" case: its
            # CreateChartCommand emits CHART_CREATED, which TabContainer
            # reacts to by auto-opening and activating the new chart's tab --
            # synchronously, before this dispatch's own on_complete runs).
            # Applying it now (reassigning current_chart_id, bumping
            # _generation via _populate_sources()) would corrupt
            # on_complete's own staleness check against a context it
            # captured before dispatch. Defer instead of dropping it
            # outright: replay once on_complete has made its display
            # decision, so a genuine tab switch -- self-caused or a real
            # concurrent one by the user -- still lands, just after the
            # pending dispatch settles rather than mid-flight. Only the
            # most recent tab change while pending needs to survive; an
            # earlier one superseded by a later one before completion
            # doesn't need separate replay.
            self._deferred_tab_change = event_data
            return
        super()._on_tab_changed(event_data)

    def _apply_chart_update(self, chart, event_data):
        if self._pending_quick_plot:
            # An in-flight add_results_to_project() dispatch with quick-plot
            # enabled can itself fire this event for the current chart --
            # its own AddAnalysisSeriesCommand's AddSeriesCommand emits
            # CHART_UPDATED("series_added") strictly before on_complete
            # runs (see ChartSignalAnalysisCommand._on_commit_computed() and
            # _on_tab_changed()'s matching comment for why applying it now
            # would corrupt on_complete's staleness check). A second,
            # genuinely unrelated CHART_UPDATED for the same chart can also
            # land in this same window (e.g. another panel adds a series
            # while this dispatch is still computing) -- matching only
            # chart id + update_type can't tell those two apart, so defer
            # unconditionally instead of guessing which one is "ours":
            # replay every deferred event, in order, once on_complete has
            # made its decision against the untouched dispatch-time context.
            self._deferred_chart_updates.append(event_data)
            return
        super()._apply_chart_update(chart, event_data)

    def _on_dataset_changed(self, event_data):
        changed_dataset_id = event_data.get("dataset_id")
        if changed_dataset_id is None or self.current_chart is None:
            return
        # Only invalidate if this chart actually plots the changed dataset --
        # mirrors ChartTab.on_dataset_changed's own filter.
        if changed_dataset_id in self.current_chart.get_all_datasets():
            self._populate_sources()

    @override
    def showEvent(self, event):
        """Force a refresh whenever this panel becomes the visible sidebar
        panel (PanelArea is a QStackedWidget, and Qt fires this on
        setCurrentWidget()).

        A Chart Properties > Data tab edit to a series' dataset/X/Y/type
        binding mutates the chart live but deliberately emits only a
        `dirtyOnly` signal, not ChartEvents.CHART_UPDATED (see data_tab.py's
        _on_series_config_changed -- routing every keystroke-driven combo
        change through CHART_UPDATED would redraw the chart on every one),
        and switching the active sidebar panel emits nothing at all. Without
        this, a user could edit a series' source in the Data tab, switch to
        this panel, and have Add to Project's cached-result fast path commit
        a preview computed from the pre-edit source. _populate_sources()
        already does exactly the invalidation this scenario needs -- it's
        just never otherwise triggered by either of those two events.
        """
        super().showEvent(event)
        if self.current_chart is not None:
            self._populate_sources()

    # -- theme ------------------------------------------------------------------

    @override
    def _apply_theme(self):
        self._retint_source_combos()
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        tokens = theme_manager.get_design_tokens()

        card_bg = palette.get("card_bg", "#ffffff")
        card_border = palette.get("card_border", "#dee2e6")
        base_fg = palette.get("base_fg", "#333333")
        secondary_fg = palette.get("secondary_fg", "#666666")

        self.setStyleSheet(f"""
            ChartSignalAnalysisPanel {{
                background-color: {card_bg};
                color: {base_fg};
            }}
            QGroupBox {{
                font-weight: bold;
                font-size: {tokens['font_size_group_title']}pt;
                color: {base_fg};
                margin-top: 5px;
                padding-top: 10px;
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: 4px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
                background-color: {card_bg};
            }}
        """)

        self._apply_title_theme(base_fg, card_border)
        self.status_message.retint()

        self.source_hint.setStyleSheet(
            f"QLabel {{ color: {secondary_fg}; background-color: transparent; }}"
        )
        value_label_style = f"QLabel {{ color: {secondary_fg}; background-color: transparent; }}"
        self.start_value_label.setStyleSheet(value_label_style)
        self.end_value_label.setStyleSheet(value_label_style)
        self.plot_result_cb.setStyleSheet(f"QCheckBox {{ color: {base_fg}; background-color: transparent; }}")

        self.results_text.setStyleSheet(f"""
            QTextEdit {{
                background-color: {card_bg};
                color: {base_fg};
                border: 1px solid {card_border};
                border-radius: 4px;
            }}
        """)
