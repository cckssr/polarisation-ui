"""Step-by-step guide through setup and measurement: which step comes next, what is wrong.

Pure logic without Qt. The UI collects a :class:`GuideState` and the list of experiments from
the controllers and shows the :class:`GuideStep` that :func:`current_step` returns; texts and the
widgets a step points at live in config.json.

The program keeps running between experiments, so the guide works per experiment (per tab):

* connect the Arduino and choose the group: once per session;
* choose the experiment (its tab), then its setup steps as its :class:`ExperimentPlan` lists them
  (detector, dark current, encoder zero); the zero is asked again for every experiment, because
  the bench is rebuilt in between, while one dark tare covers every gain stage and the session;
* start, record points, stop, save; then the next experiment, without a reset.

Setup steps are optional (the user may skip them) unless the plan requires them; they no longer
matter once a measurement runs or holds data. Problems (*issues*) are reported alongside the step:
the link, the detector and the devices an experiment depends on.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field

STEP_CONNECT = "connect"
STEP_GROUP = "group"
STEP_EXPERIMENT = "experiment"  # pick the experiment tab
STEP_DETECTOR = "detector"
STEP_DARK = "dark"
STEP_ZERO = "zero"
STEP_START = "start"
STEP_RECORD = "record"  # measuring, no point yet
STEP_FINISH = "finish"  # measuring with points: record more, then stop
STEP_SAVE = "save"
STEP_DONE = "done"  # the data of the active experiment is saved

SETUP_STEPS: tuple[str, ...] = (STEP_DETECTOR, STEP_DARK, STEP_ZERO)
ALL_STEPS: tuple[str, ...] = (
    STEP_CONNECT,
    STEP_GROUP,
    STEP_EXPERIMENT,
    *SETUP_STEPS,
    STEP_START,
    STEP_RECORD,
    STEP_FINISH,
    STEP_SAVE,
    STEP_DONE,
)
TAB_STEPS: frozenset[str] = frozenset({STEP_RECORD, STEP_FINISH})  # point at the active tab

# step states in the checklist
STATE_DONE = "done"
STATE_SKIPPED = "skipped"  # skipped by the user, or left out before the measurement started
STATE_CURRENT = "current"
STATE_OPEN = "open"

# problems; the general ones apply to every experiment, the others where a plan lists them
ISSUE_RECONNECTING = "reconnecting"  # the link dropped, automatic reconnect running
ISSUE_LINK_LOST = "link_lost"  # the link was up and is gone
ISSUE_UNSAVED_OTHER = "unsaved_other"  # another experiment holds unsaved points
ISSUE_SATURATED = "saturated"  # the ADC is saturated
ISSUE_ENCODER_FAULT = "encoder_fault"  # an encoder reports a magnet fault
ISSUE_KDC_MISSING = "kdc_missing"  # the motorised polariser is not connected
ISSUE_POWER_MISSING = "power_missing"  # no power calibration, but the experiment needs one

GENERAL_ISSUES: tuple[str, ...] = (ISSUE_RECONNECTING, ISSUE_LINK_LOST, ISSUE_UNSAVED_OTHER)
EXPERIMENT_ISSUES: tuple[str, ...] = (
    ISSUE_POWER_MISSING,
    ISSUE_SATURATED,
    ISSUE_ENCODER_FAULT,
    ISSUE_KDC_MISSING,
)
NOTE_ISSUES: frozenset[str] = frozenset({ISSUE_KDC_MISSING})  # a hint, not a warning
_MEASURE_STEPS = frozenset({STEP_START, STEP_RECORD, STEP_FINISH})

# experiment status in the overview
EXPERIMENT_OPEN = "open"  # no data yet
EXPERIMENT_UNSAVED = "unsaved"  # holds points that are not saved as they are
EXPERIMENT_SAVED = "saved"  # its points are saved
EXPERIMENT_SAVED_EARLIER = "saved_earlier"  # saved, then reset
EXPERIMENT_UNAVAILABLE = "unavailable"  # waits for a device


@dataclass(frozen=True)
class ExperimentPlan:
    """What one experiment needs: its setup steps and the problems that matter for it.

    ``needs_power``: the experiment evaluates powers, so the detector step requires a power
    calibration and cannot be skipped.
    """

    setup: tuple[str, ...] = SETUP_STEPS
    issues: frozenset[str] = frozenset({ISSUE_SATURATED})
    needs_power: bool = False

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> ExperimentPlan:
        """Build a plan from config (``guide.experiments.<tab_id>``); unknown names raise."""
        setup_raw = data.get("setup", SETUP_STEPS)
        issues_raw = data.get("issues", (ISSUE_SATURATED,))
        if not isinstance(setup_raw, (list, tuple)) or not isinstance(issues_raw, (list, tuple)):
            raise TypeError("'setup' and 'issues' must be lists")
        setup = tuple(str(s) for s in setup_raw)
        issues = {str(i) for i in issues_raw}
        needs_power = bool(data.get("needs_power", False))
        if needs_power:
            issues.add(ISSUE_POWER_MISSING)
        if unknown := [s for s in setup if s not in SETUP_STEPS]:
            raise ValueError(f"unknown setup steps: {unknown}")
        if unknown := sorted(issues - set(EXPERIMENT_ISSUES)):
            raise ValueError(f"unknown experiment issues: {unknown}")
        return cls(tuple(s for s in SETUP_STEPS if s in setup), frozenset(issues), needs_power)

    def steps(self) -> tuple[str, ...]:
        """The numbered steps of this experiment, in order (without :data:`STEP_DONE`)."""
        return (
            STEP_CONNECT,
            STEP_GROUP,
            STEP_EXPERIMENT,
            *self.setup,
            STEP_START,
            STEP_RECORD,
            STEP_FINISH,
            STEP_SAVE,
        )

    def required(self, step_id: str) -> bool:
        """True if ``step_id`` cannot be skipped."""
        return step_id == STEP_DETECTOR and self.needs_power


@dataclass(frozen=True)
class GuideState:
    """What the guide needs to know about the application (setup flags: active experiment)."""

    connected: bool = False
    link_lost: bool = False  # the link was up once and is down now
    reconnecting: bool = False
    group_selected: bool = False
    experiment_chosen: bool = False
    detector_selected: bool = False
    power_calibrated: bool = False  # powers are available (calibration profile or PM400)
    dark_tared: bool = False
    sample_zeroed: bool = False
    detector_zeroed: bool = False
    measuring: bool = False
    points: int = 0  # saved points of the active experiment
    saved: bool = False  # the active experiment's points are saved as they are
    saturated: bool = False
    encoder_fault: bool = False
    kdc_connected: bool = False


@dataclass(frozen=True)
class Experiment:
    """One experiment tab as the UI sees it."""

    tab_id: str
    points: int = 0
    missing: tuple[str, ...] = ()  # host modules it waits for (then it is not available)
    # Fingerprint of the points (e.g. the last one): a point deleted and another recorded
    # keeps the count but changes what was saved.
    content: str = ""

    def saved_as(self, snapshot: Experiment | None) -> bool:
        """Whether *snapshot* (this experiment at its last save) holds the same points."""
        return (
            snapshot is not None
            and self.points > 0
            and (snapshot.points, snapshot.content) == (self.points, self.content)
        )


@dataclass(frozen=True)
class ExperimentEntry:
    """One line of the experiment overview."""

    tab_id: str
    status: str  # EXPERIMENT_*
    points: int
    active: bool
    missing: tuple[str, ...] = ()


@dataclass(frozen=True)
class GuideStep:
    """Everything the guide shows; ``number`` counts from 1 (0 for :data:`STEP_DONE`)."""

    step_id: str
    number: int
    total: int
    optional: bool  # the user may skip it
    tab_id: str = ""  # the active experiment tab ("" if none)
    issues: tuple[str, ...] = ()  # ISSUE_*, most urgent first
    checklist: tuple[tuple[str, str], ...] = ()  # (step id, STATE_*) of the plan's steps
    experiments: tuple[ExperimentEntry, ...] = field(default=())
    all_saved: bool = False  # every available experiment is saved

    @property
    def unsaved_elsewhere(self) -> tuple[str, ...]:
        """Tab ids of the other experiments that hold unsaved points."""
        return tuple(
            e.tab_id for e in self.experiments if e.status == EXPERIMENT_UNSAVED and not e.active
        )


def _setup_done(step_id: str, state: GuideState, plan: ExperimentPlan) -> bool:
    if step_id == STEP_DETECTOR:
        return state.detector_selected and (state.power_calibrated or not plan.needs_power)
    if step_id == STEP_DARK:
        return state.dark_tared
    if step_id == STEP_ZERO:
        return state.sample_zeroed and state.detector_zeroed
    raise ValueError(f"not a setup step: {step_id!r}")


def current_step_id(
    state: GuideState, plan: ExperimentPlan | None = None, skipped: Collection[str] = ()
) -> str:
    """The id of the first step that is still open (``skipped``: setup steps skipped)."""
    plan = plan or ExperimentPlan()
    if not state.connected:
        return STEP_CONNECT
    if not state.group_selected:
        return STEP_GROUP
    if state.measuring:
        return STEP_FINISH if state.points > 0 else STEP_RECORD
    if state.points > 0:
        return STEP_DONE if state.saved else STEP_SAVE
    if not state.experiment_chosen:
        return STEP_EXPERIMENT
    for step_id in plan.setup:
        if _setup_done(step_id, state, plan):
            continue
        if plan.required(step_id) or step_id not in skipped:
            return step_id
    return STEP_START


def _step_done(step_id: str, state: GuideState, plan: ExperimentPlan) -> bool:
    started = state.measuring or state.points > 0
    if step_id in SETUP_STEPS:
        return _setup_done(step_id, state, plan)
    return {
        STEP_CONNECT: state.connected,
        STEP_GROUP: state.group_selected,
        STEP_EXPERIMENT: state.experiment_chosen or started,
        STEP_START: started,
        STEP_RECORD: state.points > 0,
        STEP_FINISH: state.points > 0 and not state.measuring,
        STEP_SAVE: state.saved,
    }[step_id]


def checklist(
    state: GuideState, plan: ExperimentPlan, step_id: str, skipped: Collection[str] = ()
) -> tuple[tuple[str, str], ...]:
    """The state of every step of ``plan`` while ``step_id`` is the current one."""
    steps = plan.steps()
    current = steps.index(step_id) if step_id in steps else len(steps)
    rows: list[tuple[str, str]] = []
    for index, sid in enumerate(steps):
        if sid == step_id:
            rows.append((sid, STATE_CURRENT))
        elif _step_done(sid, state, plan):
            rows.append((sid, STATE_DONE))
        elif sid in SETUP_STEPS and (sid in skipped or index < current):
            rows.append((sid, STATE_SKIPPED))
        else:
            rows.append((sid, STATE_OPEN))
    return tuple(rows)


def active_issues(
    state: GuideState,
    plan: ExperimentPlan,
    step_id: str,
    unsaved_elsewhere: Collection[str] = (),
) -> tuple[str, ...]:
    """The problems to report with ``step_id``, most urgent first."""
    issues: list[str] = []
    linked = state.connected and not state.reconnecting
    if state.reconnecting:
        issues.append(ISSUE_RECONNECTING)
    if state.link_lost and not state.connected:
        issues.append(ISSUE_LINK_LOST)
    candidates = {
        ISSUE_POWER_MISSING: plan.needs_power
        and not state.power_calibrated
        and step_id in _MEASURE_STEPS,
        ISSUE_SATURATED: linked and state.saturated,
        ISSUE_ENCODER_FAULT: linked and state.encoder_fault,
        ISSUE_KDC_MISSING: not state.kdc_connected and step_id in _MEASURE_STEPS,
    }
    issues += [i for i in EXPERIMENT_ISSUES if i in plan.issues and candidates[i]]
    if unsaved_elsewhere:
        issues.append(ISSUE_UNSAVED_OTHER)
    return tuple(issues)


def experiment_entries(
    experiments: Sequence[Experiment],
    active: str,
    saved_points: Mapping[str, Experiment],
) -> tuple[ExperimentEntry, ...]:
    """The overview lines; ``saved_points``: each experiment as it was at its last save."""
    entries: list[ExperimentEntry] = []
    for exp in experiments:
        if exp.missing:
            status = EXPERIMENT_UNAVAILABLE
        elif exp.points > 0:
            saved = exp.saved_as(saved_points.get(exp.tab_id))
            status = EXPERIMENT_SAVED if saved else EXPERIMENT_UNSAVED
        elif exp.tab_id in saved_points:
            status = EXPERIMENT_SAVED_EARLIER
        else:
            status = EXPERIMENT_OPEN
        entries.append(
            ExperimentEntry(exp.tab_id, status, exp.points, exp.tab_id == active, exp.missing)
        )
    return tuple(entries)


def current_step(
    state: GuideState,
    plan: ExperimentPlan | None = None,
    skipped: Collection[str] = (),
    tab_id: str = "",
    experiments: Sequence[ExperimentEntry] = (),
) -> GuideStep:
    """The step to show for ``state``, numbered within the plan's steps."""
    plan = plan or ExperimentPlan()
    step_id = current_step_id(state, plan, skipped)
    steps = plan.steps()
    unsaved = [e.tab_id for e in experiments if e.status == EXPERIMENT_UNSAVED and not e.active]
    available = [e for e in experiments if e.status != EXPERIMENT_UNAVAILABLE]
    saved = (EXPERIMENT_SAVED, EXPERIMENT_SAVED_EARLIER)
    return GuideStep(
        step_id=step_id,
        number=steps.index(step_id) + 1 if step_id in steps else 0,
        total=len(steps),
        optional=step_id == STEP_EXPERIMENT
        or (step_id in plan.setup and not plan.required(step_id)),
        tab_id=tab_id,
        issues=active_issues(state, plan, step_id, unsaved),
        checklist=checklist(state, plan, step_id, skipped),
        experiments=tuple(experiments),
        all_saved=bool(available) and all(e.status in saved for e in available),
    )
