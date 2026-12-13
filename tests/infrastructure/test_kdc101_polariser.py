"""Mock-based unit tests for KDC101Polariser.

Patches kdc101_base's lazily-imported pylablib globals (_Thorlabs,
_ThorlabsError, _ThorlabsTimeoutError, _PYLABLIB_AVAILABLE) directly so these
tests never touch real hardware or require pylablib/a Kinesis backend to be
installed. KDC101Polariser inherits its connect/disconnect/home/move logic
from KDC101MotorBase in kdc101_base, which is where these globals actually
live and are read from. Complements test_kdc101_polariser_hw.py, which is
opt-in and requires a real connected stage.
"""

from unittest.mock import MagicMock

import pytest

import polarisation_ui.infrastructure.devices.kdc101_base as kdc_base
import polarisation_ui.infrastructure.devices.kdc101_polariser as kdc_mod
from polarisation_ui.core.exceptions import KDC101Error, KDC101TimeoutError


class _FakeThorlabsError(Exception):
    pass


class _FakeThorlabsTimeoutError(_FakeThorlabsError):
    pass


@pytest.fixture
def fake_thorlabs(monkeypatch):
    """Patch kdc101_base's cached pylablib globals with fakes; returns the fake module."""
    fake_module = MagicMock()
    monkeypatch.setattr(kdc_base, "_Thorlabs", fake_module)
    monkeypatch.setattr(kdc_base, "_ThorlabsError", _FakeThorlabsError)
    monkeypatch.setattr(kdc_base, "_ThorlabsTimeoutError", _FakeThorlabsTimeoutError)
    monkeypatch.setattr(kdc_base, "_PYLABLIB_AVAILABLE", True)
    return fake_module


@pytest.fixture
def connected(fake_thorlabs):
    """Return (KDC101Polariser, mock_motor) already connected to a fake KinesisMotor."""
    mock_motor = MagicMock()
    fake_thorlabs.KinesisMotor.return_value = mock_motor
    kdc = kdc_mod.KDC101Polariser()
    kdc.connect("mock-conn-id")
    return kdc, mock_motor


class TestConnect:
    def test_connect_opens_motor_with_prm1z8_scale(self, fake_thorlabs):
        mock_motor = MagicMock()
        fake_thorlabs.KinesisMotor.return_value = mock_motor
        kdc = kdc_mod.KDC101Polariser()

        kdc.connect("27266999")

        fake_thorlabs.KinesisMotor.assert_called_once_with("27266999", scale=kdc_mod._PRM1_Z8_SCALE)
        mock_motor.open.assert_called_once()
        mock_motor.flush_comm.assert_called_once()
        assert kdc.is_connected() is True

    def test_connect_raises_kdc101error_when_pylablib_unavailable(self, monkeypatch):
        monkeypatch.setattr(kdc_base, "_PYLABLIB_AVAILABLE", False)
        kdc = kdc_mod.KDC101Polariser()
        with pytest.raises(KDC101Error):
            kdc.connect("27266999")

    def test_connect_wraps_thorlabs_error(self, fake_thorlabs):
        fake_thorlabs.KinesisMotor.side_effect = _FakeThorlabsError("no device")
        kdc = kdc_mod.KDC101Polariser()
        with pytest.raises(KDC101Error):
            kdc.connect("27266999")
        assert kdc.is_connected() is False

    def test_connect_wraps_unexpected_error(self, fake_thorlabs):
        fake_thorlabs.KinesisMotor.side_effect = RuntimeError("backend missing")
        kdc = kdc_mod.KDC101Polariser()
        with pytest.raises(KDC101Error):
            kdc.connect("27266999")


class TestDisconnect:
    def test_disconnect_closes_motor_and_clears_state(self, connected):
        kdc, mock_motor = connected
        kdc.disconnect()
        mock_motor.close.assert_called_once()
        assert kdc.is_connected() is False

    def test_disconnect_safe_when_not_connected(self, fake_thorlabs):
        kdc = kdc_mod.KDC101Polariser()
        kdc.disconnect()  # must not raise
        assert kdc.is_connected() is False

    def test_disconnect_swallows_close_errors(self, connected):
        kdc, mock_motor = connected
        mock_motor.close.side_effect = RuntimeError("already gone")
        kdc.disconnect()  # must not raise
        assert kdc.is_connected() is False


