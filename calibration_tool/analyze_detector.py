"""Detector calibration analysis.

Reads a power-calibration JSON profile (as produced by
``polarisation_ui.core.power_calibration.PowerCalibrationProfile.save``) and
fits a watts-per-volt linear regression for each PD-TIA gain stage present in
the file, reporting slope, intercept, R², residuals, RMSE, and dynamic range
(plain least squares, kept for reference).

It then runs the main app's own analysis (``polarisation_ui.core.detector_analysis``)
on the *same* weighted fit the application uses for live power conversion:
relative residuals per power decade, curvature, forward/return-pass difference,
noise-equivalent power, the usable power window per gain, sensitivity ratios, and
a comparison with the configured auto-switch windows (``pdtia.gain_auto_switch_power_W``).

Usage:
    python analyze_detector.py Det_A.json
    python analyze_detector.py Det_A.json --no-plot
    python analyze_detector.py Det_A.json --save-plot Det_A_analysis.png
    python analyze_detector.py Det_A.json --app-config path/to/config.json
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import matplotlib.gridspec as gridspec
import matplotlib.pyplot as plt
import numpy as np
from scipy import stats

try:
    from polarisation_ui.core.detector_analysis import (
        ProfileAnalysis,
        analyse_profile,
        compare_with_limits,
    )
    from polarisation_ui.core.power_calibration import (
        PowerCalibrationProfile,
        load_gain_power_limits,
    )
except ImportError:  # run from a checkout without an editable install
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from polarisation_ui.core.detector_analysis import (
        ProfileAnalysis,
        analyse_profile,
        compare_with_limits,
    )
    from polarisation_ui.core.power_calibration import (
        PowerCalibrationProfile,
        load_gain_power_limits,
    )

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "polarisation_ui" / "config.json"


@dataclass
class GainAnalysis:
    """Linear-fit results for one PD-TIA gain stage's calibration points."""

    gain_id: str
    voltages: np.ndarray
    powers: np.ndarray
    slope: float  # W/V  (optical power per sensor volt)
    intercept: float  # W    (dark / zero-light power offset)
    r_squared: float
    residuals: np.ndarray
    rmse: float  # W
    max_abs_residual: float  # W
    v_range: tuple[float, float]
    p_range: tuple[float, float]
    dynamic_range_db: float


def _load_json(path: Path) -> dict:
    """Load the full raw calibration JSON, unfiltered."""
    with path.open() as f:
        return json.load(f)


def _load_points(path: Path) -> dict[str, list[list[float]]]:
    """Extract only the gain->points mapping from the JSON, ignoring all other fields."""
    data = _load_json(path)
    gains_raw: dict = data.get("gains", {})
    return {gain_id: entry["points"] for gain_id, entry in gains_raw.items() if entry.get("points")}


def _analyze_gain(gain_id: str, points: list[list[float]]) -> GainAnalysis:
    """Fit a watts-per-volt linear regression to one gain stage's (V, W) points."""
    arr = np.asarray(points, dtype=float)
    voltages = arr[:, 0]
    powers = arr[:, 1]

    result = stats.linregress(voltages, powers)
    slope = result.slope
    intercept = result.intercept
    r_squared = result.rvalue**2

    fitted = slope * voltages + intercept
    residuals = powers - fitted
    rmse = float(np.sqrt(np.mean(residuals**2)))
    max_abs_residual = float(np.max(np.abs(residuals)))

    v_range = (float(voltages.min()), float(voltages.max()))
    p_range = (float(powers.min()), float(powers.max()))

    p_max = powers.max()
    # Dark power estimate: use the intercept if physically meaningful (>0),
    # otherwise fall back to the minimum measured power.
    dark = max(intercept, powers.min())
    dynamic_range_db = 20 * np.log10(p_max / dark) if dark > 0 else float("inf")

    return GainAnalysis(
        gain_id=gain_id,
        voltages=voltages,
        powers=powers,
        slope=slope,
        intercept=intercept,
        r_squared=r_squared,
        residuals=residuals,
        rmse=rmse,
        max_abs_residual=max_abs_residual,
        v_range=v_range,
        p_range=p_range,
        dynamic_range_db=dynamic_range_db,
    )


