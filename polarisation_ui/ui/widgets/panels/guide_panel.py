"""Guide panel: the student guide at the top of the right dock (step, hint, problems, progress)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QGroupBox, QWidget

from polarisation_ui.infrastructure.config import AppConfig
from polarisation_ui.pyqt.ui_guide_panel import Ui_GuidePanel
from polarisation_ui.ui.i18n import apply_strings


class GuidePanel(QGroupBox):
    """The current step of the guide, filled by :class:`~polarisation_ui.ui.guide.StudentGuide`.

    Unlike a status-bar line it stays visible while status messages come and go.
    """

    show_requested = Signal()  # reveal the highlighted control and show the hint there
    skip_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build the form; the guide fills the texts."""
        super().__init__(parent)
        self.ui = Ui_GuidePanel()
        self.ui.setupUi(self)
        self.ui.buttonShow.clicked.connect(self.show_requested)
        self.ui.buttonSkip.clicked.connect(self.skip_requested)
        self.ui.buttonOverview.toggled.connect(self.ui.frameOverview.setVisible)
        self.ui.valueIssues.hide()
        self.ui.frameOverview.hide()

    def apply_config(self, config: AppConfig) -> None:
        """Apply the ``ui.guide_panel`` strings."""
        apply_strings(self, config.section("ui").get("guide_panel", {}))

    def set_overview_expanded(self, expanded: bool) -> None:
        """Show or hide the checklist and the experiment overview (button *Ablauf*)."""
        self.ui.buttonOverview.setChecked(expanded)
        self.ui.frameOverview.setVisible(expanded)

    def set_step(self, progress: str, title: str, hint: str, next_step: str) -> None:
        """Show the step: ``progress`` (``Malus · Schritt 4 von 10``), title, hint, what follows."""
        self.ui.valueProgress.setText(progress)
        self.ui.valueTitle.setText(title)
        self.ui.valueHint.setText(hint)
        self.ui.valueNext.setText(next_step)
        self.ui.valueNext.setVisible(bool(next_step))

    def set_issues(self, html: str) -> None:
        """Show the problems as rich text; hidden when ``html`` is empty."""
        self.ui.valueIssues.setText(html)
        self.ui.valueIssues.setVisible(bool(html))

    def set_skip(self, text: str) -> None:
        """Label the skip button with ``text``; hide it when ``text`` is empty."""
        self.ui.buttonSkip.setText(text)
        self.ui.buttonSkip.setVisible(bool(text))

    def set_overview(self, steps_html: str, experiments_html: str) -> None:
        """Show the checklist of the experiment's steps and the overview of all experiments."""
        self.ui.valueSteps.setText(steps_html)
        self.ui.valueExperiments.setText(experiments_html)
        self.ui.labelExperiments.setVisible(bool(experiments_html))
        self.ui.valueExperiments.setVisible(bool(experiments_html))
