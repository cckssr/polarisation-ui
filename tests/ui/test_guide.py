"""Student guide in the main window: the guide panel, framed controls, *Zeigen*."""

from __future__ import annotations

import html
import json
import xml.etree.ElementTree as ET
from collections.abc import Iterator

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from polarisation_ui.core.guide import (
    ALL_STEPS,
    EXPERIMENT_ISSUES,
    GENERAL_ISSUES,
    STEP_CONNECT,
    STEP_DARK,
    STEP_DONE,
    STEP_EXPERIMENT,
    STEP_ZERO,
    ExperimentPlan,
    GuideStep,
)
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


def _connect(qtbot, win: MainWindow) -> None:
    with qtbot.waitSignal(win.ctx.data.frame_ready, timeout=5000):
        win.ui.arduinoPanel.ui.buttonConnect.click()
    win.ctx.data.calibration_voltage_updated.emit(
        0.1
    )  # the simulated detector may sit in saturation


def test_the_expert_window_starts_without_the_guide(window: MainWindow) -> None:
    assert not window.ui.actionGuide.isChecked()
    assert not window.guide.enabled
    assert window.ui.guidePanel.isHidden()
    assert _framed(window) == set()


def test_the_student_window_starts_with_the_first_step(student: MainWindow) -> None:
    cfg, panel = student.config, student.ui.guidePanel
    tab_id = student.guide.controller.tab_id
    total = len(student.guide.controller.plan().steps())
    assert student.ui.actionGuide.isChecked()
    assert panel.isVisible()
    title = cfg.get(f"ui.tabs.{tab_id}")
    progress = cfg.text("guide_panel.text_progress", experiment=title, number=1, total=total)
    assert panel.ui.valueProgress.text() == progress
    assert panel.ui.valueTitle.text() == cfg.text("guide_panel.step_connect")
    assert panel.ui.valueHint.text() == cfg.text("guide_panel.hint_connect")
    next_step = cfg.text("guide_panel.short_group")
    assert panel.ui.valueNext.text() == cfg.text("guide_panel.text_next", name=next_step)
    assert _framed(student) == {"comboPort", "buttonConnect"}
    assert panel.ui.buttonSkip.isHidden()  # connecting is required
    assert panel.ui.valueIssues.isHidden()


def test_the_guide_sits_at_the_top_of_the_right_dock(student: MainWindow) -> None:
    layout = student.ui.contentMeasurementLayout
    assert layout.itemAt(0).widget() is student.ui.guidePanel


def test_the_action_hides_and_shows_the_guide(student: MainWindow) -> None:
    student.ui.actionGuide.setChecked(False)
    assert not student.ui.guidePanel.isVisible()
    assert _framed(student) == set()
    student.ui.actionGuide.setChecked(True)
    assert student.ui.guidePanel.isVisible()
    assert _framed(student) == {"comboPort", "buttonConnect"}


def test_a_status_message_leaves_the_guide_visible(student: MainWindow) -> None:
    student.ui.statusBar.showMessage("x", 0)
    assert student.ui.guidePanel.isVisible()


def test_the_overview_button_folds_the_checklist(student: MainWindow) -> None:
    ui = student.ui.guidePanel.ui
    assert ui.frameOverview.isHidden()  # guide.overview_expanded is false
    ui.buttonOverview.click()
    assert ui.frameOverview.isVisible()
    marks = student.config.text("guide_panel.text_mark_current")
    assert marks in ui.valueSteps.text()
    assert student.config.text("guide_panel.short_connect") in ui.valueSteps.text()


# ---- progress ---------------------------------------------------------------------------------


def test_the_guide_follows_the_connection_the_group_and_the_experiment(
    qtbot, student: MainWindow
) -> None:
    _connect(qtbot, student)
    assert _framed(student) == {"comboGroup"}
    student.ui.savePanel.ui.comboGroup.setCurrentIndex(1)
    assert student.guide.controller.step.step_id == STEP_EXPERIMENT
    framed = _framed(student) - {"buttonGain1", "buttonGainAuto"}  # the simulator may saturate
    assert framed == {"qt_tabwidget_tabbar"}  # the tab widget stands for its bar
    student.ui.tabWidget.tabBarClicked.emit(0)
    assert student.guide.controller.step.step_id not in (STEP_CONNECT, "group", STEP_EXPERIMENT)