def _print_report(results: list[GainAnalysis], source_name: str) -> None:
    """Print a human-readable calibration report to stdout."""
    sep = "=" * 72
    hyphen_sep = "-" * 72

    print(sep)
    print(f"  DETECTOR CALIBRATION ANALYSIS  —  {source_name}")
    print(sep)
    print()

    # Summary table
    col = "{:>6}  {:>6}  {:>12}  {:>12}  {:>8}  {:>10}  {:>10}"
    print(col.format("Gain", "Points", "Slope (W/V)", "Offset (W)", "R²", "RMSE (W)", "DR (dB)"))
    print(hyphen_sep)
    for r in results:
        print(
            col.format(
                r.gain_id,
                len(r.voltages),
                f"{r.slope:.6e}",
                f"{r.intercept:.3e}",
                f"{r.r_squared:.6f}",
                f"{r.rmse:.3e}",
                (f"{r.dynamic_range_db:.1f}" if r.dynamic_range_db != float("inf") else "  inf"),
            )
        )
    print()

    # Per-gain detail
    for r in results:
        print(f"  Gain {r.gain_id}")
        print(f"    Voltage range   : {r.v_range[0]:.4f} V  →  {r.v_range[1]:.4f} V")
        print(f"    Power range     : {r.p_range[0]:.3e} W  →  {r.p_range[1]:.3e} W")
        print(f"    Sensitivity     : {1 / r.slope:.3e} V/W   (= 1/slope)")
        print(f"    Dark offset     : {r.intercept:.3e} W")
        print(f"    Linearity R²    : {r.r_squared:.8f}")
        print(
            f"    RMSE            : {r.rmse:.3e} W  "
            f"({100 * r.rmse / r.p_range[1]:.3f}% of full scale)"
        )
        print(f"    Max residual    : {r.max_abs_residual:.3e} W")
        print(f"    Dynamic range   : {r.dynamic_range_db:.1f} dB")
        print()

    # Cross-gain comparison
    if len(results) > 1:
        ref = results[0]
        print(f"  Cross-gain sensitivity (relative to gain {ref.gain_id})")
        print(hyphen_sep)
        col2 = "{:>6}  {:>14}  {:>10}  {:>10}"
        print(col2.format("Gain", "Sens. (V/W)", "Ratio", "Ratio (dB)"))
        for r in results:
            sens = 1.0 / r.slope
            ratio = r.slope / ref.slope
            ratio_db = 20 * np.log10(ratio)
            print(col2.format(r.gain_id, f"{sens:.4e}", f"{ratio:.4f}", f"{ratio_db:.2f}"))
        print()
        print("  Voltage range overlap between adjacent gains")
        for i in range(len(results) - 1):
            a, b = results[i], results[i + 1]
            overlap_lo = max(a.v_range[0], b.v_range[0])
            overlap_hi = min(a.v_range[1], b.v_range[1])
            if overlap_lo <= overlap_hi:
                print(
                    f"    Gain {a.gain_id} ↔ Gain {b.gain_id}: "
                    f"overlap {overlap_lo:.3f} – {overlap_hi:.3f} V"
                )
            else:
                gap = overlap_lo - overlap_hi
                print(f"    Gain {a.gain_id} ↔ Gain {b.gain_id}: gap of {gap:.3f} V (no overlap)")
        print()

    print(sep)


