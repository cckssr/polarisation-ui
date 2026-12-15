"""AS7010 AvaSpec protocol (Avantes 020388 rev 7-02), independent of USB."""

from __future__ import annotations
from dataclasses import dataclass
import math
import struct

ERRORS = {
    0: "UNKNOWN",
    1: "INVALID_PARM",
    2: "INVALID_PASSWORD",
    3: "INVALID_CMD",
    4: "INVALID_SIZE",
    5: "MEAS_PENDING",
    6: "INVALID_PIXEL_RANGE",
    7: "INVALID_INTEGRATION_TIME",
    8: "NOT_SUPPORTED",
    9: "INVALID_COMBINATION",
    10: "NO_BUFFER_AVAIL",
    11: "NO_SPECTRA_AVAIL",
    12: "INVALID_STATE",
    14: "INVALID_CONFIGURATION",
    15: "USB_CONN_NOT_AVAILABLE",
    16: "INTERNAL_READ",
    17: "INTERNAL_WRITE",
}


class ProtocolError(RuntimeError):
    pass


class DeviceError(ProtocolError):
    def __init__(self, code, command):
        self.code, self.command = code, command
        super().__init__(f"Command 0x{command:02x}: {ERRORS.get(code, 'RESERVED')} (0x{code:02x})")


def integer(name, value, low, high):
    if not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer in [{low}, {high}]")
    return value


def exact(data, size, name):
    if len(data) != size:
        raise ProtocolError(f"{name}: expected {size} bytes, received {len(data)}")
    return data


@dataclass(frozen=True)
class Packet:
    type: int
    sequence: int
    command: int
    parameters: bytes = b""
    command_sequence: int = 0

    def encode(self):
        if self.type not in (0x20, 0x21):
            raise ValueError("Invalid message type")
        for name, value in [
            ("sequence", self.sequence),
            ("command", self.command),
            ("command_sequence", self.command_sequence),
        ]:
            integer(name, value, 0, 255)
        if len(self.parameters) > 65533:
            raise ValueError("Payload too large")
        return (
            struct.pack(
                "<BBHBB",
                self.type,
                self.sequence,
                len(self.parameters) + 2,
                self.command,
                self.command_sequence,
            )
            + self.parameters
        )


class Framer:
    """Accept fragmented/coalesced frames and optional firmware four-byte padding.

    Only zero bytes up to the preceding frame's alignment boundary are skipped.
    Never search arbitrary data for a header: corruption must be visible.
    """

    def __init__(self):
        self.buffer = bytearray()
        self.padding_due = 0

    def feed(self, data):
        self.buffer.extend(data)

    def pop(self):
        while self.padding_due and self.buffer and self.buffer[0] == 0:
            del self.buffer[0]
            self.padding_due -= 1
        if self.buffer:
            self.padding_due = 0  # unpadded next frame
        if not self.buffer:
            return None
        if self.buffer[0] not in (0x20, 0x21):
            raise ProtocolError("Invalid frame type")
        if len(self.buffer) < 4:
            return None
        typ, seq, length = struct.unpack_from("<BBH", self.buffer)
        if length < 2:
            raise ProtocolError("ML must include CID and CSEQ")
        total = length + 4
        if len(self.buffer) < total:
            return None
        cid, cseq = self.buffer[4:6]
        p = Packet(typ, seq, cid, bytes(self.buffer[6:total]), cseq)
        del self.buffer[:total]
        self.padding_due = (-total) % 4
        if cseq:
            raise ProtocolError("Unsupported nonzero CSEQ")
        return p


