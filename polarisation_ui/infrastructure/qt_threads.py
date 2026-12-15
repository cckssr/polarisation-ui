"""Qt worker threads for infrastructure-layer blocking operations.

Qt is allowed in this module only. All other infrastructure modules must remain
free of PySide6 imports.
"""

import dataclasses
import math
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QThread, Signal

from polarisation_ui.core.auto_calibration_settings import (
    AutoCalibrationParams,
    build_angle_grid,
    build_power_grid,
    positions_for_target_powers,
)
from polarisation_ui.core.detector import DETECTOR_PM400
from polarisation_ui.core.detector_crosscheck import (
    DetectorComparisonPoint,
    evaluate_detector_comparison,
)
from polarisation_ui.core.exceptions import (
    ActuatorError,
    KDC101Error,
    PM400Error,
    SpectrometerError,
)
from polarisation_ui.core.gain_crosscheck import (
    GainCrossCheckLevel,
    evaluate_gain_crosscheck,
)
from polarisation_ui.core.nd_filter import analyse_nd_scan, power_at_position
from polarisation_ui.core.nd_linearity import BACKWARD, FORWARD, NDLinearityScan
from polarisation_ui.core.power_calibration import GainCalibration, PowerCalibrationProfile
from polarisation_ui.core.spectrometer import DarkPolicy, DarkSpectrum
from polarisation_ui.core.utils import interp_monotonic, linear_angle_grid
from polarisation_ui.infrastructure.config import default_config
from polarisation_ui.infrastructure.device_manager import GoniometerDeviceManager
from polarisation_ui.infrastructure.logging import Debug
from polarisation_ui.infrastructure.spectro_engine import (
    AnalyserStage,
    ScanPlan,
    SpectroEngine,
    SpectroSettings,
)

if TYPE_CHECKING:
    from polarisation_ui.core.models import Frame
    from polarisation_ui.infrastructure.devices.intensity_actuator import IntensityActuator
    from polarisation_ui.infrastructure.devices.kdc101_polariser import KDC101Polariser
    from polarisation_ui.infrastructure.devices.nd_stepper import NDStepperStage
    from polarisation_ui.infrastructure.devices.pm400 import PM400PowerMeter


_SENSOR_INFO_KEYS = (
    "name",
    "serial",
    "calibration_message",
    "type",
    "subtype",
    "flags",
)


def _msg(key: str, **fmt: object) -> str:
    """German worker text (``log`` / ``failed`` signals) from ``messages.workers.<key>``."""
    return default_config().message(f"workers.{key}", **fmt)


def _actuator_name(actuator: "IntensityActuator") -> str:
    """Display name of an intensity actuator, by its ``kind``."""
    return _msg(f"actuator_{actuator.kind}")


def _parse_sensor_info(raw: list) -> dict:
    """Convert the flat PM400 sensor_info list to a labelled dict."""
    return {
        key: str(raw[i]).strip() if i < len(raw) else "" for i, key in enumerate(_SENSOR_INFO_KEYS)
    }


class ReconnectWorker(QThread):
    """Off-main-thread reconnection worker.

    Calls ``device_manager.reconnect_encoders()`` (which contains blocking
    ``sleep()`` calls) on a dedicated QThread so the Qt event loop — and the
    UI — stay responsive during every backoff window.

    Signals are delivered to the main thread via Qt's automatic queued-connection
    mechanism because the receiver objects live on the main thread.
    """

    succeeded = Signal()
    failed = Signal()

    def __init__(
        self,
        device_manager: GoniometerDeviceManager,
        parent=None,
    ) -> None:
        """Store the device manager whose reconnect_encoders() this worker will call."""
        super().__init__(parent)
        self._device_manager = device_manager

    def run(self) -> None:
        """Attempt one reconnect and emit succeeded or failed."""
        Debug.info("ReconnectWorker: attempting reconnect on worker thread")
        try:
            success = self._device_manager.reconnect_encoders()
        except Exception as exc:
            Debug.error(f"ReconnectWorker: exception during reconnect: {exc}")
            self.failed.emit()
            return

        if success:
            Debug.info("ReconnectWorker: reconnect succeeded")
            self.succeeded.emit()
        else:
            Debug.info("ReconnectWorker: reconnect failed")
            self.failed.emit()


