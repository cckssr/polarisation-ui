"""In-memory spectrometer for ``--simulate`` and the tests: a rotating-analyser ellipsometer.

The simulated bench: a broadband (phosphor-white) LED, a polariser fixed at ``polariser_deg``, a
transparent Cauchy film on a weakly absorbing substrate at ``aoi_deg`` and the analyser, whose
angle is read from an angle source (the KDC101 mock). The counts follow

    I(A, lambda) = rate(lambda) * t_int * [1 + alpha*cos(2A) + beta*sin(2A)] + dark

with alpha, beta from the sample's (Psi, Delta) and A the analyser azimuth relative to the plane of
incidence (stage angle + ``analyser_offset_deg``). The dark level rises with the integration time;
16-bit saturation and a little shot/read noise are included. Switching the light output
(``light_port`` at ``light_off_level``) leaves only the dark, so automatic dark spectra work.
"""

from __future__ import annotations

import threading
import time
from typing import Protocol

import numpy as np

from polarisation_ui.core.ellipsometry import psi_delta_three_phase
from polarisation_ui.core.exceptions import SpectrometerError
from polarisation_ui.core.spectro_ellipsometry import cauchy_n
from polarisation_ui.core.spectrometer import ADC_MAX_COUNTS, SpectrometerInfo, Spectrum

PIXELS = 2048
# AvaSpec-ULS2048CL-like wavelength polynomial (nm per pixel index)
WAVELENGTH_COEFFICIENTS = (336.52, 0.5974, -1.5e-05, -2.665e-09)


class AngleSource(Protocol):
    """Anything that reports a stage angle in degrees (the KDC101 mock)."""

    def get_position_deg(self) -> float:
        """Current stage angle."""
        ...


class _FixedAngle:
    def __init__(self, angle: float = 0.0) -> None:
        self.angle = angle

    def get_position_deg(self) -> float:
        return self.angle


