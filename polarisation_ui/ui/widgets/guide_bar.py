"""Guide bar: the current step of the student guide, shown in the main window's status bar."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget

from polarisation_ui.infrastructure.config import AppConfig, default_config
from polarisation_ui.pyqt.ui_guide_bar import Ui_GuideBar
from polarisation_ui.ui.i18n import apply_strings


class GuideBar(QWidget):
    """Step counter, step text (hint as tooltip), *Zeigen* and *Überspringen*.

    The window adds it to the status bar as a normal widget, so a temporary status message
    covers it briefly and it comes back afterwards.
    """

    show_requested = Signal()  # reveal the highlighted control and show the hint there
    skip_requested = Signal()

    def __init__(self, config: AppConfig | None = None, parent: QWidget | None = None) -> None:
        """Build the form and apply the ``ui.guide_bar`` strings."""
        super().__init__(parent)
        self.config = config if config is not None else default_config()
        self.ui = Ui_GuideBar()
        self.ui.setupUi(self)
        apply_strings(self, self.config.section("ui").get("guide_bar", {}))
        self.ui.valueText.set_elide_mode(Qt.TextElideMode.ElideRight)
        self.ui.buttonShow.clicked.connect(self.show_requested)
        self.ui.buttonSkip.clicked.connect(self.skip_requested)

    def set_step(self, counter: str, text: str, hint: str, skippable: bool) -> None:
        """Show a step: ``counter`` (``Schritt 3/9:``), its text, the hint as tooltip."""
        ui = self.ui
        ui.valueStep.setText(counter)
        ui.valueText.setText(text)
        ui.valueText.setToolTip(hint or text)  # after setText, which sets the plain text
        ui.valueStep.setToolTip(hint or text)
        ui.buttonSkip.setVisible(skippable)