class AutoPowerCalibrationWorker(QThread):
    """Off-main-thread worker that runs a full automated power calibration sweep.

    The caller is responsible for pausing DataController polling before
    calling ``start()`` and for resuming it after ``completed`` or ``failed``
    is emitted.  This worker interacts directly with *device_manager* for
    PDTIA gain and ADC reads; no QTimer involvement here.

    Signals are delivered to the main thread via Qt's queued-connection
    mechanism because the receiver objects live on the main thread.
    """

    gain_started = Signal(int)
    point_recorded = Signal(
        int, float, float, float
    )  # gain, angle_deg, detector_voltage, pm_power_W
    progress = Signal(int, int)
    completed = Signal(object)  # PowerCalibrationProfile
    failed = Signal(str)
    log = Signal(str)

    def __init__(
        self,
        device_manager: "GoniometerDeviceManager",
        actuator: "IntensityActuator",
        pm: "PM400PowerMeter",
        params: AutoCalibrationParams,
        parent=None,
    ) -> None:
        """Store the devices and sweep parameters this worker will drive.

        *actuator* is whatever varies beam intensity — a ``PolariserActuator``
        or ``NDFilterActuator`` (see infrastructure/devices/intensity_actuator.py).
        It is fully configured by the caller (e.g. already carries the
        polariser's max-transmission angle offset), so this worker only ever
        calls ``actuator.home()`` / ``actuator.move_to(level)``.
        """
        super().__init__(parent)
        self._device_manager = device_manager
        self._actuator = actuator
        self._pm = pm
        self._params = params
        self._abort: bool = False

    def abort(self) -> None:
        """Request a clean stop.  The worker will emit ``failed`` with an abort message."""
        self._abort = True

    def run(self) -> None:
        """Run the full calibration sweep, catching and reporting unexpected errors."""
        Debug.info("AutoPowerCalibrationWorker: starting sweep")
        try:
            self._run_sweep()
        except Exception as exc:
            Debug.error(f"AutoPowerCalibrationWorker: unexpected error: {exc}", exc_info=True)
            self.failed.emit(str(exc))

    def _run_sweep(self) -> None:
        p = self._params

        from_curve = p.intensity_source == "nd_filter" and p.power_from_nd_curve
        sensor_meta: dict = {}
        if from_curve:
            self.log.emit(_msg("nd_curve_power"))
        else:
            # Configure PM400 for this run
            self.log.emit(
                _msg(
                    "pm400_settings",
                    wavelength=p.wavelength_nm,
                    attenuation=p.beamsplitter_attenuation_dB,
                )
            )
            try:
                self._pm.set_wavelength_nm(p.wavelength_nm)
                self._pm.set_attenuation_dB(p.beamsplitter_attenuation_dB)
                self._pm.set_averaging(p.pm_averaging)
            except PM400Error as exc:
                self.failed.emit(_msg("pm400_config_failed", error=exc))
                return

            # Collect sensor identification for metadata
            raw_sensor = self._pm.sensor_info()
            sensor_meta = _parse_sensor_info(raw_sensor)
        if sensor_meta:
            self.log.emit(
                _msg(
                    "pm400_sensor",
                    name=sensor_meta.get("name", "?"),
                    serial=sensor_meta.get("serial", "?"),
                    sensor_type=sensor_meta.get("type", "?"),
                )
            )

        # Home the intensity actuator
        self.log.emit(_msg("actuator_homing", actuator=_actuator_name(self._actuator)))
        try:
            self._actuator.home()
        except ActuatorError as exc:
            self.failed.emit(
                _msg("actuator_homing_failed", actuator=_actuator_name(self._actuator), error=exc)
            )
            return

        profile = PowerCalibrationProfile(
            name=p.profile_name,
            wavelength_nm=p.wavelength_nm,
            beamsplitter_attenuation_dB=p.beamsplitter_attenuation_dB,
            adc_saturation_threshold_V=p.adc_saturation_threshold_V,
            sensor=sensor_meta,
        )

        sat_threshold = p.adc_saturation_threshold_V
        self.log.emit(_msg("saturation_threshold", threshold=sat_threshold))

        if p.intensity_source == "nd_filter":
            recorded_levels = self._run_sweep_nd(profile, sat_threshold)
        else:
            recorded_levels = self._run_sweep_polariser(profile, sat_threshold)
        if recorded_levels is None:
            return  # failed/aborted — the signal has already been emitted

        intensity_meta = self._actuator.metadata()
        intensity_meta["grid"] = {
            "mode": p.power_grid_mode if p.intensity_source == "nd_filter" else p.grid_mode,
            "n": p.n_points,
            "tolerance_pct": p.power_tolerance_pct,
            "max_refine_steps": p.max_refine_steps,
            "return_pass": p.return_pass,
        }
        intensity_meta["levels"] = recorded_levels
        intensity_meta["power_source"] = "nd_curve" if from_curve else "pm400"
        profile.intensity_control = intensity_meta

        self.log.emit(_msg("sweep_complete"))
        self.completed.emit(profile)

    def _run_sweep_polariser(
        self, profile: PowerCalibrationProfile, sat_threshold: float
    ) -> "list[list[float]] | None":
        """Run the Malus-law (rotating-polariser) sweep.

        Returns the recorded ``[angle, power_W]`` levels for the first
        selected gain, or None if the sweep failed/aborted (the
        corresponding signal has been emitted).
        """
        p = self._params
        angles = build_angle_grid(p)
        total = len(angles) * len(p.selected_gains) * (2 if p.return_pass else 1)
        done = 0
        recorded_levels: list[list[float]] = []

        for gain in p.selected_gains:
            if self._abort:
                self.failed.emit(_msg("aborted"))
                return None

            self.gain_started.emit(gain)
            self.log.emit(_msg("gain_start_angles", gain=gain, count=len(angles)))

            ok = self._device_manager.set_pdtia_gain(gain - 1)  # firmware is 0-based
            if not ok:
                self.failed.emit(_msg("gain_set_failed", gain=gain))
                return None
            time.sleep(p.gain_settle_s)

            # Mutable per-gain angle list: allows tail redistribution after
            # the first non-saturated point when the sweep starts in saturation.
            gain_angles: list[float] = list(angles)
            visited: list[tuple[float, float | None]] = []
            first_valid_found = False
            idx = 0
            while idx < len(gain_angles):
                if self._abort:
                    self.failed.emit(_msg("aborted"))
                    return None

                angle = gain_angles[idx]

                try:
                    self._actuator.move_to(angle)
                except ActuatorError as exc:
                    self.failed.emit(
                        _msg(
                            "actuator_move_failed",
                            actuator=_actuator_name(self._actuator),
                            error=exc,
                        )
                    )
                    return None

                time.sleep(p.point_settle_s)

                voltage_mean = self._average_adc_voltage(p.detector_samples)
                if voltage_mean is None:
                    self.log.emit(_msg("no_adc_readings", angle=angle))
                    done += 1
                    self.progress.emit(done, total)
                    idx += 1
                    continue

                # Saturation guard — skip PM400 read and don't record the point
                if voltage_mean >= sat_threshold:
                    profile.gains[gain].n_saturated_skipped += 1
                    self.log.emit(
                        _msg(
                            "saturated_point",
                            angle=angle,
                            voltage=voltage_mean,
                            threshold=sat_threshold,
                        )
                    )
                    done += 1
                    self.progress.emit(done, total)
                    idx += 1
                    continue

                # First valid point after a saturated prefix: rebuild the full
                # p.n_points grid from this angle to angle_end so the usable
                # range is sampled at the originally requested density.
                # Example: 30 steps over 0–90°, first 10 saturated → rebuild
                # 30 steps over 30–90°, giving 2° spacing instead of 3°.
                if not first_valid_found and profile.gains[gain].n_saturated_skipped > 0:
                    sub = dataclasses.replace(
                        p,
                        angle_start_deg=angle,
                        angle_end_deg=p.angle_end_deg,
                    )
                    new_grid = build_angle_grid(sub)  # p.n_points points from `angle`
                    gain_angles[idx + 1 :] = new_grid[1:]
                    # Tail grew by idx entries; keep progress denominator consistent.
                    total += idx
                    self.log.emit(
                        _msg(
                            "grid_recalculated", count=p.n_points, start=angle, end=p.angle_end_deg
                        )
                    )
                first_valid_found = True

                try:
                    power_W = self._pm.read_power_W()
                except PM400Error as exc:
                    self.failed.emit(_msg("pm400_read_failed", error=exc))
                    return None

                profile.gains[gain].add_point(voltage_mean, power_W)
                if gain == p.selected_gains[0]:
                    recorded_levels.append([angle, power_W])
                visited.append((angle, None))
                done += 1
                self.point_recorded.emit(gain, angle, voltage_mean, power_W)
                self.progress.emit(done, total)
                self.log.emit(f"  θ={angle:.1f}° | V={voltage_mean:.6f} V | P={power_W:.3e} W")
                idx += 1

            if p.return_pass:
                outcome = self._run_return_pass(
                    profile,
                    gain,
                    visited,
                    sat_threshold,
                    done,
                    len(angles),
                    self._gains_left_after(gain),
                )
                if outcome is None:
                    return None
                done, total = outcome

            n_sat = profile.gains[gain].n_saturated_skipped
            n_rec = len(profile.gains[gain].points)
            if n_sat:
                self.log.emit(_msg("gain_summary", gain=gain, recorded=n_rec, skipped=n_sat))

        return recorded_levels

    def _gains_left_after(self, gain: int) -> int:
        """Number of selected gain stages still to run after *gain*."""
        gains = self._params.selected_gains
        return len(gains) - gains.index(gain) - 1

    def _run_return_pass(
        self,
        profile: PowerCalibrationProfile,
        gain: int,
        visited: "list[tuple[float, float | None]]",
        sat_threshold: float,
        done: int,
        nominal_points: int,
        gains_left: int,
    ) -> "tuple[int, int] | None":
        """Re-measure *visited* positions in reverse order for *gain*.

        *visited* holds ``(position, curve_power)`` of every point recorded in
        the forward pass; ``curve_power`` is ``None`` when the PM400 is read.
        The positions are not refined again — the point of the pass is to see
        whether the same position gives the same reading when approached from
        the other side. Returns the updated ``(done, total)`` for the progress
        bar, or None if the sweep failed/aborted (signal already emitted).
        """
        p = self._params
        cal = profile.gains[gain]
        n_forward = len(cal.points)
        points = list(reversed(visited))
        total = done + len(points) + gains_left * nominal_points * 2
        self.log.emit(_msg("return_pass", gain=gain, count=len(points)))

        for position, curve_power in points:
            if self._abort:
                self.failed.emit(_msg("aborted"))
                return None
            try:
                self._actuator.move_to(position)
            except ActuatorError as exc:
                self.failed.emit(
                    _msg("actuator_move_failed", actuator=_actuator_name(self._actuator), error=exc)
                )
                return None
            time.sleep(p.point_settle_s)

            voltage_mean = self._average_adc_voltage(p.detector_samples)
            if voltage_mean is None or voltage_mean >= sat_threshold:
                if voltage_mean is not None:
                    cal.n_saturated_skipped += 1
                self.log.emit(_msg("return_point_skipped", angle=position))
                done += 1
                self.progress.emit(done, total)
                continue

            if curve_power is not None:
                power_W = curve_power
            else:
                try:
                    power_W = self._pm.read_power_W()
                except PM400Error as exc:
                    self.failed.emit(_msg("pm400_read_failed", error=exc))
                    return None

            cal.add_point(voltage_mean, power_W)
            done += 1
            self.point_recorded.emit(gain, position, voltage_mean, power_W)
            self.progress.emit(done, total)
            self.log.emit(f"  ← θ={position:.2f}° | V={voltage_mean:.6f} V | P={power_W:.3e} W")

        # Compare the fitted slopes of both passes (same fit as the profile uses); a mean of
        # the per-point P/V ratios would be biased by the low-voltage points.
        forward = GainCalibration(gain, cal.points[:n_forward]).conversion_factor_W_per_V()
        backward = GainCalibration(gain, cal.points[n_forward:]).conversion_factor_W_per_V()
        if forward and backward:
            self.log.emit(
                _msg(
                    "return_pass_slope",
                    gain=gain,
                    forward=forward,
                    backward=backward,
                    deviation=100.0 * (backward - forward) / forward,
                )
            )
        return done, total

    def _run_sweep_nd(
        self, profile: PowerCalibrationProfile, sat_threshold: float
    ) -> "list[list[float]] | None":
        """Run the ND-filter (power-domain) sweep.

        Returns the recorded ``[angle_deg, power_W]`` levels for the first
        selected gain, or None if the sweep failed/aborted (the
        corresponding signal has been emitted).
        """
        p = self._params
        scan = p.nd_scan_points
        powers_in_scan = [power for _, power in scan]
        p_hi = max(powers_in_scan)
        p_lo = min(powers_in_scan)

        targets = build_power_grid(p_hi, p_lo, p.n_points, p.power_grid_mode)
        positions = positions_for_target_powers(targets, scan)
        total = len(targets) * len(p.selected_gains) * (2 if p.return_pass else 1)
        done = 0
        recorded_levels: list[list[float]] = []

        for gain in p.selected_gains:
            if self._abort:
                self.failed.emit(_msg("aborted"))
                return None

            self.gain_started.emit(gain)
            self.log.emit(_msg("gain_start_targets", gain=gain, count=len(targets)))

            ok = self._device_manager.set_pdtia_gain(gain - 1)  # firmware is 0-based
            if not ok:
                self.failed.emit(_msg("gain_set_failed", gain=gain))
                return None
            time.sleep(p.gain_settle_s)

            # Mutable per-gain lists: allow tail redistribution after the
            # first non-saturated point when the sweep starts in saturation.
            gain_targets: list[float] = list(targets)
            gain_positions: list[float] = list(positions)
            visited: list[tuple[float, float | None]] = []
            first_valid_found = False
            idx = 0
            while idx < len(gain_targets):
                if self._abort:
                    self.failed.emit(_msg("aborted"))
                    return None

                target = gain_targets[idx]
                position = gain_positions[idx]

                try:
                    self._actuator.move_to(position)
                except ActuatorError as exc:
                    self.failed.emit(
                        _msg(
                            "actuator_move_failed",
                            actuator=_actuator_name(self._actuator),
                            error=exc,
                        )
                    )
                    return None
                time.sleep(p.point_settle_s)

                if p.power_from_nd_curve:
                    # The position was obtained by inverting the curve for this
                    # target, so the curve says the power here *is* the target.
                    achieved_power = target
                else:
                    try:
                        achieved_power = self._pm.read_power_W()
                    except PM400Error as exc:
                        self.failed.emit(_msg("pm400_read_failed", error=exc))
                        return None

                    position, achieved_power = self._refine_to_target(
                        target, position, achieved_power, scan
                    )

                voltage_mean = self._average_adc_voltage(p.detector_samples)
                if voltage_mean is None:
                    self.log.emit(_msg("no_adc_readings", angle=position))
                    done += 1
                    self.progress.emit(done, total)
                    idx += 1
                    continue

                # Saturation guard — don't record the point
                if voltage_mean >= sat_threshold:
                    profile.gains[gain].n_saturated_skipped += 1
                    self.log.emit(
                        _msg(
                            "saturated_point",
                            angle=position,
                            voltage=voltage_mean,
                            threshold=sat_threshold,
                        )
                    )
                    done += 1
                    self.progress.emit(done, total)
                    idx += 1
                    continue

                # First valid point after a saturated prefix: rebuild the
                # remaining target-power grid from the achieved power down to
                # the originally requested lowest power, at the requested
                # density — the power-domain equivalent of the angle regrid.
                if not first_valid_found and profile.gains[gain].n_saturated_skipped > 0:
                    new_targets = build_power_grid(
                        achieved_power, targets[-1], p.n_points, p.power_grid_mode
                    )
                    new_positions = positions_for_target_powers(new_targets, scan)
                    gain_targets[idx + 1 :] = new_targets[1:]
                    gain_positions[idx + 1 :] = new_positions[1:]
                    total += idx
                    self.log.emit(
                        _msg(
                            "target_grid_recalculated",
                            count=p.n_points,
                            start=achieved_power,
                            end=targets[-1],
                        )
                    )
                first_valid_found = True

                profile.gains[gain].add_point(voltage_mean, achieved_power)
                if gain == p.selected_gains[0]:
                    recorded_levels.append([position, achieved_power])
                visited.append((position, achieved_power if p.power_from_nd_curve else None))
                done += 1
                self.point_recorded.emit(gain, position, voltage_mean, achieved_power)
                self.progress.emit(done, total)
                source = (
                    _msg("power_source_nd_curve")
                    if p.power_from_nd_curve
                    else _msg("power_source_target", target=target)
                )
                self.log.emit(
                    f"  θ={position:.2f}° | V={voltage_mean:.6f} V | "
                    f"P={achieved_power:.3e} W {source}"
                )
                idx += 1

            if p.return_pass:
                outcome = self._run_return_pass(
                    profile,
                    gain,
                    visited,
                    sat_threshold,
                    done,
                    len(targets),
                    self._gains_left_after(gain),
                )
                if outcome is None:
                    return None
                done, total = outcome

            n_sat = profile.gains[gain].n_saturated_skipped
            n_rec = len(profile.gains[gain].points)
            if n_sat:
                self.log.emit(_msg("gain_summary", gain=gain, recorded=n_rec, skipped=n_sat))

        return recorded_levels

    def _refine_to_target(
        self,
        target_W: float,
        position: float,
        achieved_power: float,
        scan: "tuple[tuple[float, float], ...]",
    ) -> "tuple[float, float]":
        """Bisect the ND position within its calibrated-scan bracket to reach *target_W*.

        Returns ``(position, achieved_power)`` after up to
        ``params.max_refine_steps`` additional moves — the position/power
        pair actually achieved, whether or not it landed within tolerance
        (the caller records what was actually measured, not the target).
        """
        p = self._params
        if target_W <= 0:
            return position, achieved_power
        tolerance = p.power_tolerance_pct / 100.0
        if abs(achieved_power - target_W) / target_W <= tolerance:
            return position, achieved_power

        lo_pos, hi_pos = _power_bracket(target_W, scan)
        for _ in range(p.max_refine_steps):
            if abs(achieved_power - target_W) / target_W <= tolerance:
                break
            mid = (lo_pos + hi_pos) / 2.0
            try:
                self._actuator.move_to(mid)
            except ActuatorError:
                break  # keep the last good reading rather than failing the whole sweep
            time.sleep(p.point_settle_s)
            try:
                achieved_power = self._pm.read_power_W()
            except PM400Error:
                break
            position = mid
            if achieved_power > target_W:
                lo_pos = mid  # too bright — the target sits further along (lower power)
            else:
                hi_pos = mid
        return position, achieved_power

    def _average_adc_voltage(self, n_samples: int) -> float | None:
        """Return the mean of up to *n_samples* ADC voltage reads, or None if all failed."""
        voltages: list[float] = []
        for _ in range(n_samples):
            v = self._device_manager.read_adc_voltage()
            if v is not None:
                voltages.append(v)
        if not voltages:
            return None
        return sum(voltages) / len(voltages)


