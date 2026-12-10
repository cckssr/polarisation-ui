"""Student guide in the main window: the step text in the status bar, highlighted controls.

The :class:`~polarisation_ui.ui.controllers.guide_controller.GuideController` decides the step;
:class:`StudentGuide` shows it without taking over the window:

* the :class:`~polarisation_ui.ui.widgets.guide_bar.GuideBar` in the status bar names the step
  (``ui.guide_bar.step_<id>[_<tab_id>]``, the longer ``hint_…`` as tooltip);
* the controls of the step get a frame and a light tint in the palette's highlight colour
  (:class:`GuideFrameEffect`, a graphics effect: layout and native look stay as they are);
* *Zeigen* brings the first of them into view (opens its dock, switches to its tab page, scrolls
  to it) and shows the hint next to it in a ``GuideHint`` note: opaque, opening towards the
  middle of the window, open until the next click.

Which controls belong to a step is configured in ``guide.targets`` (``"<root>.<objectName>"``
with the roots of :func:`~polarisation_ui.ui.profile.profile_roots`); the record and finish steps
add ``guide.tab_targets.<tab_id>`` of the active tab. Controls a profile hides are left out.
``guide.enabled`` sets the initial state of the toolbar action *Anleitung*, ``guide.hint_width_px``
the width of the note.
"""

from __future__ import annotations

import html
from collections.abc import Iterable
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QDockWidget,
    QGraphicsEffect,
    QScrollArea,
    QStackedWidget,
    QTabWidget,
    QWidget,
)
from shiboken6 import isValid

from polarisation_ui.core.guide import TAB_STEPS, GuideStep
from polarisation_ui.infrastructure.config import AppConfig
from polarisation_ui.infrastructure.logging import Debug
from polarisation_ui.ui.profile import profile_roots
from polarisation_ui.ui.widgets.guide_bar import GuideBar
from polarisation_ui.ui.widgets.guide_hint import GuideHint

if TYPE_CHECKING:
    from polarisation_ui.ui.windows.main_window import MainWindow


def resolve_targets(
    roots: dict[str, QObject], names: Iterable[str]
) -> tuple[list[tuple[QWidget, QObject]], list[str]]:
    """Look up ``"<root>.<objectName>"`` entries: ``([(widget, root)], [unresolved entries])``."""
    found: list[tuple[QWidget, QObject]] = []
    missing: list[str] = []
    for entry in names:
        root_name, _, name = entry.partition(".")
        root = roots.get(root_name)
        widget = root.findChild(QWidget, name) if root is not None and name else None
        if isinstance(widget, QWidget) and root is not None:
            found.append((widget, root))
        else:
            missing.append(entry)
    return found, missing


def _shown_in_root(widget: QWidget, root: QObject) -> bool:
    """False if a profile (or the panel itself) hides ``widget`` below its root."""
    return widget.isVisibleTo(root) if isinstance(root, QWidget) and root is not widget else True


