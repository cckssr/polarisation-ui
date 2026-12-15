"""Data controller for continuous sensor reading.

Manages threaded data acquisition from encoder devices and
emits signals for UI updates. Separates data collection from UI rendering.
"""

import math
import random
import time
from collections import deque
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from polarisation_ui.core.dark_tare import DarkTareRun, DarkTareSettings
from polarisation_ui.core.detector import DETECTOR_PDTIA, DETECTOR_PM400
from polarisation_ui.core.formatting import export_angle, export_intensity
from polarisation_ui.core.models import AcquisitionSettings, Frame
from polarisation_ui.core.power_calibration import PowerCalibrationProfile
from polarisation_ui.core.utils import circular_mean_deg
from polarisation_ui.infrastructure.config import AppConfig, default_config
from polarisation_ui.infrastructure.device_manager import GoniometerDeviceManager
from polarisation_ui.infrastructure.logging import Debug
from polarisation_ui.infrastructure.qt_threads import PM400PollWorker, ReconnectWorker
from polarisation_ui.infrastructure.session_journal import SessionJournal

if TYPE_CHECKING:
    from pathlib import Path

    from polarisation_ui.infrastructure.devices.pm400 import PM400PowerMeter

# A cached PM400 reading older than this counts as absent for the current
# poll — a defensive fallback in case PM400PollWorker stalls or dies without
# emitting connection_lost (the worker's own 3-consecutive-failure check is
# the primary detector for a genuine unplug).
_PM400_STALE_S = 1.0


def _evaluate_encoder(diag: dict | None, label: str, config: AppConfig) -> tuple[bool, str]:
    """Evaluate one encoder's SYST:DIAG? dict.

    Returns (ok, description) — description is "<label>: OK" when healthy or
    "<label>: <fault list>" when one or more flags are set. The fault texts come
    from ``messages.connection`` of *config*.
    """
    if diag is None:
        return False, config.message("connection.diag_no_response", label=label)
    faults: list[str] = []
    if diag.get("compHigh"):
        faults.append(config.message("connection.diag_comp_high"))
    if diag.get("compLow"):
        faults.append(config.message("connection.diag_comp_low"))
    if diag.get("cof"):
        faults.append(config.message("connection.diag_cof"))
    if not diag.get("ocf", True):
        faults.append(config.message("connection.diag_ocf"))
    ok = len(faults) == 0
    return ok, f"{label}: {'; '.join(faults) if faults else 'OK'}"


def _circular_delta(a: float, b: float) -> float:
    """Smallest absolute angular difference between two angles in [0, 360)."""
    diff = abs(a - b) % 360.0
    return min(diff, 360.0 - diff)


