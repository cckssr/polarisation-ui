"""GuideController: follows the controllers on the simulated bench, without a window."""

from __future__ import annotations

from pathlib import Path

from polarisation_ui.core.guide import (
    EXPERIMENT_SAVED,
    EXPERIMENT_UNSAVED,
    ISSUE_LINK_LOST,
    ISSUE_RECONNECTING,
    ISSUE_SATURATED,
    ISSUE_UNSAVED_OTHER,
    STEP_CONNECT,
    STEP_DARK,
    STEP_DETECTOR,
    STEP_DONE,
    STEP_EXPERIMENT,
    STEP_FINISH,
    STEP_GROUP,
    STEP_RECORD,
    STEP_SAVE,
    STEP_START,
    STEP_ZERO,
    Experiment,
)
from polarisation_ui.core.models import TabExport


def _export() -> TabExport:
    return TabExport(
        filename_hint="malus",
        columns=["angle", "intensity"],
        rows=[["0", "1.0"]],
        metadata={"experiment": "malus"},
    )


def _tabs(guide, active: str, **points: int) -> None:
    """Tell the guide the experiments malus, brewster and ellipsometry and the active one."""
    names = ("malus", "brewster", "ellipsometry")
    guide.set_experiments(active, [Experiment(n, points.get(n, 0)) for n in names])


def _ready(ctx) -> None:
    """Group chosen, experiment confirmed, Malus active."""
    ctx.measurement.set_group("A")
    _tabs(ctx.guide, "malus")
    ctx.guide.confirm_experiment()


def test_the_guide_starts_at_the_connection(ctx) -> None:
    assert ctx.guide.step.step_id == STEP_CONNECT


def test_connecting_choosing_a_group_and_an_experiment_advance_the_guide(online, record) -> None:
    steps = record(online.guide.step_changed)
    online.guide.refresh()
    assert online.guide.step.step_id == STEP_GROUP
    online.measurement.set_group("A")
    assert online.guide.step.step_id == STEP_EXPERIMENT
    online.guide.confirm_experiment()
    assert online.guide.step.step_id in (STEP_DETECTOR, STEP_DARK)
    assert len(steps) >= 2


def test_skipping_the_experiment_step_keeps_the_active_tab(online) -> None:
    online.measurement.set_group("A")
    _tabs(online.guide, "brewster")
    assert online.guide.step.optional
    online.guide.skip()
    assert online.guide.state().experiment_chosen
    assert online.guide.step.tab_id == "brewster"


def test_the_setup_steps_follow_detector_dark_tare_and_zero(online) -> None:
    guide = online.guide
    _ready(online)
    _tabs(guide, "brewster")  # the plan of Brewster includes the zero
    online.detector.set_pdtia_id(online.detector.pdtia_ids[0])
    guide.refresh()
    assert guide.step.step_id == STEP_DARK
    online.detector.dark_tared_changed.emit(True)
    assert guide.step.step_id == STEP_ZERO
    assert online.connection.zero_sample()
    assert guide.step.step_id == STEP_ZERO
    assert online.connection.zero_detector()
    assert guide.step.step_id == STEP_START


def test_malus_needs_no_zero(online) -> None:
    guide = online.guide
    _ready(online)
    online.detector.set_pdtia_id(online.detector.pdtia_ids[0])
    online.detector.dark_tared_changed.emit(True)
    assert guide.step.step_id == STEP_START
    assert STEP_ZERO not in guide.plan("malus").setup


def test_ellipsometry_needs_a_power_calibration(online) -> None:
    guide = online.guide
    _ready(online)
    _tabs(guide, "ellipsometry")
    online.detector.set_pdtia_id("")
    guide.refresh()
    assert guide.step.step_id == STEP_DETECTOR
    assert not guide.step.optional
    guide.skip()
    assert guide.step.step_id == STEP_DETECTOR


def test_optional_steps_can_be_skipped_and_restarted(online) -> None:
    guide = online.guide
    _ready(online)
    online.detector.set_pdtia_id("")
    guide.refresh()
    assert guide.step.step_id == STEP_DETECTOR
    guide.skip()
    assert guide.step.step_id == STEP_DARK
    guide.restart()
    assert guide.step.step_id == STEP_DETECTOR


def test_a_required_step_cannot_be_skipped(ctx) -> None:
    ctx.guide.skip()
    assert ctx.guide.step.step_id == STEP_CONNECT


def test_measuring_recording_and_saving(online, tmp_path: Path) -> None:
    guide = online.guide
    _ready(online)
    guide.skip()  # detector
    guide.skip()  # dark tare
    assert guide.step.step_id == STEP_START
    online.measurement.start()
    assert (guide.step.step_id, guide.step.tab_id) == (STEP_RECORD, "malus")
    _tabs(guide, "malus", malus=2)
    assert guide.step.step_id == STEP_FINISH
    online.measurement.stop()
    assert guide.step.step_id == STEP_SAVE
    online.measurement.save_export(tmp_path / "malus.csv", _export())
    assert guide.step.step_id == STEP_DONE
    _tabs(guide, "malus", malus=3)  # a new point after the save
    assert guide.step.step_id == STEP_SAVE


