"""Tests for DataController reconnect resilience.

Verifies exponential backoff, buffer preservation across reconnects,
gap markers in the session journal, and DesiredState reapplication.
Also includes a PTY-based disconnection-path test against the real MockArduino
(exercises the real PTY transport instead of a MagicMock).

Run with: .venv/bin/pytest tests/infrastructure/test_reconnect.py
"""

import sys
import time
from unittest.mock import MagicMock, patch

import pytest

from polarisation_ui.core.models import Frame
from polarisation_ui.infrastructure.devices.dual_encoder import DesiredState

# ── Helpers ───────────────────────────────────────────────────────────────────


def _make_device_manager(connected: bool = True, reconnect_result: bool = True) -> MagicMock:
    dm = MagicMock()
    dm.is_encoder_connected.return_value = connected
    dm.reconnect_encoders.return_value = reconnect_result
    dm.get_firmware_version.return_value = "2.0.0"
    dm.get_desired_state.return_value = DesiredState()
    dm.firmware_restarted = False
    return dm


# ── DesiredState ──────────────────────────────────────────────────────────────


class TestDesiredState:
    def test_default_state(self):
        s = DesiredState()
        assert s.adc_gain == 1
        assert s.adc_vref == "EXT"
        assert s.adc_temp is False
        assert s.pdtia_gain is None
        assert s.as_config_snapshot()["pdtia_gain"] == ""

    def test_as_config_snapshot(self):
        s = DesiredState(adc_gain=8, pdtia_gain=2)
        snap = s.as_config_snapshot()
        assert snap["adc_gain"] == 8
        assert snap["pdtia_gain"] == 2

    def test_reapply_desired_state(self):
        from polarisation_ui.infrastructure.devices.dual_encoder import (
            DualEncoderArduino,
        )

        dev = MagicMock(spec=DualEncoderArduino)
        dev.adc = MagicMock()
        dev.adc.configure.return_value = True
        dev.adc.set_pdtia_gain.return_value = True

        state = DesiredState(adc_gain=4, pdtia_gain=1)
        # Call the actual method on the real class but with a mock device
        DualEncoderArduino.reapply_desired_state(dev, state)

        dev.adc.configure.assert_called_once_with(
            gain=4,
            mux="DIFF01",
            rate=20,
            mode="NORM",
            fir="OFF",
            vref="EXT",
            temp=False,
        )
        dev.adc.set_pdtia_gain.assert_called_once_with(1)

    def test_reapply_skips_pdtia_when_never_set(self):
        from polarisation_ui.infrastructure.devices.dual_encoder import (
            DualEncoderArduino,
        )

        dev = MagicMock(spec=DualEncoderArduino)
        dev.adc = MagicMock()
        dev.adc.configure.return_value = True

        DualEncoderArduino.reapply_desired_state(dev, DesiredState())
        dev.adc.set_pdtia_gain.assert_not_called()

    def test_reapply_restores_stage_zero(self):
        from polarisation_ui.infrastructure.devices.dual_encoder import (
            DualEncoderArduino,
        )

        dev = MagicMock(spec=DualEncoderArduino)
        dev.adc = MagicMock()
        dev.adc.configure.return_value = True
        dev.adc.set_pdtia_gain.return_value = True

        DualEncoderArduino.reapply_desired_state(dev, DesiredState(pdtia_gain=0))
        dev.adc.set_pdtia_gain.assert_called_once_with(0)

    def test_a_failed_gain_query_is_not_mistaken_for_stage_zero(self):
        from polarisation_ui.infrastructure.device_manager import GoniometerDeviceManager

        dm = GoniometerDeviceManager.__new__(GoniometerDeviceManager)
        device = MagicMock()
        dm.get_encoder_device = MagicMock(return_value=device)

        device.adc.get_pdtia_gain.return_value = None
        assert dm.get_pdtia_gain() is None
        device.adc.get_pdtia_gain.side_effect = OSError("port gone")
        assert dm.get_pdtia_gain() is None
        device.adc.get_pdtia_gain.side_effect = None
        device.adc.get_pdtia_gain.return_value = {"stage": 0, "pattern": "0b0001"}
        assert dm.get_pdtia_gain() == 0

    def test_reapply_applies_stream_sources_when_set(self):
        from polarisation_ui.infrastructure.devices.dual_encoder import (
            DualEncoderArduino,
        )

        dev = MagicMock(spec=DualEncoderArduino)
        dev.adc = MagicMock()
        dev.adc.configure.return_value = True
        dev.set_stream_sources.return_value = True

        state = DesiredState(stream_sources=frozenset({"ADC", "ENC:BOTH"}))
        DualEncoderArduino.reapply_desired_state(dev, state)
        dev.set_stream_sources.assert_called_once_with({"ADC", "ENC:BOTH"})

    def test_reapply_skips_stream_sources_when_empty(self):
        from polarisation_ui.infrastructure.devices.dual_encoder import (
            DualEncoderArduino,
        )

        dev = MagicMock(spec=DualEncoderArduino)
        dev.adc = MagicMock()
        dev.adc.configure.return_value = True

        state = DesiredState()  # stream_sources defaults to an empty frozenset
        DualEncoderArduino.reapply_desired_state(dev, state)
        dev.set_stream_sources.assert_not_called()


