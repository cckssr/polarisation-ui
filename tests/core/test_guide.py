"""The guide's logic: step order per experiment, problems, checklist and experiment overview."""

from __future__ import annotations

from dataclasses import replace

import pytest

from polarisation_ui.core.guide import (
    EXPERIMENT_ISSUES,
    EXPERIMENT_OPEN,
    EXPERIMENT_SAVED,
    EXPERIMENT_SAVED_EARLIER,
    EXPERIMENT_UNAVAILABLE,
    EXPERIMENT_UNSAVED,
    ISSUE_ENCODER_FAULT,
    ISSUE_KDC_MISSING,
    ISSUE_LINK_LOST,
    ISSUE_POWER_MISSING,
    ISSUE_RECONNECTING,
    ISSUE_SATURATED,
    ISSUE_UNSAVED_OTHER,
    SETUP_STEPS,
    STATE_CURRENT,
    STATE_DONE,
    STATE_OPEN,
    STATE_SKIPPED,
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
    ExperimentPlan,
    GuideState,
    current_step,
    current_step_id,
    experiment_entries,
)

READY = GuideState(
    connected=True,
    group_selected=True,
    experiment_chosen=True,
    detector_selected=True,
    power_calibrated=True,
    dark_tared=True,
    sample_zeroed=True,
    detector_zeroed=True,
    kdc_connected=True,
)
MALUS = ExperimentPlan.from_mapping({"setup": ["detector", "dark"], "issues": ["kdc_missing"]})
ELLIPSO = ExperimentPlan.from_mapping({"setup": ["detector", "dark"], "needs_power": True})


# ---- step order -------------------------------------------------------------------------------


def test_a_fresh_start_asks_to_connect_first() -> None:
    assert current_step_id(GuideState()) == STEP_CONNECT


def test_the_full_plan_walks_group_experiment_and_every_setup_step() -> None:
    state = GuideState(connected=True)
    assert current_step_id(state) == STEP_GROUP
    state = replace(state, group_selected=True)
    assert current_step_id(state) == STEP_EXPERIMENT
    state = replace(state, experiment_chosen=True)
    assert current_step_id(state) == STEP_DETECTOR
    state = replace(state, detector_selected=True)
    assert current_step_id(state) == STEP_DARK
    state = replace(state, dark_tared=True)
    assert current_step_id(state) == STEP_ZERO
    state = replace(state, sample_zeroed=True)
    assert current_step_id(state) == STEP_ZERO  # both stages
    state = replace(state, detector_zeroed=True)
    assert current_step_id(state) == STEP_START


def test_an_experiment_without_zero_in_its_plan_never_asks_for_it() -> None:
    state = replace(READY, sample_zeroed=False, detector_zeroed=False)
    assert current_step_id(state, MALUS) == STEP_START
    assert STEP_ZERO not in MALUS.steps()


def test_the_measurement_steps_follow_the_points_and_the_save() -> None:
    assert current_step_id(replace(READY, measuring=True)) == STEP_RECORD
    assert current_step_id(replace(READY, measuring=True, points=3)) == STEP_FINISH
    assert current_step_id(replace(READY, points=3)) == STEP_SAVE
    assert current_step_id(replace(READY, points=3, saved=True)) == STEP_DONE


def test_skipped_setup_steps_are_passed_over() -> None:
    state = GuideState(connected=True, group_selected=True, experiment_chosen=True)
    assert current_step_id(state, skipped={STEP_DETECTOR}) == STEP_DARK
    assert current_step_id(state, skipped=set(SETUP_STEPS)) == STEP_START


def test_a_power_experiment_requires_a_calibrated_detector() -> None:
    state = replace(READY, power_calibrated=False)
    assert current_step_id(state, ELLIPSO, skipped={STEP_DETECTOR}) == STEP_DETECTOR
    assert current_step_id(state, MALUS) == STEP_START  # a detector without profile is enough
    step = current_step(state, ELLIPSO)
    assert step.step_id == STEP_DETECTOR and not step.optional


