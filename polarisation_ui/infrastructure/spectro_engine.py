"""Spectrometer acquisition jobs without Qt: dark spectra, auto-integration, analyser scans.

The Qt workers in :mod:`polarisation_ui.infrastructure.qt_threads` run these blocking jobs off the
main thread; keeping them here makes the sequencing testable with plain mocks.

Dark spectra: when the light can be switched by a spectrometer digital output
(:attr:`DarkPolicy.can_switch_light`), a dark is taken by switching the light off, waiting the
settle time, acquiring and switching the light on again — automatically whenever the dark is due
(settings changed, older than the interval). Otherwise the caller has blocked the beam by hand.
"""

from __future__ import annotations

import dataclasses
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from polarisation_ui.core.exceptions import SpectrometerError
from polarisation_ui.core.spectro_ellipsometry import SpectralSample
from polarisation_ui.core.spectrometer import (
    ADC_MAX_COUNTS,
    AutoIntegrationOptions,
    DarkPolicy,
    DarkSpectrum,
    Spectrum,
    band_stats,
    dark_problem,
    is_converged,
    next_integration_ms,
)
from polarisation_ui.core.utils import linear_angle_grid
from polarisation_ui.infrastructure.devices.spectrometer_base import SpectrometerBase


class AnalyserStage(Protocol):
    """The part of the KDC101 the analyser scan uses."""

    def is_homed(self) -> bool:
        """True if the stage has a valid home reference."""
        ...

    def home(self, wait: bool = True, timeout: float = 120.0) -> None:
        """Home the stage."""
        ...

    def move_to_logical(self, angle_deg: float, wait: bool = True, timeout: float = 60.0) -> None:
        """Move to an angle relative to the zero offset."""
        ...

    def get_position_deg(self) -> float:
        """Current stage position."""
        ...


@dataclass(frozen=True)
class SpectroSettings:
    """Integration time and number of averages of one acquisition."""

    integration_ms: float
    averages: int


@dataclass(frozen=True)
class ScanPlan:
    """Analyser angles of one scan (logical degrees, inclusive) and the settle time per move."""

    start_deg: float
    end_deg: float
    step_deg: float
    settle_s: float = 0.2

    def angles(self) -> list[float]:
        """The analyser angles of the scan (at least two)."""
        if self.step_deg <= 0:
            raise ValueError("step_deg must be positive")
        n = max(2, round(abs(self.end_deg - self.start_deg) / self.step_deg) + 1)
        return linear_angle_grid(self.start_deg, self.end_deg, n)


class Cancelled(SpectrometerError):
    """The job was cancelled by the user."""

    def __init__(self) -> None:
        """Key ``cancelled``."""
        super().__init__("cancelled")


