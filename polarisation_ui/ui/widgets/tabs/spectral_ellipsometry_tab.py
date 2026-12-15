"""Spectroscopic rotating-analyser ellipsometry tab (expert profile).

Bench: broadband LED -> fixed polariser -> sample (angle of incidence from the sample encoder or
typed in) -> analyser on the KDC101 -> collection lens -> Avantes spectrometer. Physics in
:mod:`polarisation_ui.core.spectro_ellipsometry`; device, dark spectra and the scan worker in
:class:`~polarisation_ui.ui.controllers.spectrometer_controller.SpectrometerController`, which
the tab receives as host module ``spectrometer``.

Workflow:
  1. Connect the spectrometer, run the auto-integration (at the brightest analyser angle) and take
     a dark spectrum — by hand with the beam blocked, or automatically when a spectrometer digital
     output switches the LED (then it is also renewed in the configured interval).
  2. Set the angle of incidence and start the analyser scan: one spectrum per analyser angle.
     Psi/Delta update live from the third angle on.
  3. A complete scan becomes one row of the AOI series. Psi/Delta of every scan and the pseudo
     n/k of the selected scan are plotted over the evaluation band.
  4. "Modell fitten" fits a transparent Cauchy film on a constant or tabulated substrate to all
     scans at once.

The raw spectra (signal and dark) are exported as a sidecar CSV next to the results.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QTimer, Signal, Slot
from PySide6.QtWidgets import QFileDialog, QHeaderView, QMessageBox, QTableWidgetItem, QWidget

from polarisation_ui.core.ellipsometry import psi_delta_three_phase
from polarisation_ui.core.exceptions import KDC101Error
from polarisation_ui.core.formatting import fmt_angle
from polarisation_ui.core.models import Frame, TabExport
from polarisation_ui.core.spectro_ellipsometry import (
    CauchyFilmFit,
    SpectralResult,
    SpectralSample,
    SpectralScan,
    cauchy_n,
    evaluate_scan,
    fit_cauchy_film,
    interpolate_nk,
)
from polarisation_ui.core.spectrometer import (
    ADC_MAX_COUNTS,
    DARK_MISSING,
    DARK_TOO_OLD,
    DarkSpectrum,
    Spectrum,
)
from polarisation_ui.infrastructure.config import AppConfig
from polarisation_ui.infrastructure.logging import Debug
from polarisation_ui.infrastructure.material_files import load_nk_table
from polarisation_ui.infrastructure.qt_threads import BackgroundJob
from polarisation_ui.infrastructure.spectro_engine import ScanPlan
from polarisation_ui.pyqt.ui_spectral_ellipsometry_tab import Ui_SpectralEllipsometryTab
from polarisation_ui.ui.i18n import apply_strings
from polarisation_ui.ui.widgets.plot_tab_base import PlotTabBase
from polarisation_ui.ui.widgets.spectral_pair_plot import SpectralSeries
from polarisation_ui.ui.widgets.tab_title import TabTitle
from polarisation_ui.ui.widgets.vscroll import lock_vertical_scroll

if TYPE_CHECKING:
    from polarisation_ui.infrastructure.devices.kdc101_polariser import KDC101Polariser
    from polarisation_ui.ui.controllers.spectrometer_controller import SpectrometerController

_KDC_POLL_INTERVAL_S = 0.5
_FORM = "spectral_ellipsometry_tab"
_SUBSTRATE_CONSTANT, _SUBSTRATE_FILE = 0, 1


class SpectralEllipsometryTab(PlotTabBase):
    """Analyser scans with the spectrometer, Psi/Delta and pseudo n/k spectra, Cauchy film fit."""

    tab_id = "spectral_ellipsometry"
    tab_title = TabTitle()  # ui.tabs.spectral_ellipsometry
    required_sources: set[str] = {"ENC:BOTH"}
    required_modules: set[str] = {"spectrometer"}  # the KDC101 is optional: it gates the scan
    persist_points = False  # raw spectra are too bulky for the session state

    points_changed = Signal(int)  # number of scans in the series

    def __init__(self, parent: QWidget | None = None, config: AppConfig | None = None) -> None:
        """Initialise empty state; :meth:`build` loads the form."""
        super().__init__(parent, config)
        self._spectro: SpectrometerController | None = None
        self._kdc: KDC101Polariser | None = None
        self._scans: list[SpectralScan] = []
        self._current: list[SpectralSample] = []
        self._scan_geometry: tuple[float, float, float, float] | None = None
        self._scan_saturated = False
        self._is_measuring = False
        self._latest_frame: Frame | None = None
        self._aoi_zero: float | None = None
        self._offset_auto = True
        self._kdc_pos: float | None = None
        self._kdc_poll_ts = 0.0
        self._substrate_table: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
        self._substrate_name = ""
        self._model: CauchyFilmFit | None = None
        self._fit_worker: BackgroundJob | None = None
        self._dark_timer = QTimer(self)

    # ---- building -----------------------------------------------------------------------------
    def build(self) -> None:
        """Load the form, apply the strings and wire the widgets."""
        self._ui = ui = Ui_SpectralEllipsometryTab()
        ui.setupUi(self)
        apply_strings(self, self.config.section("ui").get(_FORM, {}))
        ui.spectrumPlot.apply_config(self.config)
        ui.psiDeltaPlot.apply_config(self.config, "psi_delta")
        ui.nkPlot.apply_config(self.config, "nk")
        ui.comboSubstrate.addItems([str(t) for t in self._t_list("combo_substrate_items")])
        ui.comboLightPort.addItem(self._t("light_port_none"))
        for port in range(1, int(self.config.get("spectrometer.digital_outputs", 10)) + 1):
            ui.comboLightPort.addItem(self._t("light_port_item", port=port))
        ui.tableScans.setHorizontalHeaderLabels(
            [str(t) for t in self._t_list("table_scans_headers")]
        )
        ui.tableScans.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._load_spectrometer_defaults()
        self._wire()
        self._on_substrate_mode(ui.comboSubstrate.currentIndex())
        ui.valueSubstrateFile.setText(self._t("substrate_none"))
        ui.valueDeviceInfo.setText(self._t("device_none"))
        ui.spectrumPlot.set_band(ui.spinBandMin.value(), ui.spinBandMax.value())
        self._dark_timer.setInterval(
            int(self.config.get("spectrometer.dark_status_refresh_ms", 2000))
        )
        self._dark_timer.timeout.connect(self._update_dark_status)
        self._dark_timer.start()
        form_min_width = ui.scrollSide.minimumWidth()
        ui.scrollSide.setMinimumWidth(max(lock_vertical_scroll(ui.scrollSide), form_min_width))
        self._update_gates()

    def _t(self, key: str, **fmt: object) -> str:
        return self.config.text(f"{_FORM}.{key}", **fmt)

    def _t_list(self, key: str) -> list[object]:
        value = self.config.get(f"ui.{_FORM}.{key}", [])
        return list(value) if isinstance(value, list) else []

    def _load_spectrometer_defaults(self) -> None:
        """Start the acquisition fields from ``spectrometer.*`` (the controller uses the same)."""
        ui, cfg = self._ui, self.config
        for spin, key in ((ui.spinIntegration, "integration_ms"), (ui.spinAverages, "averages")):
            spin.blockSignals(True)
            spin.setValue(type(spin.value())(cfg.get(f"spectrometer.{key}", spin.value())))
            spin.blockSignals(False)
        band = cfg.get("spectrometer.band_nm", [ui.spinBandMin.value(), ui.spinBandMax.value()])
        ui.spinBandMin.setValue(float(band[0]))
        ui.spinBandMax.setValue(float(band[1]))
        port = int(cfg.get("spectrometer.light_output_port", -1))
        ui.comboLightPort.setCurrentIndex(
            port + 1 if 0 <= port < ui.comboLightPort.count() - 1 else 0
        )
        ui.checkLightOffHigh.setChecked(bool(cfg.get("spectrometer.light_off_level", False)))
        ui.checkAutoDark.setChecked(bool(cfg.get("spectrometer.auto_dark", True)))
        ui.spinAutoDarkInterval.setValue(
            float(cfg.get("spectrometer.auto_dark_interval_min", 10.0))
        )

    def _wire(self) -> None:
        ui = self._ui
        ui.buttonRefreshDevices.clicked.connect(self._refresh_devices)
        ui.buttonConnect.clicked.connect(self._connect_device)
        ui.buttonDisconnect.clicked.connect(self._disconnect_device)
        ui.spinIntegration.valueChanged.connect(self._on_integration_changed)
        ui.spinAverages.valueChanged.connect(self._on_averages_changed)
        ui.buttonAutoIntegration.clicked.connect(self._auto_integration)
        ui.checkLive.toggled.connect(self._on_live_toggled)
        ui.comboLightPort.currentIndexChanged.connect(lambda _i: self._push_light_output())
        ui.checkLightOffHigh.toggled.connect(lambda _c: self._push_light_output())
        ui.checkAutoDark.toggled.connect(lambda _c: self._push_auto_dark())
        ui.spinAutoDarkInterval.valueChanged.connect(lambda _v: self._push_auto_dark())
        ui.buttonTakeDark.clicked.connect(self._take_dark)
        ui.spinPolariser.valueChanged.connect(self._on_polariser_changed)
        ui.spinAnalyserOffset.valueChanged.connect(self._on_offset_edited)
        ui.checkAoiFromEncoder.toggled.connect(self._on_aoi_source_changed)
        ui.buttonSetAoiZero.clicked.connect(self._set_aoi_zero)
        ui.buttonStartScan.clicked.connect(self._start_scan)
        ui.buttonAbortScan.clicked.connect(self._abort)
        ui.spinBandMin.valueChanged.connect(self._on_band_changed)
        ui.spinBandMax.valueChanged.connect(self._on_band_changed)
        ui.spinBinning.valueChanged.connect(lambda _v: self._refresh_results())
        ui.tableScans.itemSelectionChanged.connect(self._refresh_results)
        ui.buttonDeleteSelected.clicked.connect(self._delete_selected)
        ui.buttonDeleteLast.clicked.connect(self._delete_last)
        ui.buttonClear.clicked.connect(self._clear_scans)
        ui.comboSubstrate.currentIndexChanged.connect(self._on_substrate_mode)
        ui.buttonLoadSubstrate.clicked.connect(self._load_substrate)
        ui.buttonFitModel.clicked.connect(self._fit_model)

    # ---- modules ------------------------------------------------------------------------------
    def inject_modules(self, modules: dict[str, object]) -> None:
        """Take the spectrometer controller and the KDC101 (analyser) from the host modules."""
        kdc = modules.get("kdc101")
        self._kdc = kdc if kdc is not None else None  # type: ignore[assignment]
        module = modules.get("spectrometer")
        controller = getattr(module, "controller", None)
        if controller is not None and controller is not self._spectro:
            self._attach(controller)
        self._update_gates()

    def _attach(self, controller: SpectrometerController) -> None:
        self._spectro = controller
        controller.devices_listed.connect(self._on_devices_listed)
        controller.connection_changed.connect(self._on_connection_changed)
        controller.spectrum_ready.connect(self._on_spectrum)
        controller.dark_changed.connect(self._on_dark_changed)
        controller.settings_changed.connect(self._on_settings_changed)
        controller.live_changed.connect(self._on_live_changed)
        controller.busy_changed.connect(lambda _b: self._update_gates())
        controller.auto_integration_step.connect(self._on_auto_step)
        controller.scan_sample.connect(self._on_scan_sample)
        controller.scan_progress.connect(self._on_scan_progress)
        controller.scan_finished.connect(self._on_scan_finished)
        self._push_settings()
        self._on_connection_changed(controller.is_connected)

    def _push_settings(self) -> None:
        if self._spectro is None:
            return
        ui = self._ui
        self._spectro.set_integration_ms(ui.spinIntegration.value())
        self._spectro.set_averages(ui.spinAverages.value())
        self._spectro.set_band(ui.spinBandMin.value(), ui.spinBandMax.value())
        if self._spectro.policy.light_port is not None and ui.comboLightPort.currentIndex() == 0:
            # the controller knows a light output (simulation): show it instead of overriding
            ui.comboLightPort.blockSignals(True)
            ui.comboLightPort.setCurrentIndex(self._spectro.policy.light_port + 1)
            ui.comboLightPort.blockSignals(False)
        self._push_light_output()
        self._push_auto_dark()

    # ---- lifecycle ----------------------------------------------------------------------------
    def on_frame(self, frame: Frame) -> None:
        """Track the sample angle (angle of incidence) and the analyser position."""
        self._latest_frame = frame
        aoi = self._live_aoi()
        self._ui.valueLiveAoi.setText(
            self._t("fmt_angle", value=fmt_angle(aoi)) if math.isfinite(aoi) else "—"
        )
        if self._ui.checkAoiFromEncoder.isChecked() and math.isfinite(aoi):
            self._ui.spinAoi.setValue(aoi)
        self._update_kdc_position()

    def on_reset(self) -> None:
        """Clear the AOI series, the running scan display and the model."""
        self._scans.clear()
        self._current.clear()
        self._model = None
        self._ui.spectrumPlot.clear()
        self._after_series_changed()

    def on_measurement_started(self) -> None:
        """Allow scans while the measurement runs."""
        self._is_measuring = True
        self._update_gates()

    def on_measurement_stopped(self) -> None:
        """Abort a running scan; no new scans until the next start."""
        self._is_measuring = False
        if self._spectro is not None and self._spectro.is_scanning:
            self._spectro.abort()
        self._update_gates()

    def shutdown(self) -> None:
        """Stop the refresh timer and wait for a running model fit."""
        self._dark_timer.stop()
        if self._fit_worker is not None:
            self._fit_worker.cancel()
            self._fit_worker.wait(10_000)

    # ---- spectrometer: connection and acquisition ------------------------------------------------
    @Slot()
    def _refresh_devices(self) -> None:
        if self._spectro is not None:
            self._spectro.refresh_devices()

    @Slot(list)
    def _on_devices_listed(self, devices: list) -> None:
        combo = self._ui.comboDevice
        current = combo.currentText()
        combo.clear()
        combo.addItems([str(d) for d in devices])
        if current in devices:
            combo.setCurrentText(current)

    @Slot()
    def _connect_device(self) -> None:
        if self._spectro is not None:
            self._spectro.connect_device(self._ui.comboDevice.currentText())

    @Slot()
    def _disconnect_device(self) -> None:
        if self._spectro is not None:
            self._spectro.disconnect_device()

    @Slot(bool)
    def _on_connection_changed(self, connected: bool) -> None:
        info = self._spectro.info if self._spectro is not None else None
        if connected and info is not None:
            self._ui.valueDeviceInfo.setText(
                self._t("device_info", serial=info.serial, pixels=info.pixels)
            )
            if self._ui.comboDevice.findText(info.serial) < 0:
                self._ui.comboDevice.addItem(info.serial)
            self._ui.comboDevice.setCurrentText(info.serial)
        else:
            self._ui.valueDeviceInfo.setText(self._t("device_none"))
            self._ui.valuePeak.setText("—")
        self._update_dark_status()
        self._update_gates()

    @Slot(float)
    def _on_integration_changed(self, value: float) -> None:
        if self._spectro is not None:
            self._spectro.set_integration_ms(value)
        self._update_dark_status()

    @Slot(int)
    def _on_averages_changed(self, value: int) -> None:
        if self._spectro is not None:
            self._spectro.set_averages(value)
        self._update_dark_status()

    @Slot(float, int)
    def _on_settings_changed(self, integration_ms: float, averages: int) -> None:
        for spin, value in (
            (self._ui.spinIntegration, integration_ms),
            (self._ui.spinAverages, averages),
        ):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self._update_dark_status()

    @Slot()
    def _auto_integration(self) -> None:
        if self._spectro is None:
            return
        stage = None
        if self._ui.checkAutoAtAnalyser.isChecked() and self._kdc_ready():
            stage = self._kdc
        self._spectro.auto_integration(stage)

    @Slot(float, float)
    def _on_auto_step(self, integration_ms: float, fraction: float) -> None:
        self._ui.valuePeak.setText(
            self._t("peak_value", counts=fraction * ADC_MAX_COUNTS, percent=fraction * 100)
        )

    @Slot(bool)
    def _on_live_toggled(self, on: bool) -> None:
        if self._spectro is not None:
            self._spectro.set_live(on)

    @Slot(bool)
    def _on_live_changed(self, live: bool) -> None:
        self._ui.checkLive.blockSignals(True)
        self._ui.checkLive.setChecked(live)
        self._ui.checkLive.blockSignals(False)

    @Slot(object)
    def _on_spectrum(self, spectrum: object) -> None:
        if not isinstance(spectrum, Spectrum):
            return
        self._ui.spectrumPlot.set_spectrum(spectrum.wavelengths_nm, spectrum.counts)
        fraction = spectrum.peak_fraction(self._band())
        counts = fraction * ADC_MAX_COUNTS
        saturated = fraction >= float(
            self.config.get("spectrometer.auto_integration.saturation_fraction", 0.98)
        )
        key = "peak_saturated" if saturated else "peak_value"
        self._ui.valuePeak.setText(self._t(key, counts=counts, percent=fraction * 100))

    # ---- dark spectra -------------------------------------------------------------------------
    def _push_light_output(self) -> None:
        if self._spectro is None:
            return
        index = self._ui.comboLightPort.currentIndex()
        self._spectro.set_light_output(
            index - 1 if index > 0 else None, self._ui.checkLightOffHigh.isChecked()
        )
        self._update_dark_status()
        self._update_gates()

    def _push_auto_dark(self) -> None:
        if self._spectro is None:
            return
        self._spectro.set_auto_dark(
            self._ui.checkAutoDark.isChecked(), self._ui.spinAutoDarkInterval.value()
        )
        self._update_dark_status()

    @Slot()
    def _take_dark(self) -> None:
        if self._spectro is None:
            return
        if not self._spectro.policy.can_switch_light:
            answer = QMessageBox.question(
                self,
                self._t("dark_prompt_title"),
                self._t("dark_prompt_text"),
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Ok:
                return
        self._spectro.take_dark()

    @Slot(object)
    def _on_dark_changed(self, dark: object) -> None:
        if isinstance(dark, DarkSpectrum) and self._spectro is not None and self._spectro.info:
            wavelengths = np.asarray(self._spectro.info.wavelengths_nm)
            self._ui.spectrumPlot.set_dark(wavelengths, dark.counts)
        else:
            self._ui.spectrumPlot.set_dark(None, None)
        self._update_dark_status()
        self._update_gates()

    def _age_text(self, seconds: float) -> str:
        if seconds < 120:
            return self._t("age_seconds", value=seconds)
        return self._t("age_minutes", value=seconds / 60.0)

    @Slot()
    def _update_dark_status(self) -> None:
        spectro = self._spectro
        dark = spectro.dark if spectro is not None else None
        problem = spectro.dark_problem() if spectro is not None else DARK_MISSING
        if dark is None or problem == DARK_MISSING:
            text = self._t("dark_missing")
        elif problem is None:
            text = self._t(
                "dark_ok",
                integration_ms=dark.integration_ms,
                age=self._age_text(dark.age_s(time.time())),
            )
        elif problem == DARK_TOO_OLD:
            text = self._t("dark_too_old", age=self._age_text(dark.age_s(time.time())))
        else:
            text = self._t("dark_settings_changed")
        self._ui.valueDarkStatus.setText(text)

    # ---- geometry -----------------------------------------------------------------------------
    @Slot(float)
    def _on_polariser_changed(self, value: float) -> None:
        if self._offset_auto:
            self._ui.spinAnalyserOffset.blockSignals(True)
            self._ui.spinAnalyserOffset.setValue((value + 90.0) % 360.0)
            self._ui.spinAnalyserOffset.blockSignals(False)

    @Slot(float)
    def _on_offset_edited(self, _value: float) -> None:
        self._offset_auto = False

    @Slot(bool)
    def _on_aoi_source_changed(self, from_encoder: bool) -> None:
        self._ui.spinAoi.setReadOnly(from_encoder)
        aoi = self._live_aoi()
        if from_encoder and math.isfinite(aoi):
            self._ui.spinAoi.setValue(aoi)
        self._update_gates()

    @Slot()
    def _set_aoi_zero(self) -> None:
        if self._latest_frame is None:
            self.status_message.emit("warning", self.config.message("tabs.spectral_no_frame"))
            return
        self._aoi_zero = self._latest_frame.sample_angle
        self.status_message.emit("info", self.config.message("tabs.spectral_aoi_zero_set"))
        self._update_gates()

    def _live_aoi(self) -> float:
        if self._latest_frame is None or self._aoi_zero is None:
            return float("nan")
        return self._latest_frame.sample_angle - self._aoi_zero

    def _scan_aoi(self) -> float:
        """Angle of incidence of a new scan (NaN while the encoder source has no zero)."""
        if self._ui.checkAoiFromEncoder.isChecked():
            return self._live_aoi()
        return self._ui.spinAoi.value()

    def _kdc_ready(self) -> bool:
        return self._kdc is not None and self._kdc.is_connected()

    def _update_kdc_position(self) -> None:
        if not self._kdc_ready():
            self._ui.valueKdcPosition.setText("—")
            return
        now = time.monotonic()
        if now - self._kdc_poll_ts >= _KDC_POLL_INTERVAL_S:
            self._kdc_poll_ts = now
            try:
                pos = self._kdc.get_position_deg_nowait()  # type: ignore[union-attr]
            except KDC101Error as exc:
                Debug.warning(f"SpectralEllipsometryTab: KDC position read failed: {exc}")
            else:
                if pos is not None:
                    self._kdc_pos = pos
        text = (
            "—" if self._kdc_pos is None else self._t("fmt_angle", value=fmt_angle(self._kdc_pos))
        )
        self._ui.valueKdcPosition.setText(text)

    # ---- scan ---------------------------------------------------------------------------------
    def _scan_block_reasons(self) -> list[str]:
        spectro = self._spectro
        reasons: list[str] = []
        if spectro is None or not spectro.is_connected:
            reasons.append(self._t("reason_not_connected"))
        if not self._kdc_ready():
            reasons.append(self._t("reason_kdc_missing"))
        if not self._is_measuring:
            reasons.append(self._t("reason_not_measuring"))
        if spectro is not None and spectro.is_busy:
            reasons.append(self._t("reason_busy"))
        if not math.isfinite(self._scan_aoi()):
            reasons.append(self._t("reason_aoi_missing"))
        return reasons

    @Slot()
    def _start_scan(self) -> None:
        if self._spectro is None or self._scan_block_reasons():
            return
        polariser = self._ui.spinPolariser.value()
        if abs(math.sin(math.radians(2 * polariser))) < 1e-6:
            self.status_message.emit(
                "warning", self.config.message("tabs.spectral_polariser_invalid")
            )
            return
        ui = self._ui
        plan = ScanPlan(
            ui.spinScanStart.value(),
            ui.spinScanEnd.value(),
            ui.spinScanStep.value(),
            ui.spinSettleMs.value() / 1000.0,
        )
        self._scan_geometry = (
            self._scan_aoi(),
            polariser,
            ui.spinAnalyserOffset.value(),
            ui.spinAmbientIndex.value(),
        )
        self._current = []
        self._scan_saturated = False
        assert self._kdc is not None
        if self._spectro.start_scan(self._kdc, plan):
            ui.valueScanProgress.setText(
                self._t("scan_progress", current=0, total=len(plan.angles()))
            )
            self.status_message.emit(
                "info", self.config.message("tabs.spectral_scan_started", count=len(plan.angles()))
            )
        self._update_gates()

    @Slot()
    def _abort(self) -> None:
        if self._spectro is not None:
            self._spectro.abort()

    @Slot(object)
    def _on_scan_sample(self, sample: object) -> None:
        if not isinstance(sample, SpectralSample):
            return
        self._current.append(sample)
        saturation = float(
            self.config.get("spectrometer.auto_integration.saturation_fraction", 0.98)
        )
        if not self._scan_saturated and sample.spectrum.peak_fraction(self._band()) >= saturation:
            self._scan_saturated = True
            self.status_message.emit("warning", self.config.message("tabs.spectral_scan_saturated"))
        self._refresh_results()

    @Slot(int, int)
    def _on_scan_progress(self, current: int, total: int) -> None:
        self._ui.valueScanProgress.setText(self._t("scan_progress", current=current, total=total))

    @Slot(bool)
    def _on_scan_finished(self, complete: bool) -> None:
        samples, self._current = tuple(self._current), []
        geometry, self._scan_geometry = self._scan_geometry, None
        if complete and geometry is not None and len(samples) >= 3:
            aoi, polariser, offset, n_ambient = geometry
            self._scans.append(SpectralScan(aoi, polariser, offset, n_ambient, samples))
            self._model = None
            self._after_series_changed()
            self._ui.tableScans.selectRow(len(self._scans) - 1)
            self.status_message.emit(
                "info", self.config.message("tabs.spectral_scan_finished", aoi=fmt_angle(aoi))
            )
        else:
            if samples:
                self.status_message.emit(
                    "warning", self.config.message("tabs.spectral_scan_incomplete")
                )
            self._refresh_results()
        self._update_gates()

    # ---- evaluation -----------------------------------------------------------------------------
    def _band(self) -> tuple[float, float]:
        lo, hi = self._ui.spinBandMin.value(), self._ui.spinBandMax.value()
        return (min(lo, hi), max(lo, hi))

    @Slot()
    def _on_band_changed(self) -> None:
        lo, hi = self._band()
        self._ui.spectrumPlot.set_band(lo, hi)
        if self._spectro is not None:
            self._spectro.set_band(lo, hi)
        self._refresh_results()

    def _evaluate(self, scan: SpectralScan) -> SpectralResult:
        return scan.evaluate(self._band(), self._ui.spinBinning.value())

    def _current_result(self) -> SpectralResult | None:
        """Live evaluation of the running scan (from its third spectrum on)."""
        if len(self._current) < 3 or self._scan_geometry is None:
            return None
        aoi, polariser, offset, n_ambient = self._scan_geometry
        try:
            return evaluate_scan(
                self._current[0].spectrum.wavelengths_nm,
                [s.analyser_deg + offset for s in self._current],
                np.vstack([s.corrected for s in self._current]),
                polariser_azimuth_deg=polariser,
                aoi_deg=aoi,
                n_ambient=n_ambient,
                band_nm=self._band(),
                binning=self._ui.spinBinning.value(),
            )
        except ValueError:
            return None

    def _selected_row(self) -> int:
        rows = {index.row() for index in self._ui.tableScans.selectedIndexes()}
        return min(rows) if rows else -1

    @Slot()
    def _refresh_results(self) -> None:
        """Redraw Psi/Delta of all scans (+ running scan, + model) and n/k of the selected one."""
        psi_delta: list[SpectralSeries] = []
        results: list[SpectralResult] = []
        for index, scan in enumerate(self._scans):
            result = self._evaluate(scan)
            results.append(result)
            psi_delta.append(
                SpectralSeries(
                    self._t("series_name", aoi=fmt_angle(scan.aoi_deg)),
                    result.wavelengths_nm,
                    result.psi_deg,
                    result.delta_deg,
                    index,
                )
            )
        current = self._current_result()
        if current is not None:
            psi_delta.append(
                SpectralSeries(
                    self._t("series_current"),
                    current.wavelengths_nm,
                    current.psi_deg,
                    current.delta_deg,
                    len(self._scans),
                )
            )
        self._ui.psiDeltaPlot.set_series(psi_delta, self._model_series(results))
        row = self._selected_row()
        shown: list[SpectralSeries] = []
        if 0 <= row < len(results):
            result, color = results[row], row
        elif current is not None:
            result, color = current, len(self._scans)
        elif results:
            result, color = results[-1], len(results) - 1
        else:
            result = None
        if result is not None:
            shown.append(
                SpectralSeries("", result.wavelengths_nm, result.n_pseudo, result.k_pseudo, color)
            )
            modulation = (
                float(np.nanmean(result.fit.modulation)) if result.fit.modulation.size else math.nan
            )
            self._ui.valueModulation.setText(
                self._t("fmt_modulation", value=modulation) if math.isfinite(modulation) else "—"
            )
        else:
            self._ui.valueModulation.setText("—")
        self._ui.nkPlot.set_series(shown)

    def _substrate_nk(
        self, wavelengths: np.ndarray
    ) -> tuple[np.ndarray | float, np.ndarray | float]:
        if self._ui.comboSubstrate.currentIndex() == _SUBSTRATE_FILE and self._substrate_table:
            return interpolate_nk(self._substrate_table, wavelengths)
        return self._ui.spinSubstrateN.value(), self._ui.spinSubstrateK.value()

    def _model_series(self, results: list[SpectralResult]) -> list[SpectralSeries]:
        if self._model is None:
            return []
        series: list[SpectralSeries] = []
        for index, (scan, result) in enumerate(zip(self._scans, results, strict=True)):
            wl = result.wavelengths_nm
            n_sub, k_sub = self._substrate_nk(wl)
            psi, delta = psi_delta_three_phase(
                scan.aoi_deg,
                wl,
                self._model.thickness_nm,
                cauchy_n(wl, self._model.a, self._model.b),
                0.0,
                n_sub,
                k_sub,
                scan.n_ambient,
            )
            delta = np.where(delta > 180.0, 360.0 - delta, delta)
            series.append(SpectralSeries("", wl, psi, delta, index))
        return series

    # ---- series table -------------------------------------------------------------------------
    def _after_series_changed(self) -> None:
        table = self._ui.tableScans
        table.setRowCount(len(self._scans))
        for row, scan in enumerate(self._scans):
            first = scan.samples[0].spectrum
            modulation = float(np.nanmean(self._evaluate(scan).fit.modulation))
            cells = (
                f"{scan.aoi_deg:.2f}",
                str(len(scan.samples)),
                f"{first.integration_ms:g}",
                str(first.averages),
                str(len(scan.darks)),
                f"{modulation:.3f}" if math.isfinite(modulation) else "—",
            )
            for column, text in enumerate(cells):
                table.setItem(row, column, QTableWidgetItem(text))
        if not self._scans:
            self._clear_model_labels()
        self._refresh_results()
        self._update_gates()
        self.points_changed.emit(len(self._scans))

    @Slot()
    def _delete_selected(self) -> None:
        row = self._selected_row()
        if 0 <= row < len(self._scans):
            del self._scans[row]
            self._model = None
            self._after_series_changed()

    @Slot()
    def _delete_last(self) -> None:
        if self._scans:
            self._scans.pop()
            self._model = None
            self._after_series_changed()

    @Slot()
    def _clear_scans(self) -> None:
        self._scans.clear()
        self._model = None
        self._after_series_changed()

    # ---- substrate and model fit --------------------------------------------------------------
    @Slot(int)
    def _on_substrate_mode(self, index: int) -> None:
        from_file = index == _SUBSTRATE_FILE
        self._ui.spinSubstrateN.setEnabled(not from_file)
        self._ui.spinSubstrateK.setEnabled(not from_file)
        self._ui.buttonLoadSubstrate.setEnabled(from_file)
        self._update_gates()

    @Slot()
    def _load_substrate(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, self._t("substrate_dialog_title"), "", self._t("substrate_dialog_filter")
        )
        if path:
            self.load_substrate_file(Path(path))

    def load_substrate_file(self, path: Path) -> bool:
        """Use the material table at ``path`` as substrate (also the entry point for tests)."""
        try:
            table = load_nk_table(path)
        except ValueError as exc:
            self.status_message.emit(
                "error", self.config.message("tabs.spectral_substrate_failed", error=exc)
            )
            return False
        self._substrate_table = table
        self._substrate_name = path.name
        self._ui.valueSubstrateFile.setText(path.name)
        self._ui.comboSubstrate.setCurrentIndex(_SUBSTRATE_FILE)
        self.status_message.emit(
            "info",
            self.config.message(
                "tabs.spectral_substrate_loaded", name=path.name, count=len(table[0])
            ),
        )
        self._update_gates()
        return True

    def _clear_model_labels(self) -> None:
        for label in (
            self._ui.valueThickness,
            self._ui.valueCauchyA,
            self._ui.valueCauchyB,
            self._ui.valueMse,
        ):
            label.setText("—")

    @Slot()
    def _fit_model(self) -> None:
        if not self._scans or self._fit_worker is not None:
            return
        results = [self._evaluate(scan) for scan in self._scans]
        wl = results[0].wavelengths_nm
        if any(r.wavelengths_nm.shape != wl.shape for r in results):
            return
        aoi = [scan.aoi_deg for scan in self._scans]
        psi = np.vstack([r.psi_deg for r in results])
        delta = np.vstack([r.delta_deg for r in results])
        n_sub, k_sub = self._substrate_nk(wl)
        ui = self._ui
        kwargs = {
            "n_sub": n_sub,
            "k_sub": k_sub,
            "n_ambient": self._scans[0].n_ambient,
            "d_range": (ui.spinDMin.value(), ui.spinDMax.value()),
            "a_range": (ui.spinAMin.value(), ui.spinAMax.value()),
            "b_range": (ui.spinBMin.value(), ui.spinBMax.value()),
            "max_wavelengths": int(self.config.get("spectrometer.cauchy_fit.max_wavelengths", 80)),
        }
        worker = BackgroundJob(
            lambda _cancel, _report: fit_cauchy_film(aoi, wl, psi, delta, **kwargs), parent=self
        )
        worker.succeeded.connect(self._on_fit_done)
        worker.failed.connect(self._on_fit_failed)
        self._fit_worker = worker
        self._update_gates()
        worker.start()

    def _end_fit(self) -> None:
        worker, self._fit_worker = self._fit_worker, None
        if worker is not None:
            worker.wait(10_000)
        self._update_gates()

    @Slot(object)
    def _on_fit_done(self, fit: object) -> None:
        self._end_fit()
        if not isinstance(fit, CauchyFilmFit):
            return
        self._model = fit
        self._ui.valueThickness.setText(self._t("fmt_thickness", value=fit.thickness_nm))
        self._ui.valueCauchyA.setText(f"{fit.a:.4f}")
        self._ui.valueCauchyB.setText(self._t("fmt_b", value=fit.b))
        self._ui.valueMse.setText(self._t("fmt_mse", value=fit.mse))
        self.status_message.emit(
            "info",
            self.config.message(
                "tabs.spectral_fit_done", thickness=fit.thickness_nm, a=fit.a, b=fit.b
            ),
        )
        self._refresh_results()

    @Slot(object)
    def _on_fit_failed(self, exc: object) -> None:
        self._end_fit()
        error = getattr(exc, "fmt", {}).get("error", exc)
        self.status_message.emit(
            "error", self.config.message("tabs.spectral_fit_failed", error=error)
        )

    # ---- gating -------------------------------------------------------------------------------
    def _update_gates(self) -> None:
        ui = self._ui
        spectro = self._spectro
        connected = spectro is not None and spectro.is_connected
        busy = spectro is not None and spectro.is_busy
        scanning = spectro is not None and spectro.is_scanning
        ui.buttonRefreshDevices.setEnabled(spectro is not None and not connected and not busy)
        ui.buttonConnect.setEnabled(spectro is not None and not connected and not busy)
        ui.comboDevice.setEnabled(not connected)
        ui.buttonDisconnect.setEnabled(connected and not scanning)
        for widget in (ui.buttonAutoIntegration, ui.buttonTakeDark, ui.checkLive):
            widget.setEnabled(connected and not busy)
        for widget in (
            ui.spinIntegration,
            ui.spinAverages,
            ui.comboLightPort,
            ui.checkLightOffHigh,
        ):
            widget.setEnabled(not scanning)
        ui.checkAutoAtAnalyser.setEnabled(self._kdc_ready())
        can_switch = spectro is not None and spectro.policy.can_switch_light
        ui.checkAutoDark.setEnabled(can_switch)
        ui.spinAutoDarkInterval.setEnabled(can_switch)
        reasons = self._scan_block_reasons()
        ui.buttonStartScan.setEnabled(not reasons)
        ui.buttonStartScan.setToolTip(
            " / ".join(reasons) if reasons else self._t("tooltip_start_scan")
        )
        ui.buttonAbortScan.setEnabled(busy)
        has_scans = bool(self._scans)
        ui.buttonDeleteSelected.setEnabled(has_scans and not scanning and self._selected_row() >= 0)
        ui.buttonDeleteLast.setEnabled(has_scans and not scanning)
        ui.buttonClear.setEnabled(has_scans and not scanning)
        substrate_ok = (
            ui.comboSubstrate.currentIndex() != _SUBSTRATE_FILE or self._substrate_table is not None
        )
        ui.buttonFitModel.setEnabled(has_scans and substrate_ok and self._fit_worker is None)

    # ---- export ---------------------------------------------------------------------------------
    def get_saved_points(self) -> list[SpectralScan]:
        """Every completed analyser scan."""
        return list(self._scans)

    def build_export(self) -> TabExport:
        """Results per (scan, wavelength) as CSV; raw signal and dark spectra as sidecar."""
        columns = [
            "scan",
            "aoi_deg",
            "wavelength_nm",
            "psi_deg",
            "delta_deg",
            "n_pseudo",
            "k_pseudo",
            "i0_counts",
            "alpha",
            "beta",
            "residual_rms_counts",
            "modulation",
            "valid",
        ]
        rows: list[list[str]] = []
        for number, scan in enumerate(self._scans, start=1):
            result = self._evaluate(scan)
            fit = result.fit
            for i, wl in enumerate(result.wavelengths_nm):
                rows.append(
                    [
                        str(number),
                        f"{scan.aoi_deg:.4f}",
                        f"{wl:.3f}",
                        _num(result.psi_deg[i]),
                        _num(result.delta_deg[i]),
                        _num(result.n_pseudo[i]),
                        _num(result.k_pseudo[i]),
                        _num(fit.i0[i]),
                        _num(fit.alpha[i]),
                        _num(fit.beta[i]),
                        _num(fit.residual_rms[i]),
                        _num(fit.modulation[i]),
                        "1" if fit.valid[i] else "0",
                    ]
                )
        metadata: dict[str, object] = {
            "experiment": self.tab_id,
            "band_nm": list(self._band()),
            "binning_px": self._ui.spinBinning.value(),
            "scans": [
                {
                    "scan": number,
                    "aoi_deg": scan.aoi_deg,
                    "polariser_deg": scan.polariser_deg,
                    "analyser_offset_deg": scan.analyser_offset_deg,
                    "n_ambient": scan.n_ambient,
                    "integration_ms": scan.samples[0].spectrum.integration_ms,
                    "averages": scan.samples[0].spectrum.averages,
                    "positions": len(scan.samples),
                    "dark_spectra": len(scan.darks),
                }
                for number, scan in enumerate(self._scans, start=1)
            ],
            "units": {
                "psi_deg": "degrees",
                "delta_deg": "degrees",
                "i0_counts": "dark-corrected counts",
                "wavelength_nm": "nm",
            },
            "delta_sign_ambiguous": True,  # RAE only measures cos(Delta)
        }
        spectro = self._spectro
        if spectro is not None and spectro.info is not None:
            metadata["spectrometer_serial"] = spectro.info.serial
        if self._kdc is not None:
            metadata["kdc_zero_offset_deg"] = self._kdc.zero_offset_deg
        if self._model is not None:
            metadata["model"] = {
                "type": "cauchy_film",
                "thickness_nm": self._model.thickness_nm,
                "cauchy_a": self._model.a,
                "cauchy_b_um2": self._model.b,
                "rms_deg": self._model.mse,
                "branches": self._model.branches,
                "substrate": (
                    {"file": self._substrate_name}
                    if self._ui.comboSubstrate.currentIndex() == _SUBSTRATE_FILE
                    else {
                        "n": self._ui.spinSubstrateN.value(),
                        "k": self._ui.spinSubstrateK.value(),
                    }
                ),
            }
        return TabExport(
            filename_hint="spectral_ellipsometry",
            columns=columns,
            rows=rows,
            metadata=metadata,
            sidecars={"spectra": self._spectra_table()},
        )

    def _spectra_table(self) -> tuple[list[str], list[list[str]]]:
        """Raw spectra: one row per dark and per analyser position, one column per pixel."""
        head = [
            "scan",
            "aoi_deg",
            "kind",
            "dark_index",
            "analyser_deg",
            "azimuth_deg",
            "kdc_position_deg",
            "timestamp_s",
            "integration_ms",
            "averages",
        ]
        if not self._scans:
            return head, []
        wavelengths = self._scans[0].wavelengths_nm
        columns = head + [f"{wl:.3f}" for wl in wavelengths]
        rows: list[list[str]] = []
        for number, scan in enumerate(self._scans, start=1):
            darks = scan.darks
            for index, dark in enumerate(darks):
                rows.append(
                    [
                        str(number),
                        f"{scan.aoi_deg:.4f}",
                        "dark",
                        str(index),
                        "",
                        "",
                        "",
                        f"{dark.timestamp_s:.3f}",
                        f"{dark.integration_ms:g}",
                        str(dark.averages),
                    ]
                    + [f"{c:.2f}" for c in dark.counts]
                )
            for sample in scan.samples:
                dark_index = next(i for i, d in enumerate(darks) if d is sample.dark)
                spectrum = sample.spectrum
                rows.append(
                    [
                        str(number),
                        f"{scan.aoi_deg:.4f}",
                        "signal",
                        str(dark_index),
                        f"{sample.analyser_deg:.4f}",
                        f"{sample.analyser_deg + scan.analyser_offset_deg:.4f}",
                        f"{sample.kdc_position_deg:.4f}",
                        f"{spectrum.timestamp_s:.3f}",
                        f"{spectrum.integration_ms:g}",
                        str(spectrum.averages),
                    ]
                    + [f"{c:.2f}" for c in spectrum.counts]
                )
        return columns, rows


def _num(value: float) -> str:
    """A finite number with 6 significant digits, empty for NaN."""
    return f"{value:.6g}" if math.isfinite(value) else ""