def _power_bracket(target_W: float, scan: "tuple[tuple[float, float], ...]") -> tuple[float, float]:
    """Return ``(pos_high_power, pos_low_power)`` bracketing *target_W* in *scan*.

    *scan* is a raw ``(position_deg, power_W)`` scan. Positions are returned
    ordered so the first element's power is >= *target_W* >= the second's,
    matching the sweep's assumption that power decreases as position
    increases. Falls back to clamping at whichever end is closest when
    *target_W* is outside the scanned power range.
    """
    ordered = sorted(scan, key=lambda pt: pt[1], reverse=True)  # descending power
    positions = [x for x, _ in ordered]
    powers = [pw for _, pw in ordered]
    if target_W >= powers[0]:
        return positions[0], positions[0]
    if target_W <= powers[-1]:
        return positions[-1], positions[-1]
    for i in range(len(powers) - 1):
        if powers[i] >= target_W >= powers[i + 1]:
            return positions[i], positions[i + 1]
    return positions[-1], positions[-1]


class AlignPolariserWorker(QThread):
    """Off-main-thread worker to find the physical angle of maximum transmission.

    The result (``angle_max_deg``) is the stage position where the mounted
    polariser is parallel to the reference analyser — i.e. the physical angle
    that corresponds to logical 0°.  Store it in
    ``AutoCalibrationConnectionSettings.angle_offset_deg`` and pass it to
    ``AutoCalibrationParams`` so subsequent sweeps are referenced correctly.

    Signals are delivered to the main thread via Qt's queued-connection
    mechanism.
    """

    point_scanned = Signal(float, float)  # (angle_deg, power_W)
    progress = Signal(int, int)  # (done, total)
    completed = Signal(float)  # angle_max_deg
    failed = Signal(str)
    log = Signal(str)

    def __init__(
        self,
        kdc: "KDC101Polariser",
        pm: "PM400PowerMeter",
        start_deg: float,
        end_deg: float,
        n_points: int,
        settle_s: float,
        parent=None,
    ) -> None:
        """Store the devices and scan parameters this worker will drive."""
        super().__init__(parent)
        self._kdc = kdc
        self._pm = pm
        self._start = start_deg
        self._end = end_deg
        self._n_points = max(n_points, 3)
        self._settle = settle_s
        self._abort: bool = False

    def abort(self) -> None:
        """Request a clean stop."""
        self._abort = True

    def run(self) -> None:
        """Run the alignment scan, catching and reporting unexpected errors."""
        Debug.info("AlignPolariserWorker: starting alignment scan")
        try:
            self._run_scan()
        except Exception as exc:
            Debug.error(f"AlignPolariserWorker: unexpected error: {exc}", exc_info=True)
            self.failed.emit(str(exc))

    def _run_scan(self) -> None:
        n = self._n_points
        angles = linear_angle_grid(self._start, self._end, n)
        step = (self._end - self._start) / (n - 1) if n > 1 else 0.0

        self.log.emit(_msg("align_scan", start=self._start, end=self._end, count=n, step=step))

        scan: list[tuple[float, float]] = []  # (angle_deg, power_W)

        for i, angle in enumerate(angles):
            if self._abort:
                self.failed.emit(_msg("aborted"))
                return

            try:
                self._kdc.move_to(angle)
            except KDC101Error as exc:
                self.failed.emit(_msg("kdc_move_failed", error=exc))
                return

            time.sleep(self._settle)

            try:
                power = self._pm.read_power_W()
            except PM400Error as exc:
                self.failed.emit(_msg("pm400_read_failed", error=exc))
                return

            scan.append((angle, power))
            self.point_scanned.emit(angle, power)
            self.progress.emit(i + 1, n)
            self.log.emit(f"  θ={angle:.1f}° | P={power:.3e} W")

        # Find the angle at peak power
        max_idx = max(range(len(scan)), key=lambda k: scan[k][1])
        angle_max, power_max = scan[max_idx]
        self.log.emit(_msg("align_maximum", angle=angle_max, power=power_max))
        self.completed.emit(angle_max)


