"""Step-by-step guide through setup and measurement: which step comes next.

Pure logic without Qt. The UI collects a :class:`GuideState` from the controllers and shows the
step :func:`current_step` returns; texts and the widgets a step points at live in config.json.

Order: connect the Arduino, choose the group, set up the detector (device, dark current) and the
stages (zero), start, record points, stop, save. The setup steps between the group and the start
are optional: the user may skip them, and they no longer matter once a measurement holds data.
Connecting and choosing the group always come first, because the UI needs both to measure.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

STEP_CONNECT = "connect"
STEP_GROUP = "group"
STEP_DETECTOR = "detector"
STEP_DARK = "dark"
STEP_ZERO = "zero"
STEP_START = "start"
STEP_RECORD = "record"  # measuring, no point yet
STEP_FINISH = "finish"  # measuring with points: record more, then stop
STEP_SAVE = "save"
STEP_DONE = "done"  # the data of the active tab is saved

STEP_ORDER: tuple[str, ...] = (
    STEP_CONNECT,
    STEP_GROUP,
    STEP_DETECTOR,
    STEP_DARK,
    STEP_ZERO,
    STEP_START,
    STEP_RECORD,
    STEP_FINISH,
    STEP_SAVE,
)
OPTIONAL_STEPS: frozenset[str] = frozenset({STEP_DETECTOR, STEP_DARK, STEP_ZERO})
ALL_STEPS: tuple[str, ...] = (*STEP_ORDER, STEP_DONE)
TAB_STEPS: frozenset[str] = frozenset({STEP_RECORD, STEP_FINISH})  # point at the active tab


@dataclass(frozen=True)
class GuideState:
    """What the guide needs to know about the application."""

    connected: bool = False
    group_selected: bool = False
    detector_selected: bool = False
    dark_tared: bool = False
    sample_zeroed: bool = False
    detector_zeroed: bool = False
    measuring: bool = False
    points: int = 0  # saved points of the active tab
    saved: bool = False  # the active tab's points are saved as they are


@dataclass(frozen=True)
class GuideStep:
    """The step to show; ``number`` counts from 1 (0 for :data:`STEP_DONE`)."""

    step_id: str
    number: int
    total: int
    optional: bool
    tab_id: str = ""  # the active experiment tab ("" if none)


def _setup_done(step_id: str, state: GuideState) -> bool:
    if step_id == STEP_DETECTOR:
        return state.detector_selected
    if step_id == STEP_DARK:
        return state.dark_tared
    if step_id == STEP_ZERO:
        return state.sample_zeroed and state.detector_zeroed
    raise ValueError(f"not a setup step: {step_id!r}")


def current_step_id(state: GuideState, skipped: Collection[str] = ()) -> str:
    """The id of the first step that is still open in ``state`` (``skipped``: optional steps)."""
    if not state.connected:
        return STEP_CONNECT
    if not state.group_selected:
        return STEP_GROUP
    if state.measuring:
        return STEP_FINISH if state.points > 0 else STEP_RECORD
    if state.points > 0:
        return STEP_DONE if state.saved else STEP_SAVE
    for step_id in (STEP_DETECTOR, STEP_DARK, STEP_ZERO):
        if step_id not in skipped and not _setup_done(step_id, state):
            return step_id
    return STEP_START


def current_step(state: GuideState, skipped: Collection[str] = (), tab_id: str = "") -> GuideStep:
    """The step to show for ``state``, numbered within :data:`STEP_ORDER`."""
    step_id = current_step_id(state, skipped)
    number = STEP_ORDER.index(step_id) + 1 if step_id in STEP_ORDER else 0
    return GuideStep(
        step_id=step_id,
        number=number,
        total=len(STEP_ORDER),
        optional=step_id in OPTIONAL_STEPS,
        tab_id=tab_id,
    )
