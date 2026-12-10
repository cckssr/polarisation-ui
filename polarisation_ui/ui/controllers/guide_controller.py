"""GuideController: follows the application state and announces the next guide step.

The step logic is :func:`polarisation_ui.core.guide.current_step`; this controller only
collects the :class:`~polarisation_ui.core.guide.GuideState` from the other controllers. The
active experiment tab and its point count come from the window (``set_active_tab``), because
the tabs are widgets. Which widgets a step points at and its texts are the window's business.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal, Slot

from polarisation_ui.core.guide import OPTIONAL_STEPS, GuideState, GuideStep, current_step
from polarisation_ui.ui.controllers.connection_controller import ConnectionController
from polarisation_ui.ui.controllers.data_controller import DataController
from polarisation_ui.ui.controllers.detector_controller import DetectorController
from polarisation_ui.ui.controllers.measurement_controller import MeasurementController


class GuideController(QObject):
    """Recompute the guide step whenever a relevant state changes."""

    step_changed = Signal(object)  # GuideStep

    def __init__(
        self,
        connection: ConnectionController,
        detector: DetectorController,
        measurement: MeasurementController,
        data: DataController,
        parent: QObject | None = None,
    ) -> None:
        """Subscribe to the controllers; call :meth:`refresh` once the window is wired."""
        super().__init__(parent)
        self._connection = connection
        self._detector = detector
        self._measurement = measurement
        self._data = data
        self._skipped: set[str] = set()
        self._tab_id = ""
        self._points = 0
        self._saved_points: dict[str, int] = {}  # tab id -> point count at its last save
        self._dark_tared = False
        self._zeroed: set[str] = set()
        self._step: GuideStep | None = None

        connection.connected_changed.connect(self._on_connected_changed)
        connection.zeroed.connect(self._on_zeroed)
        detector.pdtia_id_changed.connect(self.refresh)
        detector.active_detector_changed.connect(self.refresh)
        detector.dark_offset_changed.connect(self._on_dark_offset_changed)
        measurement.group_changed.connect(self.refresh)
        measurement.started.connect(self.refresh)
        measurement.stopped.connect(self.refresh)
        measurement.saved.connect(self._on_saved)

    # ---- state ---------------------------------------------------------------------------
    @property
    def step(self) -> GuideStep:
        """The step shown now."""
        if self._step is None:
            self._step = current_step(self.state(), self._skipped, self._tab_id)
        return self._step

    def state(self) -> GuideState:
        """The application state as the guide sees it."""
        return GuideState(
            connected=self._connection.is_connected,
            group_selected=self._measurement.group_selected,
            detector_selected=bool(self._detector.pdtia_id) or self._data.is_pm400_active,
            dark_tared=self._dark_tared,
            sample_zeroed="sample" in self._zeroed,
            detector_zeroed="detector" in self._zeroed,
            measuring=self._measurement.is_measuring,
            points=self._points,
            saved=self._points > 0 and self._saved_points.get(self._tab_id) == self._points,
        )

    @Slot()
    def refresh(self) -> None:
        """Recompute the step; announce it when it changed."""
        step = current_step(self.state(), self._skipped, self._tab_id)
        if step != self._step:
            self._step = step
            self.step_changed.emit(step)

    # ---- inputs --------------------------------------------------------------------------
    @Slot(str, int)
    def set_active_tab(self, tab_id: str, points: int) -> None:
        """The active experiment tab and its number of saved points."""
        self._tab_id = tab_id
        self._points = points
        self.refresh()

    @Slot()
    def skip(self) -> None:
        """Skip the current step if it is optional (a setup step)."""
        step_id = self.step.step_id
        if step_id in OPTIONAL_STEPS:
            self._skipped.add(step_id)
            self.refresh()

    @Slot()
    def restart(self) -> None:
        """Forget the skipped steps: the guide asks for every setup step again."""
        self._skipped.clear()
        self.refresh()

    @Slot(bool)
    def _on_connected_changed(self, connected: bool) -> None:
        if not connected:
            self._zeroed.clear()  # the encoder zero is firmware RAM: a new link may lose it
        self.refresh()

    @Slot(str)
    def _on_zeroed(self, encoder: str) -> None:
        self._zeroed.add(encoder)
        self.refresh()

    @Slot(float)
    def _on_dark_offset_changed(self, offset_v: float) -> None:
        self._dark_tared = offset_v != 0.0
        self.refresh()

    @Slot(str)
    def _on_saved(self, _path: str) -> None:
        self._saved_points[self._tab_id] = self._points
        self.refresh()