class NDRangeScanWorker(QThread):
    """Off-main-thread worker that scans the ND-filter stage across its travel.

    Reports (position_deg, power_W) pairs so
    ``core.nd_filter.analyse_nd_scan`` can derive the calibrated clear/dark
    end positions used as the ND stage's usable range.

    Signals are delivered to the main thread via Qt's queued-connection
    mechanism.
    """

    point_scanned = Signal(float, float)  # (position_deg, power_W)
    progress = Signal(int, int)  # (done, total)
    completed = Signal(object)  # NDFilterRange
    failed = Signal(str)
    log = Signal(str)

    def __init__(
        self,
        nd: "NDStepperStage",
        pm: "PM400PowerMeter",
        start_deg: float,
        end_deg: float,
        n_points: int,
        settle_s: float,
        dark_floor_W: float | None = None,
        plateau_frac: float = 0.01,
        samples_per_point: int = 1,
        parent=None,
    ) -> None:
        """Store the devices and scan parameters this worker will drive."""
        super().__init__(parent)
        self._nd = nd
        self._pm = pm
        self._start = start_deg
        self._end = end_deg
        self._n_points = max(n_points, 3)
        self._settle = settle_s
        self._dark_floor_W = dark_floor_W
        self._plateau_frac = plateau_frac
        self._samples = max(samples_per_point, 1)
        self._abort: bool = False

    def abort(self) -> None:
        """Request a clean stop."""
        self._abort = True

    def run(self) -> None:
        """Run the range scan, catching and reporting unexpected errors."""
        Debug.info("NDRangeScanWorker: starting range scan")
        try:
            self._run_scan()
        except Exception as exc:
            Debug.error(f"NDRangeScanWorker: unexpected error: {exc}", exc_info=True)
            self.failed.emit(str(exc))

    def _run_scan(self) -> None:
        n = self._n_points
        positions = linear_angle_grid(self._start, self._end, n)

        self.log.emit(
            _msg("nd_range_scan", start=self._start, end=self._end, count=n, samples=self._samples)
        )

        scan: list[tuple[float, float]] = []

        for i, pos in enumerate(positions):
            if self._abort:
                self.failed.emit(_msg("aborted"))
                return

            try:
                self._nd.move_to_deg(pos)
            except ActuatorError as exc:
                self.failed.emit(_msg("nd_move_failed", error=exc))
                return

            time.sleep(self._settle)

            try:
                power = sum(self._pm.read_power_W() for _ in range(self._samples)) / self._samples
            except PM400Error as exc:
                self.failed.emit(_msg("pm400_read_failed", error=exc))
                return

            scan.append((pos, power))
            self.point_scanned.emit(pos, power)
            self.progress.emit(i + 1, n)
            self.log.emit(f"  θ={pos:.2f}° | P={power:.3e} W")

        try:
            result = analyse_nd_scan(
                scan, plateau_frac=self._plateau_frac, dark_floor_W=self._dark_floor_W
            )
        except ValueError as exc:
            self.failed.emit(str(exc))
            return

        if not result.monotonic:
            self.log.emit(_msg("nd_not_monotonic"))
        self.log.emit(
            _msg(
                "nd_range_result",
                clear=result.pos_clear_deg,
                power_clear=result.power_clear_W,
                dark=result.pos_dark_deg,
                power_dark=result.power_dark_W,
                range_db=result.dynamic_range_dB,
            )
        )
        self.completed.emit(result)


class NDLinearityScanWorker(QThread):
    """Off-main-thread worker that runs several ND-wheel scans back to back.

    Each scan visits the same ``n_points`` angles between *start_deg* and
    *end_deg*; with *alternate* every second scan runs in the opposite
    direction so that backlash / hysteresis shows up as a forward-vs-backward
    offset. Completed scans are delivered one by one via ``scan_finished`` —
    an abort therefore keeps everything measured so far.

    Signals are delivered to the main thread via Qt's queued-connection
    mechanism.
    """

    scan_started = Signal(int, str)  # (scan index, direction)
    point_scanned = Signal(int, float, float)  # (scan index, position_deg, power_W)
    scan_finished = Signal(object)  # NDLinearityScan
    progress = Signal(int, int)  # (points done, points total over all scans)
    completed = Signal(object)  # list[NDLinearityScan] — all scans of this run
    failed = Signal(str)
    log = Signal(str)

    def __init__(
        self,
        nd: "NDStepperStage",
        pm: "PM400PowerMeter",
        start_deg: float,
        end_deg: float,
        n_points: int,
        settle_s: float,
        n_scans: int = 3,
        alternate: bool = True,
        samples_per_point: int = 1,
        first_index: int = 0,
        parent=None,
    ) -> None:
        """Store the devices and scan parameters this worker will drive."""
        super().__init__(parent)
        self._nd = nd
        self._pm = pm
        self._start = start_deg
        self._end = end_deg
        self._n_points = max(n_points, 3)
        self._settle = settle_s
        self._n_scans = max(n_scans, 1)
        self._alternate = alternate
        self._samples = max(samples_per_point, 1)
        self._first_index = first_index
        self._abort: bool = False

    def abort(self) -> None:
        """Request a clean stop (completed scans are kept)."""
        self._abort = True

    def run(self) -> None:
        """Run all scans, catching and reporting unexpected errors."""
        Debug.info("NDLinearityScanWorker: starting linearity scans")
        try:
            self._run_scans()
        except Exception as exc:
            Debug.error(f"NDLinearityScanWorker: unexpected error: {exc}", exc_info=True)
            self.failed.emit(str(exc))

    def _read_power(self) -> float:
        """Return the mean of ``samples_per_point`` power readings."""
        return sum(self._pm.read_power_W() for _ in range(self._samples)) / self._samples

    def _run_scans(self) -> None:
        grid = linear_angle_grid(self._start, self._end, self._n_points)
        total = self._n_scans * self._n_points
        done = 0
        completed: list[NDLinearityScan] = []
        self.log.emit(
            _msg(
                "nd_linearity_scan",
                scans=self._n_scans,
                start=self._start,
                end=self._end,
                count=self._n_points,
                samples=self._samples,
            )
        )

        for k in range(self._n_scans):
            backward = self._alternate and k % 2 == 1
            direction = BACKWARD if backward else FORWARD
            index = self._first_index + k
            positions = list(reversed(grid)) if backward else grid
            self.scan_started.emit(index, direction)
            self.log.emit(
                _msg(
                    "nd_linearity_pass",
                    index=index + 1,
                    direction=_msg("direction_backward" if backward else "direction_forward"),
                )
            )

            scan: list[tuple[float, float]] = []
            for pos in positions:
                if self._abort:
                    self.failed.emit(_msg("aborted"))
                    return
                try:
                    self._nd.move_to_deg(pos)
                except ActuatorError as exc:
                    self.failed.emit(_msg("nd_move_failed", error=exc))
                    return
                time.sleep(self._settle)
                try:
                    power = self._read_power()
                except PM400Error as exc:
                    self.failed.emit(_msg("pm400_read_failed", error=exc))
                    return
                scan.append((pos, power))
                done += 1
                self.point_scanned.emit(index, pos, power)
                self.progress.emit(done, total)

            result = NDLinearityScan(index=index, direction=direction, points=tuple(scan))
            completed.append(result)
            self.scan_finished.emit(result)

        self.completed.emit(completed)


