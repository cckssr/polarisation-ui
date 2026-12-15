"""Spectroscopic RAE: per-pixel fit, Psi/Delta, pseudo n/k and the Cauchy film fit."""

from __future__ import annotations

import numpy as np
import pytest

from polarisation_ui.core.ellipsometry import (
    fit_rae,
    n_k_two_phase,
    psi_delta_from_fit,
    psi_delta_three_phase,
    rho_from_psi_delta,
)
from polarisation_ui.core.spectro_ellipsometry import (
    SpectralSample,
    SpectralScan,
    bin_pixels,
    cauchy_n,
    evaluate_scan,
    fit_cauchy_film,
    fit_rae_spectral,
    interpolate_nk,
    n_k_two_phase_spectral,
    parse_nk_table,
    psi_delta_spectral,
)
from polarisation_ui.core.spectrometer import DarkSpectrum, Spectrum

WL = np.linspace(420.0, 760.0, 120)
P = 45.0
ANALYSER = np.arange(0.0, 180.0, 10.0)


def _rae_signal(psi: np.ndarray, delta: np.ndarray, i0: float = 1000.0) -> np.ndarray:
    """Analyser positions x pixels for the given (Psi, Delta) spectra (polariser at P)."""
    tan_p = np.tan(np.radians(P))
    tan_psi = np.tan(np.radians(psi))
    denom = tan_psi**2 + tan_p**2
    alpha = (tan_psi**2 - tan_p**2) / denom
    beta = 2 * tan_psi * np.cos(np.radians(delta)) * tan_p / denom
    a = np.radians(ANALYSER)[:, None]
    return i0 * (1 + alpha[None] * np.cos(2 * a) + beta[None] * np.sin(2 * a))


def _film(aoi: float, d: float = 120.0, a: float = 1.46, b: float = 0.0035):
    psi, delta = psi_delta_three_phase(aoi, WL, d, cauchy_n(WL, a, b), 0.0, 3.88, 0.02)
    return psi, np.where(delta > 180, 360 - delta, delta)


def test_the_spectral_fit_equals_the_single_wavelength_fit_per_pixel() -> None:
    psi, delta = _film(70.0)
    signal = _rae_signal(psi, delta) + np.random.default_rng(3).normal(
        0, 2, (ANALYSER.size, WL.size)
    )
    fit = fit_rae_spectral(ANALYSER, signal)
    psi_s, delta_s = psi_delta_spectral(fit, P)
    for pixel in (0, 37, 119):
        single = fit_rae(ANALYSER, signal[:, pixel])
        assert fit.i0[pixel] == pytest.approx(single.i0)
        assert fit.alpha[pixel] == pytest.approx(single.alpha)
        assert fit.beta[pixel] == pytest.approx(single.beta)
        assert fit.residual_rms[pixel] == pytest.approx(single.residual_rms)
        psi_1, delta_1 = psi_delta_from_fit(single, P)
        assert psi_s[pixel] == pytest.approx(psi_1)
        assert delta_s[pixel] == pytest.approx(delta_1)


def test_psi_and_delta_are_recovered_from_a_noiseless_scan() -> None:
    psi, delta = _film(65.0)
    fit = fit_rae_spectral(ANALYSER, _rae_signal(psi, delta))
    psi_s, delta_s = psi_delta_spectral(fit, P)
    assert np.allclose(psi_s, psi, atol=1e-9)
    assert np.allclose(delta_s, delta, atol=1e-6)


def test_a_negative_polariser_azimuth_gives_the_same_delta() -> None:
    psi, delta = _film(70.0)
    tan_p = np.tan(np.radians(-P))
    tan_psi = np.tan(np.radians(psi))
    denom = tan_psi**2 + tan_p**2
    alpha = (tan_psi**2 - tan_p**2) / denom
    beta = 2 * tan_psi * np.cos(np.radians(delta)) * tan_p / denom
    a = np.radians(ANALYSER)[:, None]
    signal = 1 + alpha[None] * np.cos(2 * a) + beta[None] * np.sin(2 * a)
    _, delta_s = psi_delta_spectral(fit_rae_spectral(ANALYSER, signal), -P)
    assert np.allclose(delta_s, delta, atol=1e-6)


def test_dark_pixels_are_invalid_and_give_nan() -> None:
    psi, delta = _film(70.0)
    signal = _rae_signal(psi, delta)
    signal[:, 5] = 0.0
    fit = fit_rae_spectral(ANALYSER, signal)
    psi_s, delta_s = psi_delta_spectral(fit, P)
    assert not fit.valid[5]
    assert np.isnan(psi_s[5]) and np.isnan(delta_s[5])
    assert np.isfinite(psi_s[6])


def test_the_spectral_fit_needs_three_positions_and_matching_rows() -> None:
    with pytest.raises(ValueError):
        fit_rae_spectral([0, 45], np.ones((2, 4)))
    with pytest.raises(ValueError):
        fit_rae_spectral([0, 45, 90], np.ones((4, 4)))


def test_rae_is_blind_with_the_polariser_in_the_plane_of_incidence() -> None:
    fit = fit_rae_spectral(ANALYSER, np.ones((ANALYSER.size, 3)) * 5)
    with pytest.raises(ValueError):
        psi_delta_spectral(fit, 0.0)
    with pytest.raises(ValueError):
        psi_delta_spectral(fit, 90.0)


