"""AS7010 Ethernet (LAN) transport and CMA discovery, Avantes 020388 rev 7-02 sections 2.2, 3.3, 4, 5.3, 6.4.2.

Not validated on hardware: exercised only against the loopback fake in ``avantes_usb.testing``.

* CMA: UDP DISCOVERY (CID 0x70) to port 6583, DISCOVERY_RESP (CID 0xF0) per device.
* SCI: TCP client to the device (default port 4500), control messages and ACKs.
* MDI: TCP server on the HOST (default port 2400); the device connects back after SCI is up and
  sends spectra (0xB0..0xB4). The listener is created *before* the SCI connect (spec STEP2).
  SharedMdiListener lets several units stream into one process (one socket, dispatch by peer IP).
* Every AvaSpec message on TCP is wrapped in the 8-byte streaming header
  ``A5 A5 A5 A5 | u16 payload size | 00 00``.
"""

from __future__ import annotations
from dataclasses import dataclass
import ipaddress
import json
import os
import queue
import select
import socket
import struct
import threading
import time
from .protocol import Framer, Packet, ProtocolError
from .transport import TransportTimeout

SOH = b"\xa5\xa5\xa5\xa5"
MAX_STREAM_PAYLOAD = 0x40000  # PS is a u16 on the wire; a larger value means corruption
DISCOVERY_PORT, SCI_PORT, MDI_PORT = 6583, 4500, 2400
HEARTBEAT_MS = 0  # MS of transport-owned keep-alive heartbeats; Spectrometer never uses it
STATUS_NAMES = {0: "available", 1: "claimed_ethernet", 2: "claimed_usb"}


class EthernetError(ProtocolError):
    """Base of Ethernet failures. `reason` is a stable key, `host`/`port` locate the problem."""

    reason = "error"

    def __init__(self, message, host=None, port=None):
        super().__init__(message)
        self.host, self.port = host, port


class ConnectError(EthernetError):
    """The TCP connection to the device's SCI port failed (no route, refused, timeout, USB claim)."""

    reason = "connect"


class MdiListenError(EthernetError):
    """The host could not listen on the MDI port (port in use, no permission)."""

    reason = "mdi_listen"


class MdiTimeoutError(EthernetError):
    """No MDI connection arrived although spectra are expected (firewall blocks inbound MDI?)."""

    reason = "mdi_timeout"


class ConnectionClosedError(EthernetError):
    """The device (or the network) closed the SCI or MDI connection."""

    reason = "closed"


# ---- streaming header ---------------------------------------------------------------------
def encode_stream(payload):
    """Wrap one AvaSpec message (bytes) in the streaming header."""
    if not 6 <= len(payload) <= 0xFFFF:
        raise ValueError("Streaming payload must be 6..65535 bytes")
    return SOH + struct.pack("<HH", len(payload), 0) + bytes(payload)


class StreamDeframer:
    """Incremental streaming-header parser. A wrong sync is an error: never resynchronize silently."""

    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data):
        self.buffer.extend(data)

    def pop(self):
        """Next payload (bytes) or None if incomplete. Raises ProtocolError on corruption."""
        b = self.buffer
        n = min(len(b), 4)
        if bytes(b[:n]) != SOH[:n]:
            raise ProtocolError(f"Invalid streaming sync {bytes(b[:4]).hex()} (expected a5a5a5a5)")
        if len(b) < 8:
            return None
        size = struct.unpack_from("<I", b, 4)[0]  # u16 size + 2 reserved zero bytes
        if not 6 <= size <= MAX_STREAM_PAYLOAD:
            raise ProtocolError(f"Invalid streaming payload size {size}")
        if len(b) < 8 + size:
            return None
        payload = bytes(b[8 : 8 + size])
        del b[: 8 + size]
        return payload