class DataController(QObject):
    """Controller for managing continuous data acquisition.

    Responsibilities:
        - Poll encoders at regular intervals
        - Process readings and emit signals
        - Manage measurement sessions
        - Handle errors gracefully

    Signals:
        angles_updated: Emitted with (sample_angle, detector_angle)
        error_occurred: Emitted when read error occurs
        measurement_started: Emitted when measurement begins
        measurement_stopped: Emitted when measurement ends
    """

    # Data signals
    angles_updated = Signal(float, float)  # sample_angle, detector_angle
    intensity_updated = Signal(float)  # photodiode / ADC reading (a.u.)
    # Raw (not dark-tared, not clipped) ADC voltage, averaged like intensity_updated. This is
    # the voltage domain of the calibration profiles (they carry their own zero-light offset),
    # so calibration points must be taken from here, not from intensity_updated.
    calibration_voltage_updated = Signal(float)
    frame_ready = Signal(Frame)  # consolidated per-sample frame
    # Per-encoder diagnostic results: (a_ok, a_desc, b_ok, b_desc)
    diagnostics_updated = Signal(bool, str, bool, str)
    # Opt-in debug signal — raw DATA:FRAME string (off by default for perf).
    # Enable via enable_raw_frame_signal(True) before opening the Raw Stream tab.
    raw_frame = Signal(str)
    # Emitted every poll with the computed optical power in watts, or NaN when
    # no calibration profile is loaded or the current gain has no calibration data,
    # or the PM400 is active but has not produced a fresh reading yet.
    power_updated = Signal(float)
    # Measured polling rate in Hz (emitted after each successful frame once
    # enough samples are available for a stable estimate).
    poll_rate_updated = Signal(float)
    # Emitted whenever the active power detector changes: DETECTOR_PDTIA or
    # DETECTOR_PM400 (see core.detector) — on set_pm400()/clear_pm400() and on
    # an automatic fallback after pm400_connection_lost.
    active_detector_changed = Signal(str)
    # Emitted when PM400PollWorker gives up after consecutive read failures —
    # the meter is treated as unplugged. Carries the last error message.
    # The active measurement (if any) is stopped before this is emitted.
    pm400_connection_lost = Signal(str)

    # Error signals
    error_occurred = Signal(str)  # error_message

    # Measurement signals
    measurement_started = Signal()
    measurement_stopped = Signal()

    # --- Mock intensity parameters -------------------------------------------
    # Used by _read_raw_adc() when use_mock_intensity=True (no hardware attached).
    _MOCK_PEAK_ANGLE: float = 90.0  # degrees — centre of simulated Gaussian
    _MOCK_SIGMA: float = 20.0  # width (degrees)
    _MOCK_AMPLITUDE: float = 1000.0  # peak intensity (a.u.)
    _MOCK_NOISE: float = 15.0  # Gaussian noise amplitude
    # -------------------------------------------------------------------------

    # Dark-tare signals
    dark_tare_progress = Signal(int, int)  # (samples_collected, samples_total) over all gains
    dark_tare_done = Signal(object)  # dict {gain stage: dark offset in V}; {} after a reset
    dark_tare_failed = Signal(str)  # the run was aborted (gain switch failed, polling stopped)

    # Signal emitted when a reconnection attempt begins
    retry_connecting = Signal(int, float)  # (attempt_number, delay_seconds)
    # Signal emitted when the connection is re-established after errors
    reconnect_succeeded = Signal()
    # the firmware restarted during a reconnect: its encoder zero is gone
    encoder_zero_lost = Signal()
    # Signal emitted when max errors are reached and we stop trying
    connection_lost = Signal()

    def __init__(
        self,
        device_manager: GoniometerDeviceManager,
        parent: QObject | None = None,
        use_mock_intensity: bool = False,
        config: AppConfig | None = None,
        journal_base: "Path | None" = None,
    ):
        """Initialize data controller.

        Args:
            device_manager: Device manager instance
            parent: Parent QObject
            use_mock_intensity: If True, _read_intensity() returns a simulated value
                instead of querying the device. Set to True in unit tests without hardware.
            config: Application configuration (default: ``default_config()``).
            journal_base: Session-journal directory (default ``~/.polarisation-ui/sessions``).
        """
        super().__init__(parent)

        self.device_manager = device_manager
        self.config: AppConfig = config if config is not None else default_config()
        self._journal_base = journal_base

        # Load tunable parameters from config so nothing is hardcoded here.
        _timers = self.config.section("timers")
        _conn = self.config.section("connection")
        _acq_cfg = self.config.section("acquisition")

        # Polling timer
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll_sensors)
        self.poll_interval: int = int(_timers.get("acquisition_timer_interval", 100))

        # Retry timer — fires once per backoff step when connection is lost
        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._attempt_reconnect)

        # Diagnostic timer — periodically sends DIAG:ENC? to both encoders
        self._diag_timer = QTimer(self)
        self._diag_timer.timeout.connect(self._check_diagnostics)
        self._diag_interval_ms: int = int(_timers.get("diag_interval_ms", 5000))

        # State tracking
        self._is_measuring = False
        self._error_count = 0
        self._max_errors: int = int(_conn.get("max_retry_attempts", 10))
        self._backoff_delays_ms: list[int] = list(
            _conn.get("backoff_delays_ms", [1000, 2000, 4000, 8000, 15000])
        )
        self._backoff_attempt = 0

        # When True, sample angle is corrected as (360 - raw) % 360 to account
        # for the diametrically flipped magnet on the sample stage.
        self.sample_inverted: bool = False

        # Acquisition settings and rolling-average buffers.
        # Populated with defaults here; call update_acq_settings() from MainWindow
        # at startup and whenever the settings dialog is accepted.
        self._acq_settings: AcquisitionSettings = AcquisitionSettings()
        self._sample_buffer: deque[float] = deque(maxlen=self._acq_settings.samp_averages)
        self._det_buffer: deque[float] = deque(maxlen=self._acq_settings.det_averages)
        self._intensity_buffer: deque[float] = deque(maxlen=self._acq_settings.pdtia_averages)
        # Raw (un-tared, un-clipped) ADC voltages for the calibrated power path:
        # the calibration profile carries its own zero-light offset per gain,
        # and clipping at 0 would discard the (small, negative) dark readings.
        self._raw_voltage_buffer: deque[float] = deque(maxlen=self._acq_settings.pdtia_averages)
        # Poll time (monotonic ms) of each sample in the intensity buffers, so a Frame can say
        # how far back its averaged intensity reaches (Frame.window_start_ms).
        self._intensity_ts_buffer: deque[int] = deque(maxlen=self._acq_settings.pdtia_averages)

        # Spike filter: last accepted angles for derivative check.
        self._last_sample_angle: float | None = None
        self._last_det_angle: float | None = None
        # Consecutive spike rejections; reference is cleared after this many in a row.
        self._spike_reject_streak: int = 0
        self._spike_reset_after: int = int(_acq_cfg.get("spike_reset_after", 5))

        # Poll-rate measurement: ring buffer of raw-read (pre-spike-filter) timestamps.
        self._poll_ts_deque: deque[float] = deque(maxlen=20)

        # When True, fall back to Gaussian simulation instead of querying ADC.
        # Set to True in unit tests that don't have a mock device attached.
        self._use_mock_intensity = use_mock_intensity

        # Current PDTIA gain stage (1–4; 0 = not set).
        self._current_pdtia_gain: int = 0

        # Host-side detector angle offset in degrees, applied after the firmware
        # zero.  0.0 for normal zeroing, 180.0 when the 180°-calibration button
        # was used.  Survives a reconnect as long as the firmware kept running; the
        # firmware zero lives in its RAM, so a firmware restart drops both
        # (encoder_zero_lost).
        self._detector_offset_deg: float = 0.0

        # Active detector calibration profile; None when not loaded.
        self._calibration_profile: PowerCalibrationProfile | None = None

        # PM400 power meter: None means the PD-TIA is the active detector.
        # Non-None means PM400 takes precedence — see _poll_sensors().
        self._pm400: PM400PowerMeter | None = None
        self._pm400_worker: PM400PollWorker | None = None
        self._pm400_power_W: float | None = None
        self._pm400_last_ts: float = 0.0

        # When True, the raw_frame signal is emitted with the DATA:FRAME string
        # on every poll.  Disabled by default — only enabled when the Raw Stream
        # tab in the debug dialog is open, to avoid unnecessary string formatting.
        self._raw_frame_enabled: bool = False

        # Quiet self-heal: track the last error message to detect new error types
        self._last_error_msg: str | None = None

        # Last seen DATA:FRAME sequence number — used to detect gaps in the stream.
        self._last_frame_seq: int | None = None

        # Dark-current offset per PD-TIA gain stage (the amplifier offset depends on the gain);
        # one tare run measures every stage, see core.dark_tare.
        self._dark_by_gain: dict[int, float] = {}
        self._tare_run: DarkTareRun | None = None
        self._tare_restore_gain: int = 0  # the stage that was active when the run started

        # Active session journal — created on start_measurement(), closed/finalized
        # when the user explicitly exports or stops. Preserved across reconnects.
        self._journal: SessionJournal | None = None

        # Current ReconnectWorker instance — kept as attribute to prevent GC while running.
        self._reconnect_worker: ReconnectWorker | None = None

        # Set to True by abort_reconnect() so queued worker callbacks are ignored.
        self._reconnect_aborted: bool = False

        Debug.debug("Data controller initialized")

    # ==================== Polling Control ====================

    # ==================== Acquisition Settings ====================

    def update_acq_settings(self, settings: AcquisitionSettings) -> None:
        """Apply new acquisition settings.

        Recreates the averaging buffers (discarding old samples) and syncs
        the sample-inversion flag.  Call at startup and whenever the settings
        dialog is accepted.
        """
        self._acq_settings = settings
        self._sample_buffer = deque(maxlen=settings.samp_averages)
        self._det_buffer = deque(maxlen=settings.det_averages)
        self._intensity_buffer = deque(maxlen=settings.pdtia_averages)
        self._raw_voltage_buffer = deque(maxlen=settings.pdtia_averages)
        self._intensity_ts_buffer = deque(maxlen=settings.pdtia_averages)
        self.sample_inverted = settings.sample_stage_inverted
        Debug.info(
            f"Acq settings updated: "
            f"samp={settings.samp_averages}× (on={settings.samp_average_on}), "
            f"det={settings.det_averages}× (on={settings.det_average_on}), "
            f"pdtia={settings.pdtia_averages}× (on={settings.pdtia_average_on}), "
            f"inverted={settings.sample_stage_inverted}, "
            f"spike_filter={settings.spike_filter_enabled} "
            f"(max_delta={settings.spike_max_delta_deg}°)"
        )

    def clear_sample_buffer(self) -> None:
        """Flush the sample-angle averaging buffer (e.g. on sensor recovery)."""
        self._sample_buffer.clear()
        self._last_sample_angle = None
        self._spike_reject_streak = 0

    def clear_det_buffer(self) -> None:
        """Flush the detector-angle averaging buffer (e.g. on sensor recovery)."""
        self._det_buffer.clear()
        self._last_det_angle = None
        self._spike_reject_streak = 0

    # ==================== Polling Control ====================

    def enable_raw_frame_signal(self, enabled: bool) -> None:
        """Enable or disable the opt-in ``raw_frame`` debug signal.

        When *enabled* is True, each poll emits ``raw_frame(str)`` with a
        synthetic ``DATA:FRAME`` string built from the latest sensor readings.
        Disable when the Raw Stream debug tab is closed to avoid the overhead
        of string formatting on every 100 ms tick.
        """
        self._raw_frame_enabled = enabled
        Debug.debug(f"raw_frame signal {'enabled' if enabled else 'disabled'}")

    def set_diag_interval(self, interval_ms: int) -> None:
        """Change the periodic diagnostic poll rate (ms). Call 500 when debug dialog opens."""
        self._diag_interval_ms = interval_ms
        if self._diag_timer.isActive():
            self._diag_timer.setInterval(interval_ms)

    def set_poll_interval(self, interval_ms: int) -> None:
        """Set polling interval.

        Args:
            interval_ms: Interval in milliseconds
        """
        self.poll_interval = max(10, interval_ms)  # Minimum 10ms

        if self.poll_timer.isActive():
            self.poll_timer.setInterval(self.poll_interval)

        Debug.debug(f"Poll interval set to {self.poll_interval}ms")

    def start_continuous_reading(self) -> bool:
        """Start continuous sensor polling.

        Returns:
            bool: True if started successfully
        """
        if not self.device_manager.is_encoder_connected():
            Debug.warning("Cannot start reading: encoders not connected")
            return False

        if self.poll_timer.isActive():
            Debug.warning("Polling already active")
            return True

        self._reconnect_aborted = False
        self._error_count = 0
        self._backoff_attempt = 0
        self.poll_timer.start(self.poll_interval)
        self._diag_timer.start(self._diag_interval_ms)
        Debug.info("Continuous reading started")
        return True

    def stop_continuous_reading(self) -> None:
        """Stop continuous sensor polling and cancel any pending reconnect.

        This is a complete stop: poll timer, diagnostic timer, retry timer, and
        the in-progress reconnect worker are all halted.  Any queued worker
        callbacks are suppressed via the abort flag so the UI stays consistent
        even if the worker thread emits just after this call returns.
        """
        self.poll_timer.stop()
        self._diag_timer.stop()
        self._retry_timer.stop()
        self._abort_dark_tare("polling stopped")
        self._reconnect_aborted = True
        self._error_count = 0
        self._backoff_attempt = 0
        self._last_error_msg = None
        Debug.info("Continuous reading stopped (retries cancelled)")

    def is_reading(self) -> bool:
        """Check if continuous reading is active."""
        return self.poll_timer.isActive()

    # ==================== Measurement Control ====================

    def start_measurement(self) -> bool:
        """Start measurement session.

        Continuous reading must already be active (started on device connect).
        Returns False if a measurement is already running.
        """
        if self._is_measuring:
            Debug.warning("Measurement already in progress")
            return False

        if not self.device_manager.is_encoder_connected():
            Debug.warning("Cannot start measurement: device not connected")
            return False

        self._is_measuring = True
        self._start_journal()
        self.measurement_started.emit()
        Debug.info("Measurement session started")
        return True

    def stop_measurement(self) -> None:
        """Stop measurement session.

        Continuous reading keeps running. Journal is closed but not finalized.
        """
        if not self._is_measuring:
            return

        self._is_measuring = False
        if self._journal is not None and self._journal.is_active:
            self._journal.close()
        self.measurement_stopped.emit()
        Debug.info("Measurement session stopped")

    @property
    def current_journal(self) -> SessionJournal | None:
        """The active (or most-recently closed) session journal, or None."""
        return self._journal

    def is_measuring(self) -> bool:
        """Check if measurement is active."""
        return self._is_measuring

    # ==================== Detector Angle Offset ====================

    @property
    def detector_offset_deg(self) -> float:
        """Host-side detector angle offset in degrees (0.0 or 180.0)."""
        return self._detector_offset_deg

    def set_detector_offset(self, offset_deg: float) -> None:
        """Set the host-side detector angle offset and clear averaging buffers."""
        self._detector_offset_deg = offset_deg % 360.0
        self.clear_det_buffer()
        # NOTE: 1 dp — no matching DisplayFormat bucket, left hardcoded rather
        # than changing visible precision (this is a log message, not a UI label).
        Debug.info(f"Detector offset set to {self._detector_offset_deg:.1f}°")

    # ==================== PDTIA Gain Control ====================

    def set_pdtia_gain(self, stage: int) -> bool:
        """Set PDTIA discrete gain stage (1–4).

        Pauses polling for the duration of the SCPI exchange (same pattern as
        _check_diagnostics) so commands don't interleave with ongoing reads.
        Updates the internal gain tracker used to annotate emitted Frames.
        """
        was_polling = self.poll_timer.isActive()
        if was_polling:
            self.poll_timer.stop()
        try:
            # device_manager/firmware indexes gain stages 0-based; _current_pdtia_gain
            # and everything derived from it (calibration lookup, exported Frame.pdtia_gain,
            # session restore) stay in the 1-4 UI-facing convention.
            ok = self.device_manager.set_pdtia_gain(stage - 1)
        finally:
            if was_polling:
                self.poll_timer.start(self.poll_interval)
        if ok:
            self._current_pdtia_gain = stage
            # Drop pre-change samples so the rolling average (and the power
            # figure derived from it) doesn't blend readings taken at two
            # different gains for the next few polls.
            self._intensity_buffer.clear()
            self._raw_voltage_buffer.clear()
            self._intensity_ts_buffer.clear()
            Debug.info(f"DataController: PDTIA gain updated to stage {stage}")
        return ok

    def update_calibration_profile(self, profile: PowerCalibrationProfile | None) -> None:
        """Set the detector calibration profile used to convert voltage → watts."""
        self._calibration_profile = profile
        Debug.info(f"Calibration profile updated: {profile.name if profile else 'None'}")

    @property
    def pdtia_gain(self) -> int:
        """Currently active PDTIA gain stage (0 = not set)."""
        return self._current_pdtia_gain

    # ==================== PM400 Detector Precedence ====================

    def set_pm400(self, pm: "PM400PowerMeter") -> None:
        """Make the already-connected *pm* the active power detector.

        Starts a ``PM400PollWorker`` to read it continuously off the main
        thread. Every subsequent ``Frame`` reports ``power_W`` from the PM400
        and ``detector=DETECTOR_PM400`` until ``clear_pm400()`` is called or
        the worker reports ``connection_lost``.
        """
        if self._pm400_worker is not None:
            self.clear_pm400()
        self._pm400 = pm
        self._pm400_power_W = None
        self._pm400_last_ts = 0.0
        worker = PM400PollWorker(pm, parent=self)
        worker.power_read.connect(self._on_pm400_power_read)
        worker.connection_lost.connect(self._on_pm400_connection_lost)
        worker.finished.connect(worker.deleteLater)
        self._pm400_worker = worker
        worker.start()
        self.active_detector_changed.emit(DETECTOR_PM400)
        Debug.info("DataController: PM400 set as active detector")

    def clear_pm400(self) -> None:
        """Stop polling the PM400 (if any) and fall back to the PD-TIA path.

        Called both for a user-initiated disconnect and, internally, right
        before ``pm400_connection_lost`` is emitted.
        """
        if self._pm400_worker is not None:
            self._pm400_worker.abort()
            # Block until the thread actually exits (bounded by the 100 ms
            # poll interval) rather than just dropping the reference — Qt
            # aborts the process if a QThread is destroyed while still
            # running, and this worker is parented to `self`.
            self._pm400_worker.wait(2000)
            self._pm400_worker = None
        was_active = self._pm400 is not None
        self._pm400 = None
        self._pm400_power_W = None
        self._pm400_last_ts = 0.0
        if was_active:
            self.active_detector_changed.emit(DETECTOR_PDTIA)
            Debug.info("DataController: PM400 cleared — PD-TIA active again")

    @property
    def is_pm400_active(self) -> bool:
        """Return True while a PM400 is set as the active detector."""
        return self._pm400 is not None

    @Slot(float)
    def _on_pm400_power_read(self, power_W: float) -> None:
        """Cache the latest PM400 reading; ignore signals from a superseded worker."""
        if self.sender() is not self._pm400_worker:
            return
        self._pm400_power_W = power_W
        self._pm400_last_ts = time.monotonic()

    @Slot(str)
    def _on_pm400_connection_lost(self, msg: str) -> None:
        """Treat the PM400 as unplugged: stop any measurement, fall back to PD-TIA.

        Ignores signals from a worker already superseded by clear_pm400()/set_pm400().
        """
        if self.sender() is not self._pm400_worker:
            return
        self.clear_pm400()
        if self._is_measuring:
            self.stop_measurement()
        self.pm400_connection_lost.emit(msg)
        Debug.error(f"DataController: PM400 connection lost — {msg}")

    # ==================== Dark-Current Tare ====================

    @property
    def _dark_V(self) -> float:
        """Dark offset of the active gain stage (0.0 when that stage was never tared)."""
        return self._dark_by_gain.get(self._current_pdtia_gain, 0.0)

    @property
    def dark_offset_V(self) -> float:
        """Dark-current offset of the active gain stage in volts."""
        return self._dark_V

    @property
    def dark_offsets_V(self) -> dict[int, float]:
        """Dark-current offset per tared gain stage in volts."""
        return dict(self._dark_by_gain)

    @property
    def dark_tare_running(self) -> bool:
        """True while a tare run walks the gain stages."""
        return self._tare_run is not None

    def start_dark_tare(self, settings: DarkTareSettings | None = None) -> bool:
        """Tare every gain stage: switch, settle, average, then restore the original gain.

        The poll timer must be running; the readings come from it. ``dark_tare_progress``
        fires after each averaged reading, ``dark_tare_done`` once with every offset, or
        ``dark_tare_failed`` if a gain switch fails. False if a run is already active or the
        first gain switch fails.
        """
        if self._tare_run is not None:
            return False
        settings = settings or DarkTareSettings()
        self._tare_restore_gain = self._current_pdtia_gain
        first = settings.stages[0]
        if not self.set_pdtia_gain(first):
            self.dark_tare_failed.emit(f"gain stage {first} could not be set")
            return False
        self._tare_run = DarkTareRun(settings, time.monotonic())
        Debug.info(
            f"Dark tare started: stages {settings.stages}, {settings.samples_per_stage} "
            f"readings each after {settings.settle_s:g} s"
        )
        return True

    def reset_dark_offset(self) -> None:
        """Clear the dark-current offsets of every gain stage."""
        self._dark_by_gain.clear()
        self.dark_tare_done.emit({})
        Debug.info("Dark offsets reset to 0")

    def _restore_tare_gain(self) -> None:
        stage = self._tare_restore_gain if 1 <= self._tare_restore_gain <= 4 else 1
        if self._current_pdtia_gain != stage:
            self.set_pdtia_gain(stage)

    def _abort_dark_tare(self, reason: str) -> None:
        if self._tare_run is None:
            return
        self._tare_run = None
        Debug.error(f"Dark tare aborted: {reason}")
        if self.device_manager.is_encoder_connected():
            self._restore_tare_gain()
        self.dark_tare_failed.emit(reason)

    def _feed_dark_tare(self, raw_V: float) -> None:
        """Add one raw reading to the running tare; switch the gain when a stage is done."""
        run = self._tare_run
        if run is None:
            return
        stage_done = run.add(raw_V, time.monotonic())
        self.dark_tare_progress.emit(*run.progress)
        if not stage_done:
            return
        next_stage = run.stage
        if next_stage is None:
            self._tare_run = None
            self._dark_by_gain.update(run.offsets)
            self._restore_tare_gain()
            offsets = ", ".join(f"{g}: {v * 1000:.3f} mV" for g, v in sorted(run.offsets.items()))
            Debug.info(f"Dark tare complete: {offsets}")
            self.dark_tare_done.emit(run.offsets)
        elif self.set_pdtia_gain(next_stage):
            run.stage_started(time.monotonic())
        else:
            self._abort_dark_tare(f"gain stage {next_stage} could not be set")

    # ==================== Intensity Reading ====================

    def _read_raw_adc(self, detector_angle: float) -> float:
        """Return the raw ADC voltage without dark offset applied."""
        if self._use_mock_intensity:
            diff = detector_angle - self._MOCK_PEAK_ANGLE
            signal = self._MOCK_AMPLITUDE * math.exp(-(diff**2) / (2.0 * self._MOCK_SIGMA**2))
            return signal + random.gauss(0.0, self._MOCK_NOISE)

        voltage = self.device_manager.read_adc_voltage()
        return float("nan") if voltage is None else voltage

    # ==================== Data Acquisition ====================

    @Slot()
    def _poll_sensors(self) -> None:
        """Poll sensors and emit updated data.

        Called by timer at regular intervals.
        """
        try:
            # Read both encoders
            angles = self.device_manager.read_angles()

            if angles is None:
                self._handle_read_error("Failed to read angles")
                return

            sample_angle = angles.sample_angle
            detector_angle = angles.detector_angle

            # Correct for diametrically flipped magnet on sample stage
            if self.sample_inverted:
                sample_angle = (360.0 - sample_angle) % 360.0

            # Apply host-side detector reference offset (0° or 180°, set by zero buttons)
            if self._detector_offset_deg:
                detector_angle = (detector_angle + self._detector_offset_deg) % 360.0

            # Track raw poll rate here, before the spike filter, so the displayed
            # Hz reflects the true timer rate rather than the acceptance rate.
            now = time.monotonic()
            self._poll_ts_deque.append(now)
            if len(self._poll_ts_deque) >= 2:
                span = self._poll_ts_deque[-1] - self._poll_ts_deque[0]
                if span > 0:
                    hz = (len(self._poll_ts_deque) - 1) / span
                    self.poll_rate_updated.emit(hz)

            # Spike filter: reject frames where either angle jumps too far.
            # After spike_reset_after consecutive rejects the reference is cleared
            # so a bad initial reading cannot permanently lock out all future frames.
            if self._acq_settings.spike_filter_enabled:
                threshold = self._acq_settings.spike_max_delta_deg
                sample_spike = (
                    self._last_sample_angle is not None
                    and _circular_delta(sample_angle, self._last_sample_angle) > threshold
                )
                det_spike = (
                    self._last_det_angle is not None
                    and _circular_delta(detector_angle, self._last_det_angle) > threshold
                )
                if sample_spike or det_spike:
                    self._spike_reject_streak += 1
                    # NOTE: 1 dp log messages below — no matching DisplayFormat
                    # bucket, left hardcoded rather than changing visible precision.
                    if sample_spike:
                        Debug.debug(
                            f"Spike rejected: sample Δ="
                            f"{_circular_delta(sample_angle, self._last_sample_angle):.1f}°"  # type: ignore[arg-type]
                        )
                    else:
                        Debug.debug(
                            f"Spike rejected: detector Δ="
                            f"{_circular_delta(detector_angle, self._last_det_angle):.1f}°"  # type: ignore[arg-type]
                        )
                    if self._spike_reject_streak >= self._spike_reset_after:
                        Debug.info(
                            f"Spike filter: {self._spike_reject_streak} consecutive "
                            "rejects — resetting reference angles"
                        )
                        self._last_sample_angle = None
                        self._last_det_angle = None
                        self._spike_reject_streak = 0
                    return
                self._spike_reject_streak = 0

            self._last_sample_angle = sample_angle
            self._last_det_angle = detector_angle

            # Reset error counter on successful read
            self._error_count = 0

            # Apply rolling circular averaging before emitting so that
            # consumers receive display-ready values.
            self._sample_buffer.append(sample_angle)
            self._det_buffer.append(detector_angle)

            display_sample = (
                circular_mean_deg(self._sample_buffer)
                if self._acq_settings.samp_average_on and self._sample_buffer
                else sample_angle
            )
            display_det = (
                circular_mean_deg(self._det_buffer)
                if self._acq_settings.det_average_on and self._det_buffer
                else detector_angle
            )

            raw_intensity = self._read_raw_adc(detector_angle)
            poll_ts_ms = int(time.monotonic() * 1000)

            # Dark tare: accumulate raw samples of the stage being measured; the offsets apply
            # once the run is complete (it may switch the gain here).
            if self._tare_run is not None and not math.isnan(raw_intensity):
                self._feed_dark_tare(raw_intensity)

            intensity = (
                max(0.0, raw_intensity - self._dark_V)
                if not math.isnan(raw_intensity)
                else raw_intensity
            )
            if not math.isnan(intensity):
                self._intensity_buffer.append(intensity)
                self._raw_voltage_buffer.append(raw_intensity)
                self._intensity_ts_buffer.append(poll_ts_ms)
            display_intensity = (
                sum(self._intensity_buffer) / len(self._intensity_buffer)
                if self._acq_settings.pdtia_average_on and self._intensity_buffer
                else intensity
            )
            self.intensity_updated.emit(display_intensity)
            if not math.isnan(raw_intensity):
                self.calibration_voltage_updated.emit(
                    sum(self._raw_voltage_buffer) / len(self._raw_voltage_buffer)
                    if self._acq_settings.pdtia_average_on and self._raw_voltage_buffer
                    else raw_intensity
                )
            self.angles_updated.emit(display_sample, display_det)

            # Compute optical power. PM400 takes precedence over the PD-TIA
            # calibration path whenever it is connected — its sensor head has
            # physically replaced the photodiode on the detector arm, so a
            # PD-TIA voltage-based figure would be meaningless. See core.detector.
            conv_factor: float | None = None
            power_offset_V = 0.0
            power_W: float | None = None
            detector_source = DETECTOR_PDTIA
            averaged = self._acq_settings.pdtia_average_on and self._intensity_ts_buffer
            window_start_ms = self._intensity_ts_buffer[0] if averaged else poll_ts_ms
            if self._pm400 is not None:
                detector_source = DETECTOR_PM400
                if time.monotonic() - self._pm400_last_ts <= _PM400_STALE_S:
                    power_W = self._pm400_power_W
                    window_start_ms = min(window_start_ms, int(self._pm400_last_ts * 1000))
            elif self._calibration_profile is not None:
                conv_factor = self._calibration_profile.conversion_factor(self._current_pdtia_gain)
                if conv_factor is not None and not math.isnan(raw_intensity):
                    # The profile maps the *raw* voltage to power, including its
                    # per-gain zero-light offset, so the user dark tare does not
                    # enter here (it only shifts the displayed voltage).
                    raw_voltage = (
                        sum(self._raw_voltage_buffer) / len(self._raw_voltage_buffer)
                        if self._acq_settings.pdtia_average_on and self._raw_voltage_buffer
                        else raw_intensity
                    )
                    zero_V = self._calibration_profile.zero_offset_V(self._current_pdtia_gain)
                    power_W = max(0.0, conv_factor * (raw_voltage - zero_V))
                    # Same offset in the tared domain, for consumers that only
                    # have the (tared, clipped) Frame.intensity — see point_power().
                    power_offset_V = zero_V - self._dark_V

            self.power_updated.emit(power_W if power_W is not None else float("nan"))

            frame = Frame(
                ts_ms=poll_ts_ms,
                window_start_ms=window_start_ms,
                sample_angle=display_sample,
                detector_angle=display_det,
                intensity=display_intensity,
                pdtia_gain=self._current_pdtia_gain,
                power_W=power_W,
                conv_factor_W_per_V=conv_factor,
                detector=detector_source,
                power_offset_V=power_offset_V,
            )
            self.frame_ready.emit(frame)
            if self._raw_frame_enabled:
                self._last_frame_seq = (self._last_frame_seq or 0) + 1
                raw = (
                    f"DATA:FRAME seq={self._last_frame_seq},"
                    f"tsMs={frame.ts_ms},"
                    f"angA={export_angle(frame.sample_angle)},"
                    f"angB={export_angle(frame.detector_angle)},"
                    f"adcV={export_intensity(frame.intensity)}"
                )
                self.raw_frame.emit(raw)
            if self._is_measuring and self._journal is not None:
                self._journal.append_frame(frame)

        except Exception as e:
            self._handle_read_error(f"Exception during sensor poll: {e}")

    def _handle_read_error(self, error_msg: str) -> None:
        """Pause polling and schedule a reconnect with exponential backoff.

        First failure is silent (no error_occurred emission) — only the banner
        is notified via retry_connecting. error_occurred is emitted only when
        the error persists or is a new error type (B1 contract).
        """
        is_first_failure = self._error_count == 0
        is_new_error_type = self._last_error_msg is not None and error_msg != self._last_error_msg

        self._error_count += 1
        self._last_error_msg = error_msg
        Debug.error(f"Read error ({self._error_count}/{self._max_errors}): {error_msg}")
        self.poll_timer.stop()
        # The diagnostics query would block the GUI thread on a dead port, and would share
        # the port with the reconnect worker; _on_reconnect_success restarts it.
        self._diag_timer.stop()

        # Emit error_occurred only after the first attempt fails or on a new error type
        if not is_first_failure or is_new_error_type:
            self.error_occurred.emit(error_msg)

        if self._error_count >= self._max_errors:
            Debug.error("Max reconnect attempts exhausted — declaring connection lost")
            if self._journal is not None and self._journal.is_active:
                self._journal.close()
            self.connection_lost.emit()
        else:
            delay_ms = self._backoff_delays_ms[
                min(self._backoff_attempt, len(self._backoff_delays_ms) - 1)
            ]
            self._backoff_attempt += 1
            Debug.info(f"Scheduling reconnect in {delay_ms} ms (attempt {self._backoff_attempt})")
            self._retry_timer.start(delay_ms)
            self.retry_connecting.emit(self._error_count, delay_ms / 1000.0)

    @Slot()
    def _attempt_reconnect(self) -> None:
        """Start a ReconnectWorker to re-establish the serial connection off the main thread."""
        if self._reconnect_aborted:
            Debug.info("Reconnect attempt skipped — aborted by user")
            return

        Debug.info(f"Reconnect attempt {self._error_count}/{self._max_errors}...")

        # Clean up any previous worker that has already finished
        if self._reconnect_worker is not None:
            self._reconnect_worker.deleteLater()

        worker = ReconnectWorker(self.device_manager, parent=self)
        worker.succeeded.connect(self._on_reconnect_success)
        worker.failed.connect(self._on_reconnect_failed)
        # Auto-cleanup: delete QThread object once it finishes
        worker.finished.connect(worker.deleteLater)
        self._reconnect_worker = worker
        worker.start()

    @Slot()
    def _on_reconnect_success(self) -> None:
        """Called on the main thread when ReconnectWorker reports success."""
        aborted = self._reconnect_aborted
        self._reconnect_aborted = False
        self._reconnect_worker = None
        if aborted:
            Debug.info("Reconnect success ignored — user aborted reconnect")
            return
        self._error_count = 0
        self._backoff_attempt = 0
        self._last_error_msg = None
        # Buffers are intentionally preserved — data continuity across gaps.
        # Write a gap marker so consumers can show a discontinuity on plots.
        if self._journal is not None and self._journal.is_active:
            self._journal.append_gap()
        # Reset spike-filter references so the first samples after reconnect
        # are never rejected as bogus spikes (B6).
        self._last_sample_angle = None
        self._last_det_angle = None
        self._spike_reject_streak = 0
        self.poll_timer.start(self.poll_interval)
        self._diag_timer.start(self._diag_interval_ms)
        self.reconnect_succeeded.emit()
        Debug.info("Reconnected successfully")
        if self.device_manager.firmware_restarted:
            # The firmware forgot the encoder zero: the angles are raw again and the
            # host-side detector offset completes a reference frame that is gone.
            self._detector_offset_deg = 0.0
            self.clear_det_buffer()
            self._sample_buffer.clear()
            self.encoder_zero_lost.emit()

    @Slot()
    def _on_reconnect_failed(self) -> None:
        """Called on the main thread when ReconnectWorker reports failure.

        Does NOT re-enter _handle_read_error — manages the backoff directly
        so the status bar is never written for retries (B2 contract).
        """
        aborted = self._reconnect_aborted
        self._reconnect_aborted = False
        self._reconnect_worker = None
        if aborted:
            Debug.info("Reconnect failure ignored — user aborted reconnect")
            return
        self._error_count += 1
        Debug.warning(
            f"Reconnect attempt {self._backoff_attempt} failed "
            f"({self._error_count}/{self._max_errors})"
        )

        if self._error_count >= self._max_errors:
            Debug.error("Max reconnect attempts exhausted — declaring connection lost")
            if self._journal is not None and self._journal.is_active:
                self._journal.close()
            self.connection_lost.emit()
        else:
            # Emit error_occurred only when we're past the first silent attempt (B1)
            if self._backoff_attempt >= 2:
                self.error_occurred.emit(
                    self.config.message(
                        "connection.reconnect_attempt_failed", attempt=self._backoff_attempt
                    )
                )
            delay_ms = self._backoff_delays_ms[
                min(self._backoff_attempt, len(self._backoff_delays_ms) - 1)
            ]
            self._backoff_attempt += 1
            self._retry_timer.start(delay_ms)
            self.retry_connecting.emit(self._error_count, delay_ms / 1000.0)

    # ==================== Diagnostics ====================

    @Slot()
    def _check_diagnostics(self) -> None:
        """Run SYST:DIAG? on both encoders and emit diagnostics_updated.

        The angle-polling timer is paused for the duration of the SCPI
        exchange so that serial commands do not interleave.
        """
        was_polling = self.poll_timer.isActive()
        if was_polling:
            self.poll_timer.stop()

        try:
            result = self.device_manager.read_diagnostics_both()
        finally:
            if was_polling:
                self.poll_timer.start(self.poll_interval)

        if result is None:
            return  # not connected — nothing to report

        a_ok, a_desc = _evaluate_encoder(result[0], "Enc A", self.config)
        b_ok, b_desc = _evaluate_encoder(result[1], "Enc B", self.config)
        self.diagnostics_updated.emit(a_ok, a_desc, b_ok, b_desc)
        if not a_ok or not b_ok:
            Debug.warning(f"Sensor diagnostics: {a_desc} | {b_desc}")
        else:
            Debug.debug(f"Sensor diagnostics OK: {a_desc} | {b_desc}")

    # ==================== Journal Helpers ====================

    def _start_journal(self) -> None:
        """Create and start a new session journal for the current measurement."""
        firmware = self.device_manager.get_firmware_version()
        config = self.device_manager.get_desired_state().as_config_snapshot()
        self._journal = SessionJournal(
            firmware_version=firmware, config_snapshot=config, base=self._journal_base
        )
        try:
            self._journal.start()
        except OSError as e:
            Debug.error(f"Failed to start session journal: {e}")
            self._journal = None

    # ==================== Cleanup ====================

    def cleanup(self) -> None:
        """Clean up resources."""
        self.stop_continuous_reading()
        self.clear_pm400()

        if self._reconnect_worker is not None and self._reconnect_worker.isRunning():
            self._reconnect_worker.quit()
            self._reconnect_worker.wait(3000)

        if self._is_measuring:
            self.stop_measurement()
        elif self._journal is not None and self._journal.is_active:
            self._journal.close()

        Debug.debug("Data controller cleaned up")
