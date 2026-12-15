"""Interface of the spectrometer adapters (the Avantes driver and the simulation mock)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from polarisation_ui.core.spectrometer import SpectrometerInfo, Spectrum


@runtime_checkable
class SpectrometerBase(Protocol):
    """A spectrometer that takes one averaged spectrum at a time.

    Methods may be called from worker threads, but only from one thread at a time (the
    controller runs at most one acquisition job). Failures raise
    :class:`~polarisation_ui.core.exceptions.SpectrometerError`.
    """

    def list_devices(self) -> list[str]:
        """Identifiers (serial numbers, or the configured LAN host) of the reachable units."""
        ...

    def connect(self, device: str | None = None) -> SpectrometerInfo:
        """Open ``device`` (None: the only reachable unit) and return its identity."""
        ...

    def disconnect(self) -> None:
        """Close the device; harmless when it is not open."""
        ...

    def is_connected(self) -> bool:
        """True while a device is open."""
        ...

    @property
    def info(self) -> SpectrometerInfo | None:
        """Identity of the open device (None when closed)."""
        ...

    def acquire(self, integration_ms: float, averages: int) -> Spectrum:
        """Take one spectrum (``averages`` scans averaged by the device), blocking."""
        ...

    def set_digital_output(self, port: int, state: bool) -> None:
        """Drive digital output ``port`` (0-based; switches the light source or a shutter)."""
        ...

    def board_temperature_c(self) -> float:
        """Board temperature in degrees Celsius."""
        ...