def unwrap(payload):
    """Parse one streaming payload into packets. Accepts optional zero padding after a message
    and several messages in one payload; a partial trailing message is a protocol error."""
    f = Framer()
    f.feed(payload)
    out = []
    while (p := f.pop()) is not None:
        out.append(p)
    if f.buffer:
        raise ProtocolError(f"{len(f.buffer)} stray bytes in streaming payload")
    if not out:
        raise ProtocolError("Empty streaming payload")
    return out


# ---- discovery (CMA) ----------------------------------------------------------------------
@dataclass(frozen=True)
class DiscoveredDevice:
    ip: str
    uid: str  # 9-byte friendly name (the serial number on AS7010 units)
    tcp_port: int
    status: int  # 0 available, 1 claimed via Ethernet, 2 claimed via USB
    client_ip: str | None = None  # IP of the Ethernet client currently connected

    @property
    def status_name(self):
        return STATUS_NAMES.get(self.status, f"unknown_{self.status}")

    @property
    def available(self):
        return self.status == 0

    @property
    def serial(self):
        return self.uid


def parse_discovery_response(data, ip):
    """Parse one UDP datagram; returns None if it is not a DISCOVERY_RESP."""
    f = Framer()
    f.feed(data)
    try:
        p = f.pop()
        if f.buffer:
            f.pop()  # skip optional zero padding
    except ProtocolError:
        return None
    if f.buffer or p is None or p.type != 0x20 or p.command != 0xF0 or len(p.parameters) != 20:
        return None
    q = p.parameters
    cip = ".".join(str(v) for v in q[12:16])  # network byte order
    return DiscoveredDevice(
        ip,
        q[:9].decode("ascii", errors="replace").rstrip("\0 "),
        struct.unpack_from("<H", q, 9)[0],
        q[11],
        None if cip == "0.0.0.0" else cip,
    )


def _local_ipv4():
    ips = set()
    try:
        ips.update(i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    try:  # connect() on UDP sends nothing; it only selects the outgoing interface
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 9))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return {i for i in ips if not i.startswith(("127.", "0."))}


def interface_broadcasts():
    """Directed broadcast addresses of the host's IPv4 interfaces plus 255.255.255.255.

    Exact with psutil when installed; otherwise a /24 is assumed for each local address (pass
    explicit subnets to discover() for other netmasks)."""
    out = set()
    try:
        import psutil

        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET and a.netmask and not a.address.startswith("127."):
                    net = ipaddress.ip_network(f"{a.address}/{a.netmask}", strict=False)
                    if net.prefixlen < 31:
                        out.add(str(net.broadcast_address))
    except Exception:
        pass
    if not out:
        out = {
            str(ipaddress.ip_network(f"{i}/24", strict=False).broadcast_address)
            for i in _local_ipv4()
        }
    out.add("255.255.255.255")
    return sorted(out)


def discover(
    timeout_s=1.0,
    *,
    broadcast=None,
    port=DISCOVERY_PORT,
    repeats=3,
    include_interfaces=True,
    reply_port=None,
):
    """Find AS7010 units by UDP DISCOVERY; returns DiscoveredDevice sorted by IP.

    The request is sent `repeats` times (UDP is lossy) to every interface broadcast address
    (include_interfaces) and to each entry of `broadcast`: a host/broadcast address ("10.0.0.255",
    "141.23.109.48") or a subnet ("141.23.109.0/24"). Replies are collected for `timeout_s`.
    `reply_port`: UDP port to receive on; None tries 6583 (in case the device answers to the
    fixed port instead of the source port) and falls back to an ephemeral port.
    """
    if timeout_s <= 0 or repeats < 1:
        raise ValueError("timeout_s must be positive and repeats >= 1")
    targets = list(interface_broadcasts()) if include_interfaces else []
    for t in broadcast or ():
        t = str(t)
        targets.append(
            str(ipaddress.ip_network(t, strict=False).broadcast_address) if "/" in t else t
        )
    request = Packet(0x20, 0, 0x70).encode()
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        ports = [DISCOVERY_PORT, 0] if reply_port is None else [reply_port]
        for i, p in enumerate(ports):
            try:
                s.bind(("", p))
                break
            except OSError:
                if i == len(ports) - 1:
                    raise
        t0 = time.monotonic()
        for i in range(repeats):
            for target in dict.fromkeys(targets):
                try:
                    s.sendto(request, (target, port))
                except OSError:
                    pass  # unreachable network / interface down: try the others
            end = t0 + timeout_s * (i + 1) / repeats
            while (left := end - time.monotonic()) > 0:
                if not select.select([s], [], [], left)[0]:
                    continue
                try:
                    data, (ip, _) = s.recvfrom(2048)
                except OSError:
                    continue
                if (d := parse_discovery_response(data, ip)) is not None:
                    found[ip] = d
    return sorted(found.values(), key=lambda d: tuple(int(x) for x in d.ip.split(".")))


