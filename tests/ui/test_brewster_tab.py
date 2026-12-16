"""Smoke tests for BrewsterTab (Brewster-angle sample scan + peak finding).

Verifies build, measurement lifecycle, save-current, and build_export schema.
"""

import pytest

from polarisation_ui.core.models import Frame
from polarisation_ui.ui.widgets.tabs.brewster_tab import BrewsterTab


def _make_frame(
    sample_angle: float = 30.0,
    detector_angle: float = 60.0,
    intensity: float = 0.75,
) -> Frame:
    return Frame(
        ts_ms=1000,
        sample_angle=sample_angle,
        detector_angle=detector_angle,
        intensity=intensity,
    )


@pytest.fixture()
def tab(qtbot):
    t = BrewsterTab()
    t.build()
    qtbot.addWidget(t)
    return t


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------


def test_build_creates_plots(tab):
    assert tab._ui.detectorPlot is not None
    assert tab._ui.brewsterCurvePlot is not None


def test_tab_metadata():
    assert BrewsterTab.tab_id == "brewster"
    assert BrewsterTab.tab_title == "Brewster"
    assert BrewsterTab.required_modules == set()


# ---------------------------------------------------------------------------
# Measurement lifecycle
# ---------------------------------------------------------------------------


def test_save_buttons_disabled_before_measurement(tab):
    assert not tab._ui.buttonSaveCurrent.isEnabled()
    assert not tab._ui.buttonSaveMax.isEnabled()


def test_save_buttons_enabled_after_start(tab):
    tab.on_measurement_started()
    assert tab._ui.buttonSaveCurrent.isEnabled()
    assert tab._ui.buttonSaveMax.isEnabled()


# ---------------------------------------------------------------------------
# Save + export
# ---------------------------------------------------------------------------


def test_save_current_adds_point(qtbot, tab):
    tab.on_measurement_started()
    frame = _make_frame(sample_angle=25.0, detector_angle=50.0, intensity=0.9)
    tab.on_frame(frame)

    with qtbot.waitSignal(tab.points_changed, timeout=500) as blocker:
        tab._save_point_current()

    assert blocker.args == [1]
    points = tab.get_saved_points()
    assert len(points) == 1
    assert points[0].sample_angle == pytest.approx(25.0)
    assert points[0].intensity_V == pytest.approx(0.9)


def test_build_export_schema(qtbot, tab):
    tab.on_measurement_started()
    tab.on_frame(_make_frame(30.0, 60.0, 0.5))
    tab._save_point_current()

    exp = tab.build_export()
    assert exp.filename_hint == "brewster"
    assert "sample_angle_deg" in exp.columns
    assert "detector_angle_deg" in exp.columns
    assert "intensity_V" in exp.columns
    assert len(exp.rows) == 1


def test_build_export_empty(tab):
    exp = tab.build_export()
    assert exp.filename_hint == "brewster"
    assert exp.rows == []


# ---------------------------------------------------------------------------
# get_saved_points / on_reset
# ---------------------------------------------------------------------------


def test_get_saved_points_initially_empty(tab):
    assert tab.get_saved_points() == []


def test_reset_clears_points(qtbot, tab):
    tab.on_measurement_started()
    tab.on_frame(_make_frame())
    tab._save_point_current()
    assert len(tab.get_saved_points()) == 1

    with qtbot.waitSignal(tab.points_changed, timeout=500):
        tab.on_reset()

    assert tab.get_saved_points() == []


def _gain_frame(detector_angle: float, intensity: float, gain: int) -> Frame:
    return Frame(
        ts_ms=1000,
        sample_angle=30.0,
        detector_angle=detector_angle,
        intensity=intensity,
        pdtia_gain=gain,
    )


def test_a_gain_switch_restarts_the_detector_scan(tab):
    warnings: list[tuple[str, str]] = []
    tab.status_message.connect(lambda level, text: warnings.append((level, text)))
    tab.on_measurement_started()
    tab.on_frame(_gain_frame(50.0, 2.4, gain=3))
    tab.on_frame(_gain_frame(52.0, 2.2, gain=3))
    assert tab._peak_intensity == pytest.approx(2.4)

    tab.on_frame(_gain_frame(54.0, 0.3, gain=2))  # AUTO switched down a stage

    assert tab._peak_intensity == pytest.approx(0.3)  # the gain-3 volts are gone
    assert tab._peak_angle == pytest.approx(54.0)
    assert warnings and warnings[-1][0] == "warning"
    tab._save_point_max()
    assert tab.get_saved_points()[-1].pdtia_gain == 2


def test_an_unchanged_gain_keeps_the_scan(tab):
    tab.on_measurement_started()
    tab.on_frame(_gain_frame(50.0, 2.4, gain=3))
    tab.on_frame(_gain_frame(52.0, 2.2, gain=3))
    assert tab._peak_intensity == pytest.approx(2.4)


def _power_frame(
    detector_angle: float,
    power_W: float | None,
    *,
    sample_angle: float = 30.0,
    gain: int = 1,
    intensity: float = 0.5,
) -> Frame:
    return Frame(
        ts_ms=1000,
        sample_angle=sample_angle,
        detector_angle=detector_angle,
        intensity=intensity,
        pdtia_gain=gain,
        power_W=power_W,
        conv_factor_W_per_V=1e-5,
    )


def test_a_calibrated_scan_tracks_power_and_survives_a_gain_switch(tab):
    tab.on_measurement_started()
    tab.on_frame(_power_frame(50.0, 4e-6, gain=3, intensity=0.4))
    tab.on_frame(_power_frame(52.0, 2e-6, gain=2, intensity=0.2))  # gain changed, power did not
    assert tab._peak_intensity == pytest.approx(4e-6)
    assert tab._ui.valueMaxIntensity.text() == "4.000 µW"
    tab._save_point_max()
    point = tab.get_saved_points()[-1]
    assert point.power_W == pytest.approx(4e-6)
    assert point.intensity_V == pytest.approx(0.4)  # voltage and gain of the peak frame
    assert point.pdtia_gain == 3


def test_a_frame_without_a_reading_keeps_the_scan(tab):
    tab.on_measurement_started()
    tab.on_frame(_power_frame(50.0, 4e-6))
    tab.on_frame(_power_frame(51.0, None))  # e.g. a stalled power reading
    tab.on_frame(_power_frame(52.0, None, intensity=float("nan")))
    assert tab._peak_intensity == pytest.approx(4e-6)


def test_the_scan_stays_until_the_sample_moved_more_than_a_degree(tab):
    tab.on_measurement_started()
    tab.on_frame(_power_frame(50.0, 4e-6, sample_angle=30.0))
    tab._save_point_max()
    assert not tab._ui.detectorPlot.is_empty()

    tab.on_frame(_power_frame(50.0, 4e-6, sample_angle=30.8))  # still within 1°
    assert tab._peak_intensity == pytest.approx(4e-6)
    assert len(tab._ui.detectorPlot._angles) == 1

    tab.on_frame(_power_frame(50.0, 1e-6, sample_angle=31.3))  # moved on: new scan
    assert tab._peak_intensity == pytest.approx(1e-6)
