"""Spectrometer jobs (dark, auto-integration, analyser scan) against the simulated bench."""

from __future__ import annotations

import threading

import numpy as np
import pytest

from polarisation_ui.core.exceptions import SpectrometerError
from polarisation_ui.core.spectro_ellipsometry import SpectralSample, SpectralScan
from polarisation_ui.core.spectrometer import AutoIntegrationOptions, DarkPolicy, DarkSpectrum
from polarisation_ui.infrastructure.mocks.mock_kdc101_polariser import MockKDC101Polariser
from polarisation_ui.infrastructure.mocks.mock_spectrometer import MockSpectrometer
from polarisation_ui.infrastructure.spectro_engine import ScanPlan, SpectroEngine, SpectroSettings

BAND = (420.0, 750.0)
SETTINGS = SpectroSettings(5.0, 1)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def kdc() -> MockKDC101Polariser:
    stage = MockKDC101Polariser()
    stage.connect("sim")
    return stage


@pytest.fixture
def spectrometer(kdc: MockKDC101Polariser) -> MockSpectrometer:
    device = MockSpectrometer(analyser=kdc, noise_counts=0.0)
    device.connect()
    return device


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def engine(spectrometer: MockSpectrometer, clock: Clock) -> SpectroEngine:
    return SpectroEngine(spectrometer, clock=clock, sleep=lambda _s: None)


def _switchable(interval_s: float | None = None) -> DarkPolicy:
    return DarkPolicy(light_port=0, light_off_level=False, settle_s=0.0, auto_interval_s=interval_s)


def test_a_dark_is_taken_with_the_light_off_and_the_light_is_on_again(engine, spectrometer):
    dark = engine.take_dark(SETTINGS, _switchable())
    assert spectrometer.light_on()
    assert np.allclose(dark.counts, 1500.0 + 2.0 * 5.0)  # offset + dark current, no light
    assert dark.matches(5.0, 1)


def test_without_a_light_output_the_dark_is_whatever_the_detector_sees(engine, spectrometer):
    spectrometer.light_port = -1  # the simulated LED cannot be switched
    dark = engine.take_dark(SETTINGS, DarkPolicy())
    assert dark.counts.max() > 5000.0  # the beam was not blocked


def test_a_due_dark_is_taken_automatically_only_when_the_light_can_be_switched(engine, clock):
    assert engine.refresh_dark(None, SETTINGS, _switchable(), required=True) is not None
    with pytest.raises(SpectrometerError) as info:
        engine.refresh_dark(None, SETTINGS, DarkPolicy(), required=True)
    assert info.value.key == "dark_required"
    assert engine.refresh_dark(None, SETTINGS, DarkPolicy(), required=False) is None


def test_a_valid_dark_is_kept(engine):
    dark = engine.take_dark(SETTINGS, _switchable())
    assert engine.refresh_dark(dark, SETTINGS, _switchable(60.0), required=True) is dark


def test_auto_integration_reports_every_probe_and_converges(engine):
    options = AutoIntegrationOptions(target_fraction=0.8, tolerance=0.05)
    steps: list[tuple[float, float]] = []
    ms = engine.auto_integration(
        SpectroSettings(0.5, 1), BAND, options, lambda t, f: steps.append((t, f))
    )
    peak = engine.acquire(SpectroSettings(ms, 1)).peak_fraction(BAND)
    assert peak == pytest.approx(0.8, abs=0.05)
    assert len(steps) >= 2
    assert steps[-1][0] == ms


def test_auto_integration_from_a_saturated_start_comes_down(engine):
    ms = engine.auto_integration(
        SpectroSettings(500.0, 1), BAND, AutoIntegrationOptions(target_fraction=0.7)
    )
    assert ms < 50.0


def test_auto_integration_gives_up_when_the_light_is_too_weak(engine, spectrometer):
    spectrometer.peak_rate = 0.0
    with pytest.raises(SpectrometerError) as info:
        engine.auto_integration(SETTINGS, BAND, AutoIntegrationOptions(max_ms=100.0))
    assert info.value.key == "auto_too_weak"


def test_auto_integration_rejects_a_band_without_pixels(engine):
    with pytest.raises(SpectrometerError) as info:
        engine.auto_integration(SETTINGS, (2000.0, 2100.0), AutoIntegrationOptions())
    assert info.value.key == "auto_band_empty"


def test_auto_integration_can_be_cancelled(engine):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(SpectrometerError) as info:
        engine.auto_integration(SETTINGS, BAND, AutoIntegrationOptions(), cancel=cancel)
    assert info.value.key == "cancelled"


def test_the_brightest_analyser_angle_is_found_and_left_in_place(engine, kdc):
    angle = engine.brightest_analyser_angle(kdc, [0.0, 45.0, 90.0, 135.0], SETTINGS, BAND)
    peaks = {}
    for a in (0.0, 45.0, 90.0, 135.0):
        kdc.move_to_logical(a)
        peaks[a] = engine.acquire(SETTINGS).peak_fraction(BAND)
    assert angle == max(peaks, key=peaks.get)
    kdc.move_to_logical(angle)
    assert kdc.get_position_deg() == pytest.approx(angle)


