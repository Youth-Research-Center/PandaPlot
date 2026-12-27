from collections.abc import Callable

from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget

from pandaplot.analysis.signal.signal_types import SignalAnalysisInfo
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.number_input import DecimalInput, IntegerInput

# Why "Add to Project" of the signal panels is disabled while Run is not.
RUN_FIRST_REASON = "Run the analysis first."
RESULTS_ADDED_REASON = "These results were already added. Run the analysis again to add new results."


def build_signal_parameter_widgets(
    parameters_layout: QFormLayout, info: SignalAnalysisInfo
) -> dict[str, QWidget]:
    """(Re)populate parameters_layout with the widgets `info` calls for
    (sampling rate / FFT size / window / segment size / overlap / peak-
    detection height/distance/prominence/threshold), and return them keyed
    by a stable name so callers can wire up dispatch params.

    Does NOT clear parameters_layout first -- callers own that (they may
    also need to clear/rebuild other rows, e.g. the smoothing sub-params
    row in ChartAnalysisPanel-style callers).
    """
    widgets: dict[str, QWidget] = {}

    # Sampling rate
    if info.uses_sampling_rate:
        sampling_rate = DecimalInput()
        sampling_rate.setRange(0.001, 1e9)
        sampling_rate.setValue(1000)

        parameters_layout.addRow(
            "Sampling rate:",
            sampling_rate
        )
        widgets["sampling_rate"] = sampling_rate

    # FFT size
    if info.uses_nfft:
        nfft_spin = IntegerInput()
        nfft_spin.setRange(16, 1_000_000)
        nfft_spin.setValue(info.default_nfft)
        parameters_layout.addRow(
            "FFT size:",
            nfft_spin
        )
        widgets["nfft"] = nfft_spin

    # Window
    if info.uses_window:
        window_combo = DropDownComboBox()

        window_combo.addItems(
            info.windows
        )

        parameters_layout.addRow(
            "Window:",
            window_combo
        )
        widgets["window"] = window_combo

    # STFT / PSD
    if info.uses_nperseg:
        nperseg_spin = IntegerInput()
        nperseg_spin.setRange(8, 1_000_000)
        nperseg_spin.setValue(
            info.default_nperseg
        )

        parameters_layout.addRow(
            "Segment size:",
            nperseg_spin
        )
        widgets["nperseg"] = nperseg_spin

    if info.uses_overlap:
        overlap_spin = DecimalInput()
        overlap_spin.setRange(0.0, 0.99)
        overlap_spin.setSingleStep(0.05)
        overlap_spin.setValue(
            info.default_overlap
        )

        parameters_layout.addRow(
            "Overlap:",
            overlap_spin
        )
        widgets["overlap"] = overlap_spin

    # Peak detection
    if info.uses_height:
        height_spin = DecimalInput()
        height_spin.setRange(
            -1e12,
            1e12
        )

        parameters_layout.addRow(
            "Minimum height:",
            height_spin
        )
        widgets["height"] = height_spin

    if info.uses_distance:
        distance_spin = IntegerInput()
        distance_spin.setRange(
            1,
            1_000_000
        )
        distance_spin.setValue(1)

        parameters_layout.addRow(
            "Minimum distance:",
            distance_spin
        )
        widgets["distance"] = distance_spin

    if info.uses_prominence:
        prominence_spin = DecimalInput()
        prominence_spin.setRange(
            0,
            1e12
        )

        parameters_layout.addRow(
            "Prominence:",
            prominence_spin
        )
        widgets["prominence"] = prominence_spin

    if info.uses_threshold:
        threshold_spin = DecimalInput()
        threshold_spin.setRange(
            -1e12,
            1e12
        )

        parameters_layout.addRow(
            "Threshold:",
            threshold_spin
        )
        widgets["threshold"] = threshold_spin

    return widgets


def connect_signal_parameter_changes(widgets: dict[str, QWidget], on_change: Callable[[], None]) -> None:
    """Call `on_change` whenever a parameter built by :func:`build_signal_parameter_widgets` changes."""
    for widget in widgets.values():
        if isinstance(widget, QComboBox):
            widget.currentIndexChanged.connect(on_change)
        elif isinstance(widget, (DecimalInput, IntegerInput)):
            widget.valueChanged.connect(on_change)
