"""Base class for experiment tab widgets.

Each experiment tab (Malus, Ellipsometry, …) subclasses PlotTabBase,
declares its metadata, and implements the lifecycle hooks.  The
TabRegistry gates tabs whose required_modules are not currently injected.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from polarisation_ui.core.exceptions import KDC101Error
from polarisation_ui.core.models import Frame
from polarisation_ui.infrastructure.config import AppConfig, default_config
from polarisation_ui.infrastructure.logging import Debug

if TYPE_CHECKING:
    from polarisation_ui.infrastructure.devices.kdc101_polariser import KDC101Polariser
    from polarisation_ui.infrastructure.qt_threads import KDCSweepWorker

# How long a closing window waits for a stopped sweep thread to finish its last step.
_SWEEP_STOP_TIMEOUT_MS = 10_000


def stop_kdc_sweep(worker: KDCSweepWorker | None, kdc: KDC101Polariser | None) -> None:
    """Abort a running KDC sweep, halt the stage and wait for the sweep thread to end.

    Called before the window releases the stage: a ``QThread`` destroyed while it runs
    takes the whole process down, and a sweep blocked in a move would otherwise keep
    waiting for the stage to settle.
    """
    if worker is None or not worker.isRunning():
        return
    worker.abort()
    if kdc is not None and kdc.is_connected():
        try:
            kdc.stop()
        except KDC101Error as exc:
            Debug.warning(f"Could not stop the KDC101 for shutdown: {exc}")
    if not worker.wait(_SWEEP_STOP_TIMEOUT_MS):
        Debug.error("KDC sweep thread still running at shutdown")


class ConnState(Enum):
    """Device connection state as surfaced to experiment tabs."""

    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    LOST = "lost"


class PlotTabBase(QWidget):
    """Abstract base for all experiment tabs.

    Subclasses must define tab_id and tab_title and implement build().
    All other hooks have default no-op implementations.
    """

    tab_id: str = ""
    tab_title: str = ""
    required_sources: set[str] = set()
    required_modules: set[str] = set()
    # False: the saved points are not kept in the session state (a long recording whose raw
    # frames are in the session journal anyway).
    persist_points: bool = True

    # --- outbound signals ----------------------------------------------------
    status_message = Signal(str, str)  # (level, message) — "info"/"warning"/"error"
    filename_hint_changed = Signal()  # emitted when filename_hint or tokens change

    def __init__(self, parent: QWidget | None = None, config: AppConfig | None = None) -> None:
        """Construct the bare QWidget; subclasses build their layout in build().

        ``config`` provides the configured texts and tunables (default: ``default_config()``).
        """
        super().__init__(parent)
        self.config: AppConfig = config if config is not None else default_config()

    # --- lifecycle hooks (override in subclass) ------------------------------

    def build(self) -> None:
        """Construct layout, plots, and controls. Called once before the tab is shown."""

    def on_frame(self, frame: Frame) -> None:
        """Receive a new data frame at the polling rate (~10 Hz)."""

    def on_reset(self) -> None:
        """Clear all buffered data. Called when the user triggers a measurement reset."""

    def on_connection_state(self, state: ConnState) -> None:
        """React to changes in device connection state."""

    def on_activated(self) -> None:
        """Called when this tab becomes the visible/active tab."""

    def on_deactivated(self) -> None:
        """Called when this tab is hidden (another tab activated)."""

    def on_measurement_started(self) -> None:
        """Called when a measurement session starts (enable plot interaction buttons)."""

    def on_measurement_stopped(self) -> None:
        """Called when a measurement session stops (disable plot interaction buttons)."""

    def shutdown(self) -> None:
        """Called before the window closes: stop background threads the tab started."""

    # --- inbound injection ---------------------------------------------------

    def inject_modules(self, modules: dict[str, object]) -> None:
        """Receive host-side module references (e.g. {"kdc101": KdcController})."""

    def restore_points(self, points: list[dict]) -> None:
        """Reload saved points from a prior session. Override in subclasses."""
