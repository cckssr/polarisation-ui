"""Brewster-angle experiment tab.

Owns both plots (live detector scan + manually saved Brewster curve) and the
Save / Delete-point controls.  Data arrives via on_frame(); the tab stores
the latest frame so the Save buttons can snapshot values on demand.

Two save modes:
  - "Save current": snapshot the *current* live ADC reading.
  - "Save maximum": snapshot the *peak* intensity found in the detector
    scan above.

Both modes keep the detector scan until the sample has turned by more than 1°, so the next
sweep starts clean without wiping the scan while the arm still stands on the old maximum.
"""

from __future__ import annotations

import math
from typing import Literal

from PySide6.QtCore import Signal, Slot
from PySide6.QtWidgets import QButtonGroup, QHeaderView, QTableWidgetItem, QWidget

from polarisation_ui.core.detector import DETECTOR_PM400
from polarisation_ui.core.formatting import (
    export_angle,
    export_intensity,
    fmt_angle,
    fmt_intensity,
    fmt_si,
)
from polarisation_ui.core.models import BrewsterPoint, Frame, TabExport
from polarisation_ui.infrastructure.config import AppConfig
from polarisation_ui.pyqt.ui_brewster_tab import Ui_BrewsterTab
from polarisation_ui.ui.i18n import apply_strings
from polarisation_ui.ui.widgets.plot_tab_base import ConnState, PlotTabBase
from polarisation_ui.ui.widgets.tab_title import TabTitle
from polarisation_ui.ui.widgets.vscroll import lock_vertical_scroll

# After a point is saved the detector scan stays until the sample has turned by more than this,
# because the detector arm still stands on the old maximum until then.
_SAMPLE_MOVE_CLEARS_SCAN_DEG = 1.0