def _print_app_fit_report(
    analysis: ProfileAnalysis,
    limits: dict[int, tuple[float, float]],
    sep: str,
) -> None:
    """Print the weighted-fit analysis the application itself relies on."""
    print("  Application fit (weighted, P = slope * (V - V0)) and usable windows")
    print(sep)
    col = "{:>5}  {:>12}  {:>9}  {:>8}  {:>8}  {:>8}  {:>8}  {:>10}  {:>10}"
    print(
        col.format(
            "Gain",
            "Slope (W/V)",
            "V0 (mV)",
            "rms %",
            "max %",
            "nonlin %",
            "return %",
            "min (W)",
            "max (W)",
        )
    )
    for stage, r in analysis.gains.items():
        if r.slope_W_per_V is None:
            print(f"{stage:>5}  no usable fit")
            continue
        hyst = "-" if r.hysteresis_pct is None else f"{r.hysteresis_pct:+.2f}"
        print(
            col.format(
                stage,
                f"{r.slope_W_per_V:.4e}",
                f"{r.offset_V * 1e3:+.2f}",
                f"{r.rms_rel_pct:.2f}",
                f"{r.max_rel_pct:.2f}",
                f"{r.nonlinearity_pct:.2f}",
                hyst,
                f"{r.p_min_W:.2e}",
                f"{r.p_max_W:.2e}",
            )
        )
    print()
    print("  Mean relative residual per power quintile (low -> high), %")
    for stage, r in analysis.gains.items():
        cells = "  ".join(f"{p:.1e}W:{b:+.2f}" for p, b in r.decade_bias_pct)
        print(f"    Gain {stage}: {cells}")
    print()
    if analysis.sensitivity_ratios:
        print(
            "  Sensitivity ratio slope(g)/slope(g+1) and usable-window overlap p_max(g+1)/p_min(g)"
        )
        for g, ratio in analysis.sensitivity_ratios.items():
            ov = analysis.window_overlap_ratios.get(g)
            ov_txt = "n/a" if ov is None else f"{ov:.1f}x"
            print(f"    Gain {g} -> {g + 1}: ratio {ratio:.2f}, overlap {ov_txt}")
        print()
    if limits:
        notes = compare_with_limits(analysis, limits)
        print("  Configured auto-switch windows vs. usable windows")
        for note in notes or ["consistent"]:
            print(f"    {note}")
        print()
    if analysis.warnings:
        print("  Warnings")
        for w in analysis.warnings:
            print(f"    {w}")
        print()


def _print_metadata(data: dict, hyphen_sep: str) -> None:
    """Print the optional intensity_control and gain_crosscheck blocks, if present.

    Both are informational metadata added for the ND-filter intensity source
    (see polarisation_ui.infrastructure.devices.intensity_actuator and
    polarisation_ui.core.gain_crosscheck) — entirely absent in profiles from
    older app versions or from a rotating-polariser-only calibration, so this
    prints nothing extra for those.
    """
    intensity = data.get("intensity_control")
    if intensity:
        print("  Intensity source")
        print(hyphen_sep)
        print(f"    Kind            : {intensity.get('kind', '?')}")
        if "stage" in intensity:
            print(f"    Stage           : {intensity['stage']}")
        if "range" in intensity:
            lo, hi = intensity["range"]
            unit = intensity.get("unit", "")
            print(f"    Range           : {lo:.3f} … {hi:.3f} {unit}")
        if "power_range_W" in intensity:
            p_lo, p_hi = intensity["power_range_W"]
            print(f"    Power range     : {p_lo:.3e} W … {p_hi:.3e} W")
        if "dynamic_range_dB" in intensity:
            print(f"    Dynamic range   : {intensity['dynamic_range_dB']:.1f} dB")
        if "angle_offset_deg" in intensity:
            print(f"    Angle offset    : {intensity['angle_offset_deg']:.2f}°")
        grid = intensity.get("grid")
        if grid:
            print(
                f"    Grid            : mode={grid.get('mode', '?')}, "
                f"n={grid.get('n', '?')}, tolerance={grid.get('tolerance_pct', '?')}%"
            )
        print()

    crosscheck = data.get("gain_crosscheck")
    if crosscheck:
        print("  Gain-switch cross-check")
        print(hyphen_sep)
        verdict = "OK" if crosscheck.get("passed") else "FAILED"
        print(f"    Verdict         : {verdict}")
        print(f"    Worst spread    : {crosscheck.get('worst_spread_pct', float('nan')):.2f}%")
        print(
            f"    Worst PM400 dev.: {crosscheck.get('worst_pm_deviation_pct', float('nan')):.2f}%"
        )
        print(f"    Tolerance       : {crosscheck.get('tolerance_pct', float('nan')):.2f}%")
        print(f"    Levels tested   : {len(crosscheck.get('levels', []))}")
        print()