class GuideFrameEffect(QGraphicsEffect):
    """Draws the widget unchanged, then a light tint and a rounded frame along its edge.

    Qt clips a widget's effect to the widget, so the frame lies just inside the edge.
    """

    TINT_ALPHA = 40

    def __init__(self, color: QColor, width: float, parent: QObject | None = None) -> None:
        """Frame of ``width`` pixels in ``color``."""
        super().__init__(parent)
        self._color = QColor(color)
        self._width = width

    def draw(self, painter: QPainter) -> None:  # noqa: D102
        self.drawSource(painter)
        rect = self.sourceBoundingRect(Qt.CoordinateSystem.LogicalCoordinates)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tint = QColor(self._color)
        tint.setAlpha(self.TINT_ALPHA)
        painter.fillRect(rect, tint)
        half = self._width / 2.0
        painter.setPen(QPen(self._color, self._width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(half, half, -half, -half), 3.0, 3.0)
        painter.restore()


class GuideHighlighter:
    """Frames a set of widgets; the previous set loses its frame."""

    def __init__(self, width: float) -> None:
        """Frame ``width`` in pixels (``guide.frame_width_px``)."""
        self._width = width
        self._widgets: list[QWidget] = []

    @property
    def widgets(self) -> list[QWidget]:
        """The highlighted widgets that still exist."""
        return [w for w in self._widgets if isValid(w)]

    def set_widgets(self, widgets: Iterable[QWidget]) -> None:
        """Highlight ``widgets`` (only them)."""
        self.clear()
        self._widgets = list(widgets)
        for widget in self._widgets:
            # the active group: a disabled control would get the grey of the disabled group
            color = widget.palette().color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
            widget.setGraphicsEffect(GuideFrameEffect(color, self._width, widget))  # owns it

    def clear(self) -> None:
        """Remove every frame."""
        for widget in self.widgets:
            widget.setGraphicsEffect(None)  # type: ignore[arg-type]  # None removes the effect
        self._widgets = []


def reveal(widget: QWidget) -> None:
    """Make ``widget`` reachable: open its dock, switch to its tab page, scroll to it.

    Call :func:`scroll_to` again once a newly opened dock has been laid out.
    """
    child: QWidget | None = widget
    while child is not None:
        parent = child.parentWidget()
        if isinstance(child, QDockWidget) and child.isHidden():
            child.show()
            child.raise_()
        if isinstance(parent, QStackedWidget) and isinstance(parent.parentWidget(), QTabWidget):
            tabs = parent.parentWidget()
            assert isinstance(tabs, QTabWidget)
            index = tabs.indexOf(child)
            if tabs.isTabEnabled(index) and tabs.isTabVisible(index):
                tabs.setCurrentIndex(index)
        child = parent
    scroll_to(widget)


def scroll_to(widget: QWidget) -> None:
    """Scroll every scroll area around ``widget`` so it is in view."""
    child = widget.parentWidget()
    while child is not None:
        if isinstance(child, QScrollArea):
            child.ensureWidgetVisible(widget)
        child = child.parentWidget()


class StudentGuide(QObject):
    """Shows the steps of ``window.ctx.guide`` in the window (see the module docstring)."""

    def __init__(self, window: MainWindow) -> None:
        """Add the guide bar to the status bar and follow the guide controller.

        Build after the tabs and after the profile is applied.
        """
        super().__init__(window)
        self._window = window
        self._cfg: AppConfig = window.config
        self.controller = window.ctx.guide
        self.bar = GuideBar(self._cfg)
        window.ui.statusBar.addWidget(self.bar, 1)
        self.hint = GuideHint(window)
        self._highlighter = GuideHighlighter(float(self._cfg.get("guide.frame_width_px", 2)))
        self._reported: set[str] = set()
        self._enabled = False

        self.controller.step_changed.connect(self._show_step)
        self.bar.show_requested.connect(self.show_hint)
        self.bar.skip_requested.connect(self.controller.skip)
        tabs, measurement = window.tabs, window.ctx.measurement
        tabs.points_changed.connect(self.update_tab)
        tabs.active_tab_changed.connect(self.update_tab)
        tabs.sources_changed.connect(self.update_tab)  # a tab was shown or hidden
        measurement.reset_performed.connect(self.update_tab)
        # the detector controller takes the id silently; it is connected first, so it has it
        window.ui.detectorPanel.pdtia_id_selected.connect(self.controller.refresh)

        action = window.ui.actionGuide
        action.setChecked(bool(self._cfg.get("guide.enabled", False)))
        action.toggled.connect(self.set_enabled)
        self.update_tab()
        self.set_enabled(action.isChecked())

    @property
    def enabled(self) -> bool:
        """True while the guide is shown."""
        return self._enabled

    @property
    def highlighted(self) -> list[QWidget]:
        """The framed controls of the current step."""
        return self._highlighter.widgets

    # ---- inputs --------------------------------------------------------------------------
    @Slot(bool)
    def set_enabled(self, enabled: bool) -> None:
        """Show or hide the guide; showing it again asks for skipped steps again."""
        self._enabled = enabled
        if not enabled:
            self.hint.hide()
            self.bar.hide()
            self._highlighter.clear()
            return
        self._window.ui.statusBar.clearMessage()  # a message would cover the bar until it ends
        self.bar.show()
        self.controller.restart()
        self._show_step(self.controller.step)

    @Slot()
    def update_tab(self) -> None:
        """Tell the controller the active experiment tab and its number of saved points."""
        page = self._window.ui.tabWidget.currentWidget()
        tab_id = str(getattr(page, "tab_id", "") or "")
        export_tab = self._window.tabs.active_export_tab()
        points = len(export_tab.get_saved_points()) if export_tab is not None else 0
        self.controller.set_active_tab(tab_id, points)

    # ---- output --------------------------------------------------------------------------
    def _text(self, kind: str, step: GuideStep) -> str:
        """``ui.guide_bar.<kind>_<step>_<tab>`` if configured, else ``<kind>_<step>``."""
        keys = [f"{kind}_{step.step_id}"]
        if step.tab_id:
            keys.insert(0, f"{kind}_{step.step_id}_{step.tab_id}")
        for key in keys:
            value = self._cfg.get(f"ui.guide_bar.{key}")
            if isinstance(value, str):
                return value
        return self._cfg.text(f"guide_bar.{keys[-1]}")

    def target_names(self, step: GuideStep) -> list[str]:
        """The configured ``"<root>.<objectName>"`` entries of ``step``."""
        names = list(self._cfg.get(f"guide.targets.{step.step_id}", []) or [])
        if step.step_id in TAB_STEPS and step.tab_id:
            names += list(self._cfg.get(f"guide.tab_targets.{step.tab_id}", []) or [])
        return names

    def _targets(self, step: GuideStep) -> list[QWidget]:
        found, missing = resolve_targets(profile_roots(self._window), self.target_names(step))
        for entry in missing:
            if entry not in self._reported:
                self._reported.add(entry)
                Debug.warning(f"guide: no widget {entry!r} for step {step.step_id!r}")
        shown = [widget for widget, root in found if _shown_in_root(widget, root)]
        enabled = [widget for widget in shown if widget.isEnabled()]
        return enabled or shown  # a disabled control is no place to click, unless it is all

    @Slot(object)
    def _show_step(self, step: GuideStep) -> None:
        self.hint.hide()  # it describes the previous step
        if not self._enabled:
            return
        cfg = self._cfg
        if step.number:
            counter = cfg.text("guide_bar.text_step", number=step.number, total=step.total)
        else:
            counter = cfg.text("guide_bar.text_done")
        text = self._text("step", step)
        tooltip = self._tooltip(text, self._text("hint", step))
        self.bar.set_step(counter, text, tooltip, step.optional)
        # once every slot of this change ran (a tab enables its buttons when a run starts)
        QTimer.singleShot(0, self, self._frame_targets)

    @Slot()
    def _frame_targets(self) -> None:
        if self._enabled:
            self._highlighter.set_widgets(self._targets(self.controller.step))

    @staticmethod
    def _tooltip(text: str, hint: str) -> str:
        """Rich text, so Qt wraps the long hint."""
        return f"<p><b>{html.escape(text)}</b></p><p>{html.escape(hint)}</p>"

    @Slot()
    def show_hint(self) -> None:
        """Bring the first highlighted control into view and show the hint next to it."""
        widgets = self._highlighter.widgets
        if not widgets:
            return
        target = next((w for w in widgets if w.isEnabled()), widgets[0])
        reveal(target)
        step = self.controller.step
        title, hint = self._text("step", step), self._text("hint", step)
        # after the dock/tab change has been laid out, so scrolling and the position are right
        QTimer.singleShot(0, self, lambda: self._point_at(target, title, hint))

    def _point_at(self, target: QWidget, title: str, hint: str) -> None:
        if not (isValid(target) and target.isVisible()):
            return
        scroll_to(target)
        width = int(self._cfg.get("guide.hint_width_px", 340))
        self.hint.show_beside(target, title, hint, width)
