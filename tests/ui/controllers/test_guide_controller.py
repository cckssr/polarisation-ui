"""GuideController: follows the controllers on the simulated bench, without a window."""

from __future__ import annotations

from pathlib import Path

from polarisation_ui.core.guide import (
    STEP_CONNECT,
    STEP_DARK,
    STEP_DETECTOR,
    STEP_DONE,
    STEP_FINISH,
    STEP_GROUP,
    STEP_RECORD,
    STEP_SAVE,
    STEP_START,
    STEP_ZERO,
)
from polarisation_ui.core.models import TabExport


def _export() -> TabExport:
    return TabExport(
        filename_hint="malus",
        columns=["angle", "intensity"],
        rows=[["0", "1.0"]],
        metadata={"experiment": "malus"},
    )


def test_the_guide_starts_at_the_connection(ctx) -> None:
    assert ctx.guide.step.step_id == STEP_CONNECT


def test_connecting_and_choosing_a_group_advance_the_guide(online, record) -> None:
    steps = record(online.guide.step_changed)
    online.guide.refresh()
    assert online.guide.step.step_id == STEP_GROUP
    online.measurement.set_group("A")
    assert online.guide.step.step_id in (STEP_DETECTOR, STEP_DARK)
    assert len(steps) >= 1


def test_the_setup_steps_follow_detector_dark_tare_and_zero(online) -> None:
    guide = online.guide
    online.measurement.set_group("A")
    online.detector.set_pdtia_id(online.detector.pdtia_ids[0])
    guide.refresh()
    assert guide.step.step_id == STEP_DARK
    online.detector.dark_offset_changed.emit(0.002)
    assert guide.step.step_id == STEP_ZERO
    assert online.connection.zero_sample()
    assert guide.step.step_id == STEP_ZERO
    assert online.connection.zero_detector()
    assert guide.step.step_id == STEP_START


def test_optional_steps_can_be_skipped_and_restarted(online) -> None:
    guide = online.guide
    online.measurement.set_group("A")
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
    online.measurement.set_group("A")
    for _ in range(3):  # detector, dark tare, zero (whichever are open)
        guide.skip()
    guide.set_active_tab("malus", 0)
    assert guide.step.step_id == STEP_START
    online.measurement.start()
    assert (guide.step.step_id, guide.step.tab_id) == (STEP_RECORD, "malus")
    guide.set_active_tab("malus", 2)
    assert guide.step.step_id == STEP_FINISH
    online.measurement.stop()
    assert guide.step.step_id == STEP_SAVE
    online.measurement.save_export(tmp_path / "malus.csv", _export())
    assert guide.step.step_id == STEP_DONE
    guide.set_active_tab("malus", 3)  # a new point after the save
    assert guide.step.step_id == STEP_SAVE
    guide.set_active_tab("brewster", 0)
    assert guide.step.step_id == STEP_START


def test_a_disconnect_forgets_the_encoder_zero(online) -> None:
    guide = online.guide
    online.connection.zero_sample()
    online.connection.zero_detector()
    assert guide.state().sample_zeroed and guide.state().detector_zeroed
    online.connection.disconnect_port()
    assert guide.step.step_id == STEP_CONNECT
    assert not guide.state().sample_zeroed
