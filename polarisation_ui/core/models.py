"""Core domain models for goniometer control system.

This module contains pure Python dataclasses representing the
goniometer state without any Qt or UI dependencies.
"""

from dataclasses import dataclass, field


@dataclass
class AcquisitionSettings:
    """Acquisition settings for the current session.

    Loaded from config at startup; changes made in the settings dialog
    are kept in memory only and are never written back to config.json.
    """

    det_average_on: bool = True
    det_averages: int = 5
    samp_average_on: bool = True
    samp_averages: int = 5
    pdtia_average_on: bool = True
    pdtia_averages: int = 5
    # Hardware flag: the sample-stage magnet is mounted diametrically flipped,
    # so the raw angle increases in the wrong direction.  When True the
    # DataController applies  corrected = (360 - raw) % 360  before emitting.
    sample_stage_inverted: bool = True
    spike_filter_enabled: bool = True
    spike_max_delta_deg: float = 10.0  # 100 °/s at default 10 Hz — rejects glitches

    @classmethod
    def from_config(cls, acq: dict) -> "AcquisitionSettings":
        """Build settings from a config.json ``acquisition`` dict, defaulting missing keys."""
        return cls(
            det_average_on=acq.get("det_average_on", True),
            det_averages=acq.get("det_averages", 5),
            samp_average_on=acq.get("samp_average_on", True),
            samp_averages=acq.get("samp_averages", 5),
            pdtia_average_on=acq.get("pdtia_average_on", True),
            pdtia_averages=acq.get("pdtia_averages", 5),
            sample_stage_inverted=acq.get("sample_stage_inverted", True),
            spike_filter_enabled=acq.get("spike_filter_enabled", True),
            spike_max_delta_deg=acq.get("spike_max_delta_deg", 10.0),
        )


@dataclass
class DualEncoderReading:
    """Semantic paired-angle reading from the device manager (manager layer).

    Uses domain names ``sample_angle`` / ``detector_angle`` rather than the
    raw ``angle_a`` / ``angle_b`` names in ``infrastructure.devices.DualEncoderValue``.
    The device manager maps raw → semantic after reading from the firmware.
    """

    sample_angle: float
    detector_angle: float


@dataclass
class Frame:
    """Consolidated per-sample data frame emitted by DataController at the polling rate.

    ``stat`` is the raw status bitmask from ``DATA:FRAME stat=<n>``:
      bit 0 — Encoder A parity error (transient)
      bit 1 — Encoder B parity error (transient)
      bit 2 — Encoder A persistent error flag (self-latching; clear via CONF:ENC:ERR A)
      bit 3 — Encoder B persistent error flag (self-latching; clear via CONF:ENC:ERR B)

    ``detector`` names which detector produced ``power_W``: ``"pdtia"`` (the
    default) or ``"pm400"`` — see ``core.detector``.

    ``power_offset_V`` is the PD-TIA zero-light offset expressed in the same
    (dark-tared) domain as ``intensity``: ``power = conv_factor_W_per_V *
    (intensity - power_offset_V)``. It is the calibration profile's per-gain
    zero-light voltage minus the user's dark tare, and 0.0 when no profile is
    in use.

    ``window_start_ms`` is the poll time (same clock as ``ts_ms``) of the oldest sample
    folded into this frame's averaged ``intensity`` / ``power_W``; ``None`` means the
    frame holds a single sample taken at ``ts_ms``. A frame describes the light after
    some instant only when its window starts after that instant.
    """

    ts_ms: int
    sample_angle: float
    detector_angle: float
    intensity: float
    pdtia_gain: int = 0
    power_W: float | None = None
    conv_factor_W_per_V: float | None = None
    stat: int = 0  # streaming stat bitmask (see docstring)
    power_offset_V: float = 0.0  # tare-domain zero-light offset — see docstring
    detector: str = "pdtia"  # "pdtia" or "pm400" — see core.detector
    window_start_ms: int | None = None  # oldest averaged sample — see docstring

    @property
    def window_start(self) -> int:
        """Poll time (ms) of the oldest sample averaged into this frame."""
        return self.ts_ms if self.window_start_ms is None else self.window_start_ms


@dataclass
class BrewsterPoint:
    """One saved point in the Brewster-angle curve, including power calibration columns."""

    sample_angle: float
    detector_angle: float
    intensity_V: float
    pdtia_gain: int = 0
    power_W: float | None = None
    conv_factor_W_per_V: float | None = None
    detector: str = "pdtia"  # "pdtia" or "pm400" — see core.detector


@dataclass
class MalusPoint:
    """One saved point in the Malus-law curve (manual analyser-angle entry)."""

    analyser_angle: float
    polariser_angle: float
    intensity_V: float
    pdtia_gain: int = 0
    power_W: float | None = None
    conv_factor_W_per_V: float | None = None
    detector: str = "pdtia"  # "pdtia" or "pm400" — see core.detector


@dataclass
class DriftSample:
    """One sample of the laser-drift recording (elapsed time since the recording started)."""

    t_s: float
    intensity_V: float
    sample_angle: float
    detector_angle: float
    pdtia_gain: int = 0
    power_W: float | None = None
    detector: str = "pdtia"  # "pdtia" or "pm400" — see core.detector


@dataclass
class EllipsometryPoint:
    """One raw analyser-sweep sample within a single angle-of-incidence measurement."""

    analyser_angle: float  # logical KDC101 angle (before spinAnalyserOffset correction)
    azimuth_deg: float  # analyser azimuth relative to the plane of incidence
    intensity_V: float
    power_W: float | None = None
    pdtia_gain: int = 0
    conv_factor_W_per_V: float | None = None
    aoi_deg: float = float("nan")
    detector_angle: float = float("nan")
    detector: str = "pdtia"  # "pdtia" or "pm400" — see core.detector


@dataclass
class EllipsometrySeriesPoint:
    """One completed angle-of-incidence measurement: an RAE fit plus its raw samples."""

    aoi_deg: float
    psi_deg: float
    delta_deg: float
    i0: float
    alpha: float
    beta: float
    residual_rms: float
    modulation: float
    n_pseudo: float
    k_pseudo: float
    wavelength_nm: float
    polariser_azimuth_deg: float
    samples: list[EllipsometryPoint] = field(default_factory=list)


@dataclass
class TabExport:
    """Bundle returned by a tab's build_export() for schema-agnostic CSV writing."""

    filename_hint: str
    columns: list[str]
    rows: list[list[str]]
    metadata: dict[str, object]
    filename_tokens: list[str] = field(default_factory=list)
    # Extra tables written next to the main CSV as ``<stem>_<name>.csv``: name -> (columns, rows).
    # Used for bulky raw data (e.g. the spectra of a spectroscopic scan).
    sidecars: dict[str, tuple[list[str], list[list[str]]]] = field(default_factory=dict)