class TestHome:
    def test_home_calls_motor_home_with_sync_and_timeout(self, connected):
        kdc, mock_motor = connected
        kdc.home(wait=True, timeout=42.0)
        mock_motor.home.assert_called_once_with(sync=True, timeout=42.0)

    def test_home_without_wait_passes_no_timeout(self, connected):
        kdc, mock_motor = connected
        kdc.home(wait=False)
        mock_motor.home.assert_called_once_with(sync=False, timeout=None)

    def test_home_wraps_timeout_error(self, connected):
        kdc, mock_motor = connected
        mock_motor.home.side_effect = _FakeThorlabsTimeoutError("timed out")
        with pytest.raises(KDC101TimeoutError):
            kdc.home()

    def test_home_wraps_thorlabs_error(self, connected):
        kdc, mock_motor = connected
        mock_motor.home.side_effect = _FakeThorlabsError("motor fault")
        with pytest.raises(KDC101Error):
            kdc.home()

    def test_home_raises_when_not_connected(self, fake_thorlabs):
        kdc = kdc_mod.KDC101Polariser()
        with pytest.raises(KDC101Error):
            kdc.home()


class TestMoveTo:
    """move_to() no longer calls wait_move()/is_moving() — pylablib's APT status
    queries race with the KDC101's unsolicited background frames and
    intermittently fail (see calibration_tool/devices/kdc101_stage.py).
    Completion is detected by polling get_position() until it stabilises, so
    these tests drive that polling loop via mock_motor.get_position instead.
    """

    @pytest.fixture(autouse=True)
    def _no_real_sleep(self, monkeypatch):
        """Skip real waits between polls; the wall-clock deadline check in
        _wait_until_stopped() still applies so timeout tests stay accurate."""
        monkeypatch.setattr(kdc_base.time, "sleep", lambda _seconds: None)

    def test_move_to_calls_motor_move_and_waits_for_stable_position(self, connected):
        kdc, mock_motor = connected
        mock_motor.get_position.return_value = 45.0
        kdc.move_to(45.0, wait=True, timeout=5.0)
        mock_motor.move_to.assert_called_once_with(45.0)
        mock_motor.wait_move.assert_not_called()
        mock_motor.get_position.assert_called()

    def test_move_to_without_wait_skips_position_polling(self, connected):
        kdc, mock_motor = connected
        kdc.move_to(45.0, wait=False)
        mock_motor.move_to.assert_called_once_with(45.0)
        mock_motor.get_position.assert_not_called()

    def test_move_to_times_out_when_position_never_stabilises(self, connected):
        kdc, mock_motor = connected
        # Position keeps changing every read, so it never stabilises.
        counter = iter(range(10_000))
        mock_motor.get_position.side_effect = lambda: next(counter)
        with pytest.raises(KDC101TimeoutError):
            kdc.move_to(45.0, timeout=0.05)

    def test_a_wait_ends_at_once_when_the_stage_is_disconnected(self, connected):
        """A disconnect mid-move must not leave the waiting thread spinning until the timeout."""
        kdc, mock_motor = connected
        reads = iter(range(10_000))

        def position() -> float:
            n = next(reads)
            if n == 3:
                kdc._motor = None  # another thread disconnected the stage
            return float(n)  # still moving

        mock_motor.get_position.side_effect = position
        with pytest.raises(KDC101Error, match="not connected"):
            kdc.move_to(45.0, timeout=60.0)

    def test_move_to_wraps_thorlabs_error(self, connected):
        kdc, mock_motor = connected
        mock_motor.move_to.side_effect = _FakeThorlabsError("bad position")
        with pytest.raises(KDC101Error):
            kdc.move_to(45.0)

    def test_move_to_raises_when_not_connected(self, fake_thorlabs):
        kdc = kdc_mod.KDC101Polariser()
        with pytest.raises(KDC101Error):
            kdc.move_to(45.0)