# ── DeviceManager reconnect with DesiredState ─────────────────────────────────


class TestDeviceManagerReconnect:
    def test_reconnect_calls_reapply(self, tmp_path):
        from polarisation_ui.infrastructure.device_manager import (
            GoniometerDeviceManager,
        )

        dm = GoniometerDeviceManager.__new__(GoniometerDeviceManager)
        dm.use_mock = False
        dm._encoder_device = None
        dm._encoder_status = MagicMock()
        dm._encoder_status.port = "/dev/fake"
        dm._encoder_status.baudrate = 115200
        dm._desired_state = DesiredState(adc_gain=8)
        dm._boot_time_s = None
        dm.firmware_restarted = False

        mock_device = MagicMock()
        mock_device.adc = MagicMock()
        mock_device.adc.configure.return_value = True
        mock_device.firmware_version = "2.0.0"

        with (
            patch.object(dm, "disconnect_encoders"),
            patch.object(dm, "connect_encoders", return_value=True),
        ):
            dm._encoder_device = mock_device
            result = dm.reconnect_encoders()

        assert result is True
        mock_device.reapply_desired_state.assert_called_once_with(dm._desired_state)

    def test_set_stream_sources_updates_desired_state_on_success(self):
        from polarisation_ui.infrastructure.device_manager import (
            GoniometerDeviceManager,
        )

        dm = GoniometerDeviceManager.__new__(GoniometerDeviceManager)
        dm._desired_state = DesiredState()
        mock_device = MagicMock()
        mock_device.set_stream_sources.return_value = True

        with patch.object(dm, "get_encoder_device", return_value=mock_device):
            assert dm.set_stream_sources({"ADC", "ENC:BOTH"}) is True

        mock_device.set_stream_sources.assert_called_once_with({"ADC", "ENC:BOTH"})
        assert dm._desired_state.stream_sources == frozenset({"ADC", "ENC:BOTH"})

    def test_set_stream_sources_returns_false_when_disconnected(self):
        from polarisation_ui.infrastructure.device_manager import (
            GoniometerDeviceManager,
        )

        dm = GoniometerDeviceManager.__new__(GoniometerDeviceManager)
        dm._desired_state = DesiredState()

        with patch.object(dm, "get_encoder_device", return_value=None):
            assert dm.set_stream_sources({"ADC"}) is False

        assert dm._desired_state.stream_sources == frozenset()


# ── Backoff delay computation ─────────────────────────────────────────────────


class TestBackoffDelays:
    def test_backoff_sequence(self):
        from polarisation_ui.infrastructure.config import import_config

        delays = (
            import_config()
            .get("connection", {})
            .get("backoff_delays_ms", [1000, 2000, 4000, 8000, 15000])
        )
        # Must be monotonically increasing up to the cap
        for i in range(len(delays) - 1):
            assert delays[i] <= delays[i + 1]
        # First delay must be 1 s
        assert delays[0] == 1000
        # Cap must be at most 15 s
        assert delays[-1] <= 15000

    def test_backoff_attempt_advances(self):
        """Each failed reconnect uses a longer delay."""
        import sys

        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication(sys.argv)

        dm = _make_device_manager(connected=True)
        dm.read_angles.return_value = None  # trigger errors

        from polarisation_ui.ui.controllers.data_controller import DataController

        dc = DataController(dm, use_mock_intensity=True)

        delays_used: list[int] = []
        original_start = dc._retry_timer.start

        def capture_start(delay):
            delays_used.append(delay)
            original_start(delay)

        dc._retry_timer.start = capture_start
        dc._retry_timer.stop()  # prevent actual timer from firing

        # Simulate 4 consecutive errors
        dc._error_count = 0
        dc._backoff_attempt = 0
        for _ in range(4):
            dc._handle_read_error("simulated error")
            dc._error_count -= 1  # prevent hitting max_errors

        assert delays_used[0] < delays_used[1] < delays_used[2]
        dc.cleanup()