# ---- shared MDI listener ------------------------------------------------------------------
class SharedMdiListener:
    """One MDI server socket per (bind, port) shared by every EthernetTransport of this process.

    Every unit connects back to the same host port (2400 by default), so one process can only
    stream from several units at once if a single listener hands each accepted connection to the
    transport registered for the peer IP. Connections from unregistered IPs are closed. Reference
    counted: acquire() opens (or reuses) the socket, release() closes it after the last user.
    """

    _registry, _registry_lock = {}, threading.Lock()

    def __init__(self, bind, port):
        self.key, self.users = (bind, port), 0
        self._slots, self._lock, self._stop = {}, threading.Lock(), threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.sock.bind((bind, port))
            self.sock.listen(8)
        except OSError:
            self.sock.close()
            raise
        self._thread = threading.Thread(
            target=self._accept_loop, name="avantes-mdi-listener", daemon=True
        )
        self._thread.start()

    @classmethod
    def acquire(cls, bind="0.0.0.0", port=MDI_PORT):
        """The shared listener for (bind, port), created on first use; raises MdiListenError."""
        with cls._registry_lock:
            inst = cls._registry.get((bind, port))
            if inst is None:
                try:
                    inst = cls(bind, port)
                except OSError as e:
                    raise MdiListenError(
                        f"Cannot listen on MDI port {port}: {e}", None, port
                    ) from e
                cls._registry[(bind, port)] = inst
            inst.users += 1
            return inst

    @classmethod
    def active(cls):
        """Listeners currently open in this process (for diagnostics and tests)."""
        with cls._registry_lock:
            return list(cls._registry.values())

    @property
    def port(self):
        return self.sock.getsockname()[1]

    @property
    def registered(self):
        with self._lock:
            return sorted(self._slots)

    def register(self, ip):
        """Reserve the MDI connections from `ip`; a second open transport to one unit is refused."""
        with self._lock:
            if ip in self._slots:
                raise MdiListenError(
                    f"{ip} already has an open Ethernet session in this process", ip, self.port
                )
            self._slots[ip] = queue.Queue(1)

    def take(self, ip, timeout_s):
        """The next MDI connection accepted from `ip`, or None after `timeout_s`."""
        with self._lock:
            slot = self._slots.get(ip)
        if slot is None:
            time.sleep(timeout_s)
            return None
        try:
            return slot.get(timeout=timeout_s)
        except queue.Empty:
            return None

    def release(self, ip=None):
        """Drop the registration of `ip` (if any) and one reference; the last one closes the socket."""
        with self._lock:
            slot = self._slots.pop(ip, None) if ip is not None else None
        while slot is not None and not slot.empty():
            try:
                slot.get_nowait().close()
            except (queue.Empty, OSError):
                pass
        with SharedMdiListener._registry_lock:
            self.users -= 1
            if self.users > 0:
                return
            if SharedMdiListener._registry.get(self.key) is self:
                del SharedMdiListener._registry[self.key]
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        if self._thread is not threading.current_thread():
            self._thread.join(2)

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                if not select.select([self.sock], [], [], 0.2)[0]:
                    continue
                conn, addr = self.sock.accept()
            except (BlockingIOError, InterruptedError):
                continue
            except (OSError, ValueError):
                return
            with self._lock:
                slot = self._slots.get(addr[0])
            try:
                if slot is None:
                    raise queue.Full  # only registered spectrometers may feed us data
                slot.put_nowait(conn)
            except queue.Full:
                conn.close()