class TestGetPositionDeg:
    def test_returns_float_position(self, connected):
        kdc, mock_motor = connected
        mock_motor.get_position.return_value = 12.5
        assert kdc.get_position_deg() == 12.5

    def test_wraps_thorlabs_error(self, connected):
        kdc, mock_motor = connected
        mock_motor.get_position.side_effect = _FakeThorlabsError("comm error")
        with pytest.raises(KDC101Error):
            kdc.get_position_deg()

    def test_raises_when_not_connected(self, fake_thorlabs):
        kdc = kdc_mod.KDC101Polariser()
        with pytest.raises(KDC101Error):
            kdc.get_position_deg()


class TestGetPositionDegNowait:
    def test_returns_float_position_when_idle(self, connected):
        kdc, mock_motor = connected
        mock_motor.get_position.return_value = 12.5
        assert kdc.get_position_deg_nowait() == 12.5

    def test_returns_none_when_lock_held_by_another_call(self, connected):
        kdc, _mock_motor = connected
        assert kdc._lock.acquire(blocking=False)  # simulate a worker thread mid-call
        try:
            assert kdc.get_position_deg_nowait() is None
        finally:
            kdc._lock.release()

    def test_wraps_thorlabs_error(self, connected):
        kdc, mock_motor = connected
        mock_motor.get_position.side_effect = _FakeThorlabsError("comm error")
        with pytest.raises(KDC101Error):
            kdc.get_position_deg_nowait()

    def test_raises_when_not_connected(self, fake_thorlabs):
        kdc = kdc_mod.KDC101Polariser()
        with pytest.raises(KDC101Error):
            kdc.get_position_deg_nowait()


class TestEnable:
    def test_enable_true_calls_enable_channel(self, connected):
        kdc, mock_motor = connected
        kdc.enable(True)
        mock_motor.enable_channel.assert_called_once()
        mock_motor.disable_channel.assert_not_called()

    def test_enable_false_calls_disable_channel(self, connected):
        kdc, mock_motor = connected
        kdc.enable(False)
        mock_motor.disable_channel.assert_called_once()
        mock_motor.enable_channel.assert_not_called()

    def test_enable_wraps_thorlabs_error(self, connected):
        kdc, mock_motor = connected
        mock_motor.enable_channel.side_effect = _FakeThorlabsError("fault")
        with pytest.raises(KDC101Error):
            kdc.enable(True)

    def test_enable_raises_when_not_connected(self, fake_thorlabs):
        kdc = kdc_mod.KDC101Polariser()
        with pytest.raises(KDC101Error):
            kdc.enable(True)


class TestListDevices:
    def test_normalises_tuple_entries(self, fake_thorlabs):
        fake_thorlabs.list_kinesis_devices.return_value = [("27266999", "KDC101")]
        result = kdc_mod.KDC101Polariser.list_devices()
        assert result == [("27266999", "KDC101")]

    def test_normalises_bare_string_entries(self, fake_thorlabs):
        fake_thorlabs.list_kinesis_devices.return_value = ["/dev/cu.usbserial-1"]
        result = kdc_mod.KDC101Polariser.list_devices()
        assert result == [("/dev/cu.usbserial-1", "/dev/cu.usbserial-1")]

    def test_empty_when_no_devices(self, fake_thorlabs):
        fake_thorlabs.list_kinesis_devices.return_value = []
        assert kdc_mod.KDC101Polariser.list_devices() == []

    def test_empty_when_pylablib_unavailable(self, monkeypatch):
        monkeypatch.setattr(kdc_base, "_PYLABLIB_AVAILABLE", False)
        assert kdc_mod.KDC101Polariser.list_devices() == []

    def test_empty_on_unexpected_error(self, fake_thorlabs):
        fake_thorlabs.list_kinesis_devices.side_effect = RuntimeError("usb error")
        assert kdc_mod.KDC101Polariser.list_devices() == []