def test_an_optional_step_offers_skip(qtbot, student: MainWindow) -> None:
    _connect(qtbot, student)
    student.ui.savePanel.ui.comboGroup.setCurrentIndex(1)
    panel, cfg = student.ui.guidePanel, student.config
    tab_id = student.guide.controller.tab_id
    keep = cfg.text("guide_panel.text_confirm_experiment", experiment=cfg.get(f"ui.tabs.{tab_id}"))
    assert panel.ui.buttonSkip.text() == keep
    panel.ui.buttonSkip.click()  # keep the active experiment
    student.ui.detectorPanel.ui.comboPdtiaId.setCurrentIndex(0)
    assert student.guide.controller.step.step_id == STEP_DARK
    assert _framed(student) == {"buttonDarkTare"}
    assert panel.ui.buttonSkip.text() == cfg.text("guide_panel.buttonSkip")
    assert not panel.ui.buttonSkip.isHidden()
    panel.ui.buttonSkip.click()
    step = student.guide.controller.step
    assert panel.ui.valueTitle.text() == student.guide.step_text("step", step)


def test_a_problem_is_shown_and_its_controls_are_framed(qtbot, student: MainWindow) -> None:
    _connect(qtbot, student)
    student.ctx.data.calibration_voltage_updated.emit(9.9)
    ui = student.ui.guidePanel.ui
    assert not ui.valueIssues.isHidden()
    step = student.guide.controller.step
    assert html.escape(student.guide.issue_text("saturated", step)) in ui.valueIssues.text()
    assert {"buttonGain1", "buttonGainAuto"} <= _framed(student)
    student.ctx.data.calibration_voltage_updated.emit(0.1)
    assert ui.valueIssues.isHidden()


def test_the_overview_lists_an_experiment_that_waits_for_its_device(student: MainWindow) -> None:
    cfg = student.config
    entries = {e.tab_id: e for e in student.guide.controller.step.experiments}
    assert "waveplate" in entries and entries["waveplate"].missing == ("kdc101",)
    text = student.ui.guidePanel.ui.valueExperiments.text()
    assert html.escape(cfg.text("guide_panel.device_kdc101")) in text
    assert "power_drift" not in entries  # hidden by the student profile


def _window_rect(win: MainWindow, widget: QWidget) -> QRect:
    return QRect(widget.mapTo(win, QPoint(0, 0)), widget.size())


def test_show_opens_the_dock_of_the_framed_control(qtbot, student: MainWindow) -> None:
    student.ui.dockControls.hide()
    student.ui.guidePanel.ui.buttonShow.click()
    assert student.ui.dockControls.isVisible()
    qtbot.waitUntil(student.guide.hint.isVisible, timeout=1000)  # once the dock is laid out


def test_the_hint_opens_beside_a_left_dock_towards_the_middle(qtbot, student: MainWindow) -> None:
    hint, ui = student.guide.hint, student.ui
    student.ui.guidePanel.ui.buttonShow.click()
    qtbot.waitUntil(hint.isVisible, timeout=1000)
    assert hint.geometry().left() > _window_rect(student, ui.dockControls).right()
    assert not hint.geometry().intersects(_window_rect(student, ui.dockMeasurement))
    assert hint.ui.valueTitle.text() == student.config.text("guide_panel.step_connect")
    assert hint.ui.valueHint.text() == student.config.text("guide_panel.hint_connect")


def test_the_hint_opens_left_of_the_right_dock(qtbot, student: MainWindow) -> None:
    _connect(qtbot, student)
    hint = student.guide.hint
    student.ui.guidePanel.ui.buttonShow.click()  # the group selector in the right dock
    qtbot.waitUntil(hint.isVisible, timeout=1000)
    assert hint.geometry().right() < _window_rect(student, student.ui.dockMeasurement).left()