# ---- transport ----------------------------------------------------------------------------
class EthernetTransport:
    """`Transport` over the SCI (TCP client) and MDI (TCP server) sockets.

    One reader thread per socket de-frames streaming messages into one bounded queue of Packets
    (order within a socket is preserved; between SCI and MDI it is not defined by the protocol).
    A reader error is queued behind the data already received and re-raised by read() as
    ConnectionClosedError / ProtocolError (sticky). write() always uses the SCI socket.

    MDI policy: open() does not wait for the device's MDI connection (data flows only after
    START). If a START is written and no MDI connection exists, read() raises MdiTimeoutError once
    `mdi_accept_timeout_s` has passed (or wait_mdi() can be used to check right after open()).
    `framer` is None: partial frames live in the reader threads, so a read timeout never
    leaves a half-received frame behind.
    """

    framer = None
    reserved_sequences = frozenset({HEARTBEAT_MS})

    def __init__(
        self,
        sci,
        listener,
        device_ip,
        *,
        trace=None,
        timeout_ms=3000,
        mdi_accept_timeout_s=3.0,
        queue_size=512,
        drain_quiet_s=0.1,
        drain_max_s=1.0,
    ):
        self.sci, self.listener, self.device_ip = sci, listener, device_ip
        self.drain_quiet_s, self.drain_max_s = (
            drain_quiet_s,
            drain_max_s,
        )  # see discard_measurement_data()
        self.timeout_ms, self.mdi_accept_timeout_s = timeout_ms, mdi_accept_timeout_s
        self.mdi = None
        self.closed = False
        self._stop = threading.Event()
        self._mdi_ready = threading.Event()
        self._mdi_deadline = None
        self._q = queue.Queue(queue_size)
        self._dead = None  # failure already raised by read(); sticky
        self._failure = None  # first failure seen by any thread
        self._lock = threading.RLock()
        self._wlock = threading.Lock()
        self._tlock = threading.Lock()
        self._hb_lock = threading.Lock()
        self._hb_outstanding = 0
        self._hb_stop = threading.Event()
        self._hb_thread = None
        self.trace_file = open(trace, "a", encoding="utf-8") if trace else None
        sci.setblocking(
            False
        )  # reads: select() + non-blocking recv; writes: _sendall() with a deadline
        self._threads = [
            threading.Thread(target=self._sci_loop, name="avantes-sci", daemon=True),
            threading.Thread(target=self._mdi_loop, name="avantes-mdi", daemon=True),
        ]
        for t in self._threads:
            t.start()

    @classmethod
    def open(
        cls,
        host,
        *,
        port=SCI_PORT,
        mdi_port=MDI_PORT,
        mdi_bind="0.0.0.0",
        connect_timeout_s=3.0,
        mdi_accept_timeout_s=3.0,
        trace=None,
        timeout_ms=3000,
        queue_size=512,
        drain_quiet_s=0.1,
        drain_max_s=1.0,
        shared_mdi=False,
    ):
        """Listen on the MDI port first, then connect to the device's SCI port.

        shared_mdi=True uses the process-wide SharedMdiListener for (mdi_bind, mdi_port), so several
        units can be open at once (each connects back to the same port); the unit is registered by
        its resolved IP before the SCI connect, so an immediate connect-back is not lost."""
        if shared_mdi:
            return cls._open_shared(
                host,
                port,
                mdi_port,
                mdi_bind,
                connect_timeout_s,
                dict(
                    trace=trace,
                    timeout_ms=timeout_ms,
                    mdi_accept_timeout_s=mdi_accept_timeout_s,
                    queue_size=queue_size,
                    drain_quiet_s=drain_quiet_s,
                    drain_max_s=drain_max_s,
                ),
            )
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((mdi_bind, mdi_port))
            listener.listen(2)
        except OSError as e:
            listener.close()
            raise MdiListenError(
                f"Cannot listen on MDI port {mdi_port}: {e}", host, mdi_port
            ) from e
        try:
            sci = socket.create_connection(
                (socket.gethostbyname(host), port), connect_timeout_s
            )  # IPv4 only
        except OSError as e:
            listener.close()
            raise ConnectError(f"Cannot connect to {host}:{port} (SCI): {e}", host, port) from e
        try:
            sci.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return cls(
                sci,
                listener,
                sci.getpeername()[0],
                trace=trace,
                timeout_ms=timeout_ms,
                mdi_accept_timeout_s=mdi_accept_timeout_s,
                queue_size=queue_size,
                drain_quiet_s=drain_quiet_s,
                drain_max_s=drain_max_s,
            )
        except BaseException:
            sci.close()
            listener.close()
            raise

    @classmethod
    def _open_shared(cls, host, port, mdi_port, mdi_bind, connect_timeout_s, kwargs):
        listener = SharedMdiListener.acquire(mdi_bind, mdi_port)
        ip = None
        try:
            try:
                ip = socket.gethostbyname(host)  # IPv4 only
            except OSError as e:
                raise ConnectError(f"Cannot resolve {host}: {e}", host, port) from e
            listener.register(ip)
            try:
                sci = socket.create_connection((ip, port), connect_timeout_s)
            except OSError as e:
                raise ConnectError(f"Cannot connect to {host}:{port} (SCI): {e}", host, port) from e
        except BaseException:
            listener.release(ip)
            raise
        try:
            sci.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return cls(sci, listener, ip, **kwargs)
        except BaseException:
            sci.close()
            listener.release(ip)
            raise

    @property
    def shared(self):
        return isinstance(self.listener, SharedMdiListener)

    @property
    def mdi_port(self):
        return self.listener.port if self.shared else self.listener.getsockname()[1]

    @property
    def mdi_connected(self):
        return self._mdi_ready.is_set()

    def wait_mdi(self, timeout_s=None):
        """Wait until the device has connected to the MDI listener; False on timeout or failure."""
        end = None if timeout_s is None else time.monotonic() + timeout_s
        while not self._mdi_ready.wait(0.05):
            if self._failure is not None or self.closed:
                return False
            if end is not None and time.monotonic() >= end:
                return False
        return True

    def log(self, direction, data):
        if self.trace_file:
            with self._tlock:
                if not self.trace_file.closed:
                    self.trace_file.write(
                        json.dumps(
                            {
                                "monotonic_ns": time.monotonic_ns(),
                                "direction": direction,
                                "hex": bytes(data).hex(),
                            }
                        )
                        + "\n"
                    )
                    self.trace_file.flush()

    # -- reader threads --
    def _put(self, item):
        while not self._stop.is_set():
            try:
                self._q.put(item, timeout=0.1)
                return True
            except queue.Full:
                pass
        return False

    def _fail(self, exc):
        with self._lock:
            if self._stop.is_set() or self._failure is not None:
                return
            self._failure = exc
        self._put(exc)

    def _deliver(self, p):
        if p.type == 0x20 and p.sequence == HEARTBEAT_MS and p.command in (0xC7, 0x00):
            with self._hb_lock:
                if self._hb_outstanding > 0:
                    self._hb_outstanding -= 1
                    return  # response to a keep-alive heartbeat
        self._put(p)

    def _pump(self, sock, name, direction):
        deframer = StreamDeframer()
        try:
            while not self._stop.is_set():
                try:
                    ready = select.select([sock], [], [], 0.2)[0]
                except (OSError, ValueError):
                    if self._stop.is_set():
                        return
                    raise
                if not ready:
                    continue
                try:
                    data = sock.recv(65536)
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError as e:
                    if self._stop.is_set():
                        return
                    raise ConnectionClosedError(
                        f"{name} connection lost: {e}", self.device_ip
                    ) from e
                if not data:
                    if self._stop.is_set():
                        return
                    raise ConnectionClosedError(
                        f"{name} connection closed by the device", self.device_ip
                    )
                deframer.feed(data)
                while (payload := deframer.pop()) is not None:
                    self.log(direction, payload)
                    for p in unwrap(payload):
                        self._deliver(p)
        except BaseException as e:
            self._fail(e)

    def _sci_loop(self):
        self._pump(self.sci, "SCI", "IN-SCI")

    def _accept_shared(self):
        while not self._stop.is_set():
            conn = self.listener.take(self.device_ip, 0.2)
            if conn is not None:
                return conn
        return None

    def _mdi_loop(self):
        try:
            if self.shared:
                conn = self._accept_shared()
                if conn is None:
                    return
                with self._lock:
                    if self._stop.is_set():
                        conn.close()
                        return
                    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    conn.setblocking(False)
                    self.mdi = conn
                self._mdi_ready.set()
                self._pump(conn, "MDI", "IN-MDI")
                return
            while not self._stop.is_set():
                try:
                    ready = select.select([self.listener], [], [], 0.2)[0]
                except (OSError, ValueError):
                    if self._stop.is_set():
                        return
                    raise
                if not ready:
                    continue
                try:
                    conn, addr = self.listener.accept()
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError:
                    if self._stop.is_set():
                        return
                    raise
                if addr[0] != self.device_ip:  # only the spectrometer may feed us data
                    conn.close()
                    continue
                with self._lock:
                    if self._stop.is_set():
                        conn.close()
                        return
                    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    conn.setblocking(False)
                    self.mdi = conn
                self._mdi_ready.set()
                self._pump(conn, "MDI", "IN-MDI")  # one MDI connection; its loss is fatal
                return
        except BaseException as e:
            self._fail(e)

    # -- Transport surface --
    def write(self, data, timeout_ms=None):
        if self.closed:
            raise RuntimeError("Ethernet transport closed")
        if self._failure is not None:
            raise self._failure
        frame = encode_stream(data)
        with self._wlock:
            self.log("OUT", data)
            try:
                self._sendall(frame, (timeout_ms or self.timeout_ms) / 1000)
            except TimeoutError as e:
                raise TransportTimeout("SCI write timed out; delivery uncertain") from e
            except OSError as e:
                raise ConnectionClosedError(f"SCI write failed: {e}", self.device_ip) from e
        if (
            len(data) > 4 and data[0] == 0x20 and data[4] == 0x06 and not self._mdi_ready.is_set()
        ):  # START_MEASUREMENT
            self._mdi_deadline = time.monotonic() + self.mdi_accept_timeout_s

    def _sendall(self, data, timeout_s):
        deadline = time.monotonic() + timeout_s
        view = memoryview(data)
        while view:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([], [self.sci], [], left)[1]:
                raise TimeoutError("send deadline expired")
            try:
                view = view[self.sci.send(view) :]
            except (BlockingIOError, InterruptedError):
                pass

    def read(self, timeout_ms=None):
        if self.closed:
            raise RuntimeError("Ethernet transport closed")
        budget = timeout_ms if timeout_ms is not None else self.timeout_ms
        if budget <= 0:
            raise ValueError("timeout_ms must be positive")
        deadline = time.monotonic() + budget / 1000
        while True:
            if self._dead is not None:
                raise self._dead
            mdi_dl = None if self._mdi_ready.is_set() else self._mdi_deadline
            limit = deadline if mdi_dl is None else min(deadline, mdi_dl)
            try:
                item = self._q.get(timeout=max(0.0, limit - time.monotonic()))
            except queue.Empty:
                now = time.monotonic()
                if mdi_dl is not None and now >= mdi_dl and not self._mdi_ready.is_set():
                    self._mdi_deadline = None  # not sticky: abort()/STOP over SCI must still work
                    raise MdiTimeoutError(
                        f"No MDI connection from {self.device_ip} to port {self.mdi_port} within "
                        f"{self.mdi_accept_timeout_s:g} s after START; check the host firewall (inbound TCP)",
                        self.device_ip,
                        self.mdi_port,
                    )
                if now >= deadline:
                    raise TransportTimeout("Ethernet read deadline expired")
                continue
            if isinstance(item, BaseException):
                self._dead = item
                raise item
            return item

    def _drop_measurement_packets(self):
        """Remove queued unsolicited spectra / statuses; returns how many were dropped."""
        q = self._q
        with q.mutex:
            kept = [i for i in q.queue if not (isinstance(i, Packet) and i.type == 0x21)]
            dropped = len(q.queue) - len(kept)
            q.queue.clear()
            q.queue.extend(kept)
            q.not_full.notify_all()
        return dropped

    def discard_measurement_data(self, quiet_s=None, max_s=None):
        """Drop queued unsolicited packets, including ones still in flight on MDI (SCI and MDI
        are separate TCP streams: spectra can arrive after STOP_RESP). Called after STOP.

        Drains until MDI has been quiet for `quiet_s` (default `drain_quiet_s`, 0.1 s) but at most
        `max_s` (default `drain_max_s`, 1 s): a late spectrum of the previous run must not meet
        the next measurement's configuration. `quiet_s=0` only empties the queue."""
        quiet_s = self.drain_quiet_s if quiet_s is None else quiet_s
        max_s = self.drain_max_s if max_s is None else max_s
        start = last = time.monotonic()
        while True:
            if self._drop_measurement_packets():
                last = time.monotonic()
            now = time.monotonic()
            if (
                not self._mdi_ready.is_set()
                or quiet_s <= 0
                or now - last >= quiet_s
                or now - start >= max_s
            ):
                return
            time.sleep(min(0.005, quiet_s))

    # -- keep-alive (opt-in Ethernet auto-recovery) --
    def start_keepalive(self, interval_s, window, hbi=0):
        """Send a HEARTBEAT (HBCE=0) on SCI every `interval_s` from a background thread, independent
        of the Spectrometer lock. interval_s must be < window/2 so one lost beat is tolerated."""
        if not 0 < interval_s < window / 2:
            raise ValueError("interval_s must be positive and less than window/2")
        self.stop_keepalive()
        stop = threading.Event()
        message = Packet(0x20, HEARTBEAT_MS, 0x47, bytes([0, 0, hbi, window])).encode()

        def beat():
            while not stop.is_set() and not self._stop.is_set():
                try:
                    with self._hb_lock:
                        self._hb_outstanding += 1
                    self.write(message)
                except BaseException as e:
                    with self._hb_lock:
                        self._hb_outstanding -= 1
                    if not stop.is_set() and not self._stop.is_set():
                        self._fail(e)
                    return
                stop.wait(interval_s)

        self._hb_stop = stop
        self._hb_thread = threading.Thread(target=beat, name="avantes-heartbeat", daemon=True)
        self._hb_thread.start()

    def stop_keepalive(self):
        self._hb_stop.set()
        t, self._hb_thread = self._hb_thread, None
        if t is not None and t is not threading.current_thread():
            t.join(2)

    @property
    def keepalive_active(self):
        return self._hb_thread is not None and self._hb_thread.is_alive()

    def close(self):
        with self._lock:
            if self.closed:
                return
            self.closed = True
            self._stop.set()
            own = (self.sci, self.mdi) if self.shared else (self.sci, self.mdi, self.listener)
            socks = [s for s in own if s is not None]
        self.stop_keepalive()
        for s in socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(2)
        if self.shared:
            self.listener.release(self.device_ip)
        with self._tlock:
            if self.trace_file:
                self.trace_file.close()
