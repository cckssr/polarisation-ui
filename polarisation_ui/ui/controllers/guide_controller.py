"""GuideController: follows the application state and announces the next guide step.

The step logic is :func:`polarisation_ui.core.guide.current_step`; this controller only collects
the :class:`~polarisation_ui.core.guide.GuideState` from the other controllers. The experiment
tabs and their point counts come from the window (``set_experiments``), because the tabs are
widgets. Which widgets a step points at and its texts are the window's business.

The program is not restarted between experiments, so the setup is tracked per experiment (tab):
an encoder zero and a skipped step count for the experiment that was active then. A new
experiment asks for its own setup again; the connection, the group, the detector and the dark
tare carry over (one tare covers every gain stage, see ``core.dark_tare``). The plans
(``guide.experiments.<tab_id>`` in config.json) say which setup steps and problems belong to an
experiment.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QObject, Signal, Slot

from polarisation_ui.core.detector import is_adc_saturated
from polarisation_ui.core.guide import (
    STEP_EXPERIMENT,
    Experiment,
    ExperimentPlan,
    GuideState,
    GuideStep,
    current_step,
    experiment_entries,
)
from polarisation_ui.infrastructure.config import AppConfig
from polarisation_ui.ui.controllers.connection_controller import ConnectionController
from polarisation_ui.ui.controllers.data_controller import DataController
from polarisation_ui.ui.controllers.detector_controller import DetectorController
from polarisation_ui.ui.controllers.kdc_controller import KdcController
from polarisation_ui.ui.controllers.measurement_controller import MeasurementController

ENCODERS = ("sample", "detector")


class GuideController(QObject):
    """Recompute the guide step whenever a relevant state changes."""

    step_changed = Signal(object)  # GuideStep

    def __init__(
        self,
        config: AppConfig,
        connection: ConnectionController,
        detector: DetectorController,
        measurement: MeasurementController,
        data: DataController,
        kdc: KdcController,
        parent: QObject | None = None,
    ) -> None:
        """Subscribe to the controllers; call :meth:`refresh` once the window is wired."""
        super().__init__(parent)
        self._connection = connection
        self._detector = detector
        self._measurement = measurement
        self._data = data
        self._kdc = kdc
        plans = config.get("guide.experiments", {}) or {}
        self._plans = {tab: ExperimentPlan.from_mapping(p) for tab, p in plans.items()}
        self._tab_id = ""
        self._experiments: tuple[Experiment, ...] = ()
        self._experiment_chosen = False
        self._skipped: dict[str, set[str]] = {}  # tab id -> skipped setup steps
        self._dark_tared = False  # every gain stage has a dark offset
        self._zeroed: dict[str, set[str]] = {e: set() for e in ENCODERS}  # encoder -> tab ids
        self._saved_points: dict[str, Experiment] = {}  # tab id -> the experiment at its save
        self._lost = False
        self._reconnecting = False
        self._saturated = False
        self._encoder_fault = False
        self._step: GuideStep | None = None

        connection.connected_changed.connect(self._on_connected_changed)
        connection.link_state_changed.connect(self._on_link_state)
        connection.lost.connect(self._on_lost)
        connection.zeroed.connect(self._on_zeroed)
        connection.zero_lost.connect(self._forget_zero)
        data.calibration_voltage_updated.connect(self._on_raw_voltage)  # raw, not tared
        data.diagnostics_updated.connect(self._on_diagnostics)
        detector.pdtia_id_changed.connect(self.refresh)
        detector.profile_changed.connect(self.refresh)
        detector.active_detector_changed.connect(self._on_active_detector)
        detector.dark_tared_changed.connect(self._on_dark_tared_changed)
        measurement.group_changed.connect(self.refresh)
        measurement.started.connect(self.refresh)
        measurement.stopped.connect(self.refresh)
        measurement.saved.connect(self._on_saved)
        kdc.connected_changed.connect(self.refresh)

    # ---- state ---------------------------------------------------------------------------
    @property
    def step(self) -> GuideStep:
        """The step shown now."""
        if self._step is None:
            self._step = self._compute()
        return self._step

    @property
    def tab_id(self) -> str:
        """The active experiment tab ("" if none)."""
        return self._tab_id

    def plan(self, tab_id: str | None = None) -> ExperimentPlan:
        """The plan of ``tab_id`` (default: the active tab); a full plan for unknown tabs."""
        return self._plans.get(self._tab_id if tab_id is None else tab_id, ExperimentPlan())

    def state(self) -> GuideState:
        """The application state as the guide sees it (setup flags of the active experiment)."""
        tab = self._tab_id
        current = next((e for e in self._experiments if e.tab_id == tab), Experiment(tab))
        points = current.points
        connected = self._connection.is_connected
        pm400 = self._data.is_pm400_active
        return GuideState(
            connected=connected,
            link_lost=self._lost,
            reconnecting=connected and self._reconnecting,
            group_selected=self._measurement.group_selected,
            experiment_chosen=self._experiment_chosen,
            detector_selected=bool(self._detector.pdtia_id) or pm400,
            power_calibrated=self._detector.calibration_profile is not None or pm400,
            dark_tared=self._dark_tared,
            sample_zeroed=tab in self._zeroed["sample"],
            detector_zeroed=tab in self._zeroed["detector"],
            measuring=self._measurement.is_measuring,
            points=points,
            saved=current.saved_as(self._saved_points.get(tab)),
            saturated=self._saturated,
            encoder_fault=self._encoder_fault,
            kdc_connected=self._kdc.is_connected,
        )

    def _compute(self) -> GuideStep:
        entries = experiment_entries(self._experiments, self._tab_id, self._saved_points)
        skipped = self._skipped.get(self._tab_id, set())
        return current_step(self.state(), self.plan(), skipped, self._tab_id, entries)

    @Slot()
    def refresh(self) -> None:
        """Recompute the step; announce it when anything shown changed."""
        step = self._compute()
        if step != self._step:
            self._step = step
            self.step_changed.emit(step)

    # ---- inputs from the window ----------------------------------------------------------
    def set_experiments(self, active: str, experiments: Sequence[Experiment]) -> None:
        """The active experiment tab and every experiment with its saved points."""
        self._tab_id = active
        self._experiments = tuple(experiments)
        self.refresh()

    @Slot()
    def confirm_experiment(self) -> None:
        """The user picked the experiment (clicked a tab or confirmed the active one)."""
        if not self._experiment_chosen:
            self._experiment_chosen = True
            self.refresh()

    @Slot()
    def skip(self) -> None:
        """Skip the current step if it is optional; the experiment step keeps the active tab."""
        step = self.step
        if not step.optional:
            return
        if step.step_id == STEP_EXPERIMENT:
            self.confirm_experiment()
            return
        self._skipped.setdefault(self._tab_id, set()).add(step.step_id)
        self.refresh()

    @Slot()
    def restart(self) -> None:
        """Forget the skipped steps: the guide asks for every setup step again."""
        self._skipped.clear()
        self.refresh()

    # ---- inputs from the controllers -----------------------------------------------------
    @Slot(bool)
    def _on_connected_changed(self, connected: bool) -> None:
        if connected:
            self._lost = False
            self._reconnecting = False
            self.refresh()
        else:  # the encoder zero is firmware RAM: a new link may lose it
            self._forget_zero()

    @Slot()
    def _forget_zero(self) -> None:
        """The firmware lost its encoder zero: every experiment has to zero again."""
        for tabs in self._zeroed.values():
            tabs.clear()
        self.refresh()

    @Slot(str)
    def _on_link_state(self, state: str) -> None:
        self._reconnecting = state == "reconnecting"
        self.refresh()

    @Slot()
    def _on_lost(self) -> None:
        self._lost = True
        self._reconnecting = False
        self.refresh()

    @Slot(str)
    def _on_zeroed(self, encoder: str) -> None:
        self._zeroed.setdefault(encoder, set()).add(self._tab_id)
        self.refresh()

    @Slot(float)
    def _on_raw_voltage(self, voltage: float) -> None:
        # the PD-TIA is out of the beam while the PM400 measures: its voltage is not judged
        saturated = is_adc_saturated(voltage) and not self._data.is_pm400_active
        if saturated != self._saturated:
            self._saturated = saturated
            self.refresh()

    @Slot(str)
    def _on_active_detector(self, _detector: str) -> None:
        self._saturated = False  # the next raw voltage sets it again if needed
        self.refresh()

    @Slot(bool, str, bool, str)
    def _on_diagnostics(self, a_ok: bool, _a: str, b_ok: bool, _b: str) -> None:
        fault = not (a_ok and b_ok)
        if fault != self._encoder_fault:
            self._encoder_fault = fault
            self.refresh()

    @Slot(bool)
    def _on_dark_tared_changed(self, tared: bool) -> None:
        self._dark_tared = tared
        self.refresh()

    @Slot(str)
    def _on_saved(self, _path: str) -> None:
        tab = self._tab_id
        self._saved_points[tab] = next(
            (e for e in self._experiments if e.tab_id == tab), Experiment(tab)
        )
        self.refresh()
