"""Guide hint: an opaque note next to a control, opening towards the middle of the window."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QDockWidget, QFrame, QScrollArea, QWidget

from polarisation_ui.pyqt.ui_guide_hint import Ui_GuideHint

GAP_PX = 8  # between the control and the note
MARGIN_PX = 4  # to the window edge


def hint_geometry(target: QRect, column: QRect, size: tuple[int, int], area: QRect) -> QRect:
    """Where the note of ``size`` goes beside ``target`` (all rects in ``area`` coordinates).

    It opens towards the horizontal centre of ``area``, just beyond ``column`` (the side column
    holding the control, so no neighbouring control is covered): right of a column in the left
    half, left of one in the right half. Vertically it is centred on ``target``; it always stays
    inside ``area``.
    """
    width, height = size
    if column.center().x() < area.center().x():
        x = column.right() + 1 + GAP_PX
    else:
        x = column.left() - GAP_PX - width
    y = target.center().y() - height // 2
    x = max(area.left() + MARGIN_PX, min(x, area.right() + 1 - MARGIN_PX - width))
    y = max(area.top() + MARGIN_PX, min(y, area.bottom() + 1 - MARGIN_PX - height))
    return QRect(x, y, width, height)


def _side_column(target: QWidget) -> QWidget:
    """The dock around ``target``, else its nearest scroll area (a tab's side column), else it."""
    scroll: QWidget | None = None
    parent = target.parentWidget()
    while parent is not None:
        if isinstance(parent, QDockWidget):
            return parent
        if scroll is None and isinstance(parent, QScrollArea):
            scroll = parent
        parent = parent.parentWidget()
    return scroll if scroll is not None else target


class GuideHint(QFrame):
    """The step in bold and the hint below, framed in the highlight colour.

    A floating child of the main window, not a top-level tooltip, so its background is always
    painted (opaque in light and dark palettes). It closes at the next mouse click or Escape
    anywhere in the application, and when the window is resized or moved.
    """

    def __init__(self, parent: QWidget) -> None:
        """Build the form, hidden; ``parent`` is the window the note floats in."""
        super().__init__(parent)
        self.ui = Ui_GuideHint()
        self.ui.setupUi(self)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

    def show_beside(self, target: QWidget, title: str, hint: str, width: int) -> None:
        """Show ``title`` and ``hint`` next to ``target``, ``width`` pixels wide."""
        window = self.parentWidget()
        assert window is not None
        self.ui.valueTitle.setText(title)
        self.ui.valueHint.setText(hint)
        self.setFixedWidth(width)
        layout = self.layout()
        height = layout.heightForWidth(width) if layout is not None else -1
        if height <= 0:
            height = self.sizeHint().height()
        self.setFixedHeight(height)
        column = _side_column(target)
        target_rect = QRect(target.mapTo(window, QPoint(0, 0)), target.size())
        column_rect = QRect(column.mapTo(window, QPoint(0, 0)), column.size())
        self.setGeometry(hint_geometry(target_rect, column_rect, (width, height), window.rect()))
        self.show()
        self.raise_()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def hideEvent(self, event: QEvent) -> None:  # noqa: N802, D102
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        super().hideEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        """Close on a click, Escape or a change of the window geometry; never eat the event."""
        kind = event.type()
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            self.hide()
        elif kind == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if event.key() == Qt.Key.Key_Escape:
                self.hide()
        elif kind in (QEvent.Type.Resize, QEvent.Type.Move) and watched is self.parentWidget():
            self.hide()
        return False
