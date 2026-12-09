"""Tests for core.detector_analysis."""

from __future__ import annotations

import math

import pytest

from polarisation_ui.core.detector_analysis import (
    analyse_gain,
    analyse_profile,
    compare_with_limits,
    detect_return_pass,
)
from polarisation_ui.core.power_calibration import GainCalibration, PowerCalibrationProfile


def _powers(n: int = 20, p_hi: float = 1e-4, p_lo: float = 1e-7) -> list[float]:
    step = (p_lo / p_hi) ** (1.0 / (n - 1))
    return [p_hi * step**i for i in range(n)]


def _cal(
    stage: int,
    slope: float,
    v0: float = -0.005,
    *,
    return_pass: bool = True,
    drift: float = 0.0,
) -> GainCalibration:
    powers = _powers()
    fwd = [(p / slope + v0, p) for p in powers]
    back = [(p / slope + v0 + drift, p) for p in reversed(powers)]
    return GainCalibration(stage, fwd + back if return_pass else fwd)


def test_detect_return_pass() -> None:
    cal = _cal(1, 1e-4)
    assert detect_return_pass(cal.points)
    assert not detect_return_pass(cal.points[:-1])
    assert not detect_return_pass(_cal(1, 1e-4, return_pass=False).points)


def test_clean_data_has_no_warnings() -> None:
    rep = analyse_gain(_cal(1, 1e-4), saturation_V=2.35)
    assert rep.slope_W_per_V == pytest.approx(1e-4)
    assert rep.offset_V == pytest.approx(-0.005)
    assert rep.rms_rel_pct < 1e-6
    assert rep.hysteresis_pct == pytest.approx(0.0, abs=1e-6)
    assert rep.warnings == ()
    assert rep.usable


def test_return_pass_drift_is_reported() -> None:
    rep = analyse_gain(_cal(1, 1e-4, drift=0.05), saturation_V=2.35)
    assert rep.hysteresis_pct is not None and abs(rep.hysteresis_pct) > 0
    assert any("return" in w for w in rep.warnings)


def test_no_hysteresis_without_return_pass() -> None:
    assert analyse_gain(_cal(1, 1e-4, return_pass=False)).hysteresis_pct is None


def test_saturation_limits_usable_maximum() -> None:
    rep = analyse_gain(_cal(1, 1e-4), saturation_V=0.5)
    assert rep.p_max_saturation_W == pytest.approx(1e-4 * 0.505)
    assert rep.p_max_W < rep.p_max_saturation_W
    assert any("saturation" in w for w in rep.warnings)


def test_too_few_points() -> None:
    rep = analyse_gain(GainCalibration(2, [(0.1, 1e-6)]))
    assert not rep.usable
    assert rep.warnings


def test_nonlinearity_detected() -> None:
    cal = GainCalibration(
        1, [(v, 1e-4 * v + 5e-5 * v * v) for v in [0.2 * i for i in range(1, 11)]]
    )
    assert analyse_gain(cal).nonlinearity_pct > 1.0


def test_profile_ratios_stale_factor_and_limits() -> None:
    profile = PowerCalibrationProfile(name="t", adc_saturation_threshold_V=2.35)
    profile.gains[1] = _cal(1, 1e-4)
    profile.gains[2] = _cal(2, 1e-5)
    analysis = analyse_profile(profile, stored_factors={1: 2e-4, 2: 1e-5})
    assert analysis.sensitivity_ratios[1] == pytest.approx(10.0)
    assert analysis.window_overlap_ratios[1] > 1.0
    assert any("gain 1: stored factor" in w for w in analysis.warnings)
    assert not any("gain 2: stored factor" in w for w in analysis.warnings)

    rep2 = analysis.gains[2]
    msgs = compare_with_limits(analysis, {1: (1e-5, 1e-4), 2: (0.0, rep2.p_max_W / 10)})
    assert any("gain 2" in m and "unused" in m for m in msgs)
    assert any("gain 2" in m and "below usable min" in m for m in msgs)
    assert compare_with_limits(analysis, {3: (0.0, 1.0)}) == [
        "gain 3: configured but not calibrated"
    ]
    assert not math.isnan(rep2.nep_W)
