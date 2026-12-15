"""SpectrometerController against the simulated spectrometer and KDC101 (no window)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from polarisation_ui.core.spectrometer import DarkSpectrum, Spectrum
from polarisation_ui.infrastructure.config import AppConfig, load_config
from polarisation_ui.infrastructure.mocks.mock_kdc101_polariser import MockKDC101Polariser
from polarisation_ui.infrastructure.mocks.mock_spectrometer import MockSpectrometer
from polarisation_ui.infrastructure.modules import ModuleRegistry
from polarisation_ui.infrastructure.spectro_engine import ScanPlan
from polarisation_ui.ui.controllers.spectrometer_controller import (
    MODULE_ID,
    SpectrometerController,
)
from polarisation_ui.ui.controllers.status import StatusHub

FAST = {"spectrometer": {"light_settle_ms": 0, "live_interval_ms": 5, "integration_ms": 5.0}}


@pytest.fixture
def cfg() -> AppConfig:
    return load_config(overrides=FAST, profile="expert")


@pytest.fixture
def kdc() -> MockKDC101Polariser:
    stage = MockKDC101Polariser()
    stage.connect("mock://kdc101")
    return stage


@pytest.fixture
def device(kdc: MockKDC101Polariser) -> MockSpectrometer:
    return MockSpectrometer(analyser=kdc, light_port=0)


@pytest.fixture
def status() -> StatusHub:
    return StatusHub()


@pytest.fixture
def messages(status: StatusHub) -> list[tuple[str, str]]:
    received: list[tuple[str, str]] = []
    status.message.connect(lambda level, text: received.append((level, text)))
    return received


@pytest.fixture
def ctrl(qtbot, cfg, status, device) -> Iterator[SpectrometerController]:
    ModuleRegistry.clear()
    controller = SpectrometerController(cfg, status, device)
    controller.set_light_output(device.light_port, False)  # as AppContext does for the simulation
    yield controller
    controller.shutdown()
    ModuleRegistry.clear()


def _connect(qtbot, ctrl: SpectrometerController) -> None:
    with qtbot.waitSignal(ctrl.connection_changed, timeout=3000):
        ctrl.connect_device("")
    qtbot.waitUntil(lambda: not ctrl.is_busy, timeout=3000)


def _wait_idle(qtbot, ctrl: SpectrometerController) -> None:
    qtbot.waitUntil(lambda: not ctrl.is_busy, timeout=5000)


def test_the_controller_is_a_host_module_until_shutdown(ctrl) -> None:
    module = ModuleRegistry.get(MODULE_ID)
    assert module is not None and module.controller is ctrl
    assert not module.is_connected()
    ctrl.shutdown()
    assert ModuleRegistry.get(MODULE_ID) is None


def test_the_reachable_devices_are_listed(qtbot, ctrl) -> None:
    with qtbot.waitSignal(ctrl.devices_listed, timeout=3000) as blocker:
        ctrl.refresh_devices()
    assert blocker.args == [["SIM0001"]]


def test_no_device_is_reported(qtbot, ctrl, device, messages) -> None:
    device.available = False
    with qtbot.waitSignal(ctrl.devices_listed, timeout=3000):
        ctrl.refresh_devices()
    assert messages[-1][0] == "warning"


def test_connecting_opens_the_device_and_disconnecting_closes_it(qtbot, ctrl, device) -> None:
    _connect(qtbot, ctrl)
    assert ctrl.is_connected and device.is_connected()
    assert ctrl.info is not None and ctrl.info.pixels == 2048
    with qtbot.waitSignal(ctrl.connection_changed, timeout=1000) as blocker:
        ctrl.disconnect_device()
    assert blocker.args == [False]
    assert not device.is_connected()


def test_a_failed_connect_is_reported_and_leaves_it_disconnected(qtbot, ctrl, device, messages):
    device.available = False
    ctrl.connect_device("")
    _wait_idle(qtbot, ctrl)
    assert not ctrl.is_connected
    assert messages[-1][0] == "error"


def test_the_live_view_delivers_spectra_until_it_is_stopped(qtbot, ctrl) -> None:
    _connect(qtbot, ctrl)
    with qtbot.waitSignal(ctrl.spectrum_ready, timeout=3000) as blocker:
        ctrl.set_live(True)
    assert isinstance(blocker.args[0], Spectrum)
    assert ctrl.is_live
    ctrl.set_live(False)
    assert not ctrl.is_live


def test_the_live_view_takes_an_automatic_dark_when_one_is_due(qtbot, ctrl) -> None:
    _connect(qtbot, ctrl)
    ctrl.set_auto_dark(True, 10.0)
    with qtbot.waitSignal(ctrl.dark_changed, timeout=3000):
        ctrl.set_live(True)
    assert ctrl.dark_problem() is None
    ctrl.set_live(False)


def test_a_failing_acquisition_ends_the_live_view_with_an_error(qtbot, ctrl, device, messages):
    _connect(qtbot, ctrl)
    ctrl.set_auto_dark(False, 10.0)
    device.fail_next_acquire = True
    with qtbot.waitSignal(ctrl.live_changed, timeout=3000) as blocker:
        ctrl.set_live(True)
        qtbot.waitUntil(lambda: not ctrl.is_live, timeout=3000)
    assert blocker.args == [True] or not ctrl.is_live
    assert any(level == "error" for level, _ in messages)


def test_a_dark_is_taken_with_the_light_switched_off(qtbot, ctrl, device) -> None:
    _connect(qtbot, ctrl)
    with qtbot.waitSignal(ctrl.dark_changed, timeout=3000) as blocker:
        ctrl.take_dark()
    dark = blocker.args[0]
    assert isinstance(dark, DarkSpectrum)
    assert dark.counts.max() < 2000  # no LED light in it
    assert device.light_on()
    assert ctrl.dark_problem() is None


def test_a_changed_integration_time_invalidates_the_dark(qtbot, ctrl) -> None:
    _connect(qtbot, ctrl)
    with qtbot.waitSignal(ctrl.dark_changed, timeout=3000):
        ctrl.take_dark()
    ctrl.set_integration_ms(20.0)
    assert ctrl.dark_problem() == "settings_changed"


def test_auto_integration_sets_the_time_and_takes_a_matching_dark(qtbot, ctrl, kdc) -> None:
    _connect(qtbot, ctrl)
    steps: list[tuple[float, float]] = []
    ctrl.auto_integration_step.connect(lambda t, f: steps.append((t, f)))
    with qtbot.waitSignal(ctrl.settings_changed, timeout=5000) as blocker:
        ctrl.auto_integration(kdc)
    integration_ms = blocker.args[0]
    assert steps
    assert ctrl.settings.integration_ms == integration_ms
    _wait_idle(qtbot, ctrl)
    assert ctrl.dark is not None and ctrl.dark.matches(integration_ms, ctrl.settings.averages)


def test_a_job_pauses_the_live_view_and_resumes_it(qtbot, ctrl) -> None:
    _connect(qtbot, ctrl)
    ctrl.set_live(True)
    with qtbot.waitSignal(ctrl.dark_changed, timeout=3000):
        ctrl.take_dark()
    _wait_idle(qtbot, ctrl)
    assert ctrl.is_live
    ctrl.set_live(False)


def test_a_scan_delivers_one_sample_per_angle_and_finishes(qtbot, ctrl, kdc) -> None:
    _connect(qtbot, ctrl)
    samples: list[object] = []
    ctrl.scan_sample.connect(samples.append)
    with qtbot.waitSignal(ctrl.scan_finished, timeout=10_000) as blocker:
        assert ctrl.start_scan(kdc, ScanPlan(0.0, 90.0, 10.0, 0.0))
    assert blocker.args == [True]
    assert len(samples) == 10
    assert not ctrl.is_busy
    assert ctrl.dark is not None  # taken automatically before the scan


def test_without_a_light_output_a_scan_needs_a_manual_dark(qtbot, ctrl, kdc, messages) -> None:
    _connect(qtbot, ctrl)
    ctrl.set_light_output(None, False)
    assert not ctrl.start_scan(kdc, ScanPlan(0.0, 90.0, 10.0, 0.0))
    assert messages[-1][0] == "warning"


def test_an_aborted_scan_finishes_incomplete(qtbot, ctrl, kdc, device) -> None:
    _connect(qtbot, ctrl)
    device.acquire_delay_scale = 2.0  # 10 ms per spectrum
    ctrl.scan_sample.connect(lambda _s: ctrl.abort())
    with qtbot.waitSignal(ctrl.scan_finished, timeout=10_000) as blocker:
        ctrl.start_scan(kdc, ScanPlan(0.0, 170.0, 10.0, 0.0))
    assert blocker.args == [False]


def test_a_second_job_is_refused_while_one_runs(qtbot, ctrl, kdc, messages) -> None:
    _connect(qtbot, ctrl)
    ctrl.start_scan(kdc, ScanPlan(0.0, 170.0, 10.0, 0.0))
    ctrl.take_dark()
    assert any(level == "warning" for level, _ in messages)
    _wait_idle(qtbot, ctrl)


def test_shutdown_stops_a_running_scan(qtbot, ctrl, kdc, device) -> None:
    _connect(qtbot, ctrl)
    device.acquire_delay_scale = 2.0
    ctrl.start_scan(kdc, ScanPlan(0.0, 170.0, 10.0, 0.0))
    ctrl.shutdown()
    assert not device.is_connected()
