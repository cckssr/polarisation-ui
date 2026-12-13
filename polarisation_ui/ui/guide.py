"""Student guide in the main window: the guide panel in the right dock, highlighted controls.

The :class:`~polarisation_ui.ui.controllers.guide_controller.GuideController` decides the step;
:class:`StudentGuide` shows it without taking over the window:

* the :class:`~polarisation_ui.ui.widgets.panels.guide_panel.GuidePanel` at the top of the right
  dock names the experiment and the step (``ui.guide_panel.step_<id>[_<tab_id>]``), explains it
  (``hint_…``), lists the problems that matter for the experiment (``issue_<id>[_<tab_id>]``),
  the checklist of its steps and the state of every experiment of the session;
* the controls of the step (and of its problems) get a frame and a light tint in the palette's
  highlight colour (:class:`GuideFrameEffect`, a graphics effect: layout and native look stay);
* *Zeigen* brings the first of them into view (opens its dock, switches to its tab page, scrolls
  to it) and shows the hint next to it in a ``GuideHint`` note: opaque, opening towards the
  middle of the window, open until the next click.

Texts are looked up for the active experiment first (``<kind>_<id>_<tab_id>``), then generic
(``<kind>_<id>``); ``{experiment}`` is replaced by the tab title. Which controls belong to a step
is configured in ``guide.targets`` (``"<root>.<objectName>"`` with the roots of
:func:`~polarisation_ui.ui.profile.profile_roots`; a ``QTabWidget`` stands for its tab bar); the
record and finish steps add ``guide.tab_targets.<tab_id>``, problems ``guide.issue_targets``.
Controls a profile hides are left out. ``guide.enabled`` sets the initial state of the toolbar
action *Anleitung*, ``guide.hint_width_px`` the width of the note.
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

from polarisation_ui.core.guide import (
    NOTE_ISSUES,
    STATE_CURRENT,
    STATE_DONE,
    STATE_OPEN,
    STATE_SKIPPED,
    STEP_DONE,
    STEP_EXPERIMENT,
    TAB_STEPS,
    Experiment,
    GuideStep,
)
from polarisation_ui.infrastructure.config import AppConfig
from polarisation_ui.infrastructure.logging import Debug
from polarisation_ui.infrastructure.modules import ModuleRegistry
from polarisation_ui.ui.profile import profile_roots
from polarisation_ui.ui.widgets.guide_hint import GuideHint
from polarisation_ui.ui.widgets.tab_registry import TabRegistry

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
        """Fill the guide panel and follow the guide controller.

        Build after the tabs and after the profile is applied.
        """
        super().__init__(window)
        self._window = window
        self._cfg: AppConfig = window.config
        self.controller = window.ctx.guide
        self.panel = window.ui.guidePanel
        self.hint = GuideHint(window)
        self._highlighter = GuideHighlighter(float(self._cfg.get("guide.frame_width_px", 2)))
        self._reported: set[str] = set()
        self._enabled = False
        self._shown: tuple[str, str] = ("", "")  # (step id, tab id) on display

        self.controller.step_changed.connect(self._show_step)
        self.panel.show_requested.connect(self.show_hint)
        self.panel.skip_requested.connect(self.controller.skip)
        tabs, measurement = window.tabs, window.ctx.measurement
        tabs.points_changed.connect(self.update_experiments)
        tabs.active_tab_changed.connect(self.update_experiments)
        tabs.sources_changed.connect(self.update_experiments)  # a tab was shown or hidden
        measurement.reset_performed.connect(self.update_experiments)
        window.ui.tabWidget.tabBarClicked.connect(self._on_tab_clicked)
        # the detector controller takes the id silently; it is connected first, so it has it
        window.ui.detectorPanel.pdtia_id_selected.connect(self.controller.refresh)

        action = window.ui.actionGuide
        action.setChecked(bool(self._cfg.get("guide.enabled", False)))
        action.toggled.connect(self.set_enabled)
        self.panel.set_overview_expanded(bool(self._cfg.get("guide.overview_expanded", False)))
        self.update_experiments()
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
        self.panel.setVisible(enabled)
        if not enabled:
            self.hint.hide()
            self._highlighter.clear()
            return
        self.controller.restart()
        self._show_step(self.controller.step)

    @Slot()
    def update_experiments(self) -> None:
        """Tell the controller the active tab and the saved points of every experiment.

        Experiments without an export (nothing to save) are left out; experiments waiting for
        a device are listed with the modules they miss.
        """
        widget = self._window.ui.tabWidget
        page = widget.currentWidget()
        active = str(getattr(page, "tab_id", "") or "")
        hidden = set(self._cfg.hidden_tabs())
        modules = set(ModuleRegistry.all())
        tabs = {tab.tab_id: tab for tab in self._window.tabs.tabs}
        experiments: list[Experiment] = []
        for cls in TabRegistry.all():
            if cls.tab_id in hidden or not hasattr(cls, "get_saved_points"):
                continue
            tab = tabs.get(cls.tab_id)
            if tab is not None and widget.isTabVisible(widget.indexOf(tab)):
                pts = tab.get_saved_points()  # type: ignore[attr-defined]
                content = repr(pts[-1]) if pts else ""
                experiments.append(Experiment(cls.tab_id, len(pts), content=content))
            elif missing := tuple(sorted(cls.required_modules - modules)):
                experiments.append(Experiment(cls.tab_id, 0, missing))
        self.controller.set_experiments(active, experiments)

    @Slot(int)
    def _on_tab_clicked(self, index: int) -> None:
        if index >= 0 and self._window.ui.tabWidget.isTabEnabled(index):
            self.controller.confirm_experiment()

    # ---- texts ---------------------------------------------------------------------------
    def _title(self, tab_id: str) -> str:
        """The title of an experiment tab."""
        title = self._cfg.get(f"ui.tabs.{tab_id}")
        return title if isinstance(title, str) else tab_id

    def lookup(self, key: str, tab_id: str = "", **fmt: object) -> str:
        """``ui.guide_panel.<key>_<tab_id>`` if configured, else ``<key>``; formatted."""
        keys = [f"{key}_{tab_id}", key] if tab_id else [key]
        found = next(
            (k for k in keys if isinstance(self._cfg.get(f"ui.guide_panel.{k}"), str)), key
        )
        return self._cfg.text(f"guide_panel.{found}", **fmt)

    def _step_key(self, step: GuideStep) -> str:
        return "done_all" if step.step_id == STEP_DONE and step.all_saved else step.step_id

    def step_text(self, kind: str, step: GuideStep) -> str:
        """The ``step`` or ``hint`` text of ``step`` for its experiment."""
        experiment = self._title(step.tab_id) if step.tab_id else ""
        return self.lookup(f"{kind}_{self._step_key(step)}", step.tab_id, experiment=experiment)

    def _progress(self, step: GuideStep) -> str:
        experiment = self._title(step.tab_id) if step.tab_id else ""
        if step.step_id == STEP_DONE:
            return self.lookup("text_progress_done", experiment=experiment)
        key = "text_progress" if experiment else "text_progress_no_tab"
        return self.lookup(key, experiment=experiment, number=step.number, total=step.total)

    def _next_text(self, step: GuideStep) -> str:
        """``Danach: <the next open step>`` ("" when nothing follows the current step)."""
        ids = [step_id for step_id, _ in step.checklist]
        after = step.checklist[ids.index(step.step_id) + 1 :] if step.step_id in ids else ()
        following = next((step_id for step_id, state in after if state == STATE_OPEN), "")
        return self.lookup("text_next", name=self.lookup(f"short_{following}")) if following else ""

    def issue_text(self, issue: str, step: GuideStep) -> str:
        """The text of problem ``issue`` for the experiment of ``step``."""
        others = ", ".join(self._title(tab_id) for tab_id in step.unsaved_elsewhere)
        experiment = self._title(step.tab_id) if step.tab_id else ""
        return self.lookup(f"issue_{issue}", step.tab_id, experiment=experiment, experiments=others)

    @staticmethod
    def _rows(rows: Iterable[tuple[str, str]]) -> str:
        """A two-column rich-text table: marker, text (already escaped)."""
        cells = "".join(
            f'<tr><td valign="top">{mark}&nbsp;</td><td>{text}</td></tr>' for mark, text in rows
        )
        return (
            f'<table cellspacing="0" cellpadding="1" width="100%">{cells}</table>' if cells else ""
        )

    def _issues_html(self, step: GuideStep) -> str:
        rows = []
        for issue in step.issues:
            mark = self.lookup("text_mark_note" if issue in NOTE_ISSUES else "text_mark_warning")
            rows.append((html.escape(mark), html.escape(self.issue_text(issue, step))))
        return self._rows(rows)

    def _muted(self, text: str) -> str:
        color = self.panel.palette().color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text)
        return f'<span style="color:{color.name()}">{text}</span>'

    def _checklist_html(self, step: GuideStep) -> str:
        marks = {STATE_DONE: "done", STATE_CURRENT: "current", STATE_SKIPPED: "skipped"}
        rows = []
        for step_id, state in step.checklist:
            mark = html.escape(self.lookup(f"text_mark_{marks.get(state, 'open')}"))
            name = self.lookup(f"short_{step_id}")
            if state == STATE_SKIPPED:
                name = self.lookup("text_step_skipped", name=name)
            text = html.escape(name)
            if state == STATE_CURRENT:
                text = f"<b>{text}</b>"
            elif state != STATE_DONE:
                text, mark = self._muted(text), self._muted(mark)
            rows.append((mark, text))
        return self._rows(rows)

    def _experiments_html(self, step: GuideStep) -> str:
        rows = []
        for entry in step.experiments:
            devices = ", ".join(self.lookup(f"device_{m}") for m in entry.missing)
            status = self.lookup(
                f"text_experiment_{entry.status}", points=entry.points, devices=devices
            )
            text = html.escape(f"{self._title(entry.tab_id)}: {status}")
            mark = html.escape(self.lookup("text_mark_current")) if entry.active else ""
            rows.append((mark, f"<b>{text}</b>" if entry.active else text))
        return self._rows(rows)

    # ---- output --------------------------------------------------------------------------
    def target_names(self, step: GuideStep) -> list[str]:
        """The configured ``"<root>.<objectName>"`` entries of ``step`` and its problems."""
        names = list(self._cfg.get(f"guide.targets.{step.step_id}", []) or [])
        if step.step_id in TAB_STEPS and step.tab_id:
            names += list(self._cfg.get(f"guide.tab_targets.{step.tab_id}", []) or [])
        for issue in step.issues:
            names += list(self._cfg.get(f"guide.issue_targets.{issue}", []) or [])
        return names

    def _targets(self, step: GuideStep) -> list[QWidget]:
        found, missing = resolve_targets(profile_roots(self._window), self.target_names(step))
        for entry in missing:
            if entry not in self._reported:
                self._reported.add(entry)
                Debug.warning(f"guide: no widget {entry!r} for step {step.step_id!r}")
        shown = [
            widget.tabBar() if isinstance(widget, QTabWidget) else widget
            for widget, root in found
            if _shown_in_root(widget, root)
        ]
        enabled = [widget for widget in shown if widget.isEnabled()]
        return enabled or shown  # a disabled control is no place to click, unless it is all

    @Slot(object)
    def _show_step(self, step: GuideStep) -> None:
        if (step.step_id, step.tab_id) != self._shown:
            self._shown = (step.step_id, step.tab_id)
            self.hint.hide()  # it describes the previous step
        if not self._enabled:
            return
        panel = self.panel
        title, hint = self.step_text("step", step), self.step_text("hint", step)
        panel.set_step(self._progress(step), title, hint, self._next_text(step))
        panel.set_issues(self._issues_html(step))
        if not step.optional:
            skip = ""
        elif step.step_id == STEP_EXPERIMENT:
            skip = self.lookup("text_confirm_experiment", experiment=self._title(step.tab_id))
        else:
            skip = self.lookup("buttonSkip")
        panel.set_skip(skip)
        panel.set_overview(self._checklist_html(step), self._experiments_html(step))
        # once every slot of this change ran (a tab enables its buttons when a run starts)
        QTimer.singleShot(0, self, self._frame_targets)

    @Slot()
    def _frame_targets(self) -> None:
        if self._enabled:
            self._highlighter.set_widgets(self._targets(self.controller.step))

    @Slot()
    def show_hint(self) -> None:
        """Bring the first highlighted control into view and show the hint next to it."""
        widgets = self._highlighter.widgets
        if not widgets:
            return
        target = next((w for w in widgets if w.isEnabled()), widgets[0])
        reveal(target)
        step = self.controller.step
        title, hint = self.step_text("step", step), self.step_text("hint", step)
        # after the dock/tab change has been laid out, so scrolling and the position are right
        QTimer.singleShot(0, self, lambda: self._point_at(target, title, hint))

    def _point_at(self, target: QWidget, title: str, hint: str) -> None:
        if not (isValid(target) and target.isVisible()):
            return
        scroll_to(target)
        width = int(self._cfg.get("guide.hint_width_px", 340))
        self.hint.show_beside(target, title, hint, width)