class MockSpectrometer:
    """Simulated AvaSpec behind the :class:`SpectrometerBase` interface."""

    def __init__(
        self,
        analyser: AngleSource | None = None,
        *,
        serial: str = "SIM0001",
        polariser_deg: float = 45.0,
        aoi_deg: float = 70.0,
        analyser_offset_deg: float = 135.0,
        film_thickness_nm: float = 120.0,
        film_cauchy: tuple[float, float] = (1.46, 0.0035),
        substrate_nk: tuple[float, float] = (3.88, 0.02),
        peak_rate_counts_per_ms: float = 4000.0,
        dark_offset_counts: float = 1500.0,
        dark_current_counts_per_ms: float = 2.0,
        noise_counts: float = 4.0,
        light_port: int = 0,
        light_off_level: bool = False,
        acquire_delay_scale: float = 0.0,
        seed: int | None = 1,
    ) -> None:
        """Build the simulated sample and LED; the device starts disconnected.

        ``acquire_delay_scale``: fraction of the integration time an acquisition really sleeps
        (0 keeps tests fast).
        """
        self.analyser: AngleSource = analyser if analyser is not None else _FixedAngle()
        self.serial = serial
        self.polariser_deg = polariser_deg
        self.aoi_deg = aoi_deg
        self.analyser_offset_deg = analyser_offset_deg
        self.film_thickness_nm = film_thickness_nm
        self.film_cauchy = film_cauchy
        self.substrate_nk = substrate_nk
        self.peak_rate = peak_rate_counts_per_ms
        self.dark_offset = dark_offset_counts
        self.dark_current = dark_current_counts_per_ms
        self.noise = noise_counts
        self.light_port = light_port
        self.light_off_level = light_off_level
        self.acquire_delay_scale = acquire_delay_scale
        self.fail_next_acquire = False  # tests: the next acquire raises
        self.available = True  # tests: False makes the unit unreachable
        self.acquisitions = 0
        self._outputs: dict[int, bool] = {}
        self._rng = np.random.default_rng(seed)
        self._lock = threading.Lock()
        self._connected = False
        pixels = np.arange(PIXELS, dtype=float)
        self.wavelengths_nm = sum(c * pixels**i for i, c in enumerate(WAVELENGTH_COEFFICIENTS))
        self._led = self._led_spectrum(self.wavelengths_nm)
        self._update_sample()

    # ---- the simulated optics -----------------------------------------------------------------
    @staticmethod
    def _led_spectrum(wl: np.ndarray) -> np.ndarray:
        """Relative emission of a phosphor-white LED (blue pump + broad phosphor band), peak 1."""
        blue = np.exp(-0.5 * ((wl - 450.0) / 10.0) ** 2)
        phosphor = 0.75 * np.exp(-0.5 * ((wl - 565.0) / 55.0) ** 2)
        spectrum = blue + phosphor
        return spectrum / spectrum.max()

    def _update_sample(self) -> None:
        """Recompute alpha(lambda), beta(lambda) and the reflectance scale of the sample."""
        a, b = self.film_cauchy
        n_sub, k_sub = self.substrate_nk
        psi, delta = psi_delta_three_phase(
            self.aoi_deg,
            self.wavelengths_nm,
            self.film_thickness_nm,
            cauchy_n(self.wavelengths_nm, a, b),
            0.0,
            n_sub,
            k_sub,
        )
        self.psi_deg = np.asarray(psi, dtype=float)
        self.delta_deg = np.asarray(delta, dtype=float)
        tan_p = np.tan(np.radians(self.polariser_deg))
        tan_psi = np.tan(np.radians(self.psi_deg))
        denom = tan_psi**2 + tan_p**2
        self._alpha = (tan_psi**2 - tan_p**2) / denom
        self._beta = 2.0 * tan_psi * np.cos(np.radians(self.delta_deg)) * tan_p / denom

    def set_sample(self, **params: object) -> None:
        """Change sample parameters (e.g. ``aoi_deg=65``) and recompute the optics."""
        for key, value in params.items():
            if not hasattr(self, key):
                raise AttributeError(key)
            setattr(self, key, value)
        self._update_sample()

    def light_on(self) -> bool:
        """True unless the light output is at its off level."""
        if self.light_port < 0:
            return True
        return self._outputs.get(self.light_port, not self.light_off_level) != self.light_off_level

    # ---- SpectrometerBase -----------------------------------------------------------------
    def list_devices(self) -> list[str]:
        """The simulated unit, while it is reachable."""
        return [self.serial] if self.available else []

    def connect(self, device: str | None = None) -> SpectrometerInfo:
        """Open the simulated unit."""
        if not self.available or (device and device != self.serial):
            raise SpectrometerError("open_failed", error=f"no unit {device or ''}".strip())
        self._connected = True
        return self.info  # type: ignore[return-value]

    def disconnect(self) -> None:
        """Close the simulated unit."""
        self._connected = False

    def is_connected(self) -> bool:
        """True while open."""
        return self._connected

    @property
    def info(self) -> SpectrometerInfo | None:
        """Identity of the open unit."""
        if not self._connected:
            return None
        return SpectrometerInfo(
            serial=self.serial,
            model="Simulated AvaSpec",
            firmware="sim",
            wavelengths_nm=tuple(float(w) for w in self.wavelengths_nm),
        )

    def acquire(self, integration_ms: float, averages: int) -> Spectrum:
        """Simulated spectrum at the current analyser angle and light state."""
        if not self._connected:
            raise SpectrometerError("not_connected")
        if self.fail_next_acquire:
            self.fail_next_acquire = False
            raise SpectrometerError("acquisition_failed", error="simulated failure")
        if self.acquire_delay_scale > 0:
            time.sleep(integration_ms * averages * self.acquire_delay_scale / 1000.0)
        with self._lock:
            self.acquisitions += 1
            counts = np.full(PIXELS, self.dark_offset + self.dark_current * integration_ms)
            if self.light_on():
                azimuth = np.radians(self.analyser.get_position_deg() + self.analyser_offset_deg)
                modulation = (
                    1.0 + self._alpha * np.cos(2 * azimuth) + self._beta * np.sin(2 * azimuth)
                )
                counts = counts + self.peak_rate * integration_ms * self._led * modulation / 2.0
            if self.noise > 0:  # read noise plus 5 % of the shot noise
                sigma = self.noise + np.sqrt(np.maximum(counts, 0.0)) * 0.05
                draw = self._rng.normal(0.0, 1.0, PIXELS)
                counts = counts + draw * sigma / np.sqrt(max(averages, 1))
            counts = np.clip(counts, 0.0, ADC_MAX_COUNTS)
        return Spectrum(
            wavelengths_nm=self.wavelengths_nm.copy(),
            counts=counts,
            integration_ms=float(integration_ms),
            averages=int(averages),
            timestamp_s=time.time(),
        )

    def set_digital_output(self, port: int, state: bool) -> None:
        """Remember the output level (the light port switches the simulated LED)."""
        if not self._connected:
            raise SpectrometerError("not_connected")
        self._outputs[int(port)] = bool(state)

    def board_temperature_c(self) -> float:
        """A constant board temperature."""
        if not self._connected:
            raise SpectrometerError("not_connected")
        return 31.5
