"""Laser-Drift (power stability) experiment tab.

Tracks laser intensity and both encoder angles over time so students can
observe the thermal warm-up behaviour and confirm the setup is stable before
taking Malus-law data.  Intended for runs of up to 1 hour after switching on
the laser.

The signal is the optical power when a calibration profile or the PM400 provides
one, else the PD-TIA voltage. The recording is exported like the points of the
other tabs, but not kept in the session state (its raw frames are in the
session journal).
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np
from PySide6.QtCore import Signal, Slot
from PySide6.QtWidgets import QWidget

from polarisation_ui.core.formatting import export_angle, export_intensity
from polarisation_ui.core.models import DriftSample, Frame, TabExport
from polarisation_ui.infrastructure.config import AppConfig
from polarisation_ui.pyqt.ui_power_drift_tab import Ui_PowerDriftTab
from polarisation_ui.ui.i18n import apply_strings
from polarisation_ui.ui.widgets.plot_tab_base import ConnState, PlotTabBase
from polarisation_ui.ui.widgets.tab_title import TabTitle
from polarisation_ui.ui.widgets.vscroll import lock_vertical_scroll

_MAX_DURATION_S: int = 3600  # 1 hour cap
_MAX_POINTS: int = _MAX_DURATION_S * 10  # 36 000 samples at 10 Hz
_DASH = "—"  # placeholder for an unavailable value
_POINTS_SIGNAL_EVERY = 10  # emit points_changed once a second at 10 Hz, not per frame
# Redrawing re-reads the whole recording: every frame during the first minute, then once a
# second, so a long run does not cost the GUI thread more and more per frame.
_REDRAW_EVERY_FRAME_UNTIL = 600
_REDRAW_EVERY = 10


def _angle_delta(angle: float, reference: float) -> float:
    """Signed angle difference wrapped to [-180°, 180°) (an encoder crossing 0°/360°)."""
    return (angle - reference + 180.0) % 360.0 - 180.0


def _power(frame: Frame) -> float:
    """The frame's optical power in W, NaN when no detector calibration provides one."""
    p = frame.power_W
    return p if p is not None and math.isfinite(p) else float("nan")