# ── Buffer preservation ───────────────────────────────────────────────────────


class TestBufferPreservation:
    def test_buffers_preserved_after_reconnect(self):
        """Ring buffers must NOT be cleared when a reconnect succeeds."""
        import sys

        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(sys.argv)

        dm = _make_device_manager(connected=True, reconnect_result=True)

        from polarisation_ui.ui.controllers.data_controller import DataController

        dc = DataController(dm, use_mock_intensity=True)

        # Pre-populate both buffers
        dc._sample_buffer.extend([10.0, 11.0, 12.0])
        dc._det_buffer.extend([20.0, 21.0, 22.0])

        sample_before = list(dc._sample_buffer)
        det_before = list(dc._det_buffer)

        # Simulate a successful reconnect (now runs on a QThread worker)
        dc._attempt_reconnect()
        if dc._reconnect_worker is not None:
            dc._reconnect_worker.wait()  # block until worker thread finishes
        app.processEvents()  # deliver the succeeded/failed signal to main thread

        assert list(dc._sample_buffer) == sample_before
        assert list(dc._det_buffer) == det_before
        dc.cleanup()


# ── Journal gap markers ───────────────────────────────────────────────────────


class TestJournalGapMarker:
    def test_gap_written_on_reconnect(self, tmp_path):
        """A gap row must appear in the journal after a successful reconnect."""
        import sys

        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(sys.argv)

        import polarisation_ui.infrastructure.session_journal as sj_mod

        original_base = sj_mod.JOURNAL_BASE
        sj_mod.JOURNAL_BASE = tmp_path / "sessions"

        try:
            dm = _make_device_manager(connected=True, reconnect_result=True)

            from polarisation_ui.ui.controllers.data_controller import DataController

            dc = DataController(dm, use_mock_intensity=True)

            # Start a journal manually (simulating start_measurement)
            dc._is_measuring = True
            dc._start_journal()
            assert dc._journal is not None

            frame = Frame(ts_ms=100, sample_angle=10.0, detector_angle=20.0, intensity=500.0)
            dc._journal.append_frame(frame)

            # Simulate reconnect (runs on a QThread worker)
            dc._attempt_reconnect()
            if dc._reconnect_worker is not None:
                dc._reconnect_worker.wait()  # block until worker thread finishes
            app.processEvents()  # deliver the succeeded signal to main thread

            # Journal should have a gap row
            dc._journal.close()
            content = dc._journal.journal_path.read_text()
            lines = [line for line in content.splitlines() if not line.startswith("#")]
            # header + 1 data row + 1 gap row
            assert len(lines) >= 3
            # Last data line (gap) should have "1" in column 5
            import csv

            rows = list(csv.reader(lines[1:]))  # skip header
            gap_rows = [r for r in rows if len(r) >= 5 and r[4] == "1"]
            assert len(gap_rows) == 1
        finally:
            sj_mod.JOURNAL_BASE = original_base
            dc.cleanup()


# ── PTY disconnection-path (real MockArduino transport) ───────────────────────