@dataclass(frozen=True)
class MeasurementConfig:
    start_pixel: int = 0
    stop_pixel: int = 2047
    integration_ms: float = 10.0
    integration_delay: int = 0
    averages: int = 1
    dynamic_dark: int = 0
    dark_forget_percent: int = 0
    smooth_pixels: int = 0
    smooth_model: int = 0
    saturation_detection: int = 0
    trigger_mode: int = 0
    trigger_source: int = 0
    trigger_type: int = 0
    strobe_count: int = 0
    laser_delay: int = 0
    laser_width: int = 0
    laser_wavelength_nm: float = 0.0
    store_to_ram: int = 0

    def encode(self, pixels=2048):
        integer("start_pixel", self.start_pixel, 0, pixels - 1)
        integer("stop_pixel", self.stop_pixel, self.start_pixel, pixels - 1)
        # Model-specific limits; generic AS7010 limits are not appropriate here.
        if not math.isfinite(self.integration_ms) or not 0.009 <= self.integration_ms <= 59000:
            raise ValueError("ULS2048CL-EVO integration_ms must be 0.009..59000")
        for name, lo, hi in [
            ("integration_delay", 0, 0xFFFFFFFF),
            ("averages", 1, 0xFFFFFFFF),
            ("dynamic_dark", 0, 1),
            ("dark_forget_percent", 0, 100),
            ("smooth_pixels", 0, 2048),
            ("smooth_model", 0, 0),
            ("saturation_detection", 0, 2),
            ("trigger_mode", 0, 2),
            ("trigger_source", 0, 1),
            ("trigger_type", 0, 1),
            ("strobe_count", 0, 65535),
            ("laser_delay", 0, 0xFFFFFFFF),
            ("laser_width", 0, 65535),
            ("store_to_ram", 0, 65535),
        ]:
            integer(name, getattr(self, name), lo, hi)
        if self.smooth_pixels and 2 * self.smooth_pixels >= self.stop_pixel - self.start_pixel + 1:
            raise ValueError("smooth_pixels must be less than half the pixel range")
        if not math.isfinite(self.laser_wavelength_nm):
            raise ValueError("Invalid laser wavelength")
        b = bytearray(41)
        struct.pack_into(
            "<HHfII",
            b,
            0,
            self.start_pixel,
            self.stop_pixel,
            self.integration_ms,
            self.integration_delay,
            self.averages,
        )
        struct.pack_into(
            "<BBHBBBBB",
            b,
            16,
            self.dynamic_dark,
            self.dark_forget_percent,
            self.smooth_pixels,
            self.smooth_model,
            self.saturation_detection,
            self.trigger_mode,
            self.trigger_source,
            self.trigger_type,
        )
        struct.pack_into(
            "<HIIfH",
            b,
            25,
            self.strobe_count,
            self.laser_delay,
            self.laser_width,
            self.laser_wavelength_nm,
            self.store_to_ram,
        )
        return bytes(b)


@dataclass(frozen=True)
class DeviceConfiguration:
    raw: bytes

    def __post_init__(self):
        exact(self.raw, 63484, "device configuration rev 0x0101")
        if self.length != len(self.raw):
            raise ProtocolError("Configuration length mismatch")
        if self.version != 0x0101:
            raise ProtocolError(f"Unsupported configuration version {self.version:#x}")
        if self.sensor != 0x16 or self.pixels != 2048:
            raise ProtocolError("High-level driver supports S11639 / 2048 pixels only")
        if not all(math.isfinite(v) for v in self.wavelength_coefficients):
            raise ProtocolError("Nonfinite wavelength calibration")

    @property
    def length(self):
        return struct.unpack_from("<H", self.raw)[0]

    @property
    def version(self):
        return struct.unpack_from("<H", self.raw, 2)[0]

    @property
    def user_id(self):
        return self.raw[4:68].split(b"\0")[0].decode("ascii", errors="replace")

    @property
    def sensor(self):
        return self.raw[68]

    @property
    def pixels(self):
        return struct.unpack_from("<H", self.raw, 69)[0]

    @property
    def wavelength_coefficients(self):
        return struct.unpack_from("<5f", self.raw, 71)

    # DetectorType starts at blob offset 68; see report section 9.
    @property
    def nonlinearity_enabled(self):
        return bool(self.raw[68 + 23])

    @property
    def nonlinearity_coefficients(self):
        return struct.unpack_from("<8d", self.raw, 68 + 24)

    @property
    def nonlinearity_limits(self):
        return struct.unpack_from("<2d", self.raw, 68 + 88)

    @property
    def gain(self):
        return struct.unpack_from("<2f", self.raw, 68 + 104)

    @property
    def offset(self):
        return struct.unpack_from("<2f", self.raw, 68 + 116)

    @property
    def external_offset(self):
        return struct.unpack_from("<f", self.raw, 68 + 124)[0]

    @property
    def defective_pixels(self):
        """Stored defective pixel numbers; values >= pixel count are unused markers."""
        return tuple(v for v in struct.unpack_from("<30H", self.raw, 68 + 128) if v < self.pixels)

    @property
    def smoothing_pixels(self):
        return struct.unpack_from("<H", self.raw, 16652)[0]

    @property
    def smoothing_model(self):
        return self.raw[16652 + 2]

    @property
    def network_settings(self):
        """NetworkSettingsType at 49652. Address bytes are in stored (network) order."""
        b = self.raw[49652 : 49652 + 16]
        dotted = lambda x: ".".join(str(v) for v in x)
        return {
            "ip": dotted(b[0:4]),
            "netmask": dotted(b[4:8]),
            "gateway": dotted(b[8:12]),
            "dhcp": bool(b[12]),
            "tcp_port": struct.unpack_from("<H", b, 13)[0],
            "link_status": b[15],
        }

    def with_wavelength_coefficients(self, coefficients):
        """Return a copy with only the five float32 wavelength coefficients (bytes 71..90) replaced."""
        try:
            c = tuple(coefficients)
        except TypeError:
            raise ValueError("coefficients must be a sequence of 5 floats") from None
        if len(c) != 5:
            raise ValueError("Exactly 5 wavelength coefficients required")
        packed = bytearray(20)
        for i, v in enumerate(c):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ValueError("Coefficients must be real numbers")
            try:
                v = float(v)
                struct.pack_into("<f", packed, 4 * i, v)
            except OverflowError:
                raise ValueError(f"Coefficient {i} is not representable as float32") from None
            if not math.isfinite(v):
                raise ValueError(f"Coefficient {i} is not finite")
        stored = struct.unpack("<5f", packed)  # validate what the device will actually hold
        wl = [0.0] * self.pixels
        for p in range(self.pixels):
            r = 0.0
            for k in reversed(stored):
                r = r * p + k
            wl[p] = r
        if not all(math.isfinite(w) for w in wl) or not all(b > a for a, b in zip(wl, wl[1:])):
            raise ValueError(
                "Wavelength polynomial must be finite and strictly increasing over all pixels"
            )
        raw = bytearray(self.raw)
        raw[71:91] = packed
        return DeviceConfiguration(bytes(raw))

    def wavelength(self, pixel):
        integer("pixel", pixel, 0, self.pixels - 1)
        result = 0.0
        for c in reversed(self.wavelength_coefficients):
            result = result * pixel + c
        return result

    def wavelengths(self, start=0, stop=None):
        if stop is None:
            stop = self.pixels - 1
        integer("start", start, 0, self.pixels - 1)
        integer("stop", stop, start, self.pixels - 1)
        return tuple(self.wavelength(i) for i in range(start, stop + 1))


