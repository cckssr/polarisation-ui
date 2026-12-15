"""Avantes AvaSpec (AS7010, e.g. ULS2048CL-EVO) adapter on the pure-Python ``avantes_usb`` driver.

The driver is the independent PyUSB implementation developed in the sibling project spectrum-ui
(``spectrum-ui/avantes-driver``, distribution ``avantes-as7010-usb``). It is an optional
dependency: it is imported only when a spectrometer is listed or connected, and a missing driver
is reported as ``SpectrometerError("driver_missing")`` instead of breaking the application.

USB is the default transport; with a configured ``host`` the unit is opened over Ethernet
(not hardware-validated in the driver). AvaSoft or spectrum-ui must not hold the device at the
same time.
"""

from __future__ import annotations

import importlib
import threading
import time
from types import ModuleType
from typing import Any

import numpy as np

from polarisation_ui.core.exceptions import SpectrometerError
from polarisation_ui.core.spectrometer import SpectrometerInfo, Spectrum
from polarisation_ui.infrastructure.logging import Debug

_DRIVER = "avantes_usb"
_MODEL = "AvaSpec AS7010"


def _load_driver() -> ModuleType:
    try:
        return importlib.import_module(_DRIVER)
    except ImportError as exc:
        raise SpectrometerError("driver_missing", error=exc) from exc


class AvantesSpectrometer:
    """Avantes adapter implementing ``spectrometer_base.SpectrometerBase``."""

    def __init__(
        self,
        host: str = "",
        port: int = 4500,
        mdi_port: int = 2400,
        libusb_path: str = "",
        timeout_ms: int = 3000,
    ) -> None:
        """Store the transport options; nothing is opened yet.

        ``host``: open over Ethernet at this address instead of USB (empty: USB).
        ``libusb_path``: native libusb library to use (empty: the driver's search).
        """
        self._host = host.strip()
        self._port = port
        self._mdi_port = mdi_port
        self._libusb_path = libusb_path or None
        self._timeout_ms = timeout_ms
        self._lock = threading.RLock()
        self._spec: Any = None
        self._info: SpectrometerInfo | None = None

    # ---- discovery and connection -----------------------------------------------------------
    def list_devices(self) -> list[str]:
        """Serial numbers of the connected USB units, or the configured LAN host."""
        if self._host:
            return [self._host]
        drv = _load_driver()
        serials: list[str] = []
        try:
            devices = drv.USBTransport.discover(self._libusb_path)
        except Exception as exc:  # no libusb backend, permission problems, ...
            raise SpectrometerError("usb_unavailable", error=exc) from exc
        for device in devices:
            spec = None
            try:
                spec = drv.Spectrometer(drv.USBTransport(device, None, self._timeout_ms))
                serials.append(str(spec.ident()["serial"]).strip())
            except Exception as exc:  # claimed by another program: skip, but say why
                Debug.warning(f"Avantes unit on bus {getattr(device, 'bus', '?')} skipped: {exc}")
            finally:
                if spec is not None:
                    self._safe_close(spec)
        return serials

    def connect(self, device: str | None = None) -> SpectrometerInfo:
        """Open the unit with serial ``device`` (None: the only one), or the LAN host."""
        with self._lock:
            if self._spec is not None:
                self.disconnect()
            drv = _load_driver()
            try:
                if self._host:
                    spec = drv.Spectrometer.open_ethernet(
                        self._host, port=self._port, mdi_port=self._mdi_port
                    )
                else:
                    kwargs: dict[str, Any] = {"timeout_ms": self._timeout_ms}
                    if device:
                        kwargs["serial"] = device
                    if self._libusb_path:
                        kwargs["libusb_path"] = self._libusb_path
                    spec = drv.Spectrometer.open(**kwargs)
            except Exception as exc:
                raise SpectrometerError("open_failed", error=exc) from exc
            try:
                ident = spec.ident()
                config = spec.configuration or spec.read_configuration()
                wavelengths = tuple(float(w) for w in config.wavelengths())
            except Exception as exc:
                self._safe_close(spec)
                raise SpectrometerError("open_failed", error=exc) from exc
            self._spec = spec
            self._info = SpectrometerInfo(
                serial=str(ident.get("serial", "")).strip(),
                model=_MODEL,
                firmware=str(ident.get("firmware", "")),
                wavelengths_nm=wavelengths,
            )
            Debug.info(f"Spectrometer {self._info.serial} opened ({self._info.pixels} px)")
            return self._info

    def disconnect(self) -> None:
        """Close the device (stops a running acquisition first)."""
        with self._lock:
            spec, self._spec, self._info = self._spec, None, None
        if spec is not None:
            self._safe_close(spec)
            Debug.info("Spectrometer closed")

    def is_connected(self) -> bool:
        """True while a device is open."""
        return self._spec is not None

    @property
    def info(self) -> SpectrometerInfo | None:
        """Identity of the open device."""
        return self._info

    # ---- acquisition and I/O --------------------------------------------------------------
    def acquire(self, integration_ms: float, averages: int) -> Spectrum:
        """Take one averaged spectrum over every pixel."""
        with self._lock:
            spec, info = self._require_open()
            drv = _load_driver()
            config = drv.MeasurementConfig(
                start_pixel=0,
                stop_pixel=info.pixels - 1,
                integration_ms=float(integration_ms),
                averages=int(averages),
            )
            try:
                scan = spec.acquire(config)[0]
            except Exception as exc:
                self._recover(spec)
                raise SpectrometerError("acquisition_failed", error=exc) from exc
        return Spectrum(
            wavelengths_nm=np.asarray(info.wavelengths_nm, dtype=float),
            counts=np.asarray(scan.counts, dtype=float),
            integration_ms=float(integration_ms),
            averages=int(averages),
            timestamp_s=time.time(),
        )

    def set_digital_output(self, port: int, state: bool) -> None:
        """Drive digital output ``port`` (0-based, DO1 = 0)."""
        with self._lock:
            spec, _ = self._require_open()
            try:
                spec.set_digital_output(int(port), int(bool(state)))
            except Exception as exc:
                raise SpectrometerError("digital_output_failed", port=port + 1, error=exc) from exc

    def board_temperature_c(self) -> float:
        """Board temperature in degrees Celsius."""
        with self._lock:
            spec, _ = self._require_open()
            try:
                return float(spec.board_temperature())
            except Exception as exc:
                raise SpectrometerError("acquisition_failed", error=exc) from exc

    # ---- helpers --------------------------------------------------------------------------
    def _require_open(self) -> tuple[Any, SpectrometerInfo]:
        if self._spec is None or self._info is None:
            raise SpectrometerError("not_connected")
        return self._spec, self._info

    @staticmethod
    def _recover(spec: Any) -> None:
        """Bring a desynchronised session back (STOP and discard), if the driver can."""
        if getattr(spec, "desynchronized", False):
            try:
                spec.abort()
            except Exception as exc:
                Debug.warning(f"Spectrometer abort after a failed acquisition failed: {exc}")

    @staticmethod
    def _safe_close(spec: Any) -> None:
        try:
            spec.close()
        except Exception as exc:
            Debug.warning(f"Closing the spectrometer failed: {exc}")