class BrewsterTab(PlotTabBase):
    """Brewster-angle experiment tab: detector scan plot + saved-curve plot."""

    tab_id = "brewster"
    tab_title = TabTitle()  # ui.tabs.brewster
    required_sources: set[str] = {"ENC:BOTH", "ADC"}
    required_modules: set[str] = set()

    points_changed = Signal(int)  # emits current point count after every add/remove/clear

    def __init__(self, parent: QWidget | None = None, config: AppConfig | None = None) -> None:
        """Initialise empty buffers; build() constructs the widgets."""
        super().__init__(parent, config)
        self._latest_frame: Frame | None = None
        self._peak_intensity: float = float("nan")
        self._peak_angle: float = float("nan")
        self._scan_gain: int | None = None  # PD-TIA gain of the samples in the raw-voltage scan
        # Whether the live scan plots calibrated power (W) or, without a calibration, the raw
        # PD-TIA voltage. Power is preferred: the voltage jumps whenever the gain changes.
        self._scan_is_power: bool = False
        # Frames of the running scan by detector angle, to recover the voltage and gain at
        # the peak when the scan holds power.
        self._scan_frames: dict[float, Frame] = {}
        # Sample angle at the last save; the scan is cleared once the sample leaves it.
        self._clear_scan_after_sample_moves_from: float | None = None
        self._polarisation: Literal["p", "s"] = "p"
        self._is_measuring: bool = False

    def build(self) -> None:
        """Construct the tab's widgets and wire up signal connections."""
        self._ui = Ui_BrewsterTab()
        self._ui.setupUi(self)
        apply_strings(self, self.config.section("ui").get("brewster_tab", {}))
        self._ui.detectorPlot.apply_config(self.config)
        self._ui.brewsterCurvePlot.apply_config(self.config)
        self._ui.tablePoints.setHorizontalHeaderLabels(
            [
                self.config.text(f"brewster_tab.column_{key}")
                for key in ("sample_angle", "detector_angle", "intensity", "gain", "power")
            ]
        )
        self._ui.tablePoints.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._ui.buttonClearDetector.clicked.connect(self._clear_detector_plot)
        self._ui.buttonDeleteLast.clicked.connect(self._delete_last_point)
        self._ui.buttonDeleteSelected.clicked.connect(self._delete_selected_point)
        self._ui.buttonSaveCurrent.clicked.connect(self._save_point_current)
        self._ui.buttonSaveMax.clicked.connect(self._save_point_max)
        self._ui.tablePoints.itemSelectionChanged.connect(self._on_table_selection_changed)
        self._ui.detectorPlot.peak_changed.connect(self._update_max_labels)

        # p/s polarisation selection — QButtonGroup is a non-visual logical helper
        self._pol_group = QButtonGroup(self)
        self._pol_group.addButton(self._ui.radioPolP, 0)
        self._pol_group.addButton(self._ui.radioPolS, 1)
        self._pol_group.idToggled.connect(self._on_polarisation_toggled)
        lock_vertical_scroll(self._ui.scrollSide)

    # ── PlotTabBase lifecycle ─────────────────────────────────────────────────

    def on_frame(self, frame: Frame) -> None:
        """Cache the latest frame and update the live detector-scan plot.

        The scan tracks the optical power whenever the frame carries one (PM400, or a PD-TIA
        with a calibration profile); only an uncalibrated PD-TIA falls back to its raw voltage.
        A frame without a reading (``power_W`` None, NaN voltage) is skipped and leaves the
        scan as it is.
        """
        self._latest_frame = frame
        self._clear_scan_when_sample_moved(frame.sample_angle)
        # Decided by the detector's capability, not by the single reading, so one missing
        # reading does not flip the quantity and wipe the scan.
        is_power = frame.detector == DETECTOR_PM400 or frame.conv_factor_W_per_V is not None
        if is_power != self._scan_is_power:
            # The two quantities cannot share one curve: start the scan afresh.
            self._scan_is_power = is_power
            self._clear_detector_plot()
            self._ui.detectorPlot.set_power_mode(is_power)
        if is_power:
            if frame.power_W is None:
                return
            value = frame.power_W
        else:
            if math.isnan(frame.intensity):
                return
            value = frame.intensity
            self._restart_scan_on_gain_change(frame.pdtia_gain)
        self._scan_frames[frame.detector_angle] = frame
        if len(self._scan_frames) > 2 * self._ui.detectorPlot.MAX_POINTS:
            self._scan_frames.pop(next(iter(self._scan_frames)))
        self._ui.detectorPlot.update_data(frame.detector_angle, value)

    def _clear_scan_when_sample_moved(self, sample_angle: float) -> None:
        """Clear the scan of the saved point once the sample has moved on by more than 1°."""
        saved = self._clear_scan_after_sample_moves_from
        if saved is None:
            return
        diff = abs(sample_angle - saved) % 360.0
        if min(diff, 360.0 - diff) > _SAMPLE_MOVE_CLEARS_SCAN_DEG:
            self._clear_detector_plot()

    def _restart_scan_on_gain_change(self, gain: int) -> None:
        """Start the raw-voltage scan afresh when the PD-TIA gain changes during it.

        Voltages of different gain stages are not comparable, so the peak would be wrong.
        (A power scan is unaffected: power does not depend on the gain stage.)
        """
        if self._scan_gain is not None and gain != self._scan_gain:
            if not self._ui.detectorPlot.is_empty():
                self._clear_detector_plot()
                self.status_message.emit(
                    "warning", self.config.message("tabs.brewster_gain_changed")
                )
        self._scan_gain = gain

    def on_reset(self) -> None:
        """Clear both plots and the saved-points table."""
        self._ui.detectorPlot.clear()
        self._ui.brewsterCurvePlot.clear()
        self._refresh_table()
        self.points_changed.emit(0)

    def on_connection_state(self, state: ConnState) -> None:
        """No-op — this tab has no connection-state-dependent UI."""

    def on_activated(self) -> None:
        """No-op — this tab has no activation-dependent UI."""

    def on_deactivated(self) -> None:
        """No-op — this tab has no deactivation-dependent UI."""

    def on_measurement_started(self) -> None:
        """Enable the save/clear controls for the new measurement session."""
        self._is_measuring = True
        self._ui.buttonClearDetector.setEnabled(True)
        self._ui.buttonDeleteLast.setEnabled(True)
        self._ui.buttonSaveCurrent.setEnabled(True)
        self._ui.buttonSaveMax.setEnabled(True)
        self._on_table_selection_changed()

    def on_measurement_stopped(self) -> None:
        """Disable the save/clear controls until the next measurement session."""
        self._is_measuring = False
        self._ui.buttonClearDetector.setEnabled(False)
        self._ui.buttonDeleteLast.setEnabled(False)
        self._ui.buttonDeleteSelected.setEnabled(False)
        self._ui.buttonSaveCurrent.setEnabled(False)
        self._ui.buttonSaveMax.setEnabled(False)

    def inject_modules(self, modules: dict[str, object]) -> None:
        """No-op — this tab does not require any host modules."""

    @Slot(int, bool)
    def _on_polarisation_toggled(self, btn_id: int, checked: bool) -> None:
        if checked:
            self._polarisation = "p" if btn_id == 0 else "s"
            self.filename_hint_changed.emit()

    # ── Export contract ───────────────────────────────────────────────────────

    def get_saved_points(self) -> list[BrewsterPoint]:
        """Return all points saved to the Brewster curve plot."""
        return self._ui.brewsterCurvePlot.get_points()

    def build_export(self) -> TabExport:
        """Build the CSV-ready export of all saved Brewster points."""
        points = self.get_saved_points()
        columns = [
            "sample_angle_deg",
            "detector_angle_deg",
            "intensity_V",
            "pdtia_gain",
            "power_W",
            "conv_factor_W_per_V",
            "detector",
        ]
        rows = [
            [
                export_angle(pt.sample_angle),
                export_angle(pt.detector_angle),
                export_intensity(pt.intensity_V),
                str(pt.pdtia_gain) if pt.pdtia_gain else "",
                f"{pt.power_W:.6e}" if pt.power_W is not None else "",
                (f"{pt.conv_factor_W_per_V:.6e}" if pt.conv_factor_W_per_V is not None else ""),
                pt.detector,
            ]
            for pt in points
        ]
        metadata: dict = {
            "columns": columns,
            "units": {
                "sample_angle_deg": "degrees",
                "detector_angle_deg": "degrees",
                "intensity_V": "volts",
                "power_W": "watts",
                "conv_factor_W_per_V": "watts_per_volt",
                "detector": "pdtia or pm400",
            },
            "polarisation": self._polarisation,
        }
        return TabExport(
            filename_hint="brewster",
            columns=columns,
            rows=rows,
            metadata=metadata,
            filename_tokens=[self._polarisation],
        )

    def restore_points(self, points: list[dict]) -> None:
        """Reload previously-saved points from a prior session."""
        for p in points:
            try:
                self._ui.brewsterCurvePlot.add_point(
                    sample_angle=float(p["sample_angle"]),
                    detector_angle=float(p["detector_angle"]),
                    intensity_V=float(p["intensity_V"]),
                    pdtia_gain=int(p.get("pdtia_gain") or 0),
                    power_W=p.get("power_W"),
                    conv_factor_W_per_V=p.get("conv_factor_W_per_V"),
                    detector=p.get("detector") or "pdtia",
                )
            except (KeyError, TypeError, ValueError):
                pass
        self._refresh_table()
        self.points_changed.emit(len(self._ui.brewsterCurvePlot.get_points()))

    # ── Save helpers ──────────────────────────────────────────────────────────

    @Slot()
    def _save_point_current(self) -> None:
        if self._latest_frame is None:
            return
        frame = self._latest_frame
        self._ui.brewsterCurvePlot.add_point(
            sample_angle=frame.sample_angle,
            detector_angle=frame.detector_angle,
            intensity_V=frame.intensity,
            pdtia_gain=frame.pdtia_gain,
            power_W=frame.power_W,
            conv_factor_W_per_V=frame.conv_factor_W_per_V,
            detector=frame.detector,
        )
        self._clear_scan_after_sample_moves_from = frame.sample_angle
        self._refresh_table()
        self.points_changed.emit(len(self._ui.brewsterCurvePlot.get_points()))

    @Slot()
    def _save_point_max(self) -> None:
        if self._latest_frame is None:
            return
        if math.isnan(self._peak_intensity):
            self.status_message.emit("warning", self.config.message("tabs.brewster_no_peak"))
            return
        frame = self._latest_frame
        if self._scan_is_power:
            # The scan holds power, so the peak value *is* the power; the voltage, gain and
            # conversion factor are those of the frame recorded at the peak angle.
            peak_frame = self._scan_frames.get(self._peak_angle, frame)
            peak_power_W: float | None = self._peak_intensity
            intensity_V = peak_frame.intensity
        else:
            peak_frame = frame
            peak_power_W = None
            intensity_V = self._peak_intensity
        self._ui.brewsterCurvePlot.add_point(
            sample_angle=frame.sample_angle,
            detector_angle=self._peak_angle,
            intensity_V=intensity_V,
            pdtia_gain=peak_frame.pdtia_gain,
            power_W=peak_power_W,
            conv_factor_W_per_V=peak_frame.conv_factor_W_per_V,
            detector=frame.detector,
        )
        self._clear_scan_after_sample_moves_from = frame.sample_angle
        self._refresh_table()
        self.points_changed.emit(len(self._ui.brewsterCurvePlot.get_points()))

    @Slot()
    def _clear_detector_plot(self) -> None:
        self._clear_scan_after_sample_moves_from = None
        self._scan_frames.clear()
        self._ui.detectorPlot.clear()

    @Slot()
    def _delete_last_point(self) -> None:
        if not self._ui.brewsterCurvePlot.remove_last_point():
            self.status_message.emit(
                "warning", self.config.message("tabs.brewster_no_points_to_delete")
            )
        else:
            self._refresh_table()
            self.points_changed.emit(len(self._ui.brewsterCurvePlot.get_points()))

    @Slot()
    def _delete_selected_point(self) -> None:
        selected = self._ui.tablePoints.selectedItems()
        if not selected:
            return
        row = self._ui.tablePoints.currentRow()
        if not self._ui.brewsterCurvePlot.remove_point_at(row):
            self.status_message.emit("warning", self.config.message("tabs.brewster_delete_failed"))
        else:
            self._refresh_table()
            self.points_changed.emit(len(self._ui.brewsterCurvePlot.get_points()))

    @Slot(float, float)
    def _update_max_labels(self, intensity: float, angle: float) -> None:
        """Show the scan peak. *intensity* is PM400 power (W) or PD-TIA voltage (V)."""
        self._peak_intensity = intensity
        self._peak_angle = angle
        if math.isnan(intensity):
            self._ui.valueMaxIntensity.setText("—")
            self._ui.valueMaxAngle.setText("—")
            return
        if self._scan_is_power:
            intensity_text = fmt_si(intensity, "W")
        else:
            intensity_text = self.config.text(
                "brewster_tab.fmt_voltage", value=fmt_intensity(intensity)
            )
        self._ui.valueMaxIntensity.setText(intensity_text)
        self._ui.valueMaxAngle.setText(
            self.config.text("brewster_tab.fmt_angle", value=fmt_angle(angle))
        )

    def _refresh_table(self) -> None:
        points = self._ui.brewsterCurvePlot.get_points()
        self._ui.tablePoints.setRowCount(len(points))
        for row, pt in enumerate(points):
            # NOTE: sample/detector angle here use 3 dp, which matches neither
            # DisplayFormat.angle_dp (2) nor ExportFormat.angle_dp (4) — left as a
            # hardcoded outlier rather than silently changing visible precision.
            self._ui.tablePoints.setItem(row, 0, QTableWidgetItem(f"{pt.sample_angle:.3f}"))
            self._ui.tablePoints.setItem(row, 1, QTableWidgetItem(f"{pt.detector_angle:.3f}"))
            self._ui.tablePoints.setItem(row, 2, QTableWidgetItem(fmt_si(pt.intensity_V, "V")))
            self._ui.tablePoints.setItem(
                row, 3, QTableWidgetItem(str(pt.pdtia_gain) if pt.pdtia_gain else "—")
            )
            if pt.power_W is not None:
                self._ui.tablePoints.setItem(row, 4, QTableWidgetItem(fmt_si(pt.power_W, "W")))
            else:
                self._ui.tablePoints.setItem(row, 4, QTableWidgetItem("—"))
        self._on_table_selection_changed()

    @Slot()
    def _on_table_selection_changed(self) -> None:
        has_selection = bool(self._ui.tablePoints.selectedItems())
        self._ui.buttonDeleteSelected.setEnabled(self._is_measuring and has_selection)
