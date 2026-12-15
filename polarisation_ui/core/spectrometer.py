"""Spectrometer domain logic — spectra, dark spectra, auto-integration. Pure numpy, no Qt or I/O.

The detector of the spectroscopic ellipsometry bench is an Avantes AvaSpec (16-bit ADC, 2048
pixels). A :class:`Spectrum` holds the averaged raw counts of one acquisition; a
:class:`DarkSpectrum` the counts with the light switched off, taken with the same integration time
and number of averages. The dark is valid only for exactly those settings and only for a limited
time (the dark current drifts with the board temperature).

The auto-integration search follows the one of spectrum-ui (``core/auto_integration.py``): the
peak above the baseline inside the evaluation band is scaled linearly to the target level, a
saturated probe divides the integration time by four and a probe without signal multiplies it by
ten.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

__all__ = [
    "ADC_MAX_COUNTS",
    "INTEGRATION_MIN_MS",
    "INTEGRATION_MAX_MS",
    "SpectrometerInfo",
    "Spectrum",
    "DarkSpectrum",
    "AutoIntegrationOptions",
    "DarkPolicy",
    "band_mask",
    "band_stats",
    "next_integration_ms",
    "is_converged",
    "dark_problem",
    "DARK_MISSING",
    "DARK_SETTINGS_CHANGED",
    "DARK_TOO_OLD",
]

ADC_MAX_COUNTS = 65535.0
INTEGRATION_MIN_MS = 0.009  # AvaSpec-ULS2048CL-EVO limits
INTEGRATION_MAX_MS = 59000.0

SATURATION_DIVISOR = 4.0
WEAK_SIGNAL_FRACTION = 0.01
WEAK_SIGNAL_GAIN = 10.0
ROUND_DECIMALS = 3  # integration times are set in 1 us steps

# Why a dark spectrum cannot be used (dark_problem)
DARK_MISSING = "missing"
DARK_SETTINGS_CHANGED = "settings_changed"
DARK_TOO_OLD = "too_old"


@dataclass(frozen=True)
class SpectrometerInfo:
    """Identity and wavelength axis of a connected spectrometer."""

    serial: str
    model: str
    firmware: str
    wavelengths_nm: tuple[float, ...]

    @property
    def pixels(self) -> int:
        """Number of detector pixels."""
        return len(self.wavelengths_nm)


@dataclass(frozen=True, eq=False)
class Spectrum:
    """One acquisition: averaged raw counts per pixel (dark not subtracted).

    ``timestamp_s`` is ``time.time()`` at the end of the acquisition.
    """

    wavelengths_nm: NDArray[np.float64]
    counts: NDArray[np.float64]
    integration_ms: float
    averages: int
    timestamp_s: float

    def peak_fraction(self, band_nm: tuple[float, float] | None = None) -> float:
        """Highest count (inside ``band_nm`` if given) as a fraction of the ADC full scale."""
        counts = self.counts
        if band_nm is not None:
            mask = band_mask(self.wavelengths_nm, band_nm)
            if np.any(mask):
                counts = counts[mask]
        return float(np.max(counts)) / ADC_MAX_COUNTS if counts.size else 0.0


@dataclass(frozen=True, eq=False)
class DarkSpectrum:
    """Counts with the light switched off, valid for one integration time and averaging."""

    counts: NDArray[np.float64]
    integration_ms: float
    averages: int
    timestamp_s: float

    @classmethod
    def from_spectrum(cls, spectrum: Spectrum) -> DarkSpectrum:
        """The dark of an acquisition taken with the light off."""
        return cls(
            counts=np.asarray(spectrum.counts, dtype=float),
            integration_ms=spectrum.integration_ms,
            averages=spectrum.averages,
            timestamp_s=spectrum.timestamp_s,
        )

    def matches(self, integration_ms: float, averages: int) -> bool:
        """True if the dark was taken with these settings (integration time to 1 us)."""
        return (
            round(self.integration_ms, ROUND_DECIMALS) == round(integration_ms, ROUND_DECIMALS)
            and self.averages == averages
        )

    def age_s(self, now_s: float) -> float:
        """Seconds since the dark was taken."""
        return max(0.0, now_s - self.timestamp_s)

    def subtract_from(self, spectrum: Spectrum) -> NDArray[np.float64]:
        """Dark-corrected counts of ``spectrum``."""
        return np.asarray(spectrum.counts, dtype=float) - self.counts


@dataclass(frozen=True)
class AutoIntegrationOptions:
    """Tunables of the auto-integration search (``spectrometer.auto_integration``)."""

    target_fraction: float = 0.8
    tolerance: float = 0.05
    max_iterations: int = 12
    min_ms: float = 0.01
    max_ms: float = 5000.0
    baseline_percentile: float = 5.0
    saturation_fraction: float = 0.98
    search_averages: int = 1

    @classmethod
    def from_mapping(cls, data: dict[str, object]) -> AutoIntegrationOptions:
        """Options from a config mapping; missing keys keep their defaults."""
        default = cls()

        def num(key: str) -> float:
            return float(data.get(key, getattr(default, key)))  # type: ignore[arg-type]

        return cls(
            target_fraction=num("target_fraction"),
            tolerance=num("tolerance"),
            max_iterations=int(num("max_iterations")),
            min_ms=max(num("min_ms"), INTEGRATION_MIN_MS),
            max_ms=min(num("max_ms"), INTEGRATION_MAX_MS),
            baseline_percentile=num("baseline_percentile"),
            saturation_fraction=num("saturation_fraction"),
            search_averages=max(1, int(num("search_averages"))),
        )


@dataclass(frozen=True)
class DarkPolicy:
    """When a dark spectrum is due and how the light is switched off for it.

    ``light_port`` is the spectrometer digital output that switches the source (LED driver or
    shutter); ``None`` means the light cannot be switched by software, so darks are taken by hand
    and never automatically. ``light_off_level`` is the output level that turns the light off.
    ``auto_interval_s``: retake the dark when it is older (``None``: only when the settings change).
    ``max_age_s``: a dark older than this is not used at all.
    """

    light_port: int | None = None
    light_off_level: bool = False
    settle_s: float = 0.3
    auto_interval_s: float | None = None
    max_age_s: float = 1800.0

    @property
    def can_switch_light(self) -> bool:
        """True if the software can switch the light off for a dark."""
        return self.light_port is not None and self.light_port >= 0

    @property
    def automatic(self) -> bool:
        """True if darks are retaken automatically during live view and scans."""
        return self.can_switch_light and self.auto_interval_s is not None


def dark_problem(
    dark: DarkSpectrum | None,
    integration_ms: float,
    averages: int,
    now_s: float,
    policy: DarkPolicy,
) -> str | None:
    """Why ``dark`` cannot be used for the given settings (``DARK_*``), or None if it can.

    With automatic darks the interval is the age limit, otherwise ``policy.max_age_s``.
    """
    if dark is None:
        return DARK_MISSING
    if not dark.matches(integration_ms, averages):
        return DARK_SETTINGS_CHANGED
    limit = policy.auto_interval_s if policy.automatic else policy.max_age_s
    if limit is not None and dark.age_s(now_s) > limit:
        return DARK_TOO_OLD
    return None


def band_mask(wavelengths_nm: NDArray[np.float64], band_nm: tuple[float, float]) -> NDArray:
    """Boolean mask of the pixels inside ``band_nm`` (inclusive, order of the bounds ignored)."""
    lo, hi = sorted(band_nm)
    wl = np.asarray(wavelengths_nm, dtype=float)
    return (wl >= lo) & (wl <= hi)


def band_stats(
    spectrum: Spectrum,
    band_nm: tuple[float, float],
    options: AutoIntegrationOptions,
) -> tuple[float, float, bool]:
    """(peak, baseline, saturated) of the counts inside ``band_nm``.

    The baseline is a low percentile of the band (the dark level plus stray light), so the search
    scales the signal above it. Raises ValueError if the band holds no pixel.
    """
    mask = band_mask(spectrum.wavelengths_nm, band_nm)
    if not np.any(mask):
        raise ValueError(f"no pixel inside the band {band_nm}")
    counts = np.asarray(spectrum.counts, dtype=float)[mask]
    peak = float(np.max(counts))
    baseline = float(np.percentile(counts, options.baseline_percentile))
    return peak, baseline, peak >= ADC_MAX_COUNTS * options.saturation_fraction


def next_integration_ms(
    current_ms: float,
    peak_counts: float,
    baseline_counts: float,
    saturated: bool,
    target_counts: float,
    min_ms: float,
    max_ms: float,
) -> float:
    """Next integration time to try, clamped to ``[min_ms, max_ms]`` and rounded to 1 us.

    Saturated: ``current / 4``. Signal above baseline below 1 % of the target: ``x 10``.
    Otherwise the signal above the baseline is scaled linearly so the peak reaches the target.
    """
    signal = peak_counts - baseline_counts
    target_signal = max(target_counts - baseline_counts, 0.0)
    if saturated:
        proposal = current_ms / SATURATION_DIVISOR
    elif not signal > WEAK_SIGNAL_FRACTION * target_counts:
        proposal = current_ms * WEAK_SIGNAL_GAIN
    else:
        proposal = current_ms * target_signal / signal
    return round(min(max(proposal, min_ms), max_ms), ROUND_DECIMALS)


def is_converged(
    peak_counts: float, baseline_counts: float, target_counts: float, tolerance: float
) -> bool:
    """True if the peak above the baseline is within ``tolerance`` (relative) of the target."""
    target_signal = target_counts - baseline_counts
    if target_signal <= 0.0:
        return False
    return abs((peak_counts - baseline_counts) - target_signal) <= tolerance * target_signal