def _check(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled()


class SpectroEngine:
    """Blocking spectrometer jobs on one device (call from one thread at a time)."""

    def __init__(
        self,
        device: SpectrometerBase,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Wrap ``device``; ``clock`` and ``sleep`` are injectable for tests."""
        self.device = device
        self._clock = clock
        self._sleep = sleep

    # ---- basics ---------------------------------------------------------------------------
    def acquire(self, settings: SpectroSettings) -> Spectrum:
        """One spectrum with ``settings``."""
        return self.device.acquire(settings.integration_ms, settings.averages)

    def set_light(self, policy: DarkPolicy, on: bool) -> None:
        """Switch the light output (no-op when the light cannot be switched)."""
        if policy.can_switch_light:
            assert policy.light_port is not None
            level = (not policy.light_off_level) if on else policy.light_off_level
            self.device.set_digital_output(policy.light_port, level)

    def dark_due(
        self, dark: DarkSpectrum | None, settings: SpectroSettings, policy: DarkPolicy
    ) -> str | None:
        """Why a new dark is needed (``DARK_*`` reason) or None."""
        return dark_problem(dark, settings.integration_ms, settings.averages, self._clock(), policy)

    def take_dark(self, settings: SpectroSettings, policy: DarkPolicy) -> DarkSpectrum:
        """Acquire a dark spectrum; switches the light off and on again if it can.

        Without a switchable light the caller must have blocked the beam.
        """
        if not policy.can_switch_light:
            return self._stamped(self.acquire(settings))
        self.set_light(policy, on=False)
        try:
            self._sleep(policy.settle_s)
            spectrum = self.acquire(settings)
        finally:
            self.set_light(policy, on=True)
        self._sleep(policy.settle_s)
        return self._stamped(spectrum)

    def _stamped(self, spectrum: Spectrum) -> DarkSpectrum:
        """The dark of ``spectrum``, timed by this engine's clock (the clock its age is read by)."""
        return dataclasses.replace(DarkSpectrum.from_spectrum(spectrum), timestamp_s=self._clock())

    def refresh_dark(
        self,
        dark: DarkSpectrum | None,
        settings: SpectroSettings,
        policy: DarkPolicy,
        *,
        required: bool,
    ) -> DarkSpectrum | None:
        """A dark that is valid now: ``dark`` itself, or a new one if it is due and can be taken.

        Takes a new dark only when the light can be switched. Otherwise returns ``dark`` unchanged,
        or raises ``SpectrometerError("dark_required", reason=...)`` if ``required``.
        """
        reason = self.dark_due(dark, settings, policy)
        if reason is None:
            return dark
        if policy.can_switch_light:
            return self.take_dark(settings, policy)
        if required:
            raise SpectrometerError("dark_required", reason=reason)
        return dark

    # ---- auto-integration -------------------------------------------------------------------
    def auto_integration(
        self,
        settings: SpectroSettings,
        band_nm: tuple[float, float],
        options: AutoIntegrationOptions,
        on_step: Callable[[float, float], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> float:
        """Integration time (ms) that puts the peak inside ``band_nm`` at the target level.

        ``on_step(integration_ms, peak_fraction)`` is called for every probe.

        Raises:
            SpectrometerError: ``auto_saturated`` (still saturated at the shortest time),
                ``auto_too_weak`` (too weak at the longest), ``auto_not_converged``,
                ``auto_band_empty`` (no pixel inside the band) or ``cancelled``.
        """
        target = options.target_fraction * ADC_MAX_COUNTS
        current = min(max(settings.integration_ms, options.min_ms), options.max_ms)
        probe = SpectroSettings(current, options.search_averages)
        for _ in range(max(options.max_iterations, 1)):
            _check(cancel)
            spectrum = self.acquire(probe)
            try:
                peak, baseline, saturated = band_stats(spectrum, band_nm, options)
            except ValueError as exc:
                raise SpectrometerError("auto_band_empty", band=band_nm) from exc
            if on_step is not None:
                on_step(probe.integration_ms, peak / ADC_MAX_COUNTS)
            if not saturated and is_converged(peak, baseline, target, options.tolerance):
                return probe.integration_ms
            proposal = next_integration_ms(
                probe.integration_ms,
                peak,
                baseline,
                saturated,
                target,
                options.min_ms,
                options.max_ms,
            )
            if math.isclose(proposal, probe.integration_ms):  # clamped at a limit
                if saturated:
                    raise SpectrometerError("auto_saturated", min_ms=proposal)
                if proposal >= options.max_ms:
                    raise SpectrometerError("auto_too_weak", max_ms=proposal)
                return proposal
            probe = dataclasses.replace(probe, integration_ms=proposal)
        raise SpectrometerError("auto_not_converged", iterations=options.max_iterations)

    def brightest_analyser_angle(
        self,
        stage: AnalyserStage,
        angles: list[float],
        settings: SpectroSettings,
        band_nm: tuple[float, float],
        cancel: threading.Event | None = None,
    ) -> float:
        """Move the analyser to the angle with the highest peak (of ``angles``) and return it.

        The RAE signal varies with the analyser, so the integration time is set where it is
        brightest; a saturated probe counts as brightest.
        """
        if not stage.is_homed():
            stage.home()
        best_angle, best_peak = angles[0], -1.0
        for angle in angles:
            _check(cancel)
            stage.move_to_logical(angle)
            peak = self.acquire(settings).peak_fraction(band_nm)
            if peak > best_peak:
                best_angle, best_peak = angle, peak
        stage.move_to_logical(best_angle)
        return best_angle

    # ---- analyser scan ------------------------------------------------------------------------
    def run_scan(
        self,
        stage: AnalyserStage,
        plan: ScanPlan,
        settings: SpectroSettings,
        policy: DarkPolicy,
        dark: DarkSpectrum | None,
        *,
        on_sample: Callable[[SpectralSample], None],
        on_dark: Callable[[DarkSpectrum], None] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
        on_homing: Callable[[], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> None:
        """Step the analyser through ``plan`` and take one dark-corrected spectrum per angle.

        A valid dark is required before the first angle (taken automatically if the light can be
        switched, else ``SpectrometerError("dark_required")``); with automatic darks it is retaken
        between two angles whenever it is due.
        """
        angles = plan.angles()
        self.set_light(policy, on=True)
        current = self._ensure_dark(dark, settings, policy, on_dark)
        if not stage.is_homed():
            if on_homing is not None:
                on_homing()
            stage.home()
        for index, angle in enumerate(angles):
            _check(cancel)
            if policy.automatic:
                current = self._ensure_dark(current, settings, policy, on_dark)
            stage.move_to_logical(angle)
            position = stage.get_position_deg()
            self._sleep(plan.settle_s)
            _check(cancel)
            spectrum = self.acquire(settings)
            on_sample(SpectralSample(angle, position, spectrum, current))
            if on_progress is not None:
                on_progress(index + 1, len(angles))

    def _ensure_dark(
        self,
        dark: DarkSpectrum | None,
        settings: SpectroSettings,
        policy: DarkPolicy,
        on_dark: Callable[[DarkSpectrum], None] | None,
    ) -> DarkSpectrum:
        fresh = self.refresh_dark(dark, settings, policy, required=True)
        assert fresh is not None  # required=True raises instead
        if fresh is not dark and on_dark is not None:
            on_dark(fresh)
        return fresh
