"""Test helpers: a loopback fake of an AS7010 on Ethernet (no hardware, no real network).

`FakeEthernetDevice` runs three small threaded servers on 127.0.0.1 with ephemeral ports: a UDP
CMA responder (DISCOVERY -> DISCOVERY_RESP), the SCI TCP server (GET_IDENT, GET_DEVICE_CONFIGURATION,
PREPARE/START/STOP, GET_VERSION_INFO, GET_BOARD_TEMPERATURE, HEARTBEAT and a few I/O commands) and
the MDI client that connects back to the host's MDI port when SCI is accepted. After START(n) it
sends spectra on MDI and waits for MEASUREMENT_ACKNOWLEDGE (with the spectrum's MS) on SCI before
sending the next one. Observations: `commands`, `acks`, `heartbeats`, `sent`.
"""

from __future__ import annotations
import queue
import select
import socket
import struct
import threading
import time
from .ethernet import StreamDeframer, encode_stream, unwrap
from .protocol import Packet

DEFAULT_COEFFICIENTS = (
    336.5245056152344,
    0.597435474395752,
    -1.4999755876488052e-05,
    -2.665e-09,
    0.0,
)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_configuration(
    coefficients=DEFAULT_COEFFICIENTS,
    user_id="FAKE",
    *,
    ip=(141, 23, 109, 48),
    netmask=(255, 255, 255, 0),
    gateway=(141, 23, 109, 1),
    dhcp=False,
    tcp_port=4500,
):
    """A valid 63,484-byte S11639 / 2048 px configuration blob (everything else zero)."""
    raw = bytearray(63484)
    struct.pack_into("<HH", raw, 0, 63484, 0x0101)
    raw[4 : 4 + len(user_id)] = user_id.encode("ascii")
    raw[68] = 0x16
    struct.pack_into("<H", raw, 69, 2048)
    struct.pack_into("<5f", raw, 71, *coefficients)
    raw[49652:49668] = (
        bytes(ip)
        + bytes(netmask)
        + bytes(gateway)
        + bytes([int(dhcp)])
        + struct.pack("<H", tcp_port)
        + b"\0"
    )
    return bytes(raw)


def spectrum_value(n, pixel):
    return (pixel + n) % 60000  # deterministic raw count of spectrum n


