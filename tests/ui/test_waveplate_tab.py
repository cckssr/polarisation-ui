"""Smoke tests for WaveplateTab."""

import pytest

from polarisation_ui.core.models import Frame
from polarisation_ui.infrastructure.mocks.mock_kdc101_polariser import (
    MockKDC101Polariser,
)
from polarisation_ui.ui.widgets.tabs.waveplate_tab import WaveplateTab


def _make_frame(ts_ms: int = 1000, intensity: float = 0.5) -> Frame:
    return Frame(ts_ms=ts_ms, sample_angle=0.0, detector_angle=0.0, intensity=intensity)


@pytest.fixture()
def tab(qtbot):
    t = WaveplateTab()
    t.build()
    qtbot.addWidget(t)
    return t


@pytest.fixture()
def tab_with_kdc(tab):
    kdc = MockKDC101Polariser()
    kdc.connect("mock://kdc101")
    tab.inject_modules({"kdc101": kdc})
    return tab, kdc


def test_metadata():
    assert WaveplateTab.tab_id == "waveplate"
    assert "kdc101" in WaveplateTab.required_modules


def test_sweep_button_disabled_without_kdc(tab):
    assert not tab._ui.buttonStartSweep.isEnabled()


def test_sweep_button_disabled_without_waveplate_placed(tab_with_kdc):
    tab, _ = tab_with_kdc
    tab.on_measurement_started()
    tab._ui.checkWaveplatePlaced.setChecked(False)
    assert not tab._ui.buttonStartSweep.isEnabled()


def test_sweep_button_enabled_when_ready(tab_with_kdc):
    tab, _ = tab_with_kdc
    tab.on_measurement_started()
    tab._ui.checkWaveplatePlaced.setChecked(True)
    assert tab._ui.buttonStartSweep.isEnabled()


def test_on_frame_populates_buffer(tab):
    tab.on_frame(_make_frame(1000, 0.4))
    assert len(tab._buffer) == 1


def test_build_export_qwp_filename_tokens(tab):
    tab._ui.comboWaveplateType.setCurrentIndex(0)  # λ/4
    exp = tab.build_export()
    assert exp.filename_tokens == ["qwp"]
    assert exp.metadata["waveplate_type"] == "lambda/4"


def test_build_export_hwp_filename_tokens(tab):
    tab._ui.comboWaveplateType.setCurrentIndex(1)  # λ/2
    exp = tab.build_export()
    assert exp.filename_tokens == ["hwp"]
    assert exp.metadata["waveplate_type"] == "lambda/2"


def test_inject_modules_enables_sweep_group(tab):
    kdc = MockKDC101Polariser()
    kdc.connect("mock://kdc101")
    tab.inject_modules({"kdc101": kdc})
    assert tab._kdc is kdc


def test_inject_modules_with_empty_dict_clears_kdc(tab):
    kdc = MockKDC101Polariser()
    kdc.connect("mock://kdc101")
    tab.inject_modules({"kdc101": kdc})
    tab.inject_modules({})
    assert tab._kdc is None


def test_sweep_point_carries_gain_and_power(tab):
    frame = Frame(
        ts_ms=1000,
        sample_angle=0.0,
        detector_angle=0.0,
        intensity=0.5,
        pdtia_gain=3,
        conv_factor_W_per_V=2e-6,
    )
    tab._on_sweep_point(10.0, 10.0, 0.5, frame)
    points = tab.get_saved_points()
    assert len(points) == 1
    assert points[0].pdtia_gain == 3
    assert points[0].power_W == pytest.approx(0.5 * 2e-6)


def test_sweep_point_without_frame_leaves_gain_and_power_unset(tab):
    tab._on_sweep_point(10.0, 10.0, 0.5, None)
    points = tab.get_saved_points()
    assert len(points) == 1
    assert points[0].pdtia_gain == 0
    assert points[0].power_W is None


def _busy_stage(nowait_positions: list):
    """A connected stage whose blocking read must never be used from the GUI thread."""
    from unittest.mock import MagicMock

    kdc = MagicMock()
    kdc.is_connected.return_value = True
    kdc.zero_offset_deg = 0.0
    kdc.get_position_deg.side_effect = AssertionError("blocking read on the GUI thread")
    kdc.get_position_deg_nowait.side_effect = nowait_positions
    return kdc


def test_the_live_position_never_blocks_on_a_busy_stage(tab):
    kdc = _busy_stage([None, 12.5])
    tab.inject_modules({"kdc101": kdc})
    tab._update_live_labels(_make_frame())  # a sweep holds the stage: no value yet
    assert tab._ui.valueKdcPosition.text() == "—"
    tab._update_live_labels(_make_frame())  # retried at the next frame, not after 0.5 s
    assert "12" in tab._ui.valueKdcPosition.text()