FULL_SCAN = ScanPlan(0.0, 170.0, 10.0, 0.0)


def _scan(engine, kdc, policy, dark=None, plan=FULL_SCAN):
    samples: list[SpectralSample] = []
    darks: list[DarkSpectrum] = []
    progress: list[tuple[int, int]] = []
    engine.run_scan(
        kdc,
        plan,
        SETTINGS,
        policy,
        dark,
        on_sample=samples.append,
        on_dark=darks.append,
        on_progress=lambda i, n: progress.append((i, n)),
    )
    return samples, darks, progress


def test_a_scan_takes_one_spectrum_per_analyser_angle(engine, kdc):
    samples, darks, progress = _scan(engine, kdc, _switchable())
    assert [s.analyser_deg for s in samples] == pytest.approx(list(range(0, 180, 10)))
    assert len(darks) == 1  # taken before the first angle
    assert all(s.dark is darks[0] for s in samples)
    assert progress[-1] == (18, 18)


def test_a_scan_of_the_simulated_sample_gives_its_psi_and_delta(engine, kdc, spectrometer):
    samples, _, _ = _scan(engine, kdc, _switchable())
    scan = SpectralScan(spectrometer.aoi_deg, 45.0, 135.0, 1.0, tuple(samples))
    result = scan.evaluate(BAND, 1)
    inside = (spectrometer.wavelengths_nm >= BAND[0]) & (spectrometer.wavelengths_nm <= BAND[1])
    expected = np.where(
        spectrometer.delta_deg > 180, 360 - spectrometer.delta_deg, spectrometer.delta_deg
    )
    assert np.allclose(result.psi_deg, spectrometer.psi_deg[inside], atol=0.05)
    assert np.allclose(result.delta_deg, expected[inside], atol=0.2)


def test_a_scan_without_a_dark_and_without_a_light_output_is_refused(engine, kdc):
    with pytest.raises(SpectrometerError) as info:
        _scan(engine, kdc, DarkPolicy())
    assert info.value.key == "dark_required"


def test_a_scan_uses_a_valid_manual_dark(engine, kdc, spectrometer):
    spectrometer.light_port = -1
    dark = DarkSpectrum(np.full(2048, 1510.0), 5.0, 1, 1000.0)
    samples, darks, _ = _scan(engine, kdc, DarkPolicy(), dark=dark)
    assert darks == []
    assert all(s.dark is dark for s in samples)


def test_an_automatic_dark_is_retaken_during_a_scan_when_it_is_due(engine, kdc, clock):
    policy = _switchable(interval_s=60.0)

    def tick(_sample: SpectralSample) -> None:
        clock.now += 25.0  # every spectrum takes 25 s of simulated time

    samples: list[SpectralSample] = []
    darks: list[DarkSpectrum] = []
    engine.run_scan(
        kdc,
        ScanPlan(0.0, 90.0, 10.0, 0.0),
        SETTINGS,
        policy,
        None,
        on_sample=lambda s: (samples.append(s), tick(s)),
        on_dark=darks.append,
    )
    assert len(darks) == 4  # before the scan and after every 60 s
    assert samples[0].dark is darks[0]
    assert samples[-1].dark is darks[-1]


def test_a_scan_homes_an_unhomed_stage_first(engine):
    stage = MockKDC101Polariser()
    stage.connect("sim")
    assert not stage.is_homed()
    homing: list[bool] = []
    engine.run_scan(
        stage,
        ScanPlan(0.0, 20.0, 10.0, 0.0),
        SETTINGS,
        _switchable(),
        None,
        on_sample=lambda _s: None,
        on_homing=lambda: homing.append(True),
    )
    assert homing == [True]
    assert stage.is_homed()


def test_a_cancelled_scan_stops(engine, kdc):
    cancel = threading.Event()
    samples: list[SpectralSample] = []

    def on_sample(sample: SpectralSample) -> None:
        samples.append(sample)
        if len(samples) == 3:
            cancel.set()

    with pytest.raises(SpectrometerError) as info:
        engine.run_scan(
            kdc,
            ScanPlan(0.0, 170.0, 10.0, 0.0),
            SETTINGS,
            _switchable(),
            None,
            on_sample=on_sample,
            cancel=cancel,
        )
    assert info.value.key == "cancelled"
    assert len(samples) == 3


def test_a_scan_plan_needs_a_positive_step() -> None:
    assert len(ScanPlan(0.0, 170.0, 10.0).angles()) == 18
    assert len(ScanPlan(0.0, 1.0, 10.0).angles()) == 2
    with pytest.raises(ValueError):
        ScanPlan(0.0, 170.0, 0.0).angles()