def test_the_vectorised_pseudo_nk_matches_the_scalar_inversion() -> None:
    psi, delta = _film(70.0)
    n, k = n_k_two_phase_spectral(psi, delta, 70.0, 1.0)
    for pixel in (0, 60, 119):
        n_1, k_1 = n_k_two_phase(rho_from_psi_delta(psi[pixel], delta[pixel]), 70.0, 1.0)
        assert n[pixel] == pytest.approx(n_1)
        assert k[pixel] == pytest.approx(k_1)


def test_a_bare_substrate_gives_back_its_own_nk() -> None:
    psi, delta = psi_delta_three_phase(70.0, WL, 0.0, 1.5, 0.0, 3.88, 0.02)
    n, k = n_k_two_phase_spectral(psi, delta, 70.0)
    assert np.allclose(n, 3.88, atol=1e-6)
    assert np.allclose(k, 0.02, atol=1e-6)


def test_binning_averages_neighbouring_pixels_and_drops_the_rest() -> None:
    values = np.arange(10.0)
    assert np.array_equal(bin_pixels(values, 3), [1.0, 4.0, 7.0])
    assert np.array_equal(bin_pixels(values, 1), values)
    assert bin_pixels(np.ones((2, 7)), 2).shape == (2, 3)


def test_evaluate_scan_limits_the_band_and_bins() -> None:
    psi, delta = _film(70.0)
    result = evaluate_scan(
        WL,
        ANALYSER,
        _rae_signal(psi, delta),
        polariser_azimuth_deg=P,
        aoi_deg=70.0,
        band_nm=(500, 700),
        binning=2,
    )
    assert result.wavelengths_nm.min() >= 500 and result.wavelengths_nm.max() <= 700
    inside = (WL >= 500) & (WL <= 700)
    assert result.psi_deg.size == inside.sum() // 2
    assert np.all(np.isfinite(result.n_pseudo))


def test_evaluate_scan_without_an_angle_of_incidence_has_no_pseudo_nk() -> None:
    psi, delta = _film(70.0)
    result = evaluate_scan(
        WL, ANALYSER, _rae_signal(psi, delta), polariser_azimuth_deg=P, aoi_deg=float("nan")
    )
    assert np.all(np.isfinite(result.psi_deg))
    assert np.all(np.isnan(result.n_pseudo))


def test_a_scan_is_evaluated_from_its_dark_corrected_samples() -> None:
    psi, delta = _film(70.0)
    signal = _rae_signal(psi, delta)
    dark = DarkSpectrum(np.full(WL.size, 1500.0), 10.0, 1, 0.0)
    samples = tuple(
        SpectralSample(
            analyser_deg=a - 135.0,
            kdc_position_deg=a - 135.0,
            spectrum=Spectrum(WL, row + 1500.0, 10.0, 1, 1.0),
            dark=dark,
        )
        for a, row in zip(ANALYSER, signal, strict=True)
    )
    scan = SpectralScan(70.0, P, 135.0, 1.0, samples)
    assert np.allclose(scan.azimuth_deg, ANALYSER)
    assert scan.darks == [dark]
    result = scan.evaluate(None, 1)
    assert np.allclose(result.psi_deg, psi, atol=1e-9)


def test_the_cauchy_fit_recovers_a_film_from_three_angles_of_incidence() -> None:
    aoi = [65.0, 70.0, 75.0]
    spectra = [_film(a) for a in aoi]
    fit = fit_cauchy_film(
        aoi,
        WL,
        np.array([s[0] for s in spectra]),
        np.array([s[1] for s in spectra]),
        n_sub=3.88,
        k_sub=0.02,
        d_range=(0, 600),
    )
    assert fit.thickness_nm == pytest.approx(120.0, abs=1.5)
    assert fit.a == pytest.approx(1.46, abs=0.01)
    assert fit.mse < 0.2
    assert fit.branches


def test_the_cauchy_fit_ignores_nan_values_and_rejects_empty_data() -> None:
    psi, delta = _film(70.0)
    psi = psi.copy()
    psi[:10] = np.nan
    fit = fit_cauchy_film(
        [70.0], WL, psi[None], delta[None], n_sub=3.88, k_sub=0.02, d_range=(0, 400)
    )
    assert fit.thickness_nm == pytest.approx(120.0, abs=3.0)
    with pytest.raises(ValueError):
        fit_cauchy_film(
            [70.0], WL, np.full((1, WL.size), np.nan), delta[None], n_sub=3.88, k_sub=0.0
        )
    with pytest.raises(ValueError):
        fit_cauchy_film(
            [], WL, np.empty((0, WL.size)), np.empty((0, WL.size)), n_sub=3.88, k_sub=0.0
        )


def test_a_material_table_is_parsed_sorted_and_interpolated() -> None:
    text = "# Si\nwavelength_nm;n;k\n600;3.94;0.025\n400, 5.57, 0.39\n800\t3.69\t0.006\n500 4.30\n"
    table = parse_nk_table(text)
    assert list(table[0]) == [400.0, 500.0, 600.0, 800.0]
    assert table[2][1] == 0.0  # missing k
    n, k = interpolate_nk(table, np.array([300.0, 700.0, 900.0]))
    assert n[0] == 5.57 and n[2] == 3.69  # constant beyond the ends
    assert n[1] == pytest.approx((3.94 + 3.69) / 2)
    with pytest.raises(ValueError):
        parse_nk_table("header only\n500 1.5\n")
