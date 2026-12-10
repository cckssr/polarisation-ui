"""Student guide in the main window: status-bar step text, framed controls, *Zeigen*."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections.abc import Iterator

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from polarisation_ui.core.guide import ALL_STEPS, STEP_CONNECT, STEP_DARK, GuideStep
from polarisation_ui.infrastructure.config import AppConfig, load_config
from polarisation_ui.infrastructure.modules import ModuleRegistry
from polarisation_ui.pyqt.forms import PYQT_DIR
from polarisation_ui.ui.guide import GuideFrameEffect
from polarisation_ui.ui.profile import profile_roots
from polarisation_ui.ui.widgets.guide_hint import hint_geometry
from polarisation_ui.ui.widgets.tab_registry import TabRegistry
from polarisation_ui.ui.windows.main_window import MainWindow
from tests.ui.conftest import FAST_SIM


def _student_window(qtbot, overrides: dict | None = None) -> MainWindow:
    config = load_config(profile="student", overrides={**FAST_SIM, **(overrides or {})})
    win = MainWindow(config, simulate=True, persist=False)
    qtbot.addWidget(win)
    win.show()
    return win


@pytest.fixture
def student(qtbot) -> Iterator[MainWindow]:
    """A student-profile window on the simulated bench."""
    ModuleRegistry.clear()
    win = _student_window(qtbot)
    yield win
    win.close()
    ModuleRegistry.clear()


def _framed(win: MainWindow) -> set[str]:
    QApplication.processEvents()  # the frames follow a step change one event-loop turn later
    return {
        w.objectName()
        for w in win.findChildren(QWidget)
        if isinstance(w.graphicsEffect(), GuideFrameEffect)
    }


# ---- profiles and the toolbar action ----------------------------------------------------------


def test_the_expert_window_starts_without_the_guide(window: MainWindow) -> None:
    assert not window.ui.actionGuide.isChecked()
    assert not window.guide.enabled
    assert not window.guide.bar.isVisible()
    assert _framed(window) == set()


def test_the_student_window_starts_with_the_first_step(student: MainWindow) -> None:
    cfg, bar = student.config, student.guide.bar
    assert student.ui.actionGuide.isChecked()
    assert bar.isVisible()
    assert bar.ui.valueStep.text() == cfg.text("guide_bar.text_step", number=1, total=9)
    assert bar.ui.valueText.text() == cfg.text("guide_bar.step_connect")
    assert cfg.text("guide_bar.hint_connect").split("„")[0] in bar.ui.valueText.toolTip()
    assert _framed(student) == {"comboPort", "buttonConnect"}
    assert bar.ui.buttonSkip.isHidden()  # connecting is required


def test_the_action_hides_and_shows_the_guide(student: MainWindow) -> None:
    student.ui.actionGuide.setChecked(False)
    assert not student.guide.bar.isVisible()
    assert _framed(student) == set()
    student.ui.actionGuide.setChecked(True)
    assert student.guide.bar.isVisible()
    assert _framed(student) == {"comboPort", "buttonConnect"}


def test_a_status_message_covers_the_bar_only_while_it_lasts(student: MainWindow) -> None:
    student.ui.statusBar.showMessage("x", 0)
    assert not student.guide.bar.isVisible()
    student.ui.statusBar.clearMessage()
    assert student.guide.bar.isVisible()


# ---- progress ---------------------------------------------------------------------------------


def test_the_guide_follows_the_connection_and_the_group(qtbot, student: MainWindow) -> None:
    with qtbot.waitSignal(student.ctx.data.frame_ready, timeout=5000):
        student.ui.arduinoPanel.ui.buttonConnect.click()
    assert _framed(student) == {"comboGroup"}
    student.ui.savePanel.ui.comboGroup.setCurrentIndex(1)
    assert student.guide.controller.step.step_id not in (STEP_CONNECT, "group")


def test_an_optional_step_offers_skip(qtbot, student: MainWindow) -> None:
    with qtbot.waitSignal(student.ctx.data.frame_ready, timeout=5000):
        student.ui.arduinoPanel.ui.buttonConnect.click()
    student.ui.savePanel.ui.comboGroup.setCurrentIndex(1)
    student.ui.detectorPanel.ui.comboPdtiaId.setCurrentIndex(0)
    bar = student.guide.bar
    assert student.guide.controller.step.step_id == STEP_DARK
    assert _framed(student) == {"buttonDarkTare"}
    assert not bar.ui.buttonSkip.isHidden()  # (a status message may cover the bar now)
    bar.ui.buttonSkip.click()
    assert student.guide.controller.step.step_id == "zero"
    assert bar.ui.valueText.text() == student.config.text("guide_bar.step_zero")


def _window_rect(win: MainWindow, widget: QWidget) -> QRect:
    return QRect(widget.mapTo(win, QPoint(0, 0)), widget.size())


def test_show_opens_the_dock_of_the_framed_control(qtbot, student: MainWindow) -> None:
    student.ui.dockControls.hide()
    student.guide.bar.ui.buttonShow.click()
    assert student.ui.dockControls.isVisible()
    qtbot.waitUntil(student.guide.hint.isVisible, timeout=1000)  # once the dock is laid out


def test_the_hint_opens_beside_a_left_dock_towards_the_middle(qtbot, student: MainWindow) -> None:
    hint, ui = student.guide.hint, student.ui
    student.guide.bar.ui.buttonShow.click()
    qtbot.waitUntil(hint.isVisible, timeout=1000)
    assert hint.geometry().left() > _window_rect(student, ui.dockControls).right()
    assert not hint.geometry().intersects(_window_rect(student, ui.dockMeasurement))
    assert hint.ui.valueTitle.text() == student.config.text("guide_bar.step_connect")
    assert hint.ui.valueHint.text() == student.config.text("guide_bar.hint_connect")


def test_the_hint_opens_left_of_the_right_dock(qtbot, student: MainWindow) -> None:
    with qtbot.waitSignal(student.ctx.data.frame_ready, timeout=5000):
        student.ui.arduinoPanel.ui.buttonConnect.click()
    hint = student.guide.hint
    student.guide.bar.ui.buttonShow.click()  # the group selector in the right dock
    qtbot.waitUntil(hint.isVisible, timeout=1000)
    assert hint.geometry().right() < _window_rect(student, student.ui.dockMeasurement).left()


def test_the_hint_has_an_opaque_background(qtbot, student: MainWindow) -> None:
    hint = student.guide.hint
    student.guide.bar.ui.buttonShow.click()
    qtbot.waitUntil(hint.isVisible, timeout=1000)
    image = hint.grab().toImage()
    inside = image.pixelColor(image.width() // 2, image.height() - 6)
    assert inside.alpha() == 255
    assert inside == hint.palette().color(QPalette.ColorRole.Base)


def test_the_hint_closes_at_the_next_click_and_on_a_new_step(qtbot, student: MainWindow) -> None:
    hint = student.guide.hint
    student.guide.bar.ui.buttonShow.click()
    qtbot.waitUntil(hint.isVisible, timeout=1000)
    QTest.mouseClick(student.ui.tabWidget, Qt.MouseButton.LeftButton)
    assert not hint.isVisible()
    student.guide.bar.ui.buttonShow.click()
    qtbot.waitUntil(hint.isVisible, timeout=1000)
    with qtbot.waitSignal(student.ctx.data.frame_ready, timeout=5000):
        student.ctx.connection.connect_port(student.ctx.simulation.port)
    assert not hint.isVisible()


def test_hint_geometry_opens_towards_the_centre_and_stays_inside() -> None:
    area = QRect(0, 0, 1000, 600)
    left_column, right_column = QRect(0, 0, 200, 600), QRect(800, 0, 200, 600)
    target = QRect(20, 100, 150, 30)
    assert hint_geometry(target, left_column, (300, 80), area) == QRect(208, 74, 300, 80)
    target = QRect(820, 100, 150, 30)
    assert hint_geometry(target, right_column, (300, 80), area).right() == 800 - 8 - 1
    low = QRect(20, 590, 150, 10)
    assert hint_geometry(low, left_column, (300, 80), area).bottom() <= 600 - 4


def test_a_disabled_control_is_not_framed_when_an_enabled_one_is(student: MainWindow) -> None:
    from polarisation_ui.ui.guide import GuideHighlighter

    button = student.ui.measurementPanel.ui.buttonStart
    assert not button.isEnabled()
    highlighter = GuideHighlighter(2)
    highlighter.set_widgets([button])
    effect = button.graphicsEffect()
    assert isinstance(effect, GuideFrameEffect)
    active = button.palette().color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
    assert effect._color == active  # not the grey of the disabled group
    highlighter.clear()


def test_a_control_hidden_by_the_profile_is_not_framed(qtbot) -> None:
    ModuleRegistry.clear()
    hidden = {"profiles": {"student": {"hidden_widgets": {"arduino_panel": ["comboPort"]}}}}
    win = _student_window(qtbot, hidden)
    try:
        assert win.ui.arduinoPanel.ui.comboPort.isHidden()
        assert _framed(win) == {"buttonConnect"}
    finally:
        win.close()
        ModuleRegistry.clear()


def test_tab_texts_override_the_generic_record_text(student: MainWindow) -> None:
    guide, cfg = student.guide, student.config
    malus = GuideStep("record", 7, 9, False, "malus")
    other = GuideStep("record", 7, 9, False, "unknown_tab")
    assert guide._text("step", malus) == cfg.text("guide_bar.step_record_malus")
    assert guide._text("step", other) == cfg.text("guide_bar.step_record")
    assert "malus.buttonAdd" in guide.target_names(malus)


# ---- configuration ----------------------------------------------------------------------------


def _all_target_entries(config: AppConfig) -> list[str]:
    entries = [e for names in config.get("guide.targets").values() for e in names]
    entries += [e for names in config.get("guide.tab_targets").values() for e in names]
    return entries


def _tab_form_names(tab_id: str) -> set[str]:
    path = PYQT_DIR / f"{tab_id}_tab.ui"
    return {el.get("name", "") for el in ET.parse(path).getroot().iter("widget")}


def test_every_guide_target_names_an_existing_control(window: MainWindow) -> None:
    roots = profile_roots(window)
    tab_ids = {cls.tab_id for cls in TabRegistry.all()}
    for entry in _all_target_entries(window.config):
        root_name, _, name = entry.partition(".")
        if root_name in roots:
            assert roots[root_name].findChild(QWidget, name) is not None, entry
        else:  # a tab the simulated window does not build (it waits for a device)
            assert root_name in tab_ids, entry
            assert name in _tab_form_names(root_name), entry


def test_every_step_and_tab_has_a_text_and_a_hint(config: AppConfig) -> None:
    strings = config.section("ui")["guide_bar"]
    for step_id in ALL_STEPS:
        assert isinstance(strings.get(f"step_{step_id}"), str), step_id
        assert isinstance(strings.get(f"hint_{step_id}"), str), step_id
        assert isinstance(config.get(f"guide.targets.{step_id}"), list), step_id
    for tab_id in config.get("guide.tab_targets"):
        assert isinstance(strings.get(f"step_record_{tab_id}"), str), tab_id
        assert isinstance(strings.get(f"hint_record_{tab_id}"), str), tab_id


def test_only_the_student_profile_turns_the_guide_on() -> None:
    raw = json.loads((PYQT_DIR.parent / "config.json").read_text(encoding="utf-8"))
    assert raw["guide"]["enabled"] is False
    assert load_config(profile="student").get("guide.enabled") is True
    assert load_config(profile="expert").get("guide.enabled") is False