@pytest.mark.skipif(sys.platform == "win32", reason="PTY not available on Windows")
class TestPtyDisconnection:
    """Disconnection-path tests that drive the real PTY transport via MockArduino.

    These verify that a mid-stream kill of the PTY master (simulating cable unplug)
    causes DualEncoderArduino.read_angle() to return None — the signal the
    DataController uses to trigger the reconnect backoff.
    """

    def test_kill_pty_causes_read_failure(self):
        """kill_pty() must make subsequent MEAS:ENC:ANGL? return None."""
        from polarisation_ui.infrastructure.devices import DualEncoderArduino, EncoderID
        from polarisation_ui.infrastructure.mocks import MockArduino

        mock = MockArduino(start_angle_a=45.0, start_angle_b=90.0)
        pty_path = mock.start()
        try:
            encoder = DualEncoderArduino(port=pty_path)
            assert encoder.connect(), "encoder should connect to mock"

            # Confirm normal reading works before the kill.
            val = encoder.read_angle(EncoderID.A)
            assert val is not None, "read_angle should succeed before kill_pty"

            # Tear down the PTY master — simulates cable unplug.
            mock.kill_pty()
            # Give the mock thread a moment to detect the broken fd.
            time.sleep(0.05)

            # Now reads must fail (timeout → None).
            val_after = encoder.read_angle(EncoderID.A)
            assert val_after is None, "read_angle must return None after kill_pty"
        finally:
            # Stop gracefully in case kill_pty was not called (test failure).
            mock.stop()
            try:
                encoder.disconnect()
            except Exception:
                pass

    def test_kill_pty_during_streaming_raises_no_thread_exception(self):
        """Regression test for a race between kill_pty() and the run loop.

        kill_pty() runs on the test thread and used to set
        ``self.pty_master = None`` with no synchronization while the
        background run loop concurrently read ``self.pty_master`` to build
        the ``select()`` fd list.  If the null-write landed between reads,
        ``select.select([None], ...)`` (or ``os.read(None, ...)``) raised an
        uncaught ``TypeError`` — not caught by the loop's
        ``except (OSError, ValueError)`` — which killed the daemon thread via
        ``threading.excepthook``.  Repeats several times with active
        streaming (so the loop is busy in select/emit) to exercise the
        narrow race window.
        """
        import threading

        from polarisation_ui.infrastructure.devices import (
            DualEncoderArduino,
            StreamSource,
        )
        from polarisation_ui.infrastructure.mocks import MockArduino

        thread_exceptions = []
        original_hook = threading.excepthook
        threading.excepthook = thread_exceptions.append
        try:
            for _ in range(20):
                mock = MockArduino(poll_interval_ms=5)
                pty_path = mock.start()
                encoder = DualEncoderArduino(port=pty_path)
                assert encoder.connect()
                encoder.start_stream([StreamSource.ENC_A])
                time.sleep(0.02)  # let the loop get busy selecting/emitting
                mock.kill_pty()
                mock.stop()
                encoder.disconnect()
        finally:
            threading.excepthook = original_hook

        assert thread_exceptions == [], (
            "MockArduino run loop raised an uncaught exception during "
            f"kill_pty(): {[e.exc_value for e in thread_exceptions]}"
        )


@pytest.mark.skipif(sys.platform == "win32", reason="PTY not available on Windows")
class TestFirmwareRestart:
    """The encoder zero lives in firmware RAM: a reconnect must notice a restarted board."""

    def test_a_reconnect_to_the_running_firmware_keeps_the_zero(self):
        from polarisation_ui.infrastructure.device_manager import GoniometerDeviceManager
        from polarisation_ui.infrastructure.mocks import MockArduino

        mock = MockArduino()
        port = mock.start()
        dm = GoniometerDeviceManager()
        try:
            assert dm.connect_encoders(port=port)
            assert dm.reconnect_encoders()
            assert dm.firmware_restarted is False
        finally:
            dm.disconnect_all()
            mock.stop()

    def test_a_replugged_board_has_lost_the_zero(self):
        from polarisation_ui.infrastructure.device_manager import GoniometerDeviceManager
        from polarisation_ui.infrastructure.mocks import MockArduino

        before = MockArduino()
        port = before.start()
        before._start_time -= 60.0  # the board has been running for a minute
        dm = GoniometerDeviceManager()
        after = MockArduino()
        try:
            assert dm.connect_encoders(port=port)
            before.kill_pty()  # cable pulled
            new_port = after.start()  # plugged back in: a fresh boot
            dm._encoder_status.port = new_port
            assert dm.reconnect_encoders()
            assert dm.firmware_restarted is True
        finally:
            dm.disconnect_all()
            before.stop()
            after.stop()

    def test_the_data_controller_drops_the_zero_after_a_restart(self):
        from PySide6.QtWidgets import QApplication

        from polarisation_ui.ui.controllers.data_controller import DataController

        QApplication.instance() or QApplication(sys.argv)
        dm = _make_device_manager()
        dc = DataController(dm, use_mock_intensity=True)
        try:
            dc.set_detector_offset(180.0)
            dc._sample_buffer.extend([1.0, 2.0])
            lost: list[bool] = []
            dc.encoder_zero_lost.connect(lambda: lost.append(True))

            dc._on_reconnect_success()
            assert lost == [] and dc.detector_offset_deg == 180.0

            dm.firmware_restarted = True
            dc._on_reconnect_success()
            assert lost == [True]
            assert dc.detector_offset_deg == 0.0
            assert not dc._sample_buffer
        finally:
            dc.cleanup()
