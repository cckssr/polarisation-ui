"""Core domain logic layer - pure Python, no Qt/PySide6 dependencies."""

from .exceptions import GoniometerError, IncompatibleFirmwareError

__all__ = [
    "GoniometerError",
    "IncompatibleFirmwareError",
]