def test_the_hint_has_an_opaque_background(qtbot, student: MainWindow) -> None:
    hint = student.guide.hint
    student.ui.guidePanel.ui.buttonShow.click()
    qtbot.waitUntil(hint.isVisible, timeout=1000)
    image = hint.grab().toImage()
    inside = image.pixelColor(image.width() // 2, image.height() - 6)
    assert inside.alpha() == 255
    assert inside == hint.palette().color(QPalette.ColorRole.Base)


def test_the_hint_closes_at_the_next_click_and_on_a_new_step(qtbot, student: MainWindow) -> None:
    hint = student.guide.hint
    student.ui.guidePanel.ui.buttonShow.click()
    qtbot.waitUntil(hint.isVisible, timeout=1000)
    QTest.mouseClick(student.ui.tabWidget, Qt.MouseButton.LeftButton)
    assert not hint.isVisible()
    student.ui.guidePanel.ui.buttonShow.click()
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


def test_experiment_texts_override_the_generic_ones(student: MainWindow) -> None:
    guide, cfg = student.guide, student.config
    malus = GuideStep("record", 7, 9, False, "malus")
    other = GuideStep("record", 7, 9, False, "unknown_tab")
    assert guide.step_text("step", malus) == cfg.text("guide_panel.step_record_malus")
    assert guide.step_text("step", other) == cfg.text(
        "guide_panel.step_record", experiment="unknown_tab"
    )
    assert "malus.buttonAdd" in guide.target_names(malus)
    issue = guide.issue_text("saturated", malus)
    assert issue == cfg.text("guide_panel.issue_saturated_malus")


# ---- configuration ----------------------------------------------------------------------------


def _all_target_entries(config: AppConfig) -> list[str]:
    entries = []
    for section in ("targets", "tab_targets", "issue_targets"):
        entries += [e for names in config.get(f"guide.{section}").values() for e in names]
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


def test_every_step_and_problem_has_a_generic_text(config: AppConfig) -> None:
    strings = config.section("ui")["guide_panel"]
    for step_id in (*ALL_STEPS, "done_all"):
        assert isinstance(strings.get(f"step_{step_id}"), str), step_id
        assert isinstance(strings.get(f"hint_{step_id}"), str), step_id
    for step_id in ALL_STEPS:
        assert isinstance(config.get(f"guide.targets.{step_id}"), list), step_id
        if step_id != STEP_DONE:
            assert isinstance(strings.get(f"short_{step_id}"), str), step_id
    for issue in (*GENERAL_ISSUES, *EXPERIMENT_ISSUES):
        assert isinstance(strings.get(f"issue_{issue}"), str), issue


def test_every_experiment_has_a_plan(config: AppConfig) -> None:
    plans = config.get("guide.experiments")
    assert {cls.tab_id for cls in TabRegistry.all()} == set(plans)
    for tab_id, plan in plans.items():
        ExperimentPlan.from_mapping(plan)  # raises on unknown names
        assert config.get(f"guide.tab_targets.{tab_id}") is not None, tab_id


def test_every_combination_of_experiment_step_and_problem_has_its_own_text(
    config: AppConfig,
) -> None:
    """Steps and problems that read differently per experiment are written out for each one."""
    strings = config.section("ui")["guide_panel"]
    for tab_id, data in config.get("guide.experiments").items():
        plan = ExperimentPlan.from_mapping(data)
        steps = {"record", "finish"} | ({STEP_ZERO} & set(plan.setup))
        steps |= {s for s in plan.setup if plan.required(s)}
        for step_id in sorted(steps):
            for kind in ("step", "hint"):
                key = f"{kind}_{step_id}_{tab_id}"
                assert isinstance(strings.get(key), str), key
        for issue in sorted(plan.issues):
            assert isinstance(strings.get(f"issue_{issue}_{tab_id}"), str), (tab_id, issue)


def test_every_device_an_experiment_waits_for_has_a_name(config: AppConfig) -> None:
    for cls in TabRegistry.all():
        for module in cls.required_modules:
            assert isinstance(config.get(f"ui.guide_panel.device_{module}"), str), module


def test_only_the_student_profile_turns_the_guide_on() -> None:
    raw = json.loads((PYQT_DIR.parent / "config.json").read_text(encoding="utf-8"))
    assert raw["guide"]["enabled"] is False
    assert load_config(profile="student").get("guide.enabled") is True
    assert load_config(profile="expert").get("guide.enabled") is False
