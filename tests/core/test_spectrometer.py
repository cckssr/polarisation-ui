"""Spectra, dark validity and the auto-integration search (core.spectrometer)."""

from __future__ import annotations

import numpy as np
import pytest

from polarisation_ui.core.spectrometer import (
    ADC_MAX_COUNTS,
    DARK_MISSING,
    DARK_SETTINGS_CHANGED,
    DARK_TOO_OLD,
    AutoIntegrationOptions,
    DarkPolicy,
    DarkSpectrum,
    Spectrum,
    band_mask,
    band_stats,
    dark_problem,
    is_converged,
    next_integration_ms,
)

WL = np.linspace(300.0, 1000.0, 701)


def _spectrum(counts: np.ndarray, integration_ms: float = 10.0, averages: int = 1) -> Spectrum:
    return Spectrum(WL, counts, integration_ms, averages, timestamp_s=100.0)


def _dark(integration_ms: float = 10.0, averages: int = 1, t: float = 100.0) -> DarkSpectrum:
    return DarkSpectrum(np.full(WL.size, 1000.0), integration_ms, averages, t)


def test_the_band_mask_ignores_the_order_of_its_bounds() -> None:
    assert np.array_equal(band_mask(WL, (400, 500)), band_mask(WL, (500, 400)))
    assert band_mask(WL, (400, 500)).sum() == 101


def test_a_dark_is_subtracted_pixel_by_pixel() -> None:
    corrected = _dark().subtract_from(_spectrum(np.full(WL.size, 1500.0)))
    assert np.allclose(corrected, 500.0)


def test_a_missing_dark_is_reported() -> None:
    assert dark_problem(None, 10.0, 1, 100.0, DarkPolicy()) == DARK_MISSING


def test_a_dark_of_other_settings_is_not_used() -> None:
    assert dark_problem(_dark(10.0), 12.0, 1, 100.0, DarkPolicy()) == DARK_SETTINGS_CHANGED
    assert dark_problem(_dark(10.0, 1), 10.0, 4, 100.0, DarkPolicy()) == DARK_SETTINGS_CHANGED


def test_an_integration_time_below_one_microsecond_apart_counts_as_equal() -> None:
    assert dark_problem(_dark(10.0), 10.0002, 1, 100.0, DarkPolicy()) is None


def test_a_dark_older_than_the_maximum_age_is_not_used() -> None:
    policy = DarkPolicy(max_age_s=60.0)
    assert dark_problem(_dark(t=0.0), 10.0, 1, 59.0, policy) is None
    assert dark_problem(_dark(t=0.0), 10.0, 1, 61.0, policy) == DARK_TOO_OLD


def test_with_automatic_darks_the_interval_is_the_age_limit() -> None:
    policy = DarkPolicy(light_port=0, auto_interval_s=30.0, max_age_s=600.0)
    assert policy.automatic
    assert dark_problem(_dark(t=0.0), 10.0, 1, 31.0, policy) == DARK_TOO_OLD


def test_without_a_light_output_darks_are_never_automatic() -> None:
    policy = DarkPolicy(light_port=None, auto_interval_s=30.0)
    assert not policy.can_switch_light
    assert not policy.automatic
    assert not DarkPolicy(light_port=-1, auto_interval_s=30.0).can_switch_light


def test_band_stats_only_look_inside_the_band() -> None:
    counts = np.full(WL.size, 1000.0)
    counts[WL < 350] = ADC_MAX_COUNTS  # saturated outside the band must not count
    counts[(WL > 500) & (WL < 510)] = 30000.0
    peak, baseline, saturated = band_stats(_spectrum(counts), (400, 800), AutoIntegrationOptions())
    assert peak == 30000.0
    assert baseline == 1000.0
    assert not saturated


def test_band_stats_reject_an_empty_band() -> None:
    with pytest.raises(ValueError):
        band_stats(_spectrum(np.zeros(WL.size)), (1200, 1300), AutoIntegrationOptions())


def test_a_saturated_probe_quarters_the_integration_time() -> None:
    assert next_integration_ms(40.0, 65535, 1000, True, 52000, 0.01, 5000) == 10.0


def test_a_probe_without_signal_multiplies_the_integration_time_by_ten() -> None:
    assert next_integration_ms(1.0, 1001, 1000, False, 52000, 0.01, 5000) == 10.0


def test_the_signal_above_the_baseline_is_scaled_to_the_target() -> None:
    # 10 ms gives 11000 - 1000 = 10000 counts of signal; the target needs 51000
    assert next_integration_ms(10.0, 11000, 1000, False, 52000, 0.01, 5000) == 51.0


def test_the_next_integration_time_is_clamped() -> None:
    assert next_integration_ms(4000.0, 2000, 1000, False, 52000, 0.01, 5000) == 5000.0
    assert next_integration_ms(0.02, 65535, 1000, True, 52000, 0.01, 5000) == 0.01


def test_convergence_is_relative_to_the_signal_above_the_baseline() -> None:
    assert is_converged(51000, 1000, 52000, 0.05)
    assert not is_converged(45000, 1000, 52000, 0.05)
    assert not is_converged(1000, 60000, 52000, 0.05)


def test_auto_integration_options_come_from_a_mapping_with_limits() -> None:
    options = AutoIntegrationOptions.from_mapping({"min_ms": 0.0, "max_ms": 1e9, "tolerance": 0.1})
    assert options.min_ms == pytest.approx(0.009)
    assert options.max_ms == 59000.0
    assert options.tolerance == 0.1
    assert options.target_fraction == AutoIntegrationOptions().target_fraction


def test_the_peak_fraction_uses_the_band_when_given() -> None:
    counts = np.full(WL.size, 0.0)
    counts[0] = ADC_MAX_COUNTS
    counts[400] = ADC_MAX_COUNTS / 2
    spectrum = _spectrum(counts)
    assert spectrum.peak_fraction() == 1.0
    assert spectrum.peak_fraction((600, 800)) == pytest.approx(0.5)
