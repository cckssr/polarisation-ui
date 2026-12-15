"""Dual AS5048A Encoder + ADS1220 ADC interface via SCPI 2.0.0.

SCPI 2.0.0 command subset used by this client:

    *IDN?                               Identification (version check on connect)
    *RST / *CLS                         Reset / clear errors
    MEAS:ENC:ANGL? A|B|BOTH             One-shot encoder angle (degrees)
    MEAS:ENC:MAGN? A|B|BOTH             One-shot encoder magnitude (raw 14-bit)
    MEAS:ADC:VOLT? [CH]                 One-shot ADC voltage (V)
    MEAS:ADC:TEMP?                      Internal temperature (°C)
    CONF:ENC:ZERO A|B|BOTH              Set zero position
    CONF:ENC:ERR  A|B|BOTH              Clear encoder error flag
    CONF:ADC:GAIN 1|2|4|8|16|32|64|128 ADS1220 PGA gain
    CONF:ADC:MUX  <ch>                  Input mux channel
    CONF:ADC:RATE <sps>                 ADC sample rate
    CONF:ADC:MODE NORM|TURBO            ADC operating mode
    CONF:ADC:FIR  OFF|50|60|BOTH        FIR filter
    CONF:ADC:VREF INT|EXT|AVDD          Reference source
    CONF:ADC:TEMP ON|OFF                Enable temperature channel
    CONF:PDTIA:GAIN <stage>             PD-TIA discrete gain stage
    CONF:PDTIA:GAIN?                    Query current stage + GPIO bit pattern
    CONF:PDTIA:ID <id>                  Store the PD-TIA device id in flash (fw >= 2.2.0)
    CONF:PDTIA:ID?                      Query the stored id, quoted ("" for none)
    CONF:SRC <src>[,<src>...]           Streaming source set (e.g. ENC:BOTH,ADC,DIAG)
    CONF:RATE <hz>                      Streaming rate
    INIT:CONT ON|OFF                    Arm / disarm streaming
    ABOR                                Stop streaming
    DIAG:ENC? A|B|BOTH                  AS5048A diagnostics
    SYST:ERR?                           Error queue
    SYST:VERS?                          Firmware version string

Firmware < 2.0.0 is rejected with IncompatibleFirmwareError.

Architecture: pure Python — no PySide6, no serial imports beyond pyserial.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal

import serial

from polarisation_ui.core.exceptions import IncompatibleFirmwareError
from polarisation_ui.infrastructure.logging import Debug
from polarisation_ui.infrastructure.serial_device import SerialDevice


class EncoderID(Enum):
    """Identifier for encoders; used in commands and responses."""

    A = "A"
    B = "B"


class StreamSource(str, Enum):
    """Streaming source tokens for use with start_stream()."""

    ENC_A = "ENC:A"
    ENC_BOTH = "ENC:BOTH"
    ADC = "ADC"
    DIAG = "DIAG"


@dataclass
class EncoderValue:
    """Represents a single encoder reading with optional raw magnitude."""

    encoder_id: EncoderID
    angle_deg: float
    angle_raw: int | None = None

    def __repr__(self) -> str:
        """Return a compact debug representation, e.g. 'EncoderValue(A, 45.0°)'."""
        raw_str = f", raw={self.angle_raw}" if self.angle_raw is not None else ""
        return f"EncoderValue({self.encoder_id.value}, {self.angle_deg}°{raw_str})"


@dataclass
class DualEncoderValue:
    """Raw paired-angle response from the firmware (device layer).

    Carries the raw `angle_a` / `angle_b` field names exactly as the firmware
    returns them, before the device manager maps them to the semantic
    `sample_angle` / `detector_angle` names in ``DualEncoderReading``.
    Not the same type as ``polarisation_ui.core.models.DualEncoderReading``.
    """

    angle_a: float
    angle_b: float

    def __repr__(self) -> str:
        """Return a compact debug representation, e.g. 'DualEncoderValue(A=45.0°, B=90.0°)'."""
        return f"DualEncoderValue(A={self.angle_a}°, B={self.angle_b}°)"


@dataclass
class DesiredState:
    """Snapshot of CONF:ADC:* and CONF:PDTIA:* settings.

    Stored by GoniometerDeviceManager and reapplied automatically after every
    successful reconnect so the Arduino config is never lost across a USB drop.
    """

    adc_gain: int = 1
    adc_mux: str = "DIFF01"
    adc_rate: int = 20
    adc_mode: str = "NORM"
    adc_fir: str = "OFF"
    adc_vref: str = "EXT"
    adc_temp: bool = False
    # Firmware-native PD-TIA stage (0-based); None until the host has set one, so
    # stage 0 is reapplied like any other stage instead of being taken for "unset".
    pdtia_gain: int | None = None
    # Union of all currently-visible tabs' required_sources (see PlotTabBase).
    # Configures which sources the firmware would include in DATA:FRAME lines
    # if streaming is later armed via INIT:CONT; never arms streaming itself.
    stream_sources: frozenset[str] = frozenset()

    def as_config_snapshot(self) -> dict:
        """Return a dict suitable for the SessionJournal config header."""
        return {
            "adc_gain": self.adc_gain,
            "adc_mux": self.adc_mux,
            "adc_rate": self.adc_rate,
            "adc_mode": self.adc_mode,
            "adc_fir": self.adc_fir,
            "adc_vref": self.adc_vref,
            "adc_temp": self.adc_temp,
            "pdtia_gain": "" if self.pdtia_gain is None else self.pdtia_gain,
            "stream_sources": ",".join(sorted(self.stream_sources)),
        }


# Firmware that keeps the PD-TIA device id in its flash (CONF:PDTIA:ID).
PDTIA_ID_MIN_FIRMWARE = (2, 2)
# What CONF:PDTIA:ID accepts; the firmware upper-cases the parameter first.
PDTIA_ID_PATTERN = re.compile(r"[A-Z0-9_-]{1,16}")


# ── ADC client facet ──────────────────────────────────────────────────────────
class ADCClient:
    """ADC sub-interface of DualEncoderArduino.

    Exposes CONF:ADC:*, CONF:PDTIA:*, MEAS:ADC:* commands as typed methods.
    Accessed via the parent's `.adc` attribute::

        dev.adc.configure(gain=8)
        voltage = dev.adc.read_voltage()
    """

    def __init__(self, parent: DualEncoderArduino) -> None:
        """Bind this facet to the owning DualEncoderArduino for command dispatch."""
        self._dev = parent

    def configure(
        self,
        gain: int = 1,
        mux: str = "DIFF01",
        rate: int = 20,
        mode: str = "NORM",
        fir: str = "OFF",
        vref: str = "EXT",
        temp: bool = False,
    ) -> bool:
        """Send a batch of CONF:ADC:* commands; returns True if all succeeded."""
        cmds = [
            f"CONF:ADC:GAIN {gain}",
            f"CONF:ADC:MUX {mux}",
            f"CONF:ADC:RATE {rate}",
            f"CONF:ADC:MODE {mode}",
            f"CONF:ADC:FIR {fir}",
            f"CONF:ADC:VREF {vref}",
            f"CONF:ADC:TEMP {'ON' if temp else 'OFF'}",
        ]
        return all(self._dev._send_command_no_response(c) for c in cmds)

    def set_gain(self, gain: int) -> bool:
        """Set ADS1220 PGA gain (1,2,4,8,16,32,64,128)."""
        return self._dev._send_command_no_response(f"CONF:ADC:GAIN {gain}")

    def set_pdtia_gain(self, stage: int) -> bool:
        """Set PD-TIA discrete gain stage (integer; mapped to GPIO pattern in firmware)."""
        return self._dev._send_command_no_response(f"CONF:PDTIA:GAIN {stage}")

    def get_pdtia_gain(self) -> dict[str, Any] | None:
        """Query current PD-TIA stage; returns {'stage': int, 'pattern': str} or None."""
        if not self._dev._device.send_command("CONF:PDTIA:GAIN?", add_newline=True):
            return None
        raw = self._dev._device.read_value(timeout=self._dev.timeout, return_type="str")
        if not raw:
            return None
        try:
            parts = raw.strip().split(",", 1)
            stage = int(parts[0])
            pattern = parts[1].strip() if len(parts) > 1 else "0b0000"
            return {"stage": stage, "pattern": pattern}
        except (ValueError, IndexError) as e:
            Debug.error(f"Failed to parse CONF:PDTIA:GAIN? response: '{raw}' ({e})")
            return None

    @property
    def supports_pdtia_id(self) -> bool:
        """True when the firmware keeps a PD-TIA device id in its flash (>= 2.2.0)."""
        return self._dev.firmware_at_least(PDTIA_ID_MIN_FIRMWARE)

    def get_pdtia_id(self) -> str | None:
        """CONF:PDTIA:ID? — the stored PD-TIA id ("" for none); None if unsupported or unread."""
        if not self.supports_pdtia_id:
            return None
        if not self._dev._device.send_command("CONF:PDTIA:ID?", add_newline=True):
            return None
        raw = self._dev._device.read_value(timeout=self._dev.timeout, return_type="str")
        if raw is None:
            return None
        text = str(raw).strip()
        if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
            Debug.error(f"Unexpected CONF:PDTIA:ID? response: '{raw}'")
            return None
        return text[1:-1]

    def set_pdtia_id(self, device_id: str) -> bool:
        """CONF:PDTIA:ID — store ``device_id`` in the Arduino's flash.

        Returns True only when reading the id back confirms the write, because the
        command itself has no response. Ids are stored upper-case.
        """
        if not self.supports_pdtia_id:
            return False
        wanted = device_id.upper()
        if not PDTIA_ID_PATTERN.fullmatch(wanted):
            Debug.error(f"PD-TIA id '{device_id}' cannot be stored (A-Z 0-9 - _, 1-16 chars)")
            return False
        if not self._dev._send_command_no_response(f"CONF:PDTIA:ID {wanted}"):
            return False
        return self.get_pdtia_id() == wanted

    def read_voltage(self) -> float | None:
        """One-shot ADC voltage read via MEAS:ADC:VOLT?; returns volts or None.

        The firmware reads from whatever input is currently selected by
        CONF:ADC:MUX — the command takes no channel argument.
        """
        cmd = "MEAS:ADC:VOLT?"
        if not self._dev._device.send_command(cmd, add_newline=True):
            Debug.error(f"Failed to send: {cmd}")
            return None
        response = self._dev._device.read_value(timeout=self._dev.timeout, return_type="str")
        if not response:
            Debug.error("No response for MEAS:ADC:VOLT?")
            return None
        try:
            return float(response.strip())
        except ValueError:
            Debug.error(f"Failed to parse ADC voltage: '{response}'")
            return None


# ── Main device class ─────────────────────────────────────────────────────────


class DualEncoderArduino:
    """High-level SCPI 2.0.0 interface for dual AS5048A encoders + ADS1220 ADC.

    Raises IncompatibleFirmwareError on connect() when the firmware reports
    a version older than 2.0.0.

    Attributes:
        adc: ADCClient — sub-interface for all ADC / PD-TIA operations.
    """

    DEFAULT_TIMEOUT = 1.0
    DEFAULT_POLL_INTERVAL_MS = 50

    def __init__(
        self,
        port: str,
        baudrate: int = 115200,
        timeout: float = DEFAULT_TIMEOUT,
        encoder_b_present: bool = True,
    ) -> None:
        """Configure the serial connection parameters; connect() opens the port."""
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.encoder_b_present = encoder_b_present

        self._device = SerialDevice(port, baudrate, timeout)
        self.adc = ADCClient(self)
        self._firmware_version: str = "unknown"

    @property
    def firmware_version(self) -> str:
        """Firmware version string reported by *IDN? at connect(), or 'unknown'."""
        return self._firmware_version

    def firmware_at_least(self, version: tuple[int, int]) -> bool:
        """True when the connected firmware's (major, minor) is at least ``version``."""
        try:
            major, minor, *_rest = self._firmware_version.split(".")
            return (int(major), int(minor)) >= version
        except ValueError:
            return False

    # ── Connection ────────────────────────────────────────────────────────────

    def connect(self) -> bool:
        """Connect and verify firmware version.

        Raises:
            IncompatibleFirmwareError: if firmware < 2.0.0.

        Returns:
            True on success, False on serial error.
        """
        try:
            self._device.reconnect()
            if not self._device.connected:
                return False
            idn = self.query_idn()
            if not idn:
                raise IncompatibleFirmwareError(
                    "No response to *IDN? — cannot verify firmware version. "
                    "Please flash firmware >= 2.0.0."
                )
            self._check_firmware_version(idn)
            self._firmware_version = self._parse_version(idn)
            # Apply required ADC configuration: gain=1, external vref (2.5 V), temp off.
            self.adc.configure(gain=1, vref="EXT", temp=False)
            Debug.info(f"DualEncoderArduino connected to {self.port}")
            return True
        except IncompatibleFirmwareError:
            self._device.close()
            raise
        except serial.SerialException as e:
            Debug.error(f"Failed to connect to encoder Arduino: {e}")
            return False

    def disconnect(self) -> None:
        """Close the serial connection."""
        self._device.close()
        Debug.info(f"DualEncoderArduino disconnected from {self.port}")

    def is_connected(self) -> bool:
        """Return whether the serial connection is currently open."""
        return self._device.connected and self._device.serial is not None

    # ── Encoder reads ─────────────────────────────────────────────────────────

    def read_angle(
        self, target: EncoderID | Literal["BOTH"]
    ) -> EncoderValue | DualEncoderValue | None:
        """MEAS:ENC:ANGL? A|B|BOTH → EncoderValue or DualEncoderValue."""
        if target == "BOTH":
            if not self.encoder_b_present:
                Debug.warning("Encoder B not present")
                return None
            cmd = "MEAS:ENC:ANGL? BOTH"
            if not self._device.send_command(cmd, add_newline=True):
                Debug.error(f"Failed to send: {cmd}")
                return None
            response = self._device.read_value(timeout=self.timeout, return_type="str")
            if not response:
                Debug.error("No response for MEAS:ENC:ANGL? BOTH")
                self._query_and_log_error()
                return None
            return self._parse_both_response(response)
        else:
            if target == EncoderID.B and not self.encoder_b_present:
                Debug.warning("Encoder B not available")
                return None
            cmd = f"MEAS:ENC:ANGL? {target.value}"
            if not self._device.send_command(cmd, add_newline=True):
                Debug.error(f"Failed to send: {cmd}")
                return None
            response = self._device.read_value(timeout=self.timeout, return_type="str")
            if not response:
                Debug.error(f"No response from encoder {target.value}")
                self._query_and_log_error()
                return None
            return self._parse_single_response(response, target)

    def read_magnitude(self, encoder_id: EncoderID) -> int | None:
        """MEAS:ENC:MAGN? A|B → raw 14-bit magnitude or None."""
        if encoder_id == EncoderID.B and not self.encoder_b_present:
            Debug.warning("Encoder B not available")
            return None

        cmd = f"MEAS:ENC:MAGN? {encoder_id.value}"
        if not self._device.send_command(cmd, add_newline=True):
            Debug.error(f"Failed to send: {cmd}")
            return None

        response = self._device.read_value(timeout=self.timeout, return_type="str")
        if not response:
            Debug.error(f"No response for {cmd}")
            return None

        try:
            return int(response.strip())
        except ValueError as e:
            Debug.error(f"Failed to parse magnitude: '{response}' ({e})")
            return None

    # ── Continuous streaming ──────────────────────────────────────────────────

    def start_stream(self, sources: list[StreamSource]) -> bool:
        """Configure CONF:SRC and arm streaming with INIT:CONT ON."""
        if not sources:
            Debug.error("start_stream requires at least one source")
            return False
        if any(s in (StreamSource.ENC_BOTH, StreamSource.DIAG) for s in sources):
            if not self.encoder_b_present:
                Debug.warning("Encoder B not present")
                return False
        src_str = ",".join(s.value for s in sources)
        return self._send_command_no_response(
            f"CONF:SRC {src_str}"
        ) and self._send_command_no_response("INIT:CONT ON")

    def set_stream_sources(self, sources: set[str]) -> bool:
        """CONF:SRC <sources> — configure without arming streaming.

        Unlike start_stream(), this never sends INIT:CONT, so it is safe to
        call at any time (e.g. whenever the set of visible experiment tabs
        changes) without emitting unread DATA:FRAME lines that would corrupt
        the next one-shot MEAS:*/CONF:*? response.
        """
        src_str = ",".join(sorted(sources))
        cmd = f"CONF:SRC {src_str}" if src_str else "CONF:SRC"
        return self._send_command_no_response(cmd)

    def abort(self) -> bool:
        """ABOR — stop streaming."""
        return self._send_command_no_response("ABOR")

    # ── Zero / error-flag ─────────────────────────────────────────────────────

    def zero(self, target: EncoderID | Literal["BOTH"]) -> bool:
        """CONF:ENC:ZERO A|B|BOTH — set current position as zero."""
        tgt = "BOTH" if target == "BOTH" else target.value
        if tgt in ("B", "BOTH") and not self.encoder_b_present:
            Debug.warning("Encoder B not present")
            return False
        return self._send_command_no_response(f"CONF:ENC:ZERO {tgt}")

    def clear_error(self, target: EncoderID | Literal["BOTH"]) -> bool:
        """CONF:ENC:ERR A|B|BOTH — clear encoder error flag."""
        tgt = "BOTH" if target == "BOTH" else target.value
        if tgt in ("B", "BOTH") and not self.encoder_b_present:
            Debug.warning("Encoder B not present")
            return False
        return self._send_command_no_response(f"CONF:ENC:ERR {tgt}")

    # ── Poll rate ─────────────────────────────────────────────────────────────

    def set_poll_interval(self, interval_ms: int) -> bool:
        """Set the streaming poll interval.

        Converts milliseconds to Hz and sends CONF:RATE.  Valid range: 1–9999 ms.
        """
        if interval_ms < 1 or interval_ms > 9999:
            Debug.error(f"Invalid poll interval: {interval_ms} ms")
            return False
        hz = max(1, round(1000 / interval_ms))
        return self._send_command_no_response(f"CONF:RATE {hz}")

    # ── Diagnostics ───────────────────────────────────────────────────────────

    def query_diagnostics(
        self, target: EncoderID | Literal["BOTH"]
    ) -> dict[str, Any] | tuple[dict[str, Any] | None, dict[str, Any] | None] | None:
        """DIAG:ENC? A|B|BOTH — single round-trip for diagnostics.

        Returns a dict for A or B, or a (diag_a, diag_b) tuple for BOTH.
        """
        if target == "BOTH":
            cmd = "DIAG:ENC? BOTH"
            if not self._device.send_command(cmd, add_newline=True):
                Debug.error(f"Failed to send: {cmd}")
                return None, None
            response = self._device.read_value(timeout=self.timeout, return_type="str")
            if not response:
                Debug.error("No response for DIAG:ENC? BOTH")
                return None, None
            # Response: compHA=N,compLA=N,cofA=N,ocfA=N,agcA=N,compHB=N,...,agcB=N
            try:
                kv = self._parse_kv(response)
                diag_a: dict[str, Any] = {
                    "compHigh": bool(int(kv.get("compHA", "0"))),
                    "compLow": bool(int(kv.get("compLA", "0"))),
                    "cof": bool(int(kv.get("cofA", "0"))),
                    "ocf": bool(int(kv.get("ocfA", "0"))),
                    "agc": int(kv.get("agcA", "0")),
                }
                if "agcB" in kv:
                    diag_b: dict[str, Any] | None = {
                        "compHigh": bool(int(kv.get("compHB", "0"))),
                        "compLow": bool(int(kv.get("compLB", "0"))),
                        "cof": bool(int(kv.get("cofB", "0"))),
                        "ocf": bool(int(kv.get("ocfB", "0"))),
                        "agc": int(kv.get("agcB", "0")),
                    }
                else:
                    diag_b = None
                return diag_a, diag_b
            except (ValueError, KeyError) as e:
                Debug.error(f"Failed to parse DIAG:ENC? BOTH: '{response}' ({e})")
                return None, None
        else:
            if target == EncoderID.B and not self.encoder_b_present:
                Debug.warning("Encoder B not present")
                return None
            cmd = f"DIAG:ENC? {target.value}"
            if not self._device.send_command(cmd, add_newline=True):
                Debug.error(f"Failed to send: {cmd}")
                return None
            response = self._device.read_value(timeout=self.timeout, return_type="str")
            if not response:
                Debug.error("No response for diagnostics command")
                return None
            return self._parse_diagnostics_response(response, target)

    def query_adc_diagnostics(self) -> dict[str, Any] | None:
        """DIAG:ADC? → dict(reg0-reg3: int, drdy: bool, last_raw: int, absent: bool)."""
        cmd = "DIAG:ADC?"
        if not self._device.send_command(cmd, add_newline=True):
            Debug.error(f"Failed to send: {cmd}")
            return None
        response = self._device.read_value(timeout=self.timeout, return_type="str")
        if not response:
            Debug.error("No response for DIAG:ADC?")
            return None
        if response.strip() == "ABSENT":
            return {"absent": True}
        try:
            kv = self._parse_kv(response)
            return {
                "absent": False,
                "reg0": int(kv.get("reg0", "0x0"), 16),
                "reg1": int(kv.get("reg1", "0x0"), 16),
                "reg2": int(kv.get("reg2", "0x0"), 16),
                "reg3": int(kv.get("reg3", "0x0"), 16),
                "drdy": bool(int(kv.get("drdy", "0"))),
                "last_raw": int(kv.get("last_raw", "0x0"), 16),
            }
        except (ValueError, KeyError) as e:
            Debug.error(f"Failed to parse DIAG:ADC? response: '{response}' ({e})")
            return None

    def query_pdtia_diagnostics(self) -> dict[str, Any] | None:
        """DIAG:PDTIA? → dict(stage: int, pattern: str like '0b1010')."""
        cmd = "DIAG:PDTIA?"
        if not self._device.send_command(cmd, add_newline=True):
            Debug.error(f"Failed to send: {cmd}")
            return None
        response = self._device.read_value(timeout=self.timeout, return_type="str")
        if not response:
            Debug.error("No response for DIAG:PDTIA?")
            return None
        try:
            kv = self._parse_kv(response)
            return {
                "stage": int(kv.get("stage", "0")),
                "pattern": kv.get("pattern", "0b0000"),
            }
        except (ValueError, KeyError) as e:
            Debug.error(f"Failed to parse DIAG:PDTIA? response: '{response}' ({e})")
            return None

    def query_self_test(self) -> list[str] | None:
        """DIAG:SELF? — runs the firmware self-test; one result line per subsystem.

        Unlike every other query in this client, the firmware answers with
        several ``DIAG:SELF <subsystem>,<result>`` lines instead of one —
        (ENC:A, ENC:B or ENC:B,ABSENT, ADC, PDTIA). The exact line count
        depends on whether encoder B is present, so this keeps reading with a
        short timeout after the first line until the stream goes quiet
        instead of assuming a fixed count.
        """
        if not self._device.send_command("DIAG:SELF?", add_newline=True):
            Debug.error("Failed to send: DIAG:SELF?")
            return None
        first = self._device.read_value(timeout=self.timeout, return_type="str")
        if not first:
            Debug.error("No response for DIAG:SELF?")
            return None
        lines = [first]
        while True:
            nxt = self._device.read_value(timeout=0.1, return_type="str")
            if not nxt:
                break
            lines.append(nxt)
        return lines

    def query_adc_config(self) -> dict[str, str]:
        """Query all current ADC config settings via CONF:ADC:*? commands."""
        config: dict[str, str] = {}
        for key, cmd in [
            ("mux", "CONF:ADC:MUX?"),
            ("gain", "CONF:ADC:GAIN?"),
            ("rate", "CONF:ADC:RATE?"),
            ("mode", "CONF:ADC:MODE?"),
            ("fir", "CONF:ADC:FIR?"),
            ("vref", "CONF:ADC:VREF?"),
        ]:
            val = self.send_query(cmd)
            config[key] = val.strip() if val else "–"
        return config

    # ── Misc ──────────────────────────────────────────────────────────────────

    def query_last_error(self) -> str | None:
        """SYST:ERR? — read one entry from the SCPI error queue."""
        if not self._device.send_command("SYST:ERR?", add_newline=True):
            return None
        return self._device.read_value(timeout=self.timeout, return_type="str")

    def query_uptime_ms(self) -> int | None:
        """SYST:UPTIME? — milliseconds since the firmware booted; None if unreadable."""
        if not self._device.send_command("SYST:UPTIME?", add_newline=True):
            return None
        response = self._device.read_value(timeout=self.timeout, return_type="str")
        try:
            return int(str(response).strip())
        except (TypeError, ValueError):
            return None

    def query_idn(self) -> str | None:
        """*IDN? — identification string."""
        if not self._device.send_command("*IDN?", add_newline=True):
            return None
        return self._device.read_value(timeout=self.timeout, return_type="str")

    def reset(self) -> bool:
        """*RST — reset firmware to defaults."""
        return self._send_command_no_response("*RST")

    def send_query(self, command: str) -> str | None:
        """Send an arbitrary SCPI command and return the response (debug terminal use)."""
        if not self._device.send_command(command, add_newline=True):
            Debug.error(f"Failed to send raw query: {command}")
            return None
        return self._device.read_value(timeout=self.timeout, return_type="str")

    def send_control_command(self, command: str) -> bool:
        """Send a non-query SCPI command that produces no response (debug terminal use).

        Thin public wrapper around ``_send_command_no_response`` so callers outside
        this class do not have to access a private method.
        """
        return self._send_command_no_response(command)

    def reapply_desired_state(self, state: DesiredState) -> bool:
        """Reapply a DesiredState snapshot after reconnect.

        Called by GoniometerDeviceManager immediately after a successful
        reconnect so the Arduino retains the last-known CONF:ADC:* / PDTIA
        settings without requiring the user to reconfigure.
        """
        ok = self.adc.configure(
            gain=state.adc_gain,
            mux=state.adc_mux,
            rate=state.adc_rate,
            mode=state.adc_mode,
            fir=state.adc_fir,
            vref=state.adc_vref,
            temp=state.adc_temp,
        )
        if state.pdtia_gain is not None:
            ok = self.adc.set_pdtia_gain(state.pdtia_gain) and ok
        if state.stream_sources:
            ok = self.set_stream_sources(set(state.stream_sources)) and ok
        Debug.info(f"DesiredState reapplied (ok={ok}): {state}")
        return ok

    # ── Internal helpers ──────────────────────────────────────────────────────

    @staticmethod
    def _parse_kv(response: str) -> dict[str, str]:
        """Parse a comma-separated ``k=v`` response into a dict.

        Shared by every diagnostics/config query that uses this token format
        (DIAG:ENC?, DIAG:ADC?, DIAG:PDTIA?, DATA:FRAME). Tokens without ``=``
        are ignored rather than raising, since some responses append bare
        flags in that format.
        """
        result: dict[str, str] = {}
        for token in response.strip().split(","):
            if "=" in token:
                k, _, v = token.partition("=")
                result[k.strip()] = v.strip()
        return result

    @staticmethod
    def _parse_version(idn: str) -> str:
        """Extract the version field from an IDN string, or 'unknown'."""
        parts = idn.strip().split(",")
        return parts[3].strip() if len(parts) >= 4 else "unknown"

    def _check_firmware_version(self, idn: str) -> None:
        """Raise IncompatibleFirmwareError if firmware version is < 2.0.0.

        Also rejects unknown or non-semver version strings, which indicate a
        garbled *IDN? response or a pre-2.0 device that doesn't report a version.
        """
        version = self._parse_version(idn)
        if version == "unknown":
            raise IncompatibleFirmwareError(
                "Could not parse firmware version from *IDN? response. "
                "Please flash firmware >= 2.0.0."
            )
        try:
            major, minor, *_rest = version.split(".")
            if (int(major), int(minor)) < (2, 0):
                raise IncompatibleFirmwareError(
                    f"Firmware {version} is incompatible; requires >= 2.0.0. "
                    "Please flash the latest firmware."
                )
        except ValueError as exc:
            raise IncompatibleFirmwareError(
                f"Non-semver firmware version string '{version}'; "
                "cannot confirm compatibility. Please flash firmware >= 2.0.0."
            ) from exc

    def _query_and_log_error(self) -> None:
        self._device.flush_input_buffer()
        error = self.query_last_error()
        if error is None:
            Debug.error("SYST:ERR? query failed (no response)")
        elif error.startswith("0,"):
            Debug.debug(f"SYST:ERR? → {error} (no device error)")
        else:
            Debug.error(f"SYST:ERR? → {error}")

    def _send_command_no_response(self, command: str) -> bool:
        if not self._device.send_command(command, add_newline=True):
            Debug.error(f"Failed to send command: {command}")
            return False
        Debug.debug(f"Command sent: {command}")
        return True

    @staticmethod
    def _parse_data_frame(line: str) -> dict[str, str]:
        """Parse a DATA:FRAME key=value line from the streaming mode.

        Known keys: seq, tsMs, angA, angB, adcV, adcT, pdGain,
                    agcA, agcB, dstatA, dstatB (when CONF:SRC includes DIAG),
                    stat.
        dstatX bits: 3=compHigh, 2=compLow, 1=cof, 0=ocf.
        Unknown keys are preserved — forward-compatible with future firmware.
        """
        if not line.startswith("DATA:FRAME "):
            return {}
        return DualEncoderArduino._parse_kv(line[len("DATA:FRAME ") :])

    def _parse_single_response(self, response: str, encoder_id: EncoderID) -> EncoderValue | None:
        try:
            angle_deg = float(response.strip())
            Debug.debug(f"Encoder {encoder_id.value}: {angle_deg}°")
            return EncoderValue(encoder_id, angle_deg)
        except ValueError as e:
            Debug.error(f"Failed to parse encoder response: '{response}' ({e})")
            return None

    def _parse_both_response(self, response: str) -> DualEncoderValue | None:
        try:
            parts = response.strip().split(",")
            if len(parts) < 2:
                Debug.error(f"Invalid dual encoder response: '{response}'")
                return None
            angle_a = float(parts[0])
            angle_b = float(parts[1])
            Debug.debug(f"Both encoders: A={angle_a}°, B={angle_b}°")
            return DualEncoderValue(angle_a, angle_b)
        except (IndexError, ValueError) as e:
            Debug.error(f"Failed to parse dual encoder response: '{response}' ({e})")
            return None

    def _parse_diagnostics_response(
        self, response: str, encoder_id: EncoderID
    ) -> dict[str, Any] | None:
        """DIAG:ENC? → 'compH=N,compL=N,cof=N,ocf=N,agc=N' → typed dict."""
        try:
            kv = self._parse_kv(response)
            if len(kv) < 5:
                Debug.error(f"Invalid diagnostics response: '{response}'")
                return None
            diag: dict[str, Any] = {
                "compHigh": bool(int(kv.get("compH", "0"))),
                "compLow": bool(int(kv.get("compL", "0"))),
                "cof": bool(int(kv.get("cof", "0"))),
                "ocf": bool(int(kv.get("ocf", "0"))),
                "agc": int(kv.get("agc", "0")),
            }
            Debug.debug(f"Diagnostics {encoder_id.value}: {diag}")
            return diag
        except (IndexError, ValueError) as e:
            Debug.error(f"Failed to parse diagnostics: '{response}' ({e})")
            return None
