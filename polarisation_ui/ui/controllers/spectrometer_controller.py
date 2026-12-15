"""Spectrometer: connection, acquisition settings, dark spectra, live view and analyser scans.

The spectrometer (an Avantes AvaSpec with a collection lens) is the detector of the spectroscopic
ellipsometry tab. The controller owns the device and runs every blocking step in a worker: device
listing and connecting, the live view, dark spectra, the auto-integration search and the analyser
scan. At most one of them uses the device at a time; a job pauses the live view and resumes it
afterwards.

Dark spectra are kept here. They are valid for one integration time and averaging and for a
limited time (``DarkPolicy``). When a spectrometer digital output switches the light source
(``light_port``), darks are taken by switching the light off — automatically before a scan and, if
enabled, again whenever the interval has passed. Without it, the user blocks the beam by hand.

The controller is registered as host module ``spectrometer`` so that the experiment tab receives
it through ``PlotTabBase.inject_modules``. It never touches widgets.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal, Slot

from polarisation_ui.core.exceptions import SpectrometerError
from polarisation_ui.core.spectrometer import (
    INTEGRATION_MAX_MS,
    INTEGRATION_MIN_MS,
    AutoIntegrationOptions,
    DarkPolicy,
    DarkSpectrum,
    SpectrometerInfo,
    Spectrum,
    dark_problem,
)
from polarisation_ui.infrastructure.config import AppConfig
from polarisation_ui.infrastructure.devices.spectrometer_base import SpectrometerBase
from polarisation_ui.infrastructure.logging import Debug
from polarisation_ui.infrastructure.modules import ModuleRegistry
from polarisation_ui.infrastructure.qt_threads import (
    BackgroundJob,
    SpectrometerLiveWorker,
    SpectroScanWorker,
)
from polarisation_ui.infrastructure.spectro_engine import (
    AnalyserStage,
    ScanPlan,
    SpectroEngine,
    SpectroSettings,
)
from polarisation_ui.ui.controllers.status import StatusHub

MODULE_ID = "spectrometer"
_STOP_TIMEOUT_MS = 10_000


class SpectrometerModule:
    """``HostModule`` entry of the spectrometer; tabs reach the controller through it."""

    id: str = MODULE_ID

    def __init__(self, controller: SpectrometerController) -> None:
        """Wrap the controller."""
        self.controller = controller

    def connect(self) -> bool:
        """Whether a spectrometer is open (connecting is done by the controller)."""
        return self.controller.is_connected

    def disconnect(self) -> None:
        """Close the spectrometer."""
        self.controller.disconnect_device()

    def is_connected(self) -> bool:
        """Whether a spectrometer is open."""
        return self.controller.is_connected

    def describe(self) -> str:
        """One-line description for the log."""
        info = self.controller.info
        return f"Spectrometer ({info.serial if info else 'not connected'})"


class SpectrometerController(QObject):
    """State and jobs of the spectrometer."""

    devices_listed = Signal(list)  # list[str]
    connection_changed = Signal(bool)
    spectrum_ready = Signal(object)  # Spectrum (live view and scan)
    dark_changed = Signal(object)  # DarkSpectrum | None
    settings_changed = Signal(float, int)  # integration_ms, averages (set by a job)
    live_changed = Signal(bool)
    busy_changed = Signal(bool)  # a job or a scan runs
    auto_integration_step = Signal(float, float)  # integration_ms, peak fraction
    scan_sample = Signal(object)  # SpectralSample
    scan_progress = Signal(int, int)
    scan_finished = Signal(bool)  # True: complete, False: failed or aborted

    def __init__(
        self,
        config: AppConfig,
        status: StatusHub,
        device: SpectrometerBase,
        parent: QObject | None = None,
    ) -> None:
        """Take the device (real or mock); settings start from ``spectrometer.*`` in the config."""
        super().__init__(parent)
        self._cfg = config
        self._status = status
        self.device = device
        self._engine = SpectroEngine(device)
        self._info: SpectrometerInfo | None = None
        self._integration_ms = float(config.get("spectrometer.integration_ms", 10.0))
        self._averages = int(config.get("spectrometer.averages", 1))
        band = config.get("spectrometer.band_nm", [420.0, 750.0])
        self._band = (float(band[0]), float(band[1]))
        port = int(config.get("spectrometer.light_output_port", -1))
        self._light_port: int | None = port if port >= 0 else None
        self._light_off_level = bool(config.get("spectrometer.light_off_level", False))
        self._settle_s = float(config.get("spectrometer.light_settle_ms", 300)) / 1000.0
        self._auto_dark = bool(config.get("spectrometer.auto_dark", True))
        self._auto_interval_s = float(config.get("spectrometer.auto_dark_interval_min", 10.0)) * 60
        self._max_age_s = float(config.get("spectrometer.dark_max_age_min", 30.0)) * 60
        self._options = AutoIntegrationOptions.from_mapping(
            config.get("spectrometer.auto_integration", {})
        )
        self._live_interval_ms = int(config.get("spectrometer.live_interval_ms", 100))
        self._dark: DarkSpectrum | None = None
        self._live_worker: SpectrometerLiveWorker | None = None
        self._job_worker: BackgroundJob | None = None
        self._scan_worker: SpectroScanWorker | None = None
        self._job_done: Callable[[object], None] | None = None
        self._resume_live = False
        self._module = SpectrometerModule(self)
        ModuleRegistry.register(self._module)

    # ---- state ------------------------------------------------------------------------------
    @property
    def is_connected(self) -> bool:
        """True while a spectrometer is open."""
        return self._info is not None

    @property
    def info(self) -> SpectrometerInfo | None:
        """Identity of the open spectrometer."""
        return self._info

    @property
    def dark(self) -> DarkSpectrum | None:
        """The last dark spectrum (check :meth:`dark_problem` before using it)."""
        return self._dark

    @property
    def settings(self) -> SpectroSettings:
        """Current integration time and averaging."""
        return SpectroSettings(self._integration_ms, self._averages)

    @property
    def band_nm(self) -> tuple[float, float]:
        """Evaluation band (auto-integration and the tab's analysis)."""
        return self._band

    @property
    def policy(self) -> DarkPolicy:
        """How darks are taken and when they are due."""
        return DarkPolicy(
            light_port=self._light_port,
            light_off_level=self._light_off_level,
            settle_s=self._settle_s,
            auto_interval_s=self._auto_interval_s if self._auto_dark else None,
            max_age_s=self._max_age_s,
        )

    @property
    def is_live(self) -> bool:
        """True while the live view runs."""
        return self._live_worker is not None

    @property
    def is_busy(self) -> bool:
        """True while a job (listing, connecting, dark, auto-integration) or a scan runs."""
        return self._job_worker is not None or self._scan_worker is not None

    @property
    def is_scanning(self) -> bool:
        """True while an analyser scan runs."""
        return self._scan_worker is not None

    def dark_problem(self) -> str | None:
        """Why the current dark cannot be used with the current settings (``DARK_*``) or None."""
        return dark_problem(
            self._dark, self._integration_ms, self._averages, time.time(), self.policy
        )

    # ---- settings ---------------------------------------------------------------------------
    def set_integration_ms(self, value: float) -> None:
        """Integration time for the next acquisitions (clamped to the device limits)."""
        self._integration_ms = min(max(float(value), INTEGRATION_MIN_MS), INTEGRATION_MAX_MS)

    def set_averages(self, value: int) -> None:
        """Number of scans the device averages per spectrum."""
        self._averages = max(1, int(value))

    def set_band(self, low_nm: float, high_nm: float) -> None:
        """Evaluation band in nm."""
        self._band = (min(low_nm, high_nm), max(low_nm, high_nm))

    def set_light_output(self, port: int | None, off_level: bool) -> None:
        """Digital output (0-based; None or negative: none) and the level that switches it off."""
        self._light_port = port if port is not None and port >= 0 else None
        self._light_off_level = bool(off_level)

    def set_auto_dark(self, enabled: bool, interval_min: float) -> None:
        """Retake the dark automatically every ``interval_min`` minutes (needs the light output)."""
        self._auto_dark = bool(enabled)
        self._auto_interval_s = max(0.1, float(interval_min)) * 60.0

    # ---- connection -------------------------------------------------------------------------
    @Slot()
    def refresh_devices(self) -> None:
        """List the reachable spectrometers in the background (:attr:`devices_listed`)."""
        self._run_job(
            lambda _cancel, _report: self.device.list_devices(),
            self._on_devices_listed,
            pause_live=False,
        )

    def _on_devices_listed(self, devices: object) -> None:
        names = [str(d) for d in devices] if isinstance(devices, list) else []
        if not names:
            self._status.warning(self._cfg.message("spectrometer.no_device"))
        self.devices_listed.emit(names)

    @Slot(str)
    def connect_device(self, device: str = "") -> None:
        """Open ``device`` (empty: the only reachable unit) in the background."""
        if self.is_connected:
            return
        self._run_job(
            lambda _cancel, _report: self.device.connect(device or None),
            self._on_connected,
            pause_live=False,
        )

    def _on_connected(self, info: object) -> None:
        if not isinstance(info, SpectrometerInfo):
            return
        self._info = info
        self._dark = None
        self._status.success(
            self._cfg.message("spectrometer.connected", serial=info.serial, pixels=info.pixels)
        )
        self.connection_changed.emit(True)
        self.dark_changed.emit(None)

    @Slot()
    def disconnect_device(self) -> None:
        """Stop the live view and any job, then close the spectrometer."""
        self._stop_workers()
        if self._info is None:
            return
        try:
            self.device.disconnect()
        except SpectrometerError as exc:
            Debug.warning(f"Spectrometer disconnect failed: {exc}")
        self._info = None
        self._dark = None
        self._status.info(self._cfg.message("spectrometer.disconnected"))
        self.connection_changed.emit(False)
        self.dark_changed.emit(None)

    # ---- live view --------------------------------------------------------------------------
    @Slot(bool)
    def set_live(self, on: bool) -> None:
        """Start or stop the continuous live spectrum."""
        if on and not self.is_live and self.is_connected and not self.is_busy:
            worker = SpectrometerLiveWorker(
                self._engine,
                settings=lambda: self.settings,
                policy=lambda: self.policy,
                dark=lambda: self._dark,
                interval_ms=self._live_interval_ms,
                parent=self,
            )
            # bound slots only: a lambda would run in the worker thread
            worker.spectrum_ready.connect(self.spectrum_ready)
            worker.dark_taken.connect(self._on_dark_taken)
            worker.failed.connect(self._on_live_failed)
            worker.finished.connect(self._on_live_finished)
            self._live_worker = worker
            worker.start()
            self.live_changed.emit(True)
        elif not on and self.is_live:
            self._stop_live()
            self._resume_live = False

    def _stop_live(self) -> None:
        worker, self._live_worker = self._live_worker, None
        if worker is None:
            return
        worker.stop()
        if not worker.wait(_STOP_TIMEOUT_MS):
            Debug.error("Spectrometer live view did not stop in time")
        self.live_changed.emit(False)

    @Slot()
    def _on_live_finished(self) -> None:
        if self._live_worker is not None and self.sender() is self._live_worker:
            self._live_worker = None  # ended by itself (failure)
            self.live_changed.emit(False)

    @Slot(object)
    def _on_live_failed(self, exc: object) -> None:
        self._report(exc)

    # ---- dark spectra -----------------------------------------------------------------------
    @Slot()
    def take_dark(self) -> None:
        """Take a dark spectrum now (light switched off, or the beam blocked by the user)."""
        settings, policy = self.settings, self.policy
        self._run_job(
            lambda _cancel, _report: self._engine.take_dark(settings, policy),
            self._on_dark_job_done,
        )

    def _on_dark_job_done(self, dark: object) -> None:
        self._on_dark_taken(dark)
        if isinstance(dark, DarkSpectrum):
            self._status.success(
                self._cfg.message("spectrometer.dark_taken", integration_ms=dark.integration_ms)
            )

    @Slot(object)
    def _on_dark_taken(self, dark: object) -> None:
        if isinstance(dark, DarkSpectrum):
            self._dark = dark
            self.dark_changed.emit(dark)

    def clear_dark(self) -> None:
        """Forget the dark spectrum."""
        self._dark = None
        self.dark_changed.emit(None)

    # ---- auto-integration ---------------------------------------------------------------------
    @Slot()
    def auto_integration(self, stage: AnalyserStage | None = None) -> None:
        """Find the integration time for the target level (at the brightest analyser angle).

        With a stage the analyser first goes to the brightest of the configured angles, because
        the signal changes with the analyser. If the light can be switched, a fresh dark for the
        new integration time is taken right after.
        """
        settings, policy, band, options = self.settings, self.policy, self._band, self._options
        angles = [float(a) for a in self._cfg.get("spectrometer.auto_integration_angles", [0])]

        def job(cancel: threading.Event, report: Callable[[object], None]) -> object:
            self._engine.set_light(policy, on=True)
            if stage is not None and len(angles) > 1:
                self._engine.brightest_analyser_angle(stage, angles, settings, band, cancel)
            ms = self._engine.auto_integration(
                settings, band, options, lambda t, f: report((t, f)), cancel
            )
            new = SpectroSettings(ms, settings.averages)
            dark = self._engine.take_dark(new, policy) if policy.can_switch_light else None
            return ms, dark

        self._run_job(job, self._on_auto_done, on_step=self._on_auto_step)

    @Slot(object)
    def _on_auto_step(self, payload: object) -> None:
        if isinstance(payload, tuple) and len(payload) == 2:
            self.auto_integration_step.emit(float(payload[0]), float(payload[1]))

    def _on_auto_done(self, result: object) -> None:
        if not isinstance(result, tuple):
            return
        ms, dark = result
        self._integration_ms = float(ms)
        self.settings_changed.emit(self._integration_ms, self._averages)
        self._on_dark_taken(dark)
        self._status.success(
            self._cfg.message("spectrometer.auto_integration_done", integration_ms=ms)
        )

    # ---- analyser scan ----------------------------------------------------------------------
    def start_scan(self, stage: AnalyserStage, plan: ScanPlan) -> bool:
        """Start an analyser scan; False (with a status message) if it cannot start now."""
        if not self.is_connected or self.is_busy:
            return False
        if self.dark_problem() is not None and not self.policy.can_switch_light:
            self._status.warning(self._cfg.message("spectrometer.dark_required"))
            return False
        self._pause_live()
        worker = SpectroScanWorker(
            self._engine, stage, plan, self.settings, self.policy, self._dark, parent=self
        )
        worker.sample_ready.connect(self._on_scan_sample)
        worker.dark_taken.connect(self._on_dark_taken)
        worker.progress.connect(self.scan_progress)
        worker.homing.connect(self._on_homing)
        worker.completed.connect(self._on_scan_completed)
        worker.failed.connect(self._on_scan_failed)
        self._scan_worker = worker
        self.busy_changed.emit(True)
        worker.start()
        return True

    @Slot(object)
    def _on_scan_sample(self, sample: object) -> None:
        self.scan_sample.emit(sample)
        spectrum = getattr(sample, "spectrum", None)
        if isinstance(spectrum, Spectrum):
            self.spectrum_ready.emit(spectrum)

    @Slot()
    def _on_homing(self) -> None:
        self._status.info(self._cfg.message("spectrometer.homing"))

    @Slot()
    def _on_scan_completed(self) -> None:
        self._on_scan_end(True, None)

    @Slot(object)
    def _on_scan_failed(self, exc: object) -> None:
        self._on_scan_end(False, exc)

    def _on_scan_end(self, complete: bool, exc: object) -> None:
        worker, self._scan_worker = self._scan_worker, None
        if worker is not None:
            worker.wait(_STOP_TIMEOUT_MS)
        if exc is not None:
            self._report(exc)
        self.busy_changed.emit(False)
        self.scan_finished.emit(complete)
        self._after_job()

    @Slot()
    def abort(self) -> None:
        """Ask the running scan or job to stop."""
        if self._scan_worker is not None:
            self._scan_worker.abort()
        if self._job_worker is not None:
            self._job_worker.cancel()

    # ---- jobs -------------------------------------------------------------------------------
    def _run_job(
        self,
        job: Callable[[threading.Event, Callable[[object], None]], object],
        on_done: Callable[[object], None],
        *,
        on_step: Callable[[object], None] | None = None,
        pause_live: bool = True,
    ) -> bool:
        if self.is_busy:
            self._status.warning(self._cfg.message("spectrometer.busy"))
            return False
        if pause_live:
            if not self.is_connected:
                self._status.warning(self._cfg.message("spectrometer.not_connected"))
                return False
            self._pause_live()
        worker = BackgroundJob(job, parent=self)
        if on_step is not None:
            worker.step.connect(on_step)  # a bound slot of this controller
        worker.succeeded.connect(self._on_job_succeeded)
        worker.failed.connect(self._on_job_failed)
        self._job_done = on_done
        self._job_worker = worker
        self.busy_changed.emit(True)
        worker.start()
        return True

    @Slot(object)
    def _on_job_succeeded(self, result: object) -> None:
        self._on_job_end(result, None)

    @Slot(object)
    def _on_job_failed(self, exc: object) -> None:
        self._on_job_end(None, exc)

    def _on_job_end(self, result: object, exc: object) -> None:
        worker, self._job_worker = self._job_worker, None
        on_done, self._job_done = self._job_done, None
        if worker is not None:
            worker.wait(_STOP_TIMEOUT_MS)
        if exc is None:
            if on_done is not None:
                on_done(result)
        else:
            self._report(exc)
        self.busy_changed.emit(False)
        self._after_job()

    def _pause_live(self) -> None:
        if self.is_live:
            self._resume_live = True
            self._stop_live()

    def _after_job(self) -> None:
        if self._resume_live and self.is_connected:
            self._resume_live = False
            self.set_live(True)

    def _report(self, exc: object) -> None:
        if isinstance(exc, SpectrometerError):
            if exc.key == "cancelled":
                self._status.info(self._cfg.message("spectrometer.cancelled"))
                return
            text = self._cfg.message(f"spectrometer.{exc.key}", **exc.fmt)
        else:
            text = str(exc)
        Debug.warning(f"Spectrometer: {exc}")
        self._status.error(text)

    # ---- shutdown -----------------------------------------------------------------------------
    def _stop_workers(self) -> None:
        self._resume_live = False
        self._stop_live()
        for worker in (self._scan_worker, self._job_worker):
            if worker is None:
                continue
            if isinstance(worker, SpectroScanWorker):
                worker.abort()
            else:
                worker.cancel()
            if not worker.wait(_STOP_TIMEOUT_MS):
                Debug.error("Spectrometer worker still running at shutdown")

    def shutdown(self) -> None:
        """Stop every worker, close the device and leave the module registry (window close)."""
        self._stop_workers()
        if self._info is not None:
            try:
                self.device.disconnect()
            except SpectrometerError as exc:
                Debug.warning(f"Spectrometer disconnect at shutdown failed: {exc}")
            self._info = None
        if ModuleRegistry.get(MODULE_ID) is self._module:
            ModuleRegistry.unregister(MODULE_ID)
