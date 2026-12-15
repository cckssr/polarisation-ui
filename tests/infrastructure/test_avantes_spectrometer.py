"""The Avantes adapter: missing driver, and a full session against the driver's loopback fake.

The driver (``avantes_usb``, from spectrum-ui's ``avantes-driver``) is optional; the session tests
are skipped without it. They use its ``FakeEthernetDevice`` (SCI/MDI on 127.0.0.1), so they
exercise the real driver code path without hardware.
"""

from __future__ import annotations

import builtins

import numpy as np
import pytest

from polarisation_ui.core.exceptions import SpectrometerError
from polarisation_ui.infrastructure.devices import avantes_spectrometer
from polarisation_ui.infrastructure.devices.avantes_spectrometer import AvantesSpectrometer
from polarisation_ui.infrastructure.devices.spectrometer_base import SpectrometerBase


def test_the_adapter_satisfies_the_spectrometer_interface() -> None:
    assert isinstance(AvantesSpectrometer(), SpectrometerBase)


def test_a_missing_driver_is_reported_with_its_own_key(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def no_driver(name: str, *args, **kwargs):
        if name.startswith("avantes_usb"):
            raise ImportError("No module named 'avantes_usb'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(avantes_spectrometer.importlib, "import_module", lambda n: no_driver(n))
    with pytest.raises(SpectrometerError) as info:
        AvantesSpectrometer().list_devices()
    assert info.value.key == "driver_missing"


def test_an_acquisition_without_a_device_is_refused() -> None:
    with pytest.raises(SpectrometerError) as info:
        AvantesSpectrometer().acquire(10.0, 1)
    assert info.value.key == "not_connected"


@pytest.fixture
def fake_unit():
    testing = pytest.importorskip("avantes_usb.testing")
    device = testing.FakeEthernetDevice(serial="7320919SP")
    device.start()
    yield device
    device.stop()


@pytest.fixture
def lan_spectrometer(fake_unit) -> AvantesSpectrometer:
    adapter = AvantesSpectrometer(
        host=fake_unit.host, port=fake_unit.sci_port, mdi_port=fake_unit.mdi_port
    )
    yield adapter
    adapter.disconnect()


def test_the_configured_lan_host_is_the_only_listed_device(lan_spectrometer, fake_unit) -> None:
    assert lan_spectrometer.list_devices() == [fake_unit.host]


def test_a_lan_session_reads_identity_spectra_and_drives_outputs(lan_spectrometer) -> None:
    info = lan_spectrometer.connect()
    assert lan_spectrometer.is_connected()
    assert info.serial == "7320919SP"
    assert info.pixels == 2048
    assert 300 < info.wavelengths_nm[0] < info.wavelengths_nm[-1]
    spectrum = lan_spectrometer.acquire(10.0, 1)
    assert spectrum.counts.shape == (2048,)
    assert spectrum.integration_ms == 10.0
    assert np.array_equal(spectrum.wavelengths_nm, np.asarray(info.wavelengths_nm))
    lan_spectrometer.set_digital_output(0, True)
    assert lan_spectrometer.board_temperature_c() == pytest.approx(29.75)
    lan_spectrometer.disconnect()
    assert not lan_spectrometer.is_connected()
    assert lan_spectrometer.info is None


def test_averaged_spectra_are_divided_by_the_number_of_averages(lan_spectrometer) -> None:
    lan_spectrometer.connect()
    single = lan_spectrometer.acquire(1.0, 1)
    averaged = lan_spectrometer.acquire(1.0, 4)
    assert averaged.averages == 4
    assert averaged.counts.max() < 65536  # sums of 4 scans are divided back
    assert single.counts.max() < 65536
