"""Spectroscopic rotating-analyser ellipsometry — pure numpy, no Qt or I/O.

Bench geometry (PSA, as in :mod:`polarisation_ui.core.ellipsometry`)::

    broadband LED -> fixed polariser (azimuth P) -> sample (AOI theta) ->
    rotating analyser (KDC101, azimuth A) -> collection lens -> spectrometer

Every spectrometer pixel sees the single-wavelength RAE signal
``I(A, lambda) = I0 * [1 + alpha*cos(2A) + beta*sin(2A)]``, so the linear least-squares fit of
:func:`~polarisation_ui.core.ellipsometry.fit_rae` is solved for all pixels at once (one design
matrix, one right-hand side per pixel). (Psi, Delta) and the pseudo (n, k) of a bare substrate
follow per pixel in closed form; the sign of Delta stays undetermined (RAE measures cos Delta).

For a transparent film on a known substrate, :func:`fit_cauchy_film` fits the thickness and the
Cauchy dispersion ``n(lambda) = A + B / lambda_um**2`` of the film to the Psi/Delta spectra of one
or more angles of incidence, by the same vectorised coarse-to-fine grid search the
single-wavelength film fit uses (no scipy). A spectrum constrains the thickness far better than a
single wavelength, but the thickness axis still has local minima: they are reported as branches.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from polarisation_ui.core.ellipsometry import _local_minima_branches, psi_delta_three_phase
from polarisation_ui.core.spectrometer import DarkSpectrum, Spectrum

__all__ = [
    "SpectralSample",
    "SpectralScan",
    "SpectralRaeFit",
    "SpectralResult",
    "CauchyFilmFit",
    "fit_rae_spectral",
    "psi_delta_spectral",
    "n_k_two_phase_spectral",
    "bin_pixels",
    "evaluate_scan",
    "cauchy_n",
    "parse_nk_table",
    "interpolate_nk",
    "fit_cauchy_film",
]

_MIN_POINTS = 3


@dataclass(frozen=True, eq=False)
class SpectralSample:
    """One spectrum of an analyser scan, with the dark spectrum it is corrected with."""

    analyser_deg: float  # logical analyser angle (relative to the KDC101 zero)
    kdc_position_deg: float  # stage position read back after the move
    spectrum: Spectrum
    dark: DarkSpectrum

    @property
    def corrected(self) -> NDArray[np.float64]:
        """Dark-corrected counts."""
        return self.dark.subtract_from(self.spectrum)


@dataclass(frozen=True, eq=False)
class SpectralScan:
    """A completed analyser scan at one angle of incidence (one row of the AOI series).

    The geometry is stored with the scan, so a later change of the input fields does not alter
    the evaluation of scans already taken.
    """

    aoi_deg: float
    polariser_deg: float
    analyser_offset_deg: float
    n_ambient: float
    samples: tuple[SpectralSample, ...]

    @property
    def wavelengths_nm(self) -> NDArray[np.float64]:
        """Wavelength axis of the spectrometer."""
        return np.asarray(self.samples[0].spectrum.wavelengths_nm, dtype=float)

    @property
    def azimuth_deg(self) -> NDArray[np.float64]:
        """Analyser azimuth of every sample, relative to the plane of incidence."""
        return np.array([s.analyser_deg + self.analyser_offset_deg for s in self.samples])

    @property
    def corrected_counts(self) -> NDArray[np.float64]:
        """Dark-corrected counts, shape ``(samples, pixels)``."""
        return np.vstack([s.corrected for s in self.samples])

    @property
    def darks(self) -> list[DarkSpectrum]:
        """The distinct dark spectra of the scan, in the order they were taken."""
        seen: list[DarkSpectrum] = []
        for sample in self.samples:
            if not any(d is sample.dark for d in seen):
                seen.append(sample.dark)
        return seen

    def evaluate(self, band_nm: tuple[float, float] | None, binning: int) -> SpectralResult:
        """Psi/Delta and pseudo (n, k) spectra of this scan."""
        return evaluate_scan(
            self.wavelengths_nm,
            self.azimuth_deg,
            self.corrected_counts,
            polariser_azimuth_deg=self.polariser_deg,
            aoi_deg=self.aoi_deg,
            n_ambient=self.n_ambient,
            band_nm=band_nm,
            binning=binning,
        )


@dataclass(frozen=True, eq=False)
class SpectralRaeFit:
    """Per-pixel fit of I(A) = I0*(1 + alpha*cos(2A) + beta*sin(2A)); arrays of one length."""

    i0: NDArray[np.float64]
    alpha: NDArray[np.float64]
    beta: NDArray[np.float64]
    residual_rms: NDArray[np.float64]
    modulation: NDArray[np.float64]
    valid: NDArray[np.bool_]
    n_points: int


@dataclass(frozen=True, eq=False)
class SpectralResult:
    """Psi/Delta and the pseudo (n, k) of one scan on its (binned, band-limited) wavelength axis."""

    wavelengths_nm: NDArray[np.float64]
    fit: SpectralRaeFit
    psi_deg: NDArray[np.float64]
    delta_deg: NDArray[np.float64]
    n_pseudo: NDArray[np.float64]
    k_pseudo: NDArray[np.float64]


@dataclass(frozen=True)
class CauchyFilmFit:
    """Fitted transparent Cauchy film: thickness, ``n = a + b / lambda_um**2``, RMS residual (deg).

    ``branches`` lists the alternative ``(thickness_nm, a, mse)`` minima along the thickness axis.
    """

    thickness_nm: float
    a: float
    b: float
    mse: float
    branches: list[tuple[float, float, float]] = field(default_factory=list)


def fit_rae_spectral(
    azimuth_deg: Sequence[float] | NDArray, signal: NDArray[np.float64]
) -> SpectralRaeFit:
    """Fit every column of ``signal`` (analyser positions x pixels) to the RAE harmonics.

    Args:
        azimuth_deg: Analyser azimuth of each row, relative to the plane of incidence.
        signal: Dark-corrected counts, shape ``(len(azimuth_deg), pixels)``.

    Returns:
        SpectralRaeFit; ``valid`` is False for pixels with ``I0 <= 0`` or modulation >= 1.

    Raises:
        ValueError: with fewer than 3 analyser positions or mismatching shapes.
    """
    az = np.radians(np.asarray(azimuth_deg, dtype=float))
    y = np.asarray(signal, dtype=float)
    if y.ndim == 1:
        y = y[:, None]
    n = az.size
    if n < _MIN_POINTS:
        raise ValueError("fit_rae_spectral requires at least 3 analyser positions")
    if y.shape[0] != n:
        raise ValueError(f"signal has {y.shape[0]} rows for {n} analyser positions")
    design = np.column_stack([np.ones(n), np.cos(2 * az), np.sin(2 * az)])
    coeffs, *_ = np.linalg.lstsq(design, y, rcond=None)
    residual_rms = np.sqrt(np.mean((y - design @ coeffs) ** 2, axis=0))
    i0 = coeffs[0]
    with np.errstate(divide="ignore", invalid="ignore"):
        alpha = np.where(i0 != 0, coeffs[1] / i0, np.nan)
        beta = np.where(i0 != 0, coeffs[2] / i0, np.nan)
    modulation = np.hypot(alpha, beta)
    valid = np.isfinite(i0) & (i0 > 0) & (modulation < 1.0) & (np.abs(alpha) < 1.0)
    return SpectralRaeFit(
        i0=i0,
        alpha=alpha,
        beta=beta,
        residual_rms=residual_rms,
        modulation=modulation,
        valid=valid,
        n_points=n,
    )


def psi_delta_spectral(
    fit: SpectralRaeFit, polariser_azimuth_deg: float
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """(Psi, Delta) in degrees per pixel; NaN where the fit is invalid or not invertible.

    Same closed form as :func:`~polarisation_ui.core.ellipsometry.psi_delta_from_fit`; Delta lies
    in [0, 180] degrees.

    Raises:
        ValueError: if the polariser azimuth is 0 or 90 degrees (RAE is blind there).
    """
    tan_p = np.tan(np.radians(polariser_azimuth_deg))
    if tan_p == 0.0 or not np.isfinite(tan_p) or abs(tan_p) > 1e12:
        raise ValueError("polariser_azimuth_deg must not be 0 or 90 deg — RAE is blind there")
    alpha = np.asarray(fit.alpha, dtype=float)
    beta = np.asarray(fit.beta, dtype=float)
    denom_sq = 1.0 - alpha**2
    ok = fit.valid & (denom_sq > 1e-12)
    with np.errstate(divide="ignore", invalid="ignore"):
        tan_psi = np.sqrt((1.0 + alpha) / (1.0 - alpha)) * abs(tan_p)
        cos_delta = np.sign(tan_p) * beta / np.sqrt(denom_sq)
    psi = np.degrees(np.arctan(tan_psi))
    delta = np.degrees(np.arccos(np.clip(cos_delta, -1.0, 1.0)))
    return np.where(ok, psi, np.nan), np.where(ok, delta, np.nan)


def n_k_two_phase_spectral(
    psi_deg: NDArray[np.float64],
    delta_deg: NDArray[np.float64],
    aoi_deg: float,
    n_ambient: float = 1.0,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Pseudo (n, k) of a bare substrate per pixel (vectorised :func:`n_k_two_phase`)."""
    rho = np.tan(np.radians(psi_deg)) * np.exp(1j * np.radians(delta_deg))
    theta = np.radians(aoi_deg)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = (1 - rho) / (1 + rho)
    eps = (n_ambient**2) * np.sin(theta) ** 2 * (1.0 + np.tan(theta) ** 2 * ratio**2)
    nk = np.sqrt(eps)
    return nk.real, -nk.imag