class DetectorCrossCheckWorker(QThread):
    """Off-main-thread worker that cross-checks two PM400s across the ND range.

    Drives the ND stage across its calibrated ``[pos_clear_deg, pos_dark_deg]``
    range and records simultaneous readings from two power meters, so
    ``core.detector_crosscheck.evaluate_detector_comparison`` can verify they
    agree before one of them is trusted as the beamsplitter-arm reference for
    PD-TIA calibration.

    Signals are delivered to the main thread via Qt's queued-connection
    mechanism.
    """

    point_recorded = Signal(float, float, float)  # (position_deg, power_a_W, power_b_W)
    progress = Signal(int, int)  # (done, total)
    completed = Signal(object)  # DetectorComparisonResult
    failed = Signal(str)
    log = Signal(str)

    def __init__(
        self,
        nd: "NDStepperStage",
        pm_a: "PM400PowerMeter",
        pm_b: "PM400PowerMeter",
        pos_clear_deg: float,
        pos_dark_deg: float,
        n_points: int,
        settle_s: float,
        tolerance_pct: float = 5.0,
        parent=None,
    ) -> None:
        """Store the devices and scan parameters this worker will drive."""
        super().__init__(parent)
        self._nd = nd
        self._pm_a = pm_a
        self._pm_b = pm_b
        self._pos_clear = pos_clear_deg
        self._pos_dark = pos_dark_deg
        self._n_points = max(n_points, 3)
        self._settle = settle_s
        self._tolerance_pct = tolerance_pct
        self._abort: bool = False

    def abort(self) -> None:
        """Request a clean stop."""
        self._abort = True

    def run(self) -> None:
        """Run the cross-check sweep, catching and reporting unexpected errors."""
        Debug.info("DetectorCrossCheckWorker: starting cross-check")
        try:
            self._run_check()
        except Exception as exc:
            Debug.error(f"DetectorCrossCheckWorker: unexpected error: {exc}", exc_info=True)
            self.failed.emit(str(exc))

    def _run_check(self) -> None:
        n = self._n_points
        positions = linear_angle_grid(self._pos_clear, self._pos_dark, n)

        self.log.emit(
            _msg("detector_crosscheck", start=self._pos_clear, end=self._pos_dark, count=n)
        )

        points: list[DetectorComparisonPoint] = []

        for i, pos in enumerate(positions):
            if self._abort:
                self.failed.emit(_msg("aborted"))
                return

            try:
                self._nd.move_to_deg(pos)
            except ActuatorError as exc:
                self.failed.emit(_msg("nd_move_failed", error=exc))
                return

            time.sleep(self._settle)

            try:
                power_a = self._pm_a.read_power_W()
                power_b = self._pm_b.read_power_W()
            except PM400Error as exc:
                self.failed.emit(_msg("pm400_read_failed", error=exc))
                return

            point = DetectorComparisonPoint(position=pos, power_a_W=power_a, power_b_W=power_b)
            points.append(point)
            self.point_recorded.emit(pos, power_a, power_b)
            self.progress.emit(i + 1, n)
            self.log.emit(f"  θ={pos:.2f}° | A={power_a:.3e} W | B={power_b:.3e} W")

        try:
            result = evaluate_detector_comparison(points, tolerance_pct=self._tolerance_pct)
        except ValueError as exc:
            self.failed.emit(str(exc))
            return

        verdict = _msg("verdict_ok" if result.passed else "verdict_failed")
        self.log.emit(
            _msg(
                "detector_crosscheck_result",
                ratio=result.mean_ratio,
                spread=result.ratio_spread_pct,
                deviation=result.worst_deviation_pct,
                verdict=verdict,
            )
        )
        self.completed.emit(result)


class GainCrossCheckWorker(QThread):
    """Off-main-thread worker that verifies PD-TIA gain-switch consistency.

    Drives the intensity actuator to each of *levels* — positions chosen so
    the resulting power sits in the overlap of adjacent gain windows — and at
    each one, cycles through *gains*, applying each stage's own calibration
    from *profile* to its averaged voltage reading. If those per-gain watts
    (and the reference PM400 reading) don't agree, the per-gain calibrations
    are inconsistent with each other even though each looks fine alone.

    Signals are delivered to the main thread via Qt's queued-connection
    mechanism.
    """

    level_done = Signal(object)  # GainCrossCheckLevel
    progress = Signal(int, int)  # (done, total)
    completed = Signal(object)  # GainCrossCheckResult
    failed = Signal(str)
    log = Signal(str)

    _DEFAULT_SAT_THRESHOLD_V = 2.35

    def __init__(
        self,
        device_manager: "GoniometerDeviceManager",
        actuator: "IntensityActuator",
        pm: "PM400PowerMeter",
        profile: PowerCalibrationProfile,
        levels: list[float],
        gains: tuple[int, ...],
        settle_s: float,
        detector_samples: int,
        tolerance_pct: float = 5.0,
        nd_curve: "tuple[tuple[float, float], ...] | None" = None,
        parent=None,
    ) -> None:
        """Store the devices, calibrated profile, and verification parameters.

        With *nd_curve* (a position/power scan) the reference power of each
        level is read off that curve instead of the PM400, which is then not
        touched and may be out of the beam.
        """
        super().__init__(parent)
        self._device_manager = device_manager
        self._actuator = actuator
        self._pm = pm
        self._profile = profile
        self._levels = levels
        self._gains = gains
        self._settle = settle_s
        self._detector_samples = detector_samples
        self._tolerance_pct = tolerance_pct
        self._nd_curve = nd_curve
        self._abort: bool = False

    def abort(self) -> None:
        """Request a clean stop."""
        self._abort = True

    def run(self) -> None:
        """Run the verification sweep, catching and reporting unexpected errors."""
        Debug.info("GainCrossCheckWorker: starting gain cross-check")
        try:
            self._run_check()
        except Exception as exc:
            Debug.error(f"GainCrossCheckWorker: unexpected error: {exc}", exc_info=True)
            self.failed.emit(str(exc))

    def _run_check(self) -> None:
        sat_threshold = self._profile.adc_saturation_threshold_V or self._DEFAULT_SAT_THRESHOLD_V
        n = len(self._levels)
        self.log.emit(
            _msg(
                "gain_check",
                levels=n,
                gains=len(self._gains),
                tolerance=self._tolerance_pct,
                reference=_msg("reference_nd_curve") if self._nd_curve is not None else "PM400",
            )
        )

        results: list[GainCrossCheckLevel] = []

        for i, level in enumerate(self._levels):
            if self._abort:
                self.failed.emit(_msg("aborted"))
                return

            try:
                self._actuator.move_to(level)
            except ActuatorError as exc:
                self.failed.emit(
                    _msg("actuator_move_failed", actuator=_actuator_name(self._actuator), error=exc)
                )
                return
            time.sleep(self._settle)

            if self._nd_curve is not None:
                pm_power = power_at_position(level, self._nd_curve)
            else:
                try:
                    pm_power = self._pm.read_power_W()
                except PM400Error as exc:
                    self.failed.emit(_msg("pm400_read_failed", error=exc))
                    return

            per_gain: dict[int, tuple[float, float]] = {}
            for gain in self._gains:
                if self._abort:
                    self.failed.emit(_msg("aborted"))
                    return

                ok = self._device_manager.set_pdtia_gain(gain - 1)  # firmware is 0-based
                if not ok:
                    self.failed.emit(_msg("gain_set_failed", gain=gain))
                    return
                time.sleep(self._settle)

                voltage_mean = self._average_adc_voltage()
                if voltage_mean is None:
                    self.log.emit(_msg("gain_check_no_adc", level=level, gain=gain))
                    continue
                if voltage_mean >= sat_threshold:
                    self.log.emit(
                        _msg("gain_check_saturated", level=level, gain=gain, voltage=voltage_mean)
                    )
                    continue

                power_W = self._profile.watts_from_voltage(voltage_mean, gain)
                if power_W is None:
                    self.log.emit(_msg("gain_check_uncalibrated", level=level, gain=gain))
                    continue

                per_gain[gain] = (voltage_mean, power_W)
                self.log.emit(
                    _msg(
                        "gain_check_point",
                        level=level,
                        gain=gain,
                        voltage=voltage_mean,
                        power=power_W,
                    )
                )

            lvl_result = GainCrossCheckLevel(level=level, pm_power_W=pm_power, per_gain=per_gain)
            results.append(lvl_result)
            self.level_done.emit(lvl_result)
            self.progress.emit(i + 1, n)

        try:
            result = evaluate_gain_crosscheck(results, tolerance_pct=self._tolerance_pct)
        except ValueError as exc:
            self.failed.emit(str(exc))
            return

        verdict = _msg("verdict_ok" if result.passed else "verdict_failed")
        self.log.emit(
            _msg(
                "gain_check_result",
                spread=result.worst_spread_pct,
                deviation=result.worst_pm_deviation_pct,
                verdict=verdict,
            )
        )
        self.completed.emit(result)

    def _average_adc_voltage(self) -> float | None:
        """Return the mean of up to detector_samples ADC voltage reads, or None if all failed."""
        voltages: list[float] = []
        for _ in range(self._detector_samples):
            v = self._device_manager.read_adc_voltage()
            if v is not None:
                voltages.append(v)
        if not voltages:
            return None
        return sum(voltages) / len(voltages)


