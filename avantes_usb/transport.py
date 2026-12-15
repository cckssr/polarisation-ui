"""Portable PyUSB/libusb transport. No vendor DLL or kernel extension required."""

from __future__ import annotations
import ctypes.util
import json
import os
from pathlib import Path
import platform
import threading
import time
from typing import Optional, Protocol, runtime_checkable
import usb.core
import usb.util
import usb.backend.libusb1
from .protocol import Framer, Packet, ProtocolError


class TransportTimeout(TimeoutError):
    pass


@runtime_checkable
class Transport(Protocol):
    """Surface of a byte transport as used by Spectrometer.

    write() sends one encoded packet (raises TransportTimeout / ProtocolError on failure);
    read() returns the next complete Packet or raises TransportTimeout; close() is idempotent.
    An optional `framer` attribute (with a `.buffer`) lets Spectrometer detect partially
    received frames after a read timeout (it uses getattr(transport,'framer',None)).

    EthernetTransport (ethernet.py) strips the 8-byte streaming header (A5 A5 A5 A5, u16 payload
    size, 00 00) and merges the SCI and MDI sockets into one packet stream; its `framer` is None.
    Optional extras used via getattr: `reserved_sequences` (MS values Spectrometer must not use)
    and `discard_measurement_data()` (called after STOP).
    """

    def write(self, data: bytes, timeout_ms: Optional[int] = None) -> None: ...
    def read(self, timeout_ms: Optional[int] = None) -> Packet: ...
    def close(self) -> None: ...


class USBTransport:
    def __init__(self, device, trace=None, timeout_ms=3000):
        self.device = device
        self.timeout_ms = timeout_ms
        self.framer = Framer()
        self.lock = threading.RLock()
        self.closed = False
        self.trace_file = open(trace, "a", encoding="utf-8") if trace else None
        self.claimed = False
        try:
            # Do not reset or re-set an already active configuration.
            try:
                cfg = device.get_active_configuration()
            except usb.core.USBError:
                device.set_configuration(1)
                cfg = device.get_active_configuration()
            if cfg.bConfigurationValue != 1:
                raise ProtocolError("Unexpected USB configuration")
            intf = cfg[(0, 0)]
            eps = {e.bEndpointAddress: e for e in intf}
            for addr in (0x02, 0x86):
                if addr not in eps or usb.util.endpoint_type(eps[addr].bmAttributes) != 2:
                    raise ProtocolError(f"Missing bulk endpoint {addr:#x}")
            self.packet_size = eps[0x86].wMaxPacketSize
            # Both 512-byte USB2 and 1024-byte USB3 packet sizes divide 65536.
            if 65536 % self.packet_size:
                raise ProtocolError("Unexpected IN packet size")
            usb.util.claim_interface(device, 0)
            self.claimed = True
        except BaseException:
            self.close()
            raise

    @staticmethod
    def backend(libusb_path=None):
        path = libusb_path or os.environ.get("AVANTES_LIBUSB")
        if not path:
            path = ctypes.util.find_library("usb-1.0")
        if not path and platform.system() == "Darwin":
            for candidate in [
                "/opt/homebrew/lib/libusb-1.0.dylib",
                "/usr/local/lib/libusb-1.0.dylib",
            ]:
                if Path(candidate).is_file():
                    path = candidate
                    break
        backend = usb.backend.libusb1.get_backend(find_library=(lambda _: path) if path else None)
        if backend is None:
            raise RuntimeError("libusb 1.0 not found; set AVANTES_LIBUSB to its library path")
        return backend

    @classmethod
    def discover(cls, libusb_path=None):
        backend = cls.backend(libusb_path)
        return list(
            usb.core.find(find_all=True, idVendor=0x1992, idProduct=0x0669, backend=backend)
        )

    @classmethod
    def open(cls, *, bus=None, address=None, libusb_path=None, trace=None, timeout_ms=3000):
        devices = cls.discover(libusb_path)
        devices = [
            d
            for d in devices
            if (bus is None or d.bus == bus) and (address is None or d.address == address)
        ]
        if not devices:
            raise RuntimeError("No matching Avantes AS7010 USB device (1992:0669)")
        if len(devices) != 1:
            raise RuntimeError("Multiple AS7010 devices; select by bus and address")
        return cls(devices[0], trace, timeout_ms)

    def log(self, direction, data):
        if self.trace_file:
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

    def write(self, data, timeout_ms=None):
        with self.lock:
            if self.closed:
                raise RuntimeError("USB transport closed")
            self.log("OUT", data)
            try:
                n = self.device.write(0x02, data, timeout=timeout_ms or self.timeout_ms)
            except usb.core.USBTimeoutError as e:
                raise TransportTimeout("USB write timed out") from e
            if n != len(data):
                raise ProtocolError(f"Short USB write {n}/{len(data)}; delivery uncertain")

    def read(self, timeout_ms=None):
        with self.lock:
            if self.closed:
                raise RuntimeError("USB transport closed")
            budget = timeout_ms if timeout_ms is not None else self.timeout_ms
            if budget <= 0:
                raise ValueError("timeout_ms must be positive")
            deadline = time.monotonic() + budget / 1000
            while True:
                p = self.framer.pop()
                if p is not None:
                    return p
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TransportTimeout("USB read deadline expired")
                try:
                    data = bytes(
                        self.device.read(0x86, 65536, timeout=max(1, int(remaining * 1000)))
                    )
                except usb.core.USBTimeoutError as e:
                    raise TransportTimeout(
                        "USB read timed out; trigger/light integration may still be pending"
                    ) from e
                if not data:
                    continue  # tolerate a USB zero-length packet
                self.log("IN", data)
                self.framer.feed(data)

    def close(self):
        with self.lock:
            if self.closed:
                return
            try:
                if self.claimed:
                    usb.util.release_interface(self.device, 0)
            finally:
                self.claimed = False
                usb.util.dispose_resources(self.device)
                self.closed = True
                if self.trace_file:
                    self.trace_file.close()