def test_open_setup_steps_do_not_matter_once_data_exists() -> None:
    state = GuideState(connected=True, group_selected=True, measuring=True)
    assert current_step_id(state) == STEP_RECORD
    assert current_step_id(replace(state, measuring=False, points=2)) == STEP_SAVE


@pytest.mark.parametrize("missing", ["connected", "group_selected"])
def test_connection_and_group_always_come_first(missing: str) -> None:
    state = replace(READY, measuring=True, points=5, **{missing: False})
    assert current_step_id(state) in (STEP_CONNECT, STEP_GROUP)


def test_steps_are_numbered_within_the_plan_and_done_has_no_number() -> None:
    step = current_step(GuideState(connected=True), MALUS, tab_id="malus")
    assert (step.step_id, step.number, step.total, step.tab_id) == (
        STEP_GROUP,
        2,
        len(MALUS.steps()),
        "malus",
    )
    assert len(MALUS.steps()) == len(ExperimentPlan().steps()) - 1  # no zero
    assert current_step(replace(READY, points=1, saved=True)).number == 0


def test_only_the_experiment_and_the_setup_steps_are_optional() -> None:
    state = GuideState(connected=True, group_selected=True)
    assert current_step(state).optional  # experiment: keep the active tab
    assert current_step(replace(state, experiment_chosen=True)).optional  # detector
    assert not current_step(GuideState()).optional
    assert not current_step(replace(READY, measuring=True)).optional


# ---- plans ------------------------------------------------------------------------------------


def test_a_plan_keeps_the_setup_order_and_adds_the_power_issue() -> None:
    plan = ExperimentPlan.from_mapping({"setup": ["zero", "detector"], "needs_power": True})
    assert plan.setup == (STEP_DETECTOR, STEP_ZERO)
    assert ISSUE_POWER_MISSING in plan.issues
    assert plan.required(STEP_DETECTOR) and not plan.required(STEP_ZERO)


@pytest.mark.parametrize(
    "data", [{"setup": ["calibrate"]}, {"issues": ["reconnecting"]}, {"setup": "dark"}]
)
def test_a_plan_rejects_unknown_names(data: dict) -> None:
    with pytest.raises((ValueError, TypeError)):
        ExperimentPlan.from_mapping(data)


# ---- problems ---------------------------------------------------------------------------------


def test_the_link_problems_apply_to_every_experiment() -> None:
    reconnecting = current_step(replace(READY, reconnecting=True), MALUS)
    assert reconnecting.issues == (ISSUE_RECONNECTING,)
    lost = current_step(replace(READY, connected=False, link_lost=True), MALUS)
    assert (lost.step_id, lost.issues) == (STEP_CONNECT, (ISSUE_LINK_LOST,))


def test_device_problems_only_show_where_the_plan_lists_them() -> None:
    state = replace(READY, saturated=True, encoder_fault=True, kdc_connected=False)
    measuring = replace(state, measuring=True)
    brewster = ExperimentPlan.from_mapping({"issues": ["saturated", "encoder_fault"]})
    assert current_step(measuring, brewster).issues == (ISSUE_SATURATED, ISSUE_ENCODER_FAULT)
    assert current_step(measuring, MALUS).issues == (ISSUE_KDC_MISSING,)


def test_device_problems_are_silent_while_the_link_is_down() -> None:
    plan = ExperimentPlan.from_mapping({"issues": ["saturated", "encoder_fault"]})
    state = replace(READY, saturated=True, encoder_fault=True, reconnecting=True)
    assert current_step(state, plan).issues == (ISSUE_RECONNECTING,)


def test_a_missing_motor_and_a_missing_calibration_matter_only_while_measuring() -> None:
    state = replace(READY, kdc_connected=False, power_calibrated=False, measuring=True)
    plan = ExperimentPlan.from_mapping({"needs_power": True, "issues": ["kdc_missing"]})
    assert current_step(state, plan).issues == (ISSUE_POWER_MISSING, ISSUE_KDC_MISSING)
    assert current_step(replace(state, measuring=False, points=2), plan).issues == ()