class KDCSweepWorker(QThread):
    """Off-main-thread worker for an automated KDC101 analyser-angle sweep.

    Shared by the Malus and Waveplate tabs. Sequence:
        1. Home the KDC stage, unless it is already homed (``is_homed()``) —
           the zero offset was established against the last homing, so a stage
           that never lost its reference doesn't need to re-home every sweep.
        2. For each angle in [start, end] with the given step: move to
           ``kdc.zero_offset_deg + angle`` via ``move_to_logical()``, wait the
           settle time, then until the caller's whole averaging window holds
           only light measured after it (see ``_read_settled``), call
           ``read_average()`` to get (intensity_V, Frame|None) and emit
           ``point_scanned(angle, kdc_pos, intensity_V, frame)``.

    The zero offset itself is no longer found here — see
    ``KDCZeroFindWorker`` — it is set once from the Configuration tab and read
    from the shared ``KDC101Polariser`` instance.
    """

    point_scanned = Signal(float, float, float, object)  # (angle, kdc_pos, intensity_V, Frame|None)
    progress = Signal(int, int)
    completed = Signal()
    failed = Signal(str)
    log = Signal(str)

    _FRESH_FRAME_MAX_WAIT_S = 2.0  # on top of the averaging window
    _FRESH_FRAME_POLL_S = 0.02

    def __init__(
        self,
        kdc: "KDC101Polariser",
        read_average: Callable[[], "tuple[float, Frame | None]"],
        start_deg: float,
        end_deg: float,
        step_deg: float,
        settle_ms: int = 150,
        average_window_ms: int = 0,
        parent=None,
    ) -> None:
        """Store the KDC handle, intensity-reader callback, and sweep parameters.

        ``average_window_ms`` is the trailing window *read_average* averages frames over;
        the sweep waits until that window holds only frames measured after the move.
        """
        super().__init__(parent)
        self._kdc = kdc
        self._read_average = read_average
        self._start = start_deg
        self._end = end_deg
        self._step = step_deg
        self._settle_ms = settle_ms / 1000.0
        self._average_window_ms = max(0, average_window_ms)
        self._abort: bool = False

    def abort(self) -> None:
        """Request a clean stop."""
        self._abort = True

    def run(self) -> None:
        """Run the full home(-if-needed) → sweep sequence, reporting errors via failed."""
        try:
            self._run()
        except KDC101Error as exc:
            self.failed.emit(_msg("kdc_error", error=exc))
        except Exception as exc:
            Debug.error(f"KDCSweepWorker: unexpected error: {exc}", exc_info=True)
            self.failed.emit(str(exc))

    def _run(self) -> None:
        if not self._kdc.is_homed():
            self.log.emit(_msg("kdc_homing"))
            self._kdc.home()
        if self._abort:
            self.failed.emit(_msg("aborted"))
            return

        n = max(2, round((self._end - self._start) / self._step) + 1)
        angles = linear_angle_grid(self._start, self._end, n)
        self.log.emit(_msg("kdc_sweep", start=self._start, end=self._end, step=self._step, count=n))
        for i, angle_set in enumerate(angles):
            if self._abort:
                self.failed.emit(_msg("aborted"))
                return
            self._kdc.move_to_logical(angle_set)
            actual_pos = self._kdc.get_position_deg()
            move_done_ts = time.monotonic()
            intensity_V, frame = self._read_settled(move_done_ts)
            if self._abort:
                self.failed.emit(_msg("aborted"))
                return
            self.point_scanned.emit(angle_set, actual_pos, intensity_V, frame)
            self.progress.emit(i + 1, n)
            self.log.emit(f"  θ={angle_set:.1f}° | pos={actual_pos:.2f}° | I={intensity_V:.4f} V")

        self.completed.emit()

    def _read_settled(self, after_ts: float) -> "tuple[float, Frame | None]":
        """Wait until the averaged reading holds only light measured after the move.

        Each frame is itself a rolling mean of earlier polls (``Frame.window_start``),
        and *read_average* averages the frames of a trailing window on top. Waits out
        the settle time, then for the first frame whose own window starts after it,
        then for one more averaging window of such frames; a bounded timeout keeps a
        stalled stream from hanging the sweep.
        """
        time.sleep(self._settle_ms)
        settled_ms = (after_ts + self._settle_ms) * 1000.0
        deadline = (
            time.monotonic() + self._FRESH_FRAME_MAX_WAIT_S + self._average_window_ms / 1000.0
        )
        first_clean_ms: int | None = None
        intensity_V, frame = self._read_average()
        while frame is not None and not self._abort and time.monotonic() < deadline:
            if first_clean_ms is None and frame.window_start >= settled_ms:
                first_clean_ms = frame.ts_ms
            if (
                first_clean_ms is not None
                and frame.ts_ms - first_clean_ms >= self._average_window_ms
            ):
                break
            time.sleep(self._FRESH_FRAME_POLL_S)
            intensity_V, frame = self._read_average()
        return intensity_V, frame