def _plot(
    results: list[GainAnalysis],
    source_name: str,
    save_path: Path | None,
    profile: PowerCalibrationProfile,
) -> None:
    """Render a multi-panel linearity/residual/comparison figure and show or save it."""
    n_gains = len(results)
    colors = plt.cm.tab10(np.linspace(0, 0.9, n_gains))

    fig = plt.figure(figsize=(14, 10))
    fig.suptitle(f"Detector calibration — {source_name}", fontsize=13, fontweight="bold")

    gs = gridspec.GridSpec(2, 3, figure=fig, hspace=0.42, wspace=0.35)

    ax_lin = fig.add_subplot(gs[0, 0])  # V vs I (linear)
    ax_log = fig.add_subplot(gs[0, 1])  # V vs I (log current)
    ax_res = fig.add_subplot(gs[0, 2])  # Residuals
    ax_dr = fig.add_subplot(gs[1, 0])  # Dynamic range bar
    ax_r2 = fig.add_subplot(gs[1, 1])  # R² bar
    ax_slope = fig.add_subplot(gs[1, 2])  # Slope comparison

    gain_labels = [f"Gain {r.gain_id}" for r in results]

    for r, color in zip(results, colors, strict=True):
        v_fit = np.linspace(r.v_range[0], r.v_range[1], 200)
        p_fit = r.slope * v_fit + r.intercept

        ax_lin.scatter(
            r.voltages,
            r.powers * 1e6,
            s=18,
            color=color,
            label=f"G{r.gain_id}",
            zorder=3,
        )
        ax_lin.plot(v_fit, p_fit * 1e6, color=color, lw=1.2, alpha=0.7)

        ax_log.scatter(r.voltages, r.powers, s=18, color=color, label=f"G{r.gain_id}", zorder=3)
        ax_log.plot(v_fit, p_fit, color=color, lw=1.2, alpha=0.7)

        fit = profile.gain_cal(int(r.gain_id)).fit()
        if fit is not None:
            rel = (fit[0] * (r.voltages - fit[1]) - r.powers) / r.powers * 100.0
            ax_res.scatter(r.powers, rel, s=18, color=color, label=f"G{r.gain_id}", zorder=3)
        ax_res.axhline(0, color="gray", lw=0.8, ls="--")

    ax_lin.set_xlabel("Sensor voltage (V)")
    ax_lin.set_ylabel("Power (µW)")
    ax_lin.set_title("Linearity (linear scale)")
    ax_lin.legend(fontsize=8)
    ax_lin.grid(True, alpha=0.3)

    ax_log.set_xlabel("Sensor voltage (V)")
    ax_log.set_ylabel("Power (W)")
    ax_log.set_yscale("log")
    ax_log.set_title("Linearity (log power)")
    ax_log.legend(fontsize=8)
    ax_log.grid(True, alpha=0.3, which="both")

    ax_res.set_xlabel("Reference power (W)")
    ax_res.set_xscale("log")
    ax_res.set_ylabel("Relative residual (%)")
    ax_res.set_title("Application-fit residuals")
    ax_res.legend(fontsize=8)
    ax_res.grid(True, alpha=0.3)

    # Bar charts
    x = np.arange(n_gains)
    dr_vals = [r.dynamic_range_db for r in results]
    ax_dr.bar(x, dr_vals, color=colors)
    ax_dr.set_xticks(x)
    ax_dr.set_xticklabels(gain_labels, fontsize=8)
    ax_dr.set_ylabel("dB")
    ax_dr.set_title("Dynamic range per gain")
    ax_dr.grid(True, axis="y", alpha=0.3)
    for xi, val in zip(x, dr_vals, strict=True):
        ax_dr.text(xi, val + 0.5, f"{val:.1f}", ha="center", va="bottom", fontsize=8)

    r2_vals = [r.r_squared for r in results]
    ax_r2.bar(x, r2_vals, color=colors)
    ax_r2.set_xticks(x)
    ax_r2.set_xticklabels(gain_labels, fontsize=8)
    ax_r2.set_ylabel("R²")
    ax_r2.set_ylim(max(0, min(r2_vals) - 1e-4), 1 + 1e-6)
    ax_r2.set_title("Linearity R² per gain")
    ax_r2.grid(True, axis="y", alpha=0.3)
    for xi, val in zip(x, r2_vals, strict=True):
        ax_r2.text(
            xi,
            val - (1 - min(r2_vals)) * 0.08,
            f"{val:.6f}",
            ha="center",
            va="top",
            fontsize=7,
        )

    slope_vals = [r.slope * 1e6 for r in results]  # µW/V for readability
    ax_slope.bar(x, slope_vals, color=colors)
    ax_slope.set_xticks(x)
    ax_slope.set_xticklabels(gain_labels, fontsize=8)
    ax_slope.set_ylabel("Slope (µW/V)")
    ax_slope.set_title("Sensitivity (slope) per gain")
    ax_slope.grid(True, axis="y", alpha=0.3)
    for xi, val in zip(x, slope_vals, strict=True):
        ax_slope.text(xi, val * 1.01, f"{val:.2f}", ha="center", va="bottom", fontsize=8)

    plt.tight_layout()

    if save_path:
        fig.savefig(save_path, dpi=150, bbox_inches="tight")
        print(f"Plot saved to: {save_path}")
    else:
        plt.show()