@dataclass(frozen=True)
class Spectrum:
    timestamp_ticks: int
    averages: int
    raw_counts: tuple[int, ...]
    start_pixel: int

    @property
    def timestamp_seconds(self):
        return self.timestamp_ticks * 1e-5

    @property
    def counts(self):
        return tuple(v / self.averages for v in self.raw_counts)

    @property
    def saturation_lower_bound(self):
        """Conservative indicator only: summed averages can hide individual saturation."""
        return tuple(v >= 65535 * self.averages for v in self.raw_counts)


@dataclass(frozen=True)
class StoredReady:
    scans: int
    averaged: bool


@dataclass(frozen=True)
class DynamicStatus:
    capacity: int
    available: int
    flags: int

    @property
    def stopped(self):
        return bool(self.flags & 1)

    @property
    def fifo_overflow(self):
        return bool(self.flags & 2)

    @property
    def internal_error(self):
        return bool(self.flags & 4)


def parse_event(packet, config):
    p = packet.parameters
    if packet.command in (0xB0, 0xB1, 0x87, 0x88):
        avg = packet.command in (0xB1, 0x88)
        n = config.stop_pixel - config.start_pixel + 1  # S11639 has no dark pixels
        exact(p, (6 if avg else 4) + n * (4 if avg else 2), "spectrum")
        ts = struct.unpack_from("<I", p)[0]
        ac = struct.unpack_from("<H", p, 4)[0] if avg else 1
        if ac == 0:
            raise ProtocolError("Zero actual averaging count")
        if avg != (config.averages > 1):
            raise ProtocolError("Unexpected averaging mode")
        values = struct.unpack_from("<" + str(n) + ("I" if avg else "H"), p, 6 if avg else 4)
        return Spectrum(ts, ac, values, config.start_pixel)
    if packet.command in (0xB2, 0xB3):
        exact(p, 4, "STR status")
        return StoredReady(struct.unpack("<I", p)[0], packet.command == 0xB3)
    if packet.command == 0xB4:
        expected = (config.stop_pixel - config.start_pixel + 1) * (
            4 if config.averages > 1 else 2
        ) + (6 if config.averages > 1 else 4)
        exact(p, expected, "DSTR status")
        if len(p) < 12:
            raise ProtocolError("DSTR status requires at least 4 raw / 2 averaged pixels")
        cap, used, flags = struct.unpack_from("<III", p)
        if flags & ~7 or used > cap:
            raise ProtocolError("Invalid DSTR status")
        return DynamicStatus(cap, used, flags)
    raise ProtocolError(f"Unknown measurement command {packet.command:#x}")


def parse_versions(p):
    exact(p, 12, "versions")
    build, minor, major = struct.unpack_from("<HBB", p)
    return {
        "firmware": f"{major}.{minor}.{build}",
        "fpga": ".".join(str(v) for v in reversed(p[4:8])),
        "hardware": ".".join(str(v) for v in reversed(p[8:12])),
    }


def parse_ident(p):
    exact(p, 86, "ident")
    return {
        **parse_versions(p[:12]),
        "serial": p[12:21].decode("ascii"),
        "user_id": p[21:85].split(b"\0")[0].decode("ascii", errors="replace"),
    }