class KDCZeroFindWorker(QThread):
    """Off-main-thread worker that finds the KDC101 polariser's extinction angle.

    Sequence:
        1. Home the stage, unless already homed.
        2. Request PDTIA gain 1 (via ``gain_requested`` — see below), then run
           a *continuous* coarse pass: move 0°→180° without waiting for each
           step, sampling stage position and live intensity concurrently while
           the stage travels, and correlating the two by timestamp afterwards
           (``Frame.ts_ms`` and the position samples share the same
           ``time.monotonic()`` clock). This avoids the ~35 s a 37-point
           stop/settle/read sweep would otherwise cost.
        3. Request PDTIA gain 3, then a stepped fine pass: ±8° around the
           coarse minimum in 0.5° steps, waiting at each step for a frame
           timestamped after the move (not a fixed sleep).
        4. Request PDTIA gain 1 again (the agreed rest state), move the stage
           to the fine minimum, and emit ``completed(offset_deg)``.

    Gain changes cannot be applied directly from this thread: setting PDTIA
    gain pauses/resumes ``DataController``'s poll ``QTimer``, which must only
    be touched from the thread that owns it. Instead this worker emits
    ``gain_requested(stage)`` and waits (via the live frame stream itself, not
    a separate synchronisation primitive) for a frame confirming the new gain
    is active before proceeding.

    Detector: when a frame reports ``detector == DETECTOR_PM400`` the PM400's
    ``power_W`` is the signal to minimise (the PD-TIA is physically replaced by
    the PM400 head, so ``Frame.intensity`` is meaningless) and the PD-TIA gain
    steps are skipped. Otherwise ``Frame.intensity`` is used as before.
    """

    gain_requested = Signal(int)
    progress = Signal(int, int)
    completed = Signal(float)  # offset_deg
    failed = Signal(str)
    log = Signal(str)

    _COARSE_START_DEG = 0.0
    _COARSE_END_DEG = 180.0
    _COARSE_TIMEOUT_S = 60.0
    _POSITION_POLL_S = 0.05
    _POSITION_ARRIVAL_TOL_DEG = 0.3
    _FINE_HALF_WINDOW_DEG = 8.0
    _FINE_STEP_DEG = 0.5
    _FINE_SETTLE_S = 0.1
    _PM400_EXTRA_SETTLE_S = 0.4
    _FRESH_FRAME_TIMEOUT_S = 2.0
    _GAIN_TIMEOUT_S = 5.0
    _GAIN_POLL_S = 0.05

    def __init__(
        self,
        kdc: "KDC101Polariser",
        read_latest: Callable[[], "Frame | None"],
        parent=None,
    ) -> None:
        """Store the KDC handle and a callback returning the most recent Frame."""
        super().__init__(parent)
        self._kdc = kdc
        self._read_latest = read_latest
        self._abort: bool = False
        self._last_seen_ts_ms: int | None = None

    @staticmethod
    def _signal(frame: "Frame") -> float:
        """Return the value to minimise for *frame* (NaN if not available)."""
        if frame.detector == DETECTOR_PM400:
            return float("nan") if frame.power_W is None else frame.power_W
        return frame.intensity

    def abort(self) -> None:
        """Request a clean stop; checked between steps and inside both scan loops."""
        self._abort = True

    def run(self) -> None:
        """Run the full home → coarse → fine sequence, reporting errors via failed."""
        try:
            self._run()
        except KDC101Error as exc:
            self.failed.emit(_msg("kdc_error", error=exc))
        except Exception as exc:
            Debug.error(f"KDCZeroFindWorker: unexpected error: {exc}", exc_info=True)
            self.failed.emit(str(exc))

    def _run(self) -> None:
        if not self._kdc.is_homed():
            self.log.emit(_msg("kdc_homing"))
            self._kdc.home()
        if self._abort:
            self.failed.emit(_msg("aborted"))
            return

        self.log.emit(_msg("zero_coarse"))
        if not self._await_gain(1):
            self.failed.emit(_msg("gain_set_failed", gain=1))
            return
        if self._abort:
            self.failed.emit(_msg("aborted"))
            return

        positions, intensities = self._scan_continuous(
            self._COARSE_START_DEG, self._COARSE_END_DEG, self._COARSE_TIMEOUT_S
        )
        if self._abort:
            self.failed.emit(_msg("aborted"))
            return
        coarse = self._correlate_minimum(positions, intensities)
        if coarse is None:
            self.failed.emit(_msg("zero_coarse_invalid"))
            return
        coarse_angle, coarse_intensity = coarse
        self.log.emit(_msg("zero_coarse_minimum", angle=coarse_angle, signal=coarse_intensity))
        self.progress.emit(1, 2)

        self.log.emit(_msg("zero_fine"))
        if not self._await_gain(3):
            self.failed.emit(_msg("gain_set_failed", gain=3))
            return
        if self._abort:
            self.failed.emit(_msg("aborted"))
            return

        fine_results = self._scan_stepped(coarse_angle)
        if self._abort:
            self.failed.emit(_msg("aborted"))
            return
        valid_fine = [(a, v) for a, v in fine_results if not math.isnan(v)]
        if not valid_fine:
            self.failed.emit(_msg("zero_fine_invalid"))
            return
        fine_angle = min(valid_fine, key=lambda x: x[1])[0]
        self.log.emit(_msg("zero_fine_minimum", angle=fine_angle))
        self.progress.emit(2, 2)

        if not self._await_gain(1):
            Debug.warning("KDCZeroFindWorker: could not restore gain 1 after tuning")
        if not self._abort:
            self._kdc.move_to(fine_angle)

        # The extinction repeats every 180°: report it in [0°, 180°) like the coarse range.
        self.completed.emit(fine_angle % 180.0)

    # ── Gain synchronisation ─────────────────────────────────────────────────

    def _await_gain(self, stage: int) -> bool:
        """Ask the main thread to set PDTIA gain *stage*.

        Returns:
            False on timeout or abort.
        """
        latest = self._read_latest()
        if latest is not None and latest.detector == DETECTOR_PM400:
            return True  # PM400 autoranges; PD-TIA gain is irrelevant
        self.gain_requested.emit(stage)
        deadline = time.monotonic() + self._GAIN_TIMEOUT_S
        while time.monotonic() < deadline:
            if self._abort:
                return False
            frame = self._read_latest()
            if frame is not None and frame.pdtia_gain == stage:
                return True
            time.sleep(self._GAIN_POLL_S)
        return False

    # ── Coarse pass: continuous move + timestamp correlation ────────────────

    def _sample_frame(self, intensities: "list[tuple[float, float]]") -> None:
        frame = self._read_latest()
        if frame is None or math.isnan(self._signal(frame)):
            return
        if self._last_seen_ts_ms is not None and frame.ts_ms <= self._last_seen_ts_ms:
            return
        self._last_seen_ts_ms = frame.ts_ms
        # A frame averages the polls since window_start: date it at the middle of that
        # span, or the minimum lags behind by the travel during half the span.
        mid_ms = (frame.window_start + frame.ts_ms) / 2.0
        intensities.append((mid_ms / 1000.0, self._signal(frame)))

    def _scan_continuous(
        self, start_deg: float, end_deg: float, timeout_s: float
    ) -> "tuple[list[tuple[float, float]], list[tuple[float, float]]]":
        """Move *start_deg* → *end_deg* without stopping.

        Sampling (ts, position) and (ts, intensity) concurrently.

        Returns:
            Tuple: position_samples, intensity_samples.
        """
        self._kdc.move_to(start_deg, wait=True)
        positions: list[tuple[float, float]] = [(time.monotonic(), start_deg)]
        intensities: list[tuple[float, float]] = []
        self._sample_frame(intensities)
        if self._abort:
            return positions, intensities

        self._kdc.move_to(end_deg, wait=False)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self._abort:
                self._kdc.stop()
                break
            pos = self._kdc.get_position_deg()
            positions.append((time.monotonic(), pos))
            self._sample_frame(intensities)
            if abs(pos - end_deg) <= self._POSITION_ARRIVAL_TOL_DEG:
                break
            time.sleep(self._POSITION_POLL_S)
        return positions, intensities

    def _correlate_minimum(
        self,
        positions: "list[tuple[float, float]]",
        intensities: "list[tuple[float, float]]",
    ) -> "tuple[float, float] | None":
        """Return the (angle, intensity) pair at the intensity minimum.

        Interpolates the stage angle at each intensity sample's timestamp; None if
        nothing usable was collected.
        """
        if len(positions) < 2 or not intensities:
            return None
        ts_pos = [p[0] for p in positions]
        angles = [p[1] for p in positions]
        best: tuple[float, float] | None = None
        for ts, intensity in intensities:
            if ts < ts_pos[0] or ts > ts_pos[-1]:
                continue
            angle = interp_monotonic(ts, ts_pos, angles)
            if best is None or intensity < best[1]:
                best = (angle, intensity)
        return best

    # ── Fine pass: stepped, waiting for a fresh frame at each step ──────────

    def _read_fresh(self) -> "Frame | None":
        """Block until a frame that averages only light measured after the settle time.

        Waits the fine-pass settle time first, then up to a bounded timeout for a frame
        newer than the last one consumed whose own averaging window starts after it.
        """
        time.sleep(self._FINE_SETTLE_S)
        settled_ms = time.monotonic() * 1000.0
        latest = self._read_latest()
        if latest is not None and latest.detector == DETECTOR_PM400:
            # The PM400 reading in a frame lags the poll thread; let it catch up
            # so the value belongs to the new stage angle.
            time.sleep(self._PM400_EXTRA_SETTLE_S)
        deadline = time.monotonic() + self._FRESH_FRAME_TIMEOUT_S
        while time.monotonic() < deadline:
            if self._abort:
                return None
            frame = self._read_latest()
            if (
                frame is not None
                and (self._last_seen_ts_ms is None or frame.ts_ms > self._last_seen_ts_ms)
                and frame.window_start >= settled_ms
            ):
                self._last_seen_ts_ms = frame.ts_ms
                return frame
            time.sleep(self._GAIN_POLL_S)
        return None

    def _scan_stepped(self, center_deg: float) -> "list[tuple[float, float]]":
        """Step ±_FINE_HALF_WINDOW_DEG around *center_deg*.

        Waits for a fresh frame at each step. Returns (angle, intensity) pairs.
        """
        # Not clamped to the coarse range: an extinction near 0°/180° needs both sides, and
        # the PRM1-Z8 rotates continuously (negative or >180° targets are valid positions).
        lo = center_deg - self._FINE_HALF_WINDOW_DEG
        hi = center_deg + self._FINE_HALF_WINDOW_DEG
        n = max(2, round((hi - lo) / self._FINE_STEP_DEG) + 1)
        results: list[tuple[float, float]] = []
        for angle in linear_angle_grid(lo, hi, n):
            if self._abort:
                break
            self._kdc.move_to(angle, wait=True)
            frame = self._read_fresh()
            if frame is not None and not math.isnan(self._signal(frame)):
                results.append((angle, self._signal(frame)))
        return results


