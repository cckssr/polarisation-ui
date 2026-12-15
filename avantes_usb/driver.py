from __future__ import annotations
from collections import deque
from dataclasses import replace
import struct
import sys
import threading
import time
from .protocol import (
    Packet,
    ProtocolError,
    DeviceError,
    DeviceConfiguration,
    MeasurementConfig,
    Spectrum,
    StoredReady,
    DynamicStatus,
    parse_event,
    parse_ident,
    parse_versions,
    integer,
    exact,
)
from .transport import USBTransport, TransportTimeout

COMMANDS = {
    0x01,
    0x02,
    0x05,
    0x06,
    0x07,
    0x08,
    0x0A,
    0x0B,
    0x0C,
    0x0D,
    0x0E,
    0x0F,
    0x10,
    0x12,
    0x13,
    0x14,
    0x19,
    0x1A,
    0x1B,
    0x1C,
    0x1D,
    0x45,
    0x46,
    0x47,
    0x48,
}


class Spectrometer:
    """Synchronous AS7010 USB controller, with a bounded unsolicited event queue.

    One reader at a time. Do not open AvaSoft or another process on the same device.
    request() is the raw protocol escape hatch; prefer typed methods for state tracking.
    """

    frame_grace_ms = 200  # extra read time to finish a frame the read deadline cut in half

    def __init__(self, transport, queue_limit=256):
        integer("queue_limit", queue_limit, 1, 1000000)
        self.transport = transport
        self.lock = threading.RLock()
        self.sequence = 0
        self.events = deque()
        self.queue_limit = queue_limit
        self.configuration = None
        self.measurement = None
        self.running = False
        self.closed = False
        self.desynchronized = False
        self.stale_frames = 0  # late spectra of an earlier run that were dropped (Ethernet)

    @classmethod
    def open(cls, *, serial=None, **kwargs):
        if serial is None:
            s = cls(USBTransport.open(**kwargs))
        else:
            # Serial is not a USB descriptor: inspect GET_IDENT on each matching unit.
            matches = []
            for d in USBTransport.discover(kwargs.get("libusb_path")):
                if kwargs.get("bus") is not None and d.bus != kwargs["bus"]:
                    continue
                if kwargs.get("address") is not None and d.address != kwargs["address"]:
                    continue
                candidate = cls(
                    USBTransport(d, kwargs.get("trace"), kwargs.get("timeout_ms", 3000))
                )
                try:
                    if candidate.ident()["serial"] == serial:
                        matches.append(candidate)
                    else:
                        candidate.close()
                except BaseException:
                    candidate.close()
                    for item in matches:
                        item.close()
                    raise
            if len(matches) != 1:
                for item in matches:
                    item.close()
                raise RuntimeError(
                    f"Expected one device with serial {serial}; found {len(matches)}"
                )
            s = matches[0]
        try:
            s.read_configuration()
            return s
        except BaseException:
            s.close()
            raise

    @classmethod
    def open_ethernet(cls, host, *, port=4500, mdi_port=2400, verify_mdi=False, **kwargs):
        """Open over LAN (SCI TCP client + MDI TCP server on this host); see ethernet.py.

        kwargs go to EthernetTransport.open (mdi_bind, connect_timeout_s, mdi_accept_timeout_s,
        trace, timeout_ms). verify_mdi=True also waits for the device's MDI connect-back now
        instead of failing at the first START. USB has priority: a device with a USB cable
        refuses the connection. Not hardware-validated.
        """
        from .ethernet import EthernetTransport, MdiTimeoutError

        t = EthernetTransport.open(host, port=port, mdi_port=mdi_port, **kwargs)
        s = cls(t)
        try:
            if verify_mdi and not t.wait_mdi(t.mdi_accept_timeout_s):
                raise MdiTimeoutError(
                    f"No MDI connection from {t.device_ip} to port {t.mdi_port}; "
                    "check the host firewall (inbound TCP)",
                    t.device_ip,
                    t.mdi_port,
                )
            s.read_configuration()
            return s
        except BaseException:
            s.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            self.close()
        except Exception:
            if exc[0] is None:
                raise

    def _next_sequence(self):
        reserved = getattr(self.transport, "reserved_sequences", ())
        self.sequence = (self.sequence + 1) & 255
        while self.sequence in reserved:
            self.sequence = (self.sequence + 1) & 255
        return self.sequence

    def _stale_frame(self, p):
        """Spectrum whose layout contradicts the current configuration (Ethernet transports only;
        on USB a mismatch is a protocol error and stays one)."""
        if getattr(self.transport, "discard_measurement_data", None) is None:
            return False
        m = self.measurement
        avg = m.averages > 1
        expected = (6 if avg else 4) + (m.stop_pixel - m.start_pixel + 1) * (4 if avg else 2)
        return (p.command == 0xB1) != avg or len(p.parameters) != expected

    def _mid_frame(self):
        framer = getattr(self.transport, "framer", None)
        return bool(framer and framer.buffer)

    def _discard_late_data(self):
        # Ethernet only: spectra on the MDI socket may still arrive after the STOP reply on SCI.
        discard = getattr(self.transport, "discard_measurement_data", None)
        if discard is not None:
            discard()

    def _unsolicited(self, p):
        if p.type != 0x21 or p.command not in (0xB0, 0xB1, 0xB2, 0xB3, 0xB4):
            raise ProtocolError("Unexpected unsolicited packet")
        if self.measurement is None:
            raise ProtocolError("Measurement data with no active configuration")
        if p.command in (0xB0, 0xB1) and self._stale_frame(p):
            # A late spectrum of the previous run (Ethernet: MDI and SCI are separate streams)
            # does not fit the current configuration. Count and drop it without desynchronizing;
            # no ACK: the stopped device waits for none and a stale MS could acknowledge the
            # new run's spectrum with the same number.
            self.stale_frames += 1
            return
        event = parse_event(p, self.measurement)
        # ACK only unsolicited spectra, using their MS; statuses and stored replies need none.
        if p.command in (0xB0, 0xB1):
            self.transport.write(Packet(0x20, p.sequence, 0xC0).encode())
        if len(self.events) >= self.queue_limit:
            raise ProtocolError(
                "Unsolicited event queue full; data loss is explicit, stop and reopen"
            )
        self.events.append(event)

    def request(self, command, parameters=b"", *, timeout_ms=3000):
        with self.lock:
            if self.closed:
                raise RuntimeError("Spectrometer closed")
            if self.desynchronized:
                raise ProtocolError(
                    "Session desynchronized; close and reopen before issuing commands"
                )
            integer("timeout_ms", timeout_ms, 1, 0x7FFFFFFF)
            if command not in COMMANDS:
                raise ValueError("Not a documented USB SCI command")
            seq = self._next_sequence()
            try:
                self.transport.write(
                    Packet(0x20, seq, command, bytes(parameters)).encode(), timeout_ms
                )
                deadline = time.monotonic() + timeout_ms / 1000
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TransportTimeout("Command response deadline expired")
                    p = self.transport.read(max(1, int(remaining * 1000)))
                    if p.type == 0x21:
                        self._unsolicited(p)
                        continue
                    if p.sequence != seq:
                        raise ProtocolError("Response MS does not match request")
                    if p.command == 0:
                        exact(p.parameters, 2, "ERROR_RESP")
                        raise DeviceError(p.parameters[0], command)
                    if p.command != (command | 0x80):
                        raise ProtocolError("Unexpected response CID")
                    return p.parameters
            except DeviceError:
                raise  # a device rejection is a synchronized response
            except BaseException:
                self.desynchronized = True
                raise

    def _empty(self, command, p=b""):
        exact(self.request(command, p), 0, f"command {command:#x} response")

    def ident(self):
        return parse_ident(self.request(0x13))

    def versions(self):
        return parse_versions(self.request(0x0E))

    def extended_versions(self):
        p = exact(self.request(0x46), 12, "extended versions")
        build, minor, major = struct.unpack_from("<HBB", p)
        return {"fx3_firmware": f"{major}.{minor}.{build}", "reserved": p[4:].hex()}

    def read_configuration(self):
        self.configuration = DeviceConfiguration(self.request(0x01))
        return self.configuration

    def write_configuration(self, raw, *, allow_persistent_write=False):
        if not allow_persistent_write:
            raise ValueError("Set allow_persistent_write=True to write device flash")
        c = DeviceConfiguration(bytes(raw))
        self._empty(0x02, c.raw)
        self.configuration = None
        return self.read_configuration()

    def write_wavelength_calibration(self, coefficients, *, allow_persistent_write=False):
        """Rewrite only the 5 wavelength coefficients in device EEPROM (offline-tested only).

        Re-reads the live configuration, writes the modified blob once (never retried) and
        verifies by read-back; a mismatch raises ProtocolError.
        """
        if not allow_persistent_write:
            raise ValueError("Set allow_persistent_write=True to write device flash")
        if self.running:
            raise RuntimeError("Stop the active sequence before writing configuration")
        current = self.read_configuration()  # do not trust the cached copy
        new = current.with_wavelength_coefficients(coefficients)
        self._empty(0x02, new.raw)
        self.configuration = None
        written = self.read_configuration()
        if written.raw != new.raw:
            raise ProtocolError("Configuration read-back differs from written data")
        return written

    def restore_factory_configuration(self, *, allow_persistent_write=False):
        if not allow_persistent_write:
            raise ValueError("Set allow_persistent_write=True to erase user configuration")
        self._empty(0x48)
        self.configuration = None
        return self.read_configuration()

    def reset(self):
        if self.running:
            self.stop()
        self._empty(0x45)
        # Handle becomes invalid as the USB controller restarts; never auto-retry reset.
        self.transport.close()
        self.closed = True

    def prepare(self, config):
        if self.running:
            raise RuntimeError("Stop the active sequence before prepare")
        if self.events:
            raise RuntimeError("Consume queued events before prepare")
        if self.configuration is None:
            self.read_configuration()
        raw = config.encode(self.configuration.pixels)
        if config.averages > 65535:
            raise ValueError("Reliable acquisition limits averages to 65535: response AC is uint16")
        # These fields are often host/DLL processing settings. Do not silently promise
        # that passing them to firmware applies those corrections to raw USB spectra.
        if config.dynamic_dark or config.smooth_pixels or config.saturation_detection:
            raise ValueError(
                "High-level acquisition returns raw ADC; dark/smoothing/saturation processing is not implemented"
            )
        self._empty(0x05, raw)
        self.measurement = config

    def start(self, count=1):
        if self.measurement is None:
            raise RuntimeError("prepare() required")
        if self.running:
            raise RuntimeError("Sequence already active; stop first")
        if self.events:
            raise RuntimeError("Consume queued events before start")
        if count not in (-1, -2):
            integer("count", count, 1, 32767)
        n = self.measurement.stop_pixel - self.measurement.start_pixel + 1
        if count == -2 and n * (4 if self.measurement.averages > 1 else 2) < 8:
            raise ValueError("DSTR status requires at least 8 bytes of pixel data")
        if count == -1 and self.measurement.store_to_ram:
            raise ValueError("STR requires finite count; use count=-2 for DSTR")
        self.running = True  # conservative if START succeeds but response is lost
        try:
            self._empty(0x06, struct.pack("<h", count))
        except DeviceError:
            self.running = False
            raise

    def read_event(self, timeout_ms=3000):
        with self.lock:
            if self.closed:
                raise RuntimeError("Spectrometer closed")
            integer("timeout_ms", timeout_ms, 1, 0x7FFFFFFF)
            if self.desynchronized:
                raise ProtocolError("Session desynchronized")
            if self.events:
                return self.events.popleft()
            deadline = time.monotonic() + timeout_ms / 1000
            first = True
            try:
                while (
                    True
                ):  # a dropped stale frame yields no event: keep reading until the deadline
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 and not first:
                        raise TransportTimeout("Event read deadline expired")
                    first = False
                    try:
                        p = self.transport.read(max(1, int(remaining * 1000)))
                    except TransportTimeout:
                        if not self._mid_frame():
                            raise
                        # The caller's deadline ended inside a frame (short slices while watching a
                        # cancel flag): the rest is normally in flight, so give it a short grace
                        # instead of declaring the stream broken.
                        p = self.transport.read(self.frame_grace_ms)
                    self._unsolicited(p)
                    if self.events:
                        return self.events.popleft()
            except TransportTimeout:
                if self._mid_frame():
                    self.desynchronized = True  # the frame did not complete
                raise
            except BaseException:
                self.desynchronized = True
                raise

    def read_spectrum(self, timeout_ms=3000):
        e = self.read_event(timeout_ms)
        if not isinstance(e, Spectrum):
            raise ProtocolError(f"Expected spectrum, got {e!r}; use read_event for RAM modes")
        return e

    def read_stored(self, averaged=None):
        if self.measurement is None:
            raise RuntimeError("prepare required for pixel layout")
        if averaged is None:
            averaged = self.measurement.averages > 1
        cid = 0x08 if averaged else 0x07
        return parse_event(Packet(0x20, 0, cid | 0x80, self.request(cid)), self.measurement)

    def stop(self):
        # Pending spectra are ACKed and queued while waiting for STOP_RESP.
        self._empty(0x0F)
        self.running = False
        self._discard_late_data()

    def acquire(self, config=None, *, count=1, timeout_ms=None):
        config = config or MeasurementConfig()
        if config.store_to_ram:
            raise ValueError("Use start/read_event/read_stored for RAM modes")
        integer("count", count, 1, 32767)
        if timeout_ms is None:
            if config.trigger_mode:
                raise ValueError("Specify timeout_ms when waiting for an external trigger")
            timeout_ms = max(3000, int(config.integration_ms * config.averages * 1.5 + 2000))
        self.prepare(config)
        try:
            self.start(count)
            return [self.read_spectrum(timeout_ms) for _ in range(count)]
        finally:
            self._finish_measurement()

    def stream(self, config=None, *, timeout_ms=3000):
        config = config or MeasurementConfig()
        if config.store_to_ram:
            raise ValueError("Use explicit RAM mode methods")
        self.prepare(config)
        try:
            self.start(-1)
            while True:
                yield self.read_spectrum(timeout_ms)
        finally:
            self._finish_measurement()

    def _finish_measurement(self):
        if not self.running:
            return
        original = sys.exc_info()[1]
        try:
            if self.desynchronized:
                self.abort()
            else:
                self.stop()
        except Exception as cleanup:
            if original is None:
                raise
            if hasattr(original, "add_note"):
                original.add_note(f"Measurement cleanup also failed: {cleanup!r}")

    def get_digital_input(self, port):
        integer("port", port, 0, 2)
        p = exact(self.request(0x0A, bytes([port])), 2, "digital input")
        if p[0] not in (0, 1):
            raise ProtocolError("Invalid digital level")
        return bool(p[0])

    def set_digital_output(self, port, enabled):
        integer("port", port, 0, 9)
        integer("enabled", enabled, 0, 1)
        self._empty(0x0B, bytes([port, enabled]))

    def get_analog_input(self, port):
        if port not in (0, 4, 5, 6):
            raise ValueError("Analog input must be 0,4,5,6")
        raw = struct.unpack("<H", exact(self.request(0x0C, bytes([port])), 2, "analog input"))[0]
        return raw / 100 - 273.15 if port == 6 else raw / 1000

    def set_analog_output(self, port, centivolts):
        integer("port", port, 0, 1)
        integer("centivolts", centivolts, 0, 500)
        self._empty(0x0D, struct.pack("<BH", port, centivolts))

    def set_pwm(self, port, frequency_hz, duty_percent):
        integer("port", port, 0, 9)
        integer("frequency_hz", frequency_hz, 500, 300000)
        integer("duty_percent", duty_percent, 0, 100)
        self._empty(0x10, struct.pack("<BIB", port, frequency_hz, duty_percent))

    def reset_reason(self):
        return exact(self.request(0x12), 1, "reset reason")[0]

    def ip_configuration(self):
        return exact(self.request(0x14), 128, "IP configuration")

    def set_sync_master(self, enabled):
        integer("enabled", enabled, 0, 1)
        self._empty(0x19, bytes([enabled]))

    def set_trigger_mode(self, mode):
        integer("mode", mode, 0, 2)
        self._empty(0x1A, bytes([mode]))
        if self.measurement:
            self.measurement = replace(self.measurement, trigger_mode=mode)

    def set_reset_time(self, microseconds):
        integer("microseconds", microseconds, 0, 0xFFFFFFFF)
        self._empty(0x1B, struct.pack("<I", microseconds))

    def set_prescan(self, enabled):
        integer("enabled", enabled, 0, 1)
        self._empty(0x1C, bytes([enabled]))

    def board_temperature(self):
        return struct.unpack("<h", exact(self.request(0x1D), 2, "board temperature"))[0] / 100

    def heartbeat(
        self, *, update_controls=False, ethernet_auto_recovery=False, interval=0, window=10
    ):
        integer("interval", interval, 0, 15)
        integer("window", window, 1, 255)
        control = int(bool(update_controls)) | (int(bool(ethernet_auto_recovery)) << 1)
        p = exact(self.request(0x47, bytes([control, 0, interval, window])), 8, "heartbeat")
        return {
            "raw_hex": p.hex(),
            "adc_bits": p[0] & 3,
            "usb_monitor_failure": bool(p[0] & 4),
            "sensor_mismatch": bool(p[0] & 8),
            "usb_connection_type": (p[0] >> 4) & 3,
            "scan_buffer_overflow": bool(p[0] & 64),
            "scan_buffer_mutex_error": bool(p[0] & 128),
            "dma_error": bool(p[1] & 1),
            "ethernet_auto_recovery": bool(p[1] & 2),
            "sci_connected": bool(p[1] & 4),
            "spurious_trigger_idle": bool(p[1] & 32),
            "spurious_trigger_overflow": bool(p[1] & 64),
            "device_configuration_status": ((p[1] >> 7) & 1) | ((p[2] & 1) << 1),
            "secure_configuration_corrupt": bool(p[2] & 2),
            "heartbeat_interval": p[2] >> 4,
            "heartbeat_window": p[3],
        }

    def heartbeat_keepalive(self, enabled=True, interval_s=None, window=10):
        """Opt-in Ethernet auto-recovery (spec 2.2.3): enable EAR with `window` seconds and keep it
        fed from a background thread (HEARTBEAT, HBCE=0) every `interval_s` (default window/3,
        must be < window/2). The device drops SCI and MDI if no heartbeat arrives within `window`;
        with enabled=False the thread stops and EAR is switched off. Ethernet transports only."""
        t = self.transport
        if not hasattr(t, "start_keepalive"):
            raise RuntimeError("Heartbeat keep-alive needs an Ethernet transport")
        integer("window", window, 1, 255)
        if not enabled:
            t.stop_keepalive()
            self.heartbeat(
                update_controls=True, ethernet_auto_recovery=False, interval=0, window=window
            )
            return
        interval_s = window / 3 if interval_s is None else interval_s
        if not 0 < interval_s < window / 2:
            raise ValueError("interval_s must be positive and less than window/2")
        hbi = min(15, max(1, round(interval_s)))
        self.heartbeat(
            update_controls=True, ethernet_auto_recovery=True, interval=hbi, window=window
        )
        t.start_keepalive(interval_s, window, hbi)

    def abort(self, timeout_ms=3000):
        """Explicit recovery: STOP, ACK/discard in-flight data, confirm matching response.

        Does not replay the command that failed. Usable after a lost response or
        opening a device left measuring by a crashed process. Discards queued data.
        A USB framing error requires releasing/reopening the transport first.
        """
        with self.lock:
            if self.closed:
                raise RuntimeError("Spectrometer closed")
            integer("timeout_ms", timeout_ms, 1, 0x7FFFFFFF)
            seq = self._next_sequence()
            discarded = len(self.events)
            self.desynchronized = True
            self.transport.write(Packet(0x20, seq, 0x0F).encode(), timeout_ms)
            deadline = time.monotonic() + timeout_ms / 1000
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TransportTimeout("Could not confirm emergency STOP")
                p = self.transport.read(max(1, int(remaining * 1000)))
                if p.type == 0x21:
                    if p.command in (0xB0, 0xB1):
                        self.transport.write(Packet(0x20, p.sequence, 0xC0).encode())
                    discarded += 1
                    continue
                if p.sequence != seq:
                    continue  # orphaned response from the failed command
                if p.command == 0:
                    exact(p.parameters, 2, "STOP error")
                    raise DeviceError(p.parameters[0], 0x0F)
                if p.command != 0x8F:
                    raise ProtocolError("Unexpected emergency STOP reply")
                exact(p.parameters, 0, "emergency STOP reply")
                self._discard_late_data()
                self.events.clear()
                self.measurement = None
                self.running = False
                self.desynchronized = False
                return discarded

    def close(self):
        with self.lock:
            if self.closed:
                return
            try:
                if self.running:
                    if self.desynchronized:
                        self.abort()
                    else:
                        self.stop()
            finally:
                self.transport.close()
                self.closed = True
