"""Closing the window ends the experiment tabs' sweep threads before the stage is released."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock

from polarisation_ui.infrastructure.qt_threads import KDCSweepWorker
from polarisation_ui.ui.widgets.plot_tab_base import stop_kdc_sweep


class _BlockingStage:
    """A stage whose moves only end when stop() is called."""

    def __init__(self) -> None:
        self.moving = threading.Event()
        self.stopped = threading.Event()

    def is_homed(self) -> bool:
        return True

    def is_connected(self) -> bool:
        return True

    def move_to_logical(self, _angle: float) -> None:
        self.moving.set()
        self.stopped.wait(30.0)

    def get_position_deg(self) -> float:
        return 0.0

    def stop(self) -> None:
        self.stopped.set()


def test_a_running_sweep_is_stopped_and_waited_for(qtbot) -> None:
    stage = _BlockingStage()
    worker = KDCSweepWorker(
        kdc=stage,  # type: ignore[arg-type]
        read_average=lambda: (0.0, None),
        start_deg=0.0,
        end_deg=90.0,
        step_deg=10.0,
        settle_ms=0,
    )
    worker.start()
    assert stage.moving.wait(5.0)

    stop_kdc_sweep(worker, stage)  # type: ignore[arg-type]

    assert stage.stopped.is_set()
    assert not worker.isRunning()


def test_nothing_happens_without_a_running_sweep() -> None:
    stage = MagicMock()
    stop_kdc_sweep(None, stage)
    stage.stop.assert_not_called()


def test_closing_the_window_stops_the_tabs_before_the_devices(window, monkeypatch) -> None:
    order: list[str] = []
    monkeypatch.setattr(window.tabs, "shutdown", lambda: order.append("tabs"))
    real_shutdown = window.ctx.shutdown

    def ctx_shutdown() -> None:
        order.append("devices")
        real_shutdown()

    monkeypatch.setattr(window.ctx, "shutdown", ctx_shutdown)
    window.close()
    assert order[:2] == ["tabs", "devices"]


def test_every_sweep_tab_stops_its_sweep_on_shutdown(window, monkeypatch) -> None:
    import polarisation_ui.ui.widgets.tabs.ellipsometry_tab as ell
    import polarisation_ui.ui.widgets.tabs.malus_tab as malus
    import polarisation_ui.ui.widgets.tabs.waveplate_tab as wave

    stopped: list[str] = []
    for mod in (malus, wave, ell):
        monkeypatch.setattr(
            mod, "stop_kdc_sweep", lambda w, k, name=mod.__name__: stopped.append(name)
        )
    window.tabs.shutdown()
    assert len(stopped) == len({t.tab_id for t in window.tabs.tabs if hasattr(t, "_sweep_worker")})
    assert len(stopped) >= 2  # Malus and Ellipsometry are always offered