class KDC101HomeWorker(QThread):
    """Runs KDC101 homing off the main thread.

    Shared between MainWindow, Malus tab worker, and Waveplate tab worker so
    each caller does not duplicate the same four lines.
    """

    done = Signal()
    error = Signal(str)

    def __init__(self, kdc: "KDC101Polariser | NDStepperStage", parent=None) -> None:
        """Store the stage handle (KDC101 polariser or ND stepper) to home when run() executes."""
        super().__init__(parent)
        self._kdc = kdc

    def run(self) -> None:
        """Home the stage, emitting done on success or error on failure."""
        try:
            self._kdc.home()
            self.done.emit()
        except ActuatorError as exc:
            self.error.emit(str(exc))


class PM400PollWorker(QThread):
    """Continuously polls a connected PM400 for power readings off the main thread.

    ``PM400PowerMeter.read_power_W()`` is a blocking VISA call; at the 10 Hz
    acquisition rate ``DataController`` runs at, doing that on the Qt main
    thread (as ``PowerCalibrationWindow`` does at its slower 250 ms rate)
    would stutter the UI. This worker owns the read loop instead and hands
    readings back via a signal.

    A transient read glitch does not stop the loop — only
    ``_DISCONNECT_THRESHOLD`` *consecutive* failures are treated as the meter
    having been unplugged, mirroring ``MainWindow``'s
    ``_KDC_DISCONNECT_THRESHOLD`` for the same reason: a single dropped VISA
    transaction is not proof the device is gone.

    Signals are delivered to the main thread via Qt's automatic queued-connection
    mechanism because the receiver objects live on the main thread.
    """

    power_read = Signal(float)  # watts
    connection_lost = Signal(str)  # last error message

    _POLL_INTERVAL_S = 0.1
    _DISCONNECT_THRESHOLD = 3

    def __init__(self, pm: "PM400PowerMeter", parent=None) -> None:
        """Store the PM400 handle to poll when run() executes."""
        super().__init__(parent)
        self._pm = pm
        self._abort: bool = False

    def abort(self) -> None:
        """Request a clean stop; checked at the top of every poll iteration."""
        self._abort = True

    def run(self) -> None:
        """Poll read_power_W() in a loop until aborted or the meter is declared lost."""
        consecutive_failures = 0
        last_error = ""
        while not self._abort:
            try:
                power_W = self._pm.read_power_W()
            except PM400Error as exc:
                consecutive_failures += 1
                last_error = str(exc)
                Debug.warning(f"PM400PollWorker: read failed ({consecutive_failures}): {exc}")
                if consecutive_failures >= self._DISCONNECT_THRESHOLD:
                    self.connection_lost.emit(last_error)
                    return
            except Exception as exc:
                Debug.error(f"PM400PollWorker: unexpected error: {exc}", exc_info=True)
                self.connection_lost.emit(str(exc))
                return
            else:
                consecutive_failures = 0
                self.power_read.emit(power_W)
            self.msleep(int(self._POLL_INTERVAL_S * 1000))


# ==================== Spectrometer (spectroscopic ellipsometry) ====================


def _as_spectrometer_error(exc: Exception) -> SpectrometerError:
    """Every failure of a spectrometer job as a SpectrometerError (unexpected ones are logged)."""
    if isinstance(exc, SpectrometerError):
        return exc
    if isinstance(exc, KDC101Error):
        return SpectrometerError("stage_failed", error=exc)
    Debug.error(f"Spectrometer job failed unexpectedly: {exc}", exc_info=True)
    return SpectrometerError("job_failed", error=exc)


class BackgroundJob(QThread):
    """Runs one blocking job off the main thread (dark spectrum, auto-integration, model fit).

    ``job(cancel, report)`` gets a cancel event and a callback that emits :attr:`step`; its return
    value is emitted by :attr:`succeeded`, an exception by :attr:`failed` (as SpectrometerError).
    """

    step = Signal(object)  # job-defined progress payload
    succeeded = Signal(object)
    failed = Signal(object)  # SpectrometerError

    def __init__(
        self,
        job: Callable[[threading.Event, Callable[[object], None]], object],
        parent=None,
    ) -> None:
        """Store the job; :meth:`start` runs it."""
        super().__init__(parent)
        self._job = job
        self._cancel = threading.Event()

    def cancel(self) -> None:
        """Ask the job to stop at its next check."""
        self._cancel.set()

    def run(self) -> None:
        """Run the job and report its result or failure."""
        try:
            result = self._job(self._cancel, self.step.emit)
        except Exception as exc:
            self.failed.emit(_as_spectrometer_error(exc))
        else:
            self.succeeded.emit(result)


class SpectrometerLiveWorker(QThread):
    """Takes spectra continuously for the live view until :meth:`stop` is called.

    The settings, the dark policy and the current dark are read from the providers before every
    acquisition, so changes apply to the next spectrum. With automatic darks a due dark is taken
    in between (:attr:`dark_taken`).
    """

    spectrum_ready = Signal(object)  # Spectrum
    dark_taken = Signal(object)  # DarkSpectrum
    failed = Signal(object)  # SpectrometerError

    def __init__(
        self,
        engine: SpectroEngine,
        settings: Callable[[], SpectroSettings],
        policy: Callable[[], DarkPolicy],
        dark: Callable[[], "DarkSpectrum | None"],
        interval_ms: int = 100,
        parent=None,
    ) -> None:
        """Store the engine and the providers; :meth:`start` begins the loop."""
        super().__init__(parent)
        self._engine = engine
        self._settings = settings
        self._policy = policy
        self._dark = dark
        self._interval_s = max(0, interval_ms) / 1000.0
        self._stop = threading.Event()
        self._own_dark: DarkSpectrum | None = None  # newer than the provider's until it catches up

    def stop(self) -> None:
        """End the loop after the running acquisition."""
        self._stop.set()

    def _current_dark(self) -> "DarkSpectrum | None":
        provided = self._dark()
        own = self._own_dark
        if own is not None and (provided is None or own.timestamp_s > provided.timestamp_s):
            return own
        return provided

    def run(self) -> None:
        """Acquire until stopped; a failure ends the loop."""
        try:
            policy = self._policy()
            self._engine.set_light(policy, on=True)
            while not self._stop.is_set():
                settings, policy = self._settings(), self._policy()
                if policy.automatic:
                    dark = self._current_dark()
                    fresh = self._engine.refresh_dark(dark, settings, policy, required=False)
                    if fresh is not None and fresh is not dark:
                        self._own_dark = fresh
                        self.dark_taken.emit(fresh)
                    if self._stop.is_set():
                        break
                self.spectrum_ready.emit(self._engine.acquire(settings))
                self._stop.wait(self._interval_s)
        except Exception as exc:
            self.failed.emit(_as_spectrometer_error(exc))


class SpectroScanWorker(QThread):
    """Analyser scan of the spectroscopic ellipsometry tab (see ``SpectroEngine.run_scan``)."""

    sample_ready = Signal(object)  # SpectralSample
    dark_taken = Signal(object)  # DarkSpectrum
    progress = Signal(int, int)
    homing = Signal()
    completed = Signal()
    failed = Signal(object)  # SpectrometerError (key "cancelled" after abort)

    def __init__(
        self,
        engine: SpectroEngine,
        stage: AnalyserStage,
        plan: ScanPlan,
        settings: SpectroSettings,
        policy: DarkPolicy,
        dark: "DarkSpectrum | None",
        parent=None,
    ) -> None:
        """Store the scan parameters; :meth:`start` runs the scan."""
        super().__init__(parent)
        self._engine = engine
        self._stage = stage
        self._plan = plan
        self._settings = settings
        self._policy = policy
        self._dark = dark
        self._cancel = threading.Event()

    def abort(self) -> None:
        """Stop after the running move or acquisition."""
        self._cancel.set()

    def run(self) -> None:
        """Run the scan and report every sample, dark and the outcome."""
        try:
            self._engine.run_scan(
                self._stage,
                self._plan,
                self._settings,
                self._policy,
                self._dark,
                on_sample=self.sample_ready.emit,
                on_dark=self.dark_taken.emit,
                on_progress=self.progress.emit,
                on_homing=self.homing.emit,
                cancel=self._cancel,
            )
        except Exception as exc:
            self.failed.emit(_as_spectrometer_error(exc))
        else:
            self.completed.emit()
