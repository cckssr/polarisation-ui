"""The guide's step order: setup first, then start, record, stop and save."""

from __future__ import annotations

from dataclasses import replace

import pytest

from polarisation_ui.core.guide import (
    OPTIONAL_STEPS,
    STEP_CONNECT,
    STEP_DARK,
    STEP_DETECTOR,
    STEP_DONE,
    STEP_FINISH,
    STEP_GROUP,
    STEP_ORDER,
    STEP_RECORD,
    STEP_SAVE,
    STEP_START,
    STEP_ZERO,
    GuideState,
    current_step,
    current_step_id,
)

READY = GuideState(
    connected=True,
    group_selected=True,
    detector_selected=True,
    dark_tared=True,
    sample_zeroed=True,
    detector_zeroed=True,
)


def test_a_fresh_start_asks_to_connect_first() -> None:
    assert current_step_id(GuideState()) == STEP_CONNECT


def test_the_setup_steps_come_in_order() -> None:
    state = GuideState(connected=True)
    assert current_step_id(state) == STEP_GROUP
    state = replace(state, group_selected=True)
    assert current_step_id(state) == STEP_DETECTOR
    state = replace(state, detector_selected=True)
    assert current_step_id(state) == STEP_DARK
    state = replace(state, dark_tared=True)
    assert current_step_id(state) == STEP_ZERO
    state = replace(state, sample_zeroed=True)
    assert current_step_id(state) == STEP_ZERO  # both stages
    state = replace(state, detector_zeroed=True)
    assert current_step_id(state) == STEP_START


def test_the_measurement_steps_follow_the_points_and_the_save() -> None:
    assert current_step_id(replace(READY, measuring=True)) == STEP_RECORD
    assert current_step_id(replace(READY, measuring=True, points=3)) == STEP_FINISH
    assert current_step_id(replace(READY, points=3)) == STEP_SAVE
    assert current_step_id(replace(READY, points=3, saved=True)) == STEP_DONE


def test_skipped_setup_steps_are_passed_over() -> None:
    state = GuideState(connected=True, group_selected=True)
    assert current_step_id(state, {STEP_DETECTOR}) == STEP_DARK
    assert current_step_id(state, {STEP_DETECTOR, STEP_DARK, STEP_ZERO}) == STEP_START


def test_open_setup_steps_do_not_matter_once_data_exists() -> None:
    state = GuideState(connected=True, group_selected=True, measuring=True)
    assert current_step_id(state) == STEP_RECORD
    assert current_step_id(replace(state, measuring=False, points=2)) == STEP_SAVE


@pytest.mark.parametrize("missing", ["connected", "group_selected"])
def test_connection_and_group_always_come_first(missing: str) -> None:
    state = replace(READY, measuring=True, points=5, **{missing: False})
    assert current_step_id(state) in (STEP_CONNECT, STEP_GROUP)


def test_steps_are_numbered_within_the_order_and_done_has_no_number() -> None:
    step = current_step(GuideState(connected=True), tab_id="malus")
    assert (step.step_id, step.number, step.total, step.tab_id) == (
        STEP_GROUP,
        2,
        len(STEP_ORDER),
        "malus",
    )
    assert current_step(replace(READY, points=1, saved=True)).number == 0


def test_only_the_setup_steps_between_group_and_start_are_optional() -> None:
    assert OPTIONAL_STEPS == {STEP_DETECTOR, STEP_DARK, STEP_ZERO}
    assert current_step(GuideState(connected=True, group_selected=True)).optional
    assert not current_step(GuideState()).optional
