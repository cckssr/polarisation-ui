"""Domain-specific exceptions for goniometer control system.

These exceptions represent business logic errors and should only
be raised and handled in the core layer.
"""


class GoniometerError(Exception):
    """Base exception for goniometer-related errors."""

    pass


class IncompatibleFirmwareError(GoniometerError):
    """Raised when firmware version is incompatible with the Python client (requires >= 2.0.0)."""

    pass


class ActuatorError(Exception):
    """Base for failures of any intensity actuator (KDC101 polariser, ND stepper).

    Lets sweep workers handle "the thing that varies beam intensity failed"
    without knowing which concrete device they are driving.
    """

    pass


class KDC101Error(ActuatorError):
    """Raised when KDC101 motor controller communication fails."""

    pass


class KDC101TimeoutError(KDC101Error):
    """Raised when a KDC101 move or home operation times out."""

    pass


class NDStageError(ActuatorError):
    """Raised when the ND-filter stepper controller (ESP32 + DRV8825) fails."""

    pass


class NDStageTimeoutError(NDStageError):
    """Raised when an ND-stage move or home operation times out."""

    pass


class JournalExportError(Exception):
    """Raised when a session journal cannot be exported (read or write failed)."""

    pass


class PM400Error(Exception):
    """Raised when PM400 power meter communication fails."""

    pass


class SpectrometerError(Exception):
    """Raised when the spectrometer (or its acquisition job) fails.

    ``key`` names the German text under ``messages.spectrometer`` and ``fmt`` holds its format
    arguments, so the UI shows a translated message while logs keep the plain key.
    """

    def __init__(self, key: str, **fmt: object) -> None:
        """Store the message key and its format arguments."""
        self.key = key
        self.fmt = fmt
        detail = ", ".join(f"{k}={v}" for k, v in fmt.items())
        super().__init__(f"{key}: {detail}" if detail else key)