def test_unsaved_points_of_another_experiment_are_reported() -> None:
    entries = experiment_entries(
        [Experiment("malus", 4), Experiment("brewster", 0)], "brewster", {}
    )
    step = current_step(
        replace(READY, measuring=True), MALUS, tab_id="brewster", experiments=entries
    )
    assert step.issues == (ISSUE_UNSAVED_OTHER,)
    assert step.unsaved_elsewhere == ("malus",)


def test_every_experiment_issue_is_known() -> None:
    assert ISSUE_POWER_MISSING in EXPERIMENT_ISSUES
    assert ISSUE_UNSAVED_OTHER not in EXPERIMENT_ISSUES


# ---- checklist and overview -------------------------------------------------------------------


def test_the_checklist_marks_done_current_skipped_and_open_steps() -> None:
    state = replace(READY, dark_tared=False, measuring=True)
    rows = dict(current_step(state, MALUS).checklist)
    assert rows[STEP_CONNECT] == rows[STEP_DETECTOR] == rows[STEP_START] == STATE_DONE
    assert rows[STEP_DARK] == STATE_SKIPPED  # left out before the start
    assert rows[STEP_RECORD] == STATE_CURRENT
    assert rows[STEP_FINISH] == rows[STEP_SAVE] == STATE_OPEN
    assert [s for s, _ in current_step(state, MALUS).checklist] == list(MALUS.steps())


def test_a_skipped_step_ahead_is_marked_as_skipped() -> None:
    state = GuideState(connected=True, group_selected=True, experiment_chosen=True)
    rows = dict(current_step(state, skipped={STEP_DARK}).checklist)
    assert rows[STEP_DETECTOR] == STATE_CURRENT
    assert rows[STEP_DARK] == STATE_SKIPPED
    assert rows[STEP_ZERO] == STATE_OPEN


def test_the_overview_tells_saved_unsaved_open_and_unavailable_apart() -> None:
    experiments = [
        Experiment("malus", 5),
        Experiment("brewster", 3),
        Experiment("ellipsometry", 0),
        Experiment("waveplate", 0, missing=("kdc101",)),
        Experiment("power_drift", 0),
    ]
    saved = {
        "malus": Experiment("malus", 5),
        "brewster": Experiment("brewster", 2),
        "power_drift": Experiment("power_drift", 7),
    }
    entries = {e.tab_id: e for e in experiment_entries(experiments, "brewster", saved)}
    assert entries["malus"].status == EXPERIMENT_SAVED
    assert entries["brewster"].status == EXPERIMENT_UNSAVED  # a point added after the save
    assert entries["brewster"].active and not entries["malus"].active
    assert entries["ellipsometry"].status == EXPERIMENT_OPEN
    assert entries["waveplate"].status == EXPERIMENT_UNAVAILABLE
    assert entries["power_drift"].status == EXPERIMENT_SAVED_EARLIER  # reset after the save


def test_all_saved_ignores_unavailable_experiments() -> None:
    entries = experiment_entries(
        [Experiment("malus", 2), Experiment("waveplate", 0, ("kdc101",))],
        "malus",
        {"malus": Experiment("malus", 2)},
    )
    step = current_step(replace(READY, points=2, saved=True), experiments=entries)
    assert step.step_id == STEP_DONE and step.all_saved
    open_entries = experiment_entries(
        [Experiment("malus", 2), Experiment("brewster", 0)],
        "malus",
        {"malus": Experiment("malus", 2)},
    )
    assert not current_step(
        replace(READY, points=2, saved=True), experiments=open_entries
    ).all_saved


def test_a_replaced_point_with_the_same_count_is_unsaved() -> None:
    at_save = Experiment("malus", 3, content="MalusPoint(analyser_angle=40.0)")
    now = Experiment("malus", 3, content="MalusPoint(analyser_angle=50.0)")
    assert Experiment("malus", 3, content=at_save.content).saved_as(at_save)
    assert not now.saved_as(at_save)
    entries = experiment_entries([now], "malus", {"malus": at_save})
    assert entries[0].status == EXPERIMENT_UNSAVED


def test_an_experiment_without_points_is_never_saved() -> None:
    assert not Experiment("malus", 0).saved_as(Experiment("malus", 0))
