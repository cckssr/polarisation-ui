"""DataController dark tare: one run walks every gain stage and keeps an offset per stage."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from polarisation_ui.core.dark_tare import DarkTareSettings

DARK = {1: 0.001, 2: 0.002, 3: 0.004, 4: 0.008}  # dark voltage the amplifier gives per stage
FAST = DarkTareSettings(samples_per_stage=3, settle_s=0.0)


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
    # the covered detector reads the dark voltage of whichever stage is active
    ctrl._read_raw_adc = lambda _angle: DARK[ctrl._current_pdtia_gain]  # type: ignore[method-assign]
    yield ctrl
    ctrl.cleanup()


def _run(ctrl, polls: int = 50) -> None:
    for _ in range(polls):
        if not ctrl.dark_tare_running:
            return
        ctrl._poll_sensors()


def test_one_run_tares_every_gain_and_restores_the_gain(controller) -> None:
    done: list[dict] = []
    progress: list[tuple[int, int]] = []
    controller.dark_tare_done.connect(done.append)
    controller.dark_tare_progress.connect(lambda c, t: progress.append((c, t)))

    assert controller.start_dark_tare(FAST)
    assert controller.pdtia_gain == 1  # starts at the first stage
    _run(controller)

    assert done == [pytest.approx(DARK)]
    assert controller.dark_offsets_V == pytest.approx(DARK)
    assert controller.pdtia_gain == 2  # back where the user was
    assert progress[-1] == (12, 12)
    stages = [c.args[0] for c in controller.device_manager.set_pdtia_gain.call_args_list]
    assert stages == [0, 1, 2, 3, 1]  # 0-based firmware stages, then the restore


def test_the_offset_follows_the_gain_without_a_new_tare(controller) -> None:
    controller.start_dark_tare(FAST)
    _run(controller)
    frames: list = []
    controller.frame_ready.connect(frames.append)
    controller._read_raw_adc = lambda _angle: 0.5  # type: ignore[method-assign]
    for stage in (1, 4):
        controller.set_pdtia_gain(stage)
        controller._poll_sensors()
        assert controller.dark_offset_V == DARK[stage]
        assert frames[-1].intensity == pytest.approx(0.5 - DARK[stage])


def test_a_failed_gain_switch_aborts_and_keeps_the_old_offsets(controller) -> None:
    controller._dark_by_gain = {2: 0.123}
    failed: list[str] = []
    controller.dark_tare_failed.connect(failed.append)
    dm = controller.device_manager
    dm.set_pdtia_gain.side_effect = lambda stage: stage != 2  # firmware stage 2 = gain 3
    controller.start_dark_tare(FAST)
    _run(controller)
    assert failed and not controller.dark_tare_running
    assert controller.dark_offsets_V == {2: 0.123}
    assert controller.pdtia_gain == 2


def test_a_disconnect_during_the_run_aborts_it(controller) -> None:
    failed: list[str] = []
    controller.dark_tare_failed.connect(failed.append)
    controller.start_dark_tare(FAST)
    controller._poll_sensors()
    controller.stop_continuous_reading()  # the link goes down / the user disconnects
    assert failed == ["polling stopped"]
    assert not controller.dark_tare_running
    assert controller.dark_offsets_V == {}


def test_a_second_start_while_running_is_ignored(controller) -> None:
    assert controller.start_dark_tare(FAST)
    assert not controller.start_dark_tare(FAST)


def test_resetting_clears_every_stage(controller) -> None:
    controller._dark_by_gain = dict(DARK)
    done: list[dict] = []
    controller.dark_tare_done.connect(done.append)
    controller.reset_dark_offset()
    assert done == [{}]
    assert controller.dark_offset_V == 0.0
