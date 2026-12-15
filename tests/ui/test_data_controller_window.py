"""DataController frames say how far back their averaged intensity reaches."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import MagicMock

import pytest


@pytest.fixture()
def controller(qapp, tmp_path, monkeypatch):
    import polarisation_ui.infrastructure.session_journal as sj_mod
    from polarisation_ui.ui.controllers.data_controller import DataController

    monkeypatch.setattr(sj_mod, "JOURNAL_BASE", tmp_path / "sessions")
    dm = MagicMock()
    dm.is_encoder_connected.return_value = True
    dm.read_angles.return_value = MagicMock(sample_angle=10.0, detector_angle=20.0)
    dm.set_pdtia_gain.return_value = True
    ctrl = DataController(dm, use_mock_intensity=True)
    ctrl._current_pdtia_gain = 2
    ctrl._read_raw_adc = lambda _angle: 0.5  # type: ignore[method-assign]
    yield ctrl
    ctrl.cleanup()


def _poll(ctrl, times: list[int], monkeypatch) -> list:
    import polarisation_ui.ui.controllers.data_controller as dc_mod

    frames: list = []
    ctrl.frame_ready.connect(frames.append)
    for t in times:
        monkeypatch.setattr(dc_mod.time, "monotonic", lambda t=t: t / 1000.0)
        ctrl._poll_sensors()
    return frames


def test_an_averaged_frame_starts_at_its_oldest_sample(controller, monkeypatch) -> None:
    settings = replace(controller._acq_settings, pdtia_average_on=True, pdtia_averages=3)
    controller.update_acq_settings(settings)
    frames = _poll(controller, [1000, 1100, 1200, 1300], monkeypatch)
    assert [f.window_start_ms for f in frames] == [1000, 1000, 1000, 1100]
    assert frames[-1].ts_ms == 1300


def test_a_gain_switch_restarts_the_window(controller, monkeypatch) -> None:
    settings = replace(controller._acq_settings, pdtia_average_on=True, pdtia_averages=5)
    controller.update_acq_settings(settings)
    _poll(controller, [1000, 1100], monkeypatch)
    controller.set_pdtia_gain(3)
    frames = _poll(controller, [1200], monkeypatch)
    assert frames[-1].window_start_ms == 1200


def test_without_averaging_a_frame_is_a_single_sample(controller, monkeypatch) -> None:
    settings = replace(controller._acq_settings, pdtia_average_on=False)
    controller.update_acq_settings(settings)
    frames = _poll(controller, [1000, 1100], monkeypatch)
    assert [f.window_start for f in frames] == [1000, 1100]
