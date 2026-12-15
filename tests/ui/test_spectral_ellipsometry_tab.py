"""Spectroscopic ellipsometry tab in the simulated main window."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtWidgets import QMessageBox

from polarisation_ui.infrastructure.config import load_config
from polarisation_ui.infrastructure.modules import ModuleRegistry
from polarisation_ui.infrastructure.save_service import save_tab_export
from polarisation_ui.ui.widgets.tabs.spectral_ellipsometry_tab import SpectralEllipsometryTab
from polarisation_ui.ui.windows.main_window import MainWindow
from tests.ui.conftest import FAST_SIM

TAB_ID = "spectral_ellipsometry"


def _tab(window: MainWindow) -> SpectralEllipsometryTab:
    """The tab, enabled by selecting a group like a user has to."""
    if window.ui.savePanel.ui.comboGroup.currentIndex() < 0:
        window.ui.savePanel.ui.comboGroup.setCurrentIndex(0)
    tab = next(t for t in window.tabs.tabs if t.tab_id == TAB_ID)
    assert isinstance(tab, SpectralEllipsometryTab)
    return tab


def _connect_spectrometer(qtbot, window: MainWindow) -> SpectralEllipsometryTab:
    tab = _tab(window)
    ui = tab._ui
    with qtbot.waitSignal(window.ctx.spectrometer.devices_listed, timeout=3000):
        ui.buttonRefreshDevices.click()
    with qtbot.waitSignal(window.ctx.spectrometer.connection_changed, timeout=3000):
        ui.buttonConnect.click()
    qtbot.waitUntil(lambda: not window.ctx.spectrometer.is_busy, timeout=3000)
    return tab


@pytest.fixture
def ready(qtbot, connected: MainWindow) -> MainWindow:
    """Arduino measuring, KDC101 connected, spectrometer connected."""
    connected.ui.kdcPanel.ui.buttonConnect.click()
    assert connected.ctx.kdc.is_connected
    assert connected.ctx.measurement.start()
    tab = _connect_spectrometer(qtbot, connected)
    tab._ui.spinSettleMs.setValue(0)
    tab._ui.spinScanStep.setValue(15.0)
    tab._ui.spinIntegration.setValue(5.0)
    return connected


def _scan(qtbot, window: MainWindow, aoi: float) -> None:
    tab = _tab(window)
    tab._ui.checkAoiFromEncoder.setChecked(False)
    tab._ui.spinAoi.setValue(aoi)
    window.ctx.simulation.spectrometer.set_sample(aoi_deg=aoi)
    with qtbot.waitSignal(window.ctx.spectrometer.scan_finished, timeout=15_000) as blocker:
        assert tab._ui.buttonStartScan.isEnabled(), tab._ui.buttonStartScan.toolTip()
        tab._ui.buttonStartScan.click()
    assert blocker.args == [True]


def test_the_expert_window_has_the_tab(window: MainWindow) -> None:
    assert TAB_ID in {t.tab_id for t in window.tabs.tabs}


def test_the_student_profile_hides_the_tab(qtbot) -> None:
    ModuleRegistry.clear()
    win = MainWindow(
        load_config(overrides=FAST_SIM, profile="student"), simulate=True, persist=False
    )
    qtbot.addWidget(win)
    try:
        assert TAB_ID not in {t.tab_id for t in win.tabs.tabs}
    finally:
        win.close()
        ModuleRegistry.clear()


def test_the_tab_shows_its_german_texts(window: MainWindow) -> None:
    ui = _tab(window)._ui
    assert ui.groupSpectrometer.title() == "Spektrometer"
    assert ui.buttonStartScan.text() == "Scan starten"
    assert ui.comboLightPort.itemText(0) == "keiner (von Hand)"
    assert ui.tableScans.horizontalHeaderItem(0).text() == "AOI (°)"
    assert ui.valueDeviceInfo.text() == "nicht verbunden"


def test_the_scan_is_blocked_with_reasons_until_everything_is_ready(window: MainWindow) -> None:
    button = _tab(window)._ui.buttonStartScan
    assert not button.isEnabled()
    assert "Spektrometer nicht verbunden" in button.toolTip()
    assert "Messung nicht gestartet" in button.toolTip()


def test_connecting_shows_the_device_and_the_live_spectrum(qtbot, window: MainWindow) -> None:
    tab = _connect_spectrometer(qtbot, window)
    assert "SIM0001" in tab._ui.valueDeviceInfo.text()
    with qtbot.waitSignal(window.ctx.spectrometer.spectrum_ready, timeout=3000):
        tab._ui.checkLive.setChecked(True)
    qtbot.waitUntil(lambda: tab._ui.valuePeak.text() != "—", timeout=3000)
    tab._ui.checkLive.setChecked(False)
    assert not window.ctx.spectrometer.is_live


def test_the_simulation_preselects_its_light_output(qtbot, window: MainWindow) -> None:
    ui = _tab(window)._ui
    assert ui.comboLightPort.currentIndex() == 1  # DO1
    assert ui.checkAutoDark.isEnabled()


def test_a_manual_dark_asks_to_block_the_beam(qtbot, window: MainWindow, monkeypatch) -> None:
    tab = _connect_spectrometer(qtbot, window)
    tab._ui.comboLightPort.setCurrentIndex(0)
    asked: list[str] = []

    def answer(*args, **kwargs):
        asked.append(args[2])
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", answer)
    tab._ui.buttonTakeDark.click()
    assert asked and "blockieren" in asked[0]
    assert window.ctx.spectrometer.dark is None


def test_auto_integration_updates_the_integration_field(qtbot, ready: MainWindow) -> None:
    ui = _tab(ready)._ui
    ui.spinIntegration.setValue(0.5)
    with qtbot.waitSignal(ready.ctx.spectrometer.settings_changed, timeout=10_000) as blocker:
        ui.buttonAutoIntegration.click()
    assert ui.spinIntegration.value() == pytest.approx(blocker.args[0], abs=1e-3)
    qtbot.waitUntil(lambda: not ready.ctx.spectrometer.is_busy, timeout=5000)
    assert ui.valueDarkStatus.text().startswith("gültig")


def test_a_scan_adds_a_row_and_gives_the_psi_delta_of_the_sample(qtbot, ready: MainWindow) -> None:
    _scan(qtbot, ready, 70.0)
    tab = _tab(ready)
    assert tab._ui.tableScans.rowCount() == 1
    assert len(tab.get_saved_points()) == 1
    result = tab.get_saved_points()[0].evaluate((450.0, 700.0), 1)
    mock = ready.ctx.simulation.spectrometer
    inside = (mock.wavelengths_nm >= 450.0) & (mock.wavelengths_nm <= 700.0)
    error = np.abs(result.psi_deg - mock.psi_deg[inside])
    # Where Delta crosses 180 deg the modulation nears 1 and noisy pixels are marked invalid (NaN).
    valid = np.isfinite(error)
    assert valid.mean() > 0.8
    # Shot noise grows towards the weak red end of the LED spectrum.
    assert np.median(error[valid]) < 0.2
    assert error[valid].max() < 2.0
    assert tab._ui.psiDeltaPlot.series_count() == 1
    assert tab._ui.nkPlot.series_count() == 1


def test_scans_at_two_angles_fit_the_simulated_film(qtbot, ready: MainWindow) -> None:
    _scan(qtbot, ready, 65.0)
    _scan(qtbot, ready, 75.0)
    tab = _tab(ready)
    ui = tab._ui
    ui.spinDMax.setValue(400.0)
    ui.buttonFitModel.click()
    qtbot.waitUntil(lambda: tab._model is not None, timeout=20_000)
    assert tab._model.thickness_nm == pytest.approx(120.0, abs=5.0)
    assert "nm" in ui.valueThickness.text()
    assert ui.psiDeltaPlot.series_count() == 4  # two scans + two model curves


def test_the_export_writes_results_and_raw_spectra(qtbot, ready: MainWindow, tmp_path: Path):
    _scan(qtbot, ready, 70.0)
    export = _tab(ready).build_export()
    assert export.columns[:3] == ["scan", "aoi_deg", "wavelength_nm"]
    assert export.rows and export.rows[0][1] == "70.0000"
    columns, rows = export.sidecars["spectra"]
    assert len(columns) == 10 + 2048
    kinds = [row[2] for row in rows]
    assert (
        kinds.count("dark") >= 1 and kinds.count("signal") == 12
    )  # 0..170 deg in about 15 deg steps
    assert export.metadata["delta_sign_ambiguous"] is True
    path = tmp_path / "messung_spectral_ellipsometry_A.csv"
    save_tab_export(
        path, export, group_letter="A", suffix="", power_cal_meta={}, saved_at=datetime.now()
    )
    assert (tmp_path / "messung_spectral_ellipsometry_A_spectra.csv").exists()


def test_deleting_scans_updates_the_table(qtbot, ready: MainWindow) -> None:
    _scan(qtbot, ready, 70.0)
    ui = _tab(ready)._ui
    ui.buttonDeleteLast.click()
    assert ui.tableScans.rowCount() == 0
    assert not ui.buttonClear.isEnabled()


def test_stopping_the_measurement_aborts_a_running_scan(qtbot, ready: MainWindow) -> None:
    tab = _tab(ready)
    tab._ui.checkAoiFromEncoder.setChecked(False)
    ready.ctx.simulation.spectrometer.acquire_delay_scale = 4.0
    with qtbot.waitSignal(ready.ctx.spectrometer.scan_finished, timeout=15_000) as blocker:
        tab._ui.buttonStartScan.click()
        ready.ctx.measurement.stop()
    assert blocker.args == [False]
    assert tab._ui.tableScans.rowCount() == 0


def test_a_material_file_becomes_the_substrate(window: MainWindow, tmp_path: Path) -> None:
    path = tmp_path / "si.txt"
    path.write_text("wavelength_nm,n,k\n400,5.57,0.39\n800,3.69,0.006\n", encoding="utf-8")
    tab = _tab(window)
    assert tab.load_substrate_file(path)
    assert tab._ui.comboSubstrate.currentIndex() == 1
    assert tab._ui.valueSubstrateFile.text() == "si.txt"
    assert not tab.load_substrate_file(tmp_path / "missing.txt")