def bin_pixels(values: NDArray[np.float64], binning: int) -> NDArray[np.float64]:
    """Average groups of ``binning`` neighbouring pixels along the last axis (rest dropped)."""
    arr = np.asarray(values, dtype=float)
    if binning <= 1:
        return arr
    usable = (arr.shape[-1] // binning) * binning
    if usable == 0:
        return arr[..., :0]
    trimmed = arr[..., :usable]
    return trimmed.reshape(*arr.shape[:-1], usable // binning, binning).mean(axis=-1)


def evaluate_scan(
    wavelengths_nm: NDArray[np.float64],
    azimuth_deg: Sequence[float] | NDArray,
    counts: NDArray[np.float64],
    *,
    polariser_azimuth_deg: float,
    aoi_deg: float,
    n_ambient: float = 1.0,
    band_nm: tuple[float, float] | None = None,
    binning: int = 1,
) -> SpectralResult:
    """Psi/Delta and pseudo (n, k) spectra of one analyser scan.

    Args:
        wavelengths_nm: Wavelength of every pixel.
        azimuth_deg: Analyser azimuth of every acquisition (relative to the plane of incidence).
        counts: Dark-corrected counts, shape ``(acquisitions, pixels)``.
        polariser_azimuth_deg: Fixed polariser azimuth P.
        aoi_deg: Angle of incidence (NaN gives NaN pseudo n, k).
        n_ambient: Ambient refractive index.
        band_nm: Only pixels inside this band are evaluated (None: all).
        binning: Neighbouring pixels averaged before the fit (noise vs. resolution).
    """
    wl = np.asarray(wavelengths_nm, dtype=float)
    data = np.asarray(counts, dtype=float)
    if band_nm is not None:
        lo, hi = sorted(band_nm)
        mask = (wl >= lo) & (wl <= hi)
        wl, data = wl[mask], data[:, mask]
    wl = bin_pixels(wl, binning)
    data = bin_pixels(data, binning)
    fit = fit_rae_spectral(azimuth_deg, data)
    psi, delta = psi_delta_spectral(fit, polariser_azimuth_deg)
    if np.isfinite(aoi_deg):
        n, k = n_k_two_phase_spectral(psi, delta, aoi_deg, n_ambient)
    else:
        n = k = np.full_like(psi, np.nan)
    return SpectralResult(
        wavelengths_nm=wl, fit=fit, psi_deg=psi, delta_deg=delta, n_pseudo=n, k_pseudo=k
    )


def cauchy_n(wavelengths_nm: NDArray | float, a: NDArray | float, b: NDArray | float) -> NDArray:
    """Cauchy refractive index ``a + b / lambda_um**2`` (b in um^2)."""
    wl_um = np.asarray(wavelengths_nm, dtype=float) / 1000.0
    return np.asarray(a, dtype=float) + np.asarray(b, dtype=float) / wl_um**2


def parse_nk_table(text: str) -> tuple[NDArray, NDArray, NDArray]:
    """Parse a material file: rows of ``wavelength_nm, n[, k]`` (comma, semicolon or whitespace).

    Lines that do not start with a number (headers, comments) are skipped; a missing k is 0.
    The rows are returned sorted by wavelength.

    Raises:
        ValueError: if fewer than two data rows are found.
    """
    rows: list[tuple[float, float, float]] = []
    for line in text.splitlines():
        parts = line.replace(";", " ").replace(",", " ").replace("\t", " ").split()
        if len(parts) < 2:
            continue
        try:
            values = [float(p) for p in parts[:3]]
        except ValueError:
            continue
        rows.append((values[0], values[1], values[2] if len(values) > 2 else 0.0))
    if len(rows) < 2:
        raise ValueError("a material table needs at least two rows 'wavelength_nm, n, k'")
    rows.sort()
    table = np.asarray(rows, dtype=float)
    return table[:, 0], table[:, 1], table[:, 2]


def interpolate_nk(
    table: tuple[NDArray, NDArray, NDArray], wavelengths_nm: NDArray
) -> tuple[NDArray, NDArray]:
    """N and k of a material table at ``wavelengths_nm`` (linear, constant beyond the ends)."""
    wl_t, n_t, k_t = table
    wl = np.asarray(wavelengths_nm, dtype=float)
    return np.interp(wl, wl_t, n_t), np.interp(wl, wl_t, k_t)


def _fold_delta(delta_deg: NDArray) -> NDArray:
    """Fold a model Delta in [0, 360) to [0, 180] like the measured one."""
    return np.where(delta_deg > 180.0, 360.0 - delta_deg, delta_deg)


def fit_cauchy_film(
    aoi_deg: Sequence[float],
    wavelengths_nm: NDArray,
    psi_deg: NDArray,
    delta_deg: NDArray,
    *,
    n_sub: NDArray | float,
    k_sub: NDArray | float,
    n_ambient: float = 1.0,
    d_range: tuple[float, float] = (0.0, 1000.0),
    a_range: tuple[float, float] = (1.3, 2.0),
    b_range: tuple[float, float] = (0.0, 0.02),
    refine_rounds: int = 5,
    grid: tuple[int, int, int] = (120, 24, 9),
    max_wavelengths: int = 80,
) -> CauchyFilmFit:
    """Fit thickness and Cauchy (A, B) of a transparent film to Psi/Delta spectra.

    Args:
        aoi_deg: Angle of incidence of each scan.
        wavelengths_nm: Common wavelength axis of the spectra.
        psi_deg: Measured Psi, shape ``(scans, wavelengths)``; NaN entries are ignored.
        delta_deg: Measured Delta in [0, 180], same shape.
        n_sub: Substrate index, scalar or per wavelength.
        k_sub: Substrate extinction, scalar or per wavelength.
        n_ambient: Ambient refractive index.
        d_range: Thickness search range, nm.
        a_range: Search range of the Cauchy constant A.
        b_range: Search range of the Cauchy constant B, um^2.
        refine_rounds: Coarse-to-fine passes.
        grid: Grid points along (thickness, A, B) per pass.
        max_wavelengths: The spectra are subsampled to at most this many evenly spaced
            wavelengths (the search time grows linearly with them).

    Returns:
        CauchyFilmFit with the RMS residual in degrees and the thickness branches of the first pass.

    Raises:
        ValueError: without scans or without a single finite (Psi, Delta) value.
    """
    aoi = np.asarray(aoi_deg, dtype=float)
    wl = np.asarray(wavelengths_nm, dtype=float)
    psi_m = np.atleast_2d(np.asarray(psi_deg, dtype=float))
    delta_m = np.atleast_2d(np.asarray(delta_deg, dtype=float))
    if aoi.size == 0 or psi_m.shape != (aoi.size, wl.size) or delta_m.shape != psi_m.shape:
        raise ValueError("fit_cauchy_film needs one Psi/Delta spectrum per angle of incidence")
    finite = np.isfinite(psi_m) & np.isfinite(delta_m)
    count = int(np.count_nonzero(finite))
    if count == 0:
        raise ValueError("fit_cauchy_film: no finite Psi/Delta value")
    n_sub_wl = np.broadcast_to(np.asarray(n_sub, dtype=float), wl.shape)
    k_sub_wl = np.broadcast_to(np.asarray(k_sub, dtype=float), wl.shape)
    if max_wavelengths > 0 and wl.size > max_wavelengths:
        keep = np.unique(np.linspace(0, wl.size - 1, max_wavelengths).round().astype(int))
        wl, n_sub_wl, k_sub_wl = wl[keep], n_sub_wl[keep], k_sub_wl[keep]
        psi_m, delta_m, finite = psi_m[:, keep], delta_m[:, keep], finite[:, keep]
        count = int(np.count_nonzero(finite))
    psi_w = np.where(finite, psi_m, 0.0)
    delta_w = np.where(finite, delta_m, 0.0)
    dof = max(2 * count - 3, 1)

    n_d, n_a, n_b = grid
    d_lo, d_hi = d_range
    a_lo, a_hi = a_range
    b_lo, b_hi = b_range
    best = (float("nan"), float("nan"), float("nan"), float("inf"))
    branches: list[tuple[float, float, float]] = []
    for round_idx in range(max(refine_rounds, 1)):
        d_vals = np.linspace(d_lo, d_hi, n_d)
        a_vals = np.linspace(a_lo, a_hi, n_a)
        b_vals = np.linspace(b_lo, b_hi, n_b) if b_hi > b_lo else np.array([b_lo])
        sq = np.full((n_d, n_a, b_vals.size), np.inf)
        d_grid = d_vals[:, None, None]  # (d, a, wl)
        for ib, b in enumerate(b_vals):
            n_film = cauchy_n(wl[None, None, :], a_vals[None, :, None], b)  # (1, a, wl)
            total = np.zeros((n_d, n_a))
            for s in range(aoi.size):
                psi_mod, delta_mod = psi_delta_three_phase(
                    float(aoi[s]), wl, d_grid, n_film, 0.0, n_sub_wl, k_sub_wl, n_ambient
                )
                dpsi = np.where(finite[s], psi_mod - psi_w[s], 0.0)
                ddelta = np.where(finite[s], _fold_delta(delta_mod) - delta_w[s], 0.0)
                total += np.sum(dpsi**2 + ddelta**2, axis=-1)
            sq[:, :, ib] = total
        mse = np.sqrt(sq / dof)
        idx = np.unravel_index(int(np.argmin(mse)), mse.shape)
        best = (
            float(d_vals[idx[0]]),
            float(a_vals[idx[1]]),
            float(b_vals[idx[2]]),
            float(mse[idx]),
        )
        if round_idx == 0:
            flat = mse.reshape(n_d, -1)
            along_d = flat.min(axis=1)
            a_along_d = a_vals[flat.argmin(axis=1) // b_vals.size]
            branches = _local_minima_branches(d_vals, along_d, a_along_d)
        d_step = (d_hi - d_lo) / max(n_d - 1, 1)
        a_step = (a_hi - a_lo) / max(n_a - 1, 1)
        b_step = (b_hi - b_lo) / max(b_vals.size - 1, 1)
        d_lo, d_hi = max(d_range[0], best[0] - 2 * d_step), min(d_range[1], best[0] + 2 * d_step)
        a_lo, a_hi = max(a_range[0], best[1] - 2 * a_step), min(a_range[1], best[1] + 2 * a_step)
        b_lo, b_hi = max(b_range[0], best[2] - 2 * b_step), min(b_range[1], best[2] + 2 * b_step)
    return CauchyFilmFit(thickness_nm=best[0], a=best[1], b=best[2], mse=best[3], branches=branches)