def main() -> None:
    """Parse CLI arguments, analyze the given detector JSON, and report/plot the results."""
    parser = argparse.ArgumentParser(description="Analyse detector calibration JSON")
    parser.add_argument("file", type=Path, help="Path to detector JSON file")
    parser.add_argument("--no-plot", action="store_true", help="Skip plotting")
    parser.add_argument(
        "--save-plot",
        type=Path,
        metavar="PATH",
        help="Save plot to file instead of showing it",
    )
    parser.add_argument(
        "--app-config",
        "--config",
        dest="config",
        type=Path,
        default=None,
        metavar="APP_CONFIG_JSON",
        help="the APP's config.json holding pdtia.gain_auto_switch_power_W, not the "
        "calibration profile (default: polarisation_ui/config.json)",
    )
    args = parser.parse_args()

    if not args.file.exists():
        print(f"Error: file not found: {args.file}", file=sys.stderr)
        sys.exit(1)

    gains_points = _load_points(args.file)
    if not gains_points:
        print("No calibration points found in file.", file=sys.stderr)
        sys.exit(1)

    results = [
        _analyze_gain(gid, pts)
        for gid, pts in sorted(gains_points.items(), key=lambda kv: int(kv[0]))
        if pts
    ]

    _print_report(results, args.file.name)

    raw = _load_json(args.file)
    profile = PowerCalibrationProfile.load(args.file)
    stored = {
        int(k): float(v["conversion_factor_W_per_V"])
        for k, v in raw.get("gains", {}).items()
        if v.get("conversion_factor_W_per_V")
    }
    analysis = analyse_profile(profile, stored_factors=stored)
    limits: dict[int, tuple[float, float]] = {}
    config_path = args.config or DEFAULT_CONFIG
    if args.config is not None and not config_path.exists():
        print(f"Error: config file not found: {config_path}", file=sys.stderr)
        sys.exit(1)
    if config_path.exists():
        with config_path.open(encoding="utf-8") as fh:
            limits = load_gain_power_limits(json.load(fh))
    _print_app_fit_report(analysis, limits, "-" * 72)
    _print_metadata(raw, "-" * 72)

    if not args.no_plot:
        _plot(results, args.file.name, args.save_plot, profile)


if __name__ == "__main__":
    main()