class FakeEthernetDevice:
    """Options: status (CMA status byte), connect_mdi=False (never connect back), refuse (accept and
    close SCI at once, like a device claimed by USB), usb_conflict (answer every command with
    INVALID_STATE), pad (zero-pad payloads to 4 bytes), chunk (send replies in pieces of that many
    bytes), spectrum_period_s (pause between spectra), ack_timeout_s (wait for each ACK),
    late_spectrum_s (after STOP_RESP send one more, stale spectrum of the stopped run on MDI after
    that many seconds, like a spectrum still in flight on the separate MDI stream)."""

    def __init__(
        self,
        *,
        serial="7320919SP",
        configuration=None,
        mdi_port=None,
        host="127.0.0.1",
        status=0,
        connect_mdi=True,
        refuse=False,
        usb_conflict=False,
        pad=False,
        chunk=None,
        spectrum_period_s=0.0,
        ack_timeout_s=2.0,
        client_ip=None,
        late_spectrum_s=None,
    ):
        self.serial, self.host, self.status, self.client_ip = serial, host, status, client_ip
        self.configuration = configuration or make_configuration()
        self.mdi_port = mdi_port or free_port()
        self.connect_mdi, self.refuse, self.usb_conflict = connect_mdi, refuse, usb_conflict
        self.pad, self.chunk = pad, chunk
        self.spectrum_period_s, self.ack_timeout_s = spectrum_period_s, ack_timeout_s
        self.late_spectrum_s = late_spectrum_s
        self.commands, self.acks, self.heartbeats, self.sent = [], [], [], 0
        self.ack_failures, self.connections, self.mdi_connected = 0, 0, False
        self.measurement = None  # (start_pixel, stop_pixel, averages) of the last PREPARE
        self.ear = False
        self._acks = queue.Queue()
        self._stop = threading.Event()
        self._meas_stop = threading.Event()
        self._meas = None
        self._sci = self._mdi = None
        self._wlock = threading.Lock()
        self._threads = []
        self._tcp = socket.socket()
        self._tcp.bind((host, 0))
        self._tcp.listen(2)
        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._udp.bind((host, 0))
        self.sci_port = self._tcp.getsockname()[1]
        self.discovery_port = self._udp.getsockname()[1]

    def start(self):
        for target in (self._udp_loop, self._accept_loop):
            t = threading.Thread(target=target, daemon=True)
            t.start()
            self._threads.append(t)
        return self

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    def stop(self):
        self._stop.set()
        self._meas_stop.set()
        for s in (self._sci, self._mdi, self._tcp, self._udp):
            if s is not None:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    s.close()
                except OSError:
                    pass
        for t in self._threads + ([self._meas] if self._meas else []):
            t.join(2)

    def drop_sci(self):
        """Close the SCI connection from the device side."""
        self._meas_stop.set()
        if self._sci is not None:
            try:
                self._sci.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._sci.close()

    def drop_mdi(self):
        if self._mdi is not None:
            try:
                self._mdi.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._mdi.close()

    # -- wire --
    def _send(self, sock, packet):
        payload = packet.encode()
        if self.pad:
            payload += b"\0" * ((-len(payload)) % 4)
        data = encode_stream(payload)
        with self._wlock:
            if self.chunk:
                for i in range(0, len(data), self.chunk):
                    sock.sendall(data[i : i + self.chunk])
            else:
                sock.sendall(data)

    def _reply(self, p, params=b""):
        self._send(self._sci, Packet(0x20, p.sequence, p.command | 0x80, params))

    def _error(self, p, code):
        self._send(self._sci, Packet(0x20, p.sequence, 0, bytes([code, 0])))

    # -- CMA --
    def _udp_loop(self):
        while not self._stop.is_set():
            try:
                if not select.select([self._udp], [], [], 0.1)[0]:
                    continue
                data, addr = self._udp.recvfrom(2048)
            except (OSError, ValueError):
                return
            if data[4:5] == b"\x70":
                cip = bytes(int(x) for x in (self.client_ip or "0.0.0.0").split("."))
                body = (
                    self.serial.encode("ascii")[:9].ljust(9)
                    + struct.pack("<H", self.sci_port)
                    + bytes([self.status])
                    + cip
                    + bytes(4)
                )
                self._udp.sendto(Packet(0x20, data[1], 0xF0, body).encode(), addr)

    # -- SCI --
    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                if not select.select([self._tcp], [], [], 0.1)[0]:
                    continue
                conn, addr = self._tcp.accept()
            except (OSError, ValueError):
                return
            self.connections += 1
            if self.refuse:
                conn.close()
                continue
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._sci = conn
            self._meas_stop.clear()
            if self.connect_mdi:
                try:
                    self._mdi = socket.create_connection(
                        (addr[0], self.mdi_port), 2, source_address=(self.host, 0)
                    )
                    self._mdi.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    self.mdi_connected = True
                except OSError:
                    self.mdi_connected = False
            t = threading.Thread(target=self._serve, args=(conn,), daemon=True)
            t.start()
            self._threads.append(t)

    def _serve(self, conn):
        deframer = StreamDeframer()
        while not self._stop.is_set():
            try:
                if not select.select([conn], [], [], 0.1)[0]:
                    continue
                data = conn.recv(65536)
            except (OSError, ValueError):
                return
            if not data:
                return
            deframer.feed(data)
            while (payload := deframer.pop()) is not None:
                for p in unwrap(payload):
                    self._handle(p)

    def _handle(self, p):
        if p.command == 0xC0:
            self.acks.append(p.sequence)
            self._acks.put(p.sequence)
            return
        self.commands.append(p.command)
        if self.usb_conflict:
            return self._error(p, 12)
        q = p.parameters
        if p.command == 0x13:
            versions = struct.pack("<HBB", 77, 3, 1) + bytes([4, 3, 2, 1]) + bytes([8, 7, 6, 5])
            self._reply(
                p,
                versions
                + self.serial.encode("ascii")[:9].ljust(9)
                + b"FAKE".ljust(64, b"\0")
                + b"\0",
            )
        elif p.command in (0x0E, 0x46):
            self._reply(p, struct.pack("<HBB", 77, 3, 1) + bytes(8))
        elif p.command == 0x01:
            self._reply(p, self.configuration)
        elif p.command == 0x05:
            if len(q) != 41:
                return self._error(p, 4)
            start, stop, _ms, _delay, averages = struct.unpack_from("<HHfII", q)
            self.measurement = (start, stop, averages)
            self._reply(p)
        elif p.command == 0x06:
            if self.measurement is None:
                return self._error(p, 12)
            self._reply(p)
            self._start_measuring(struct.unpack("<h", q)[0])
        elif p.command == 0x0F:
            self._meas_stop.set()
            if self._meas is not None and self._meas is not threading.current_thread():
                self._meas.join(2)
            self._reply(p)
            if self.late_spectrum_s is not None and self.measurement is not None:
                t = threading.Thread(
                    target=self._late_spectrum, args=(self.measurement,), daemon=True
                )
                t.start()
                self._threads.append(t)
        elif p.command == 0x1D:
            self._reply(p, struct.pack("<h", 2975))
        elif p.command == 0x47:
            self.heartbeats.append(bytes(q))
            if q[0] & 1:
                self.ear = bool(q[0] & 2)
            self._reply(
                p, bytes([0x20, 0x04 | (0x02 if self.ear else 0), q[2] << 4, q[3], 0, 0, 0, 0])
            )
        elif p.command == 0x0A:
            self._reply(p, bytes([0, q[0]]))
        elif p.command == 0x0C:
            self._reply(p, struct.pack("<H", 1234))
        elif p.command in (0x0B, 0x0D):
            self._reply(p)
        else:
            self._error(p, 3)

    # -- MDI --
    def _start_measuring(self, count):
        self._meas_stop.clear()
        while not self._acks.empty():
            self._acks.get_nowait()
        self._meas = threading.Thread(
            target=self._measure, args=(count, self.measurement), daemon=True
        )
        self._meas.start()
        self._threads.append(self._meas)

    def _late_spectrum(self, measurement):
        """One spectrum (counter 900) of the stopped run, sent late on MDI."""
        start, stop, averages = measurement
        if self._stop.wait(self.late_spectrum_s):
            return
        pixels = range(start, stop + 1)
        if averages > 1:
            body = struct.pack("<IH", 900_000, averages) + struct.pack(
                f"<{len(pixels)}I", *(averages * spectrum_value(900, i) for i in pixels)
            )
            cid = 0xB1
        else:
            body = struct.pack("<I", 900_000) + struct.pack(
                f"<{len(pixels)}H", *(spectrum_value(900, i) for i in pixels)
            )
            cid = 0xB0
        try:
            if self._mdi is not None:
                self._send(self._mdi, Packet(0x21, 200, cid, body))
        except OSError:
            pass

    def _measure(self, count, measurement):
        start, stop, averages = measurement
        n = 0
        while not self._meas_stop.is_set() and (count < 0 or n < count):
            n += 1
            ms = (n - 1) % 255 + 1
            pixels = range(start, stop + 1)
            if averages > 1:
                body = struct.pack("<IH", 1000 * n, averages) + struct.pack(
                    f"<{len(pixels)}I", *(averages * spectrum_value(n, i) for i in pixels)
                )
                cid = 0xB1
            else:
                body = struct.pack("<I", 1000 * n) + struct.pack(
                    f"<{len(pixels)}H", *(spectrum_value(n, i) for i in pixels)
                )
                cid = 0xB0
            try:
                if self._mdi is None:
                    return
                self._send(self._mdi, Packet(0x21, ms, cid, body))
            except OSError:
                return
            self.sent = n
            deadline = time.monotonic() + self.ack_timeout_s
            while True:  # one outstanding spectrum: wait for its ACK
                try:
                    got = self._acks.get(timeout=0.05)
                except queue.Empty:
                    if self._meas_stop.is_set():
                        return
                    if time.monotonic() > deadline:
                        self.ack_failures += 1
                        return
                    continue
                if got == ms:
                    break
                self.ack_failures += 1
                return
            if self.spectrum_period_s:
                self._meas_stop.wait(self.spectrum_period_s)
