"""Quality analysis of a PD-TIA power-calibration profile.

``GainCalibration.fit`` only yields ``(slope, V0)``. This module judges how far
that fit can be trusted and where each gain stage is usable, using the extra
information recorded by the auto-calibration (ND-curve power reference, return
pass, ADC saturation threshold, dark end of the ND range):

- relative residuals of the fit (rms / worst / per power decade),
- curvature (nonlinearity) of the voltage→power relation,
- forward-vs-return-pass voltage disagreement at matched power (hysteresis /
  drift) when the sweep contains a return pass,
- noise-equivalent power (NEP) and the usable power window ``[p_min, p_max]``,
- the sensitivity ratio between adjacent gain stages,
- a comparison of the usable windows with the configured auto-switch windows
  (``pdtia.gain_auto_switch_power_W``).

Pure Python + numpy — no PySide6, no Qt, no hardware I/O.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .power_calibration import (
    VALID_GAIN_STAGES,
    GainCalibration,
    PowerCalibrationProfile,
)

NEP_SIGMAS = 3.0
"""NEP is this many standard deviations of the absolute residual near the dark end."""
PRECISION_TARGET_PCT = 1.0
"""Relative noise the *lower* usable bound must stay below (1 σ)."""
HEADROOM = 0.9
"""Fraction of the calibrated/saturation-limited maximum power treated as usable."""
RESIDUAL_WARN_PCT = 2.0
HYSTERESIS_WARN_PCT = 1.0
NONLINEARITY_WARN_PCT = 2.0
STALE_FACTOR_WARN_PCT = 1.0
WINDOW_WASTE_FACTOR = 3.0
"""Warn when a configured upper bound is this many times below the usable maximum."""
_MIN_POINTS = 4
_NOISE_POINTS = 20


@dataclass(frozen=True)
class GainFitReport:
    """Fit quality and usable range of one gain stage."""

    gain_stage: int
    n_points: int
    slope_W_per_V: float | None
    offset_V: float
    rms_rel_pct: float = math.nan
    max_rel_pct: float = math.nan
    decade_bias_pct: tuple[tuple[float, float], ...] = ()
    """``(mean_power_W, mean_rel_residual_pct)`` per power quintile, low to high."""
    nonlinearity_pct: float = math.nan
    hysteresis_pct: float | None = None
    """Largest return-minus-forward voltage difference at matched power, in % of full
    scale (signed); None without a return pass."""
    nep_W: float = math.nan
    p_min_W: float = math.nan
    p_max_calibrated_W: float = math.nan
    p_max_saturation_W: float = math.nan
    """Power at the ADC saturation threshold, extrapolated from the fit."""
    p_max_W: float = math.nan
    """Usable maximum: ``HEADROOM * min(calibrated maximum, saturation-limited)``."""
    warnings: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        """True when a fit exists and ``p_min_W < p_max_W``."""
        return (
            self.slope_W_per_V is not None
            and math.isfinite(self.p_min_W)
            and math.isfinite(self.p_max_W)
            and self.p_min_W < self.p_max_W
        )


@dataclass(frozen=True)
class ProfileAnalysis:
    """Per-gain reports plus the cross-gain view."""

    gains: dict[int, GainFitReport]
    sensitivity_ratios: dict[int, float]
    """``slope(g) / slope(g+1)``: how much more sensitive stage g+1 is than stage g."""
    window_overlap_ratios: dict[int, float]
    """``p_max(g+1) / p_min(g)``: > 1 means the usable windows of g and g+1 overlap."""
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def recommended_windows(self) -> dict[int, tuple[float, float]]:
        """Usable ``(min_W, max_W)`` per usable gain stage."""
        return {g: (r.p_min_W, r.p_max_W) for g, r in self.gains.items() if r.usable}


def detect_return_pass(points: list[tuple[float, float]]) -> bool:
    """True when *points* are a forward sweep followed by its mirrored return pass.

    The auto-calibration visits the same target powers in reverse order on the
    way back, so the power sequence is a palindrome.
    """
    n = len(points)
    if n < 2 or n % 2:
        return False
    powers = [p for _, p in points]
    return all(
        math.isclose(powers[i], powers[n - 1 - i], rel_tol=1e-6, abs_tol=0.0) for i in range(n // 2)
    )


def analyse_gain(
    cal: GainCalibration,
    saturation_V: float | None = None,
) -> GainFitReport:
    """Analyse the fit quality and usable power window of one gain stage."""
    fitted = cal.fit()
    pts = [(v, p) for v, p in cal.points if math.isfinite(v) and math.isfinite(p) and p > 0]
    if fitted is None or len(pts) < _MIN_POINTS:
        return GainFitReport(
            gain_stage=cal.gain_stage,
            n_points=len(pts),
            slope_W_per_V=None if fitted is None else fitted[0],
            offset_V=0.0 if fitted is None else fitted[1],
            warnings=(f"gain {cal.gain_stage}: too few usable points ({len(pts)})",),
        )

    slope, v0 = fitted
    volts = np.array([v for v, _ in pts])
    watts = np.array([p for _, p in pts])
    resid = slope * (volts - v0) - watts
    rel = resid / watts * 100.0
    warnings: list[str] = []
    stage = cal.gain_stage

    rms = float(np.sqrt(np.mean(rel**2)))
    worst = float(np.max(np.abs(rel)))
    order = np.argsort(watts)
    bias = tuple(
        (float(watts[idx].mean()), float(rel[idx].mean()))
        for idx in np.array_split(order, 5)
        if len(idx)
    )
    if worst > RESIDUAL_WARN_PCT:
        warnings.append(f"gain {stage}: worst fit residual {worst:.1f} % > {RESIDUAL_WARN_PCT} %")

    nonlin = _nonlinearity_pct(volts, watts, slope, v0)
    if math.isfinite(nonlin) and nonlin > NONLINEARITY_WARN_PCT:
        warnings.append(f"gain {stage}: nonlinearity {nonlin:.1f} % of full scale")

    hysteresis = None
    if detect_return_pass(cal.points):
        # Same target powers on both passes: compare the voltages at matched
        # power. A slope comparison would miss a constant shift (it only moves V0).
        n = len(cal.points)
        fwd_v = np.array([v for v, _ in cal.points[: n // 2]])
        back_v = np.array([v for v, _ in cal.points[n // 2 :]][::-1])
        dv = back_v - fwd_v
        full_scale = float(np.max(fwd_v) - v0)
        if full_scale > 0:
            hysteresis = float(dv[np.argmax(np.abs(dv))]) / full_scale * 100.0
            if abs(hysteresis) > HYSTERESIS_WARN_PCT:
                warnings.append(
                    f"gain {stage}: return pass differs from forward pass by "
                    f"{hysteresis:+.1f} % of full scale"
                )

    low = order[: min(_NOISE_POINTS, len(order))]
    sigma_W = float(np.std(resid[low]))
    nep = NEP_SIGMAS * sigma_W
    # Lowest power with relative 1-sigma noise below the precision target.
    p_min = max(nep, sigma_W * 100.0 / PRECISION_TARGET_PCT)

    p_cal_max = float(watts.max())
    p_sat = slope * (saturation_V - v0) if saturation_V is not None else math.inf
    p_max = HEADROOM * min(p_cal_max, p_sat)
    if p_sat < p_cal_max:
        warnings.append(f"gain {stage}: calibrated points exceed the saturation threshold")

    return GainFitReport(
        gain_stage=stage,
        n_points=len(pts),
        slope_W_per_V=slope,
        offset_V=v0,
        rms_rel_pct=rms,
        max_rel_pct=worst,
        decade_bias_pct=bias,
        nonlinearity_pct=nonlin,
        hysteresis_pct=hysteresis,
        nep_W=nep,
        p_min_W=p_min,
        p_max_calibrated_W=p_cal_max,
        p_max_saturation_W=p_sat if math.isfinite(p_sat) else math.nan,
        p_max_W=p_max,
        warnings=tuple(warnings),
    )


def _nonlinearity_pct(volts: np.ndarray, watts: np.ndarray, slope: float, v0: float) -> float:
    """Quadratic contribution at the largest voltage, in % of the power there.

    Fits ``P = s·(V − V0) + q·V²`` with relative weights and returns
    ``|q|·Vmax² / P(Vmax) · 100``.
    """
    if len(volts) < 3:
        return math.nan
    design = np.vstack([volts - v0, volts**2]).T / watts[:, None]
    try:
        coeffs, *_ = np.linalg.lstsq(design, np.ones(len(watts)), rcond=None)
    except np.linalg.LinAlgError:
        return math.nan
    q = coeffs[1]
    vmax = float(volts.max())
    p_at_max = float(coeffs[0] * (vmax - v0) + q * vmax**2)
    return abs(float(q)) * vmax**2 / p_at_max * 100.0 if p_at_max > 0 else math.nan


def analyse_profile(
    profile: PowerCalibrationProfile,
    saturation_V: float | None = None,
    stored_factors: dict[int, float] | None = None,
) -> ProfileAnalysis:
    """Analyse every gain stage of *profile* and the transitions between them.

    Args:
        profile: loaded calibration profile.
        saturation_V: ADC saturation threshold; defaults to the profile's own
            ``adc_saturation_threshold_V``.
        stored_factors: ``conversion_factor_W_per_V`` values as stored in the
            file (``load`` recomputes them from the points); a mismatch with
            the current fit flags a file written by an older fit.
    """
    sat = saturation_V if saturation_V is not None else profile.adc_saturation_threshold_V
    reports = {
        stage: analyse_gain(profile.gain_cal(stage), sat)
        for stage in VALID_GAIN_STAGES
        if profile.gain_cal(stage).points
    }
    warnings: list[str] = [w for r in reports.values() for w in r.warnings]

    sensitivity: dict[int, float] = {}
    overlap: dict[int, float] = {}
    for g in sorted(reports):
        nxt = reports.get(g + 1)
        cur = reports[g]
        if nxt is None or cur.slope_W_per_V is None or nxt.slope_W_per_V is None:
            continue
        sensitivity[g] = cur.slope_W_per_V / nxt.slope_W_per_V
        if cur.usable and nxt.usable:
            overlap[g] = nxt.p_max_W / cur.p_min_W
            if overlap[g] <= 1.0:
                warnings.append(f"gains {g}/{g + 1}: usable windows do not overlap")

    for stage, stored in (stored_factors or {}).items():
        rep = reports.get(stage)
        if rep is None or rep.slope_W_per_V is None or not stored:
            continue
        dev = 100.0 * (stored - rep.slope_W_per_V) / rep.slope_W_per_V
        if abs(dev) > STALE_FACTOR_WARN_PCT:
            warnings.append(
                f"gain {stage}: stored factor differs from the current fit by {dev:+.0f} % "
                "(file written by an older fit)"
            )

    return ProfileAnalysis(
        gains=reports,
        sensitivity_ratios=sensitivity,
        window_overlap_ratios=overlap,
        warnings=tuple(warnings),
    )


def compare_with_limits(
    analysis: ProfileAnalysis,
    limits: dict[int, tuple[float, float]],
) -> list[str]:
    """Compare configured auto-switch windows with the measured usable windows."""
    out: list[str] = []
    for stage, (lo, hi) in sorted(limits.items()):
        rep = analysis.gains.get(stage)
        if rep is None or not rep.usable:
            out.append(f"gain {stage}: configured but not calibrated")
            continue
        if hi > rep.p_max_W:
            out.append(
                f"gain {stage}: configured max {hi:.2e} W exceeds usable max {rep.p_max_W:.2e} W"
            )
        elif hi * WINDOW_WASTE_FACTOR < rep.p_max_W:
            out.append(
                f"gain {stage}: configured max {hi:.2e} W is {rep.p_max_W / hi:.0f}x below "
                f"usable max {rep.p_max_W:.2e} W (dynamic range left unused)"
            )
        if lo < rep.p_min_W:
            out.append(
                f"gain {stage}: configured min {lo:.2e} W is below usable min {rep.p_min_W:.2e} W"
            )
    ordered = sorted(limits)
    for g, nxt in zip(ordered, ordered[1:], strict=False):
        if limits[g][0] > limits[nxt][1]:
            out.append(f"gains {g}/{nxt}: configured windows leave a gap")
    return out