class PowerDriftTab(PlotTabBase):
    """Laser-Drift experiment tab: intensity + angle stability over up to 1 hour."""

    tab_id = "power_drift"
    tab_title = TabTitle()  # type: ignore[assignment]  # config: ui.tabs.power_drift
    required_sources: set[str] = {"ENC:BOTH", "ADC"}
    required_modules: set[str] = set()
    persist_points = False  # up to 36 000 samples; the session journal holds the raw frames

    points_changed = Signal(int)  # sample count, throttled to once a second while recording

    def __init__(self, parent: QWidget | None = None, config: AppConfig | None = None) -> None:
        """Initialise empty ring buffers; build() constructs the widgets."""
        super().__init__(parent, config)
        # -1 = measurement active but first frame not yet seen (sentinel)
        # None = measurement not running
        # >=0 = reference timestamp in ms from first recorded frame
        self._t0_ms: int | None = None
        self._times_s: deque[float] = deque(maxlen=_MAX_POINTS)
        self._intensity: deque[float] = deque(maxlen=_MAX_POINTS)
        self._power: deque[float] = deque(maxlen=_MAX_POINTS)  # NaN without a calibration
        self._gain: deque[int] = deque(maxlen=_MAX_POINTS)
        self._detector: deque[str] = deque(maxlen=_MAX_POINTS)
        self._sample_angle: deque[float] = deque(maxlen=_MAX_POINTS)
        self._detector_angle: deque[float] = deque(maxlen=_MAX_POINTS)
        self._first_sample_angle: float | None = None
        self._first_detector_angle: float | None = None
        self._frames_recorded = 0  # paces redraws and points_changed (the buffers saturate)

    def build(self) -> None:
        """Construct the tab's widgets and wire up signal connections."""
        self._ui = Ui_PowerDriftTab()
        self._ui.setupUi(self)
        apply_strings(self, self.config.section("ui").get("power_drift_tab", {}))
        self._ui.intensityPlot.apply_config(self.config)
        self._ui.anglesPlot.apply_config(self.config)
        lock_vertical_scroll(self._ui.scrollSide)
        self._ui.buttonClear.clicked.connect(self._clear_data)

    # ── PlotTabBase lifecycle ─────────────────────────────────────────────────

    def on_frame(self, frame: Frame) -> None:
        """Append a new sample to the ring buffers and refresh the plots/labels."""
        if self._t0_ms is None:
            return  # not measuring

        if self._t0_ms == -1:
            # First frame: latch the reference timestamp
            self._t0_ms = frame.ts_ms

        elapsed_s = (frame.ts_ms - self._t0_ms) / 1000.0
        if elapsed_s > _MAX_DURATION_S:
            return  # past the 1-hour cap; stop recording

        self._times_s.append(elapsed_s)
        self._intensity.append(frame.intensity)
        self._power.append(_power(frame))
        self._gain.append(frame.pdtia_gain)
        self._detector.append(frame.detector)
        self._sample_angle.append(frame.sample_angle)
        self._detector_angle.append(frame.detector_angle)

        if self._first_sample_angle is None:
            self._first_sample_angle = frame.sample_angle
            self._first_detector_angle = frame.detector_angle

        self._frames_recorded += 1
        n = self._frames_recorded
        if n <= _REDRAW_EVERY_FRAME_UNTIL or n % _REDRAW_EVERY == 0:
            self._refresh()
        if n == 1 or n % _POINTS_SIGNAL_EVERY == 0:
            self.points_changed.emit(len(self._times_s))

    def on_reset(self) -> None:
        """Clear all buffered drift data."""
        self._clear_data()

    def on_connection_state(self, state: ConnState) -> None:
        """No-op — this tab has no connection-state-dependent UI."""

    def on_activated(self) -> None:
        """No-op — this tab has no activation-dependent UI."""

    def on_deactivated(self) -> None:
        """No-op — this tab has no deactivation-dependent UI."""

    def on_measurement_started(self) -> None:
        """Latch a fresh time reference (if none is running yet) and enable Clear."""
        if self._t0_ms is None:
            self._t0_ms = -1  # sentinel: first frame will latch t0
        self._ui.buttonClear.setEnabled(True)

    def on_measurement_stopped(self) -> None:
        """Keep the data visible after stopping so students can examine and save the curve."""
        self._ui.buttonClear.setEnabled(False)
        self._refresh()  # show the last samples a throttled redraw skipped
        self.points_changed.emit(len(self._times_s))  # the final count, for Save and the guide

    def inject_modules(self, modules: dict[str, object]) -> None:
        """No-op — this tab does not require any host modules."""

    # ── export contract ───────────────────────────────────────────────────────

    def get_saved_points(self) -> list[DriftSample]:
        """The recorded samples (the whole recording counts as the tab's points)."""
        return [
            DriftSample(
                t_s=t,
                intensity_V=v,
                sample_angle=a,
                detector_angle=d,
                pdtia_gain=g,
                power_W=None if math.isnan(p) else p,
                detector=det,
            )
            for t, v, a, d, g, p, det in zip(
                self._times_s,
                self._intensity,
                self._sample_angle,
                self._detector_angle,
                self._gain,
                self._power,
                self._detector,
                strict=True,
            )
        ]

    def build_export(self) -> TabExport:
        """Build the CSV-ready export of the drift recording."""
        samples = self.get_saved_points()
        columns = [
            "t_s",
            "intensity_V",
            "power_W",
            "pdtia_gain",
            "detector",
            "sample_angle_deg",
            "detector_angle_deg",
        ]
        rows = [
            [
                f"{s.t_s:.3f}",
                export_intensity(s.intensity_V),
                f"{s.power_W:.6e}" if s.power_W is not None else "",
                str(s.pdtia_gain) if s.pdtia_gain else "",
                s.detector,
                export_angle(s.sample_angle),
                export_angle(s.detector_angle),
            ]
            for s in samples
        ]
        metadata: dict = {
            "experiment": self.tab_id,
            "duration_s": samples[-1].t_s if samples else 0.0,
            "columns": columns,
            "units": {
                "t_s": "seconds since the recording started",
                "intensity_V": "volts",
                "power_W": "watts",
                "detector": "pdtia or pm400",
                "sample_angle_deg": "degrees",
                "detector_angle_deg": "degrees",
            },
        }
        return TabExport(filename_hint="laserdrift", columns=columns, rows=rows, metadata=metadata)

    # ── private helpers ──────────────────────────────────────────────────────

    @Slot()
    def _clear_data(self) -> None:
        # If a measurement is active (t0 already latched or sentinel), reset to
        # sentinel so recording resumes from the next frame with a fresh clock.
        # If no measurement is running, leave t0 as None.
        if self._t0_ms is not None:
            self._t0_ms = -1
        self._times_s.clear()
        self._intensity.clear()
        self._power.clear()
        self._gain.clear()
        self._detector.clear()
        self._sample_angle.clear()
        self._detector_angle.clear()
        self._first_sample_angle = None
        self._first_detector_angle = None
        self._frames_recorded = 0
        self._refresh()
        self.points_changed.emit(0)

    def _refresh(self) -> None:
        if not self._times_s:
            self._ui.intensityPlot.clear()
            self._ui.anglesPlot.clear()
            self._set_elapsed(0.0)
            self._update_intensity_stats([])
            self._update_angle_deltas(None, None)
            return

        t_min = [t / 60.0 for t in self._times_s]
        # Power once a calibration (or the PM400) provides it, else the PD-TIA voltage.
        use_power = not math.isnan(self._power[-1])
        signal = list(self._power) if use_power else list(self._intensity)
        sample_a = list(self._sample_angle)
        detector_a = list(self._detector_angle)

        self._ui.intensityPlot.set_power_mode(use_power)
        self._ui.intensityPlot.set_data(t_min, signal)
        self._ui.anglesPlot.set_data(t_min, sample_a, detector_a)

        self._set_elapsed(self._times_s[-1])
        self._update_intensity_stats(signal, use_power)
        self._update_angle_deltas(sample_a[-1], detector_a[-1])

    def _set_elapsed(self, elapsed_s: float) -> None:
        total = int(elapsed_s)
        h = total // 3600
        m = (total % 3600) // 60
        s = total % 60
        self._ui.valueElapsed.setText(f"{h:02d}:{m:02d}:{s:02d}")
        self._ui.progressBar.setValue(total)

    def _update_intensity_stats(self, signal: list[float], power: bool = False) -> None:
        labels = (
            self._ui.valueIntensityCurrent,
            self._ui.valueIntensityMean,
            self._ui.valueIntensityMin,
            self._ui.valueIntensityMax,
        )
        arr = np.array(signal, dtype=float)
        arr = arr[np.isfinite(arr)]
        if arr.size == 0:
            for label in labels:
                label.setText(_DASH)
            return
        values = (signal[-1], float(arr.mean()), float(arr.min()), float(arr.max()))
        for label, val in zip(labels, values, strict=True):
            if not math.isfinite(val):
                label.setText(_DASH)
            elif power:
                label.setText(
                    self.config.text("power_drift_tab.stat_power", value=f"{val * 1e6:.4f}")
                )
            else:
                label.setText(self.config.text("power_drift_tab.stat_voltage", value=f"{val:.5f}"))

    def _update_angle_deltas(self, sample: float | None, detector: float | None) -> None:
        if sample is None or detector is None or self._first_sample_angle is None:
            self._ui.valueDeltaSample.setText(_DASH)
            self._ui.valueDeltaDetector.setText(_DASH)
            return
        ds = _angle_delta(sample, self._first_sample_angle)
        dd = _angle_delta(detector, self._first_detector_angle or 0.0)
        self._ui.valueDeltaSample.setText(
            self.config.text("power_drift_tab.delta_angle", value=f"{ds:+.3f}")
        )
        self._ui.valueDeltaDetector.setText(
            self.config.text("power_drift_tab.delta_angle", value=f"{dd:+.3f}")
        )