def test_a_replaced_point_needs_a_new_save(online, tmp_path: Path) -> None:
    guide = online.guide
    _ready(online)
    guide.skip()  # detector
    guide.skip()  # dark tare
    online.measurement.start()
    guide.set_experiments("malus", [Experiment("malus", 2, content="last=40")])
    online.measurement.stop()
    online.measurement.save_export(tmp_path / "malus.csv", _export())
    assert guide.step.step_id == STEP_DONE
    # the last point deleted and another recorded: same count, other data
    guide.set_experiments("malus", [Experiment("malus", 2, content="last=50")])
    assert guide.step.step_id == STEP_SAVE


def test_the_next_experiment_asks_only_for_its_own_zero_without_a_restart(
    online, tmp_path: Path
) -> None:
    guide = online.guide
    _ready(online)
    online.detector.set_pdtia_id(online.detector.pdtia_ids[0])
    online.detector.dark_tared_changed.emit(True)  # every gain stage tared
    online.measurement.start()
    _tabs(guide, "malus", malus=4)
    online.measurement.stop()
    online.measurement.save_export(tmp_path / "malus.csv", _export())
    assert guide.step.step_id == STEP_DONE

    _tabs(guide, "brewster", malus=4)  # the student switches the tab, no reset
    assert guide.step.step_id == STEP_ZERO  # detector and dark tare carry over, the zero does not
    entries = {e.tab_id: e.status for e in guide.step.experiments}
    assert entries["malus"] == EXPERIMENT_SAVED
    online.data.calibration_voltage_updated.emit(
        0.1
    )  # the simulated detector may sit in saturation
    assert guide.step.issues == ()
    _tabs(guide, "malus", malus=4)
    assert guide.step.step_id == STEP_DONE  # Malus keeps its state


def test_unsaved_points_of_the_previous_experiment_are_reported(online) -> None:
    guide = online.guide
    _ready(online)
    online.measurement.start()
    _tabs(guide, "brewster", malus=3)
    assert guide.step.step_id == STEP_RECORD
    assert ISSUE_UNSAVED_OTHER in guide.step.issues
    assert {e.tab_id: e.status for e in guide.step.experiments}["malus"] == EXPERIMENT_UNSAVED


def test_a_disconnect_forgets_the_encoder_zero(online) -> None:
    guide = online.guide
    _tabs(guide, "brewster")
    online.connection.zero_sample()
    online.connection.zero_detector()
    assert guide.state().sample_zeroed and guide.state().detector_zeroed
    online.connection.disconnect_port()
    assert guide.step.step_id == STEP_CONNECT
    assert not guide.state().sample_zeroed
    assert ISSUE_LINK_LOST not in guide.step.issues  # the user disconnected on purpose


def test_a_firmware_restart_forgets_the_encoder_zero(online) -> None:
    guide = online.guide
    _tabs(guide, "brewster")
    online.connection.zero_sample()
    online.connection.zero_detector()
    assert guide.state().sample_zeroed and guide.state().detector_zeroed
    online.data.encoder_zero_lost.emit()
    assert not guide.state().sample_zeroed and not guide.state().detector_zeroed


def test_a_lost_link_and_a_reconnect_are_reported(online) -> None:
    guide = online.guide
    online.connection.link_state_changed.emit("reconnecting")
    assert ISSUE_RECONNECTING in guide.step.issues
    online.connection.link_state_changed.emit("connected")
    assert ISSUE_RECONNECTING not in guide.step.issues
    online.data.connection_lost.emit()  # reconnect attempts exhausted
    assert guide.step.step_id == STEP_CONNECT
    assert ISSUE_LINK_LOST in guide.step.issues


def test_a_saturated_detector_is_reported_once_per_change(online, record) -> None:
    guide = online.guide
    _ready(online)
    online.data.calibration_voltage_updated.emit(0.1)
    steps = record(guide.step_changed)
    online.data.calibration_voltage_updated.emit(9.9)
    online.data.calibration_voltage_updated.emit(9.9)
    assert ISSUE_SATURATED in guide.step.issues
    assert len(steps.calls) == 1
    online.data.calibration_voltage_updated.emit(0.1)
    assert ISSUE_SATURATED not in guide.step.issues


def test_a_dim_beam_is_not_reported_as_saturated(online) -> None:
    guide = online.guide
    _ready(online)
    online.data.calibration_voltage_updated.emit(0.002)
    online.data.intensity_updated.emit(0.0)
    assert ISSUE_SATURATED not in guide.step.issues


def test_saturation_is_ignored_while_the_pm400_measures(online) -> None:
    guide = online.guide
    _ready(online)
    online.data.calibration_voltage_updated.emit(9.9)
    assert ISSUE_SATURATED in guide.step.issues
    online.pm400.refresh_resources()
    assert online.pm400.connect_resource("USB0::0x1313::0x8078::MOCK00001::INSTR")
    assert ISSUE_SATURATED not in guide.step.issues
    online.data.calibration_voltage_updated.emit(9.9)
    assert ISSUE_SATURATED not in guide.step.issues
