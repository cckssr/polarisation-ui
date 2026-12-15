"""Two stacked spectra over a shared wavelength axis: Psi/Delta or the pseudo n/k.

One widget class serves both plots of the spectroscopic ellipsometry tab; the owning tab picks the
quantity with :meth:`SpectralPairPlot.apply_config` (``kind`` = ``"psi_delta"`` or ``"nk"``), and
the labels come from ``ui.plots.spectral_<kind>_*``. Every series (one per scan) gets its series
colour in both panels; optional model curves are drawn dashed. Builds only pyqtgraph content.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from polarisation_ui.infrastructure.config import AppConfig, default_config
from polarisation_ui.ui.plot_style import plot_colors, style_plot

KINDS = ("psi_delta", "nk")


@dataclass(frozen=True)
class SpectralSeries:
    """One curve pair: legend name, wavelengths and the upper / lower quantity."""

    name: str
    wavelengths_nm: np.ndarray
    upper: np.ndarray
    lower: np.ndarray
    color_index: int = 0


class SpectralPairPlot(QWidget):
    """Upper and lower spectrum panels, linked in wavelength."""

    def __init__(self, parent: QWidget | None = None, config: AppConfig | None = None) -> None:
        """Build both panels (Psi/Delta labels until :meth:`apply_config` says otherwise)."""
        super().__init__(parent)
        self._config: AppConfig = config if config is not None else default_config()
        self._kind = KINDS[0]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._layout_widget = pg.GraphicsLayoutWidget()
        self._upper = self._layout_widget.addPlot(row=0, col=0)
        self._lower = self._layout_widget.addPlot(row=1, col=0)
        self._lower.setXLink(self._upper)
        for plot in (self._upper, self._lower):
            plot.showGrid(x=True, y=True, alpha=0.3)
            plot.getAxis("bottom").enableAutoSIPrefix(False)
            plot.getAxis("left").enableAutoSIPrefix(False)
        self._legend = self._upper.addLegend(offset=(-10, 10))
        self._items: list[pg.PlotDataItem] = []
        self._apply_labels()
        style_plot(self._layout_widget)
        layout.addWidget(self._layout_widget)

    @property
    def kind(self) -> str:
        """``"psi_delta"`` or ``"nk"``."""
        return self._kind

    def apply_config(self, config: AppConfig, kind: str | None = None) -> None:
        """Take the labels from ``config``; ``kind`` selects the quantity pair."""
        self._config = config
        if kind is not None:
            if kind not in KINDS:
                raise ValueError(f"unknown spectral plot kind {kind!r}")
            self._kind = kind
        self._apply_labels()

    def _apply_labels(self) -> None:
        text = self._config.text
        prefix = f"plots.spectral_{self._kind}"
        for plot, part in ((self._upper, "upper"), (self._lower, "lower")):
            plot.setLabel("left", text(f"{prefix}_{part}_label"))
        self._lower.setLabel(
            "bottom", text("plots.spectrum_x_label"), units=text("plots.spectrum_x_units")
        )

    def set_series(
        self,
        series: Sequence[SpectralSeries],
        models: Sequence[SpectralSeries] = (),
    ) -> None:
        """Replace every curve: measured ``series`` solid, ``models`` dashed."""
        self.clear()
        colors = plot_colors()
        for entry, dashed in [(s, False) for s in series] + [(m, True) for m in models]:
            color = colors.series_color(entry.color_index)
            style = Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine
            pen = pg.mkPen(color, width=2 if dashed else 1, style=style)
            x = np.asarray(entry.wavelengths_nm, dtype=float)
            upper = self._upper.plot(
                x, np.asarray(entry.upper, dtype=float), pen=pen, connect="finite"
            )
            lower = self._lower.plot(
                x, np.asarray(entry.lower, dtype=float), pen=pen, connect="finite"
            )
            self._items += [upper, lower]
            if not dashed and entry.name:
                self._legend.addItem(upper, entry.name)

    def series_count(self) -> int:
        """Number of curve pairs shown (measured and model)."""
        return len(self._items) // 2

    def clear(self) -> None:
        """Remove every curve."""
        for item in self._items:
            for plot in (self._upper, self._lower):
                if item in plot.listDataItems():
                    plot.removeItem(item)
        self._items.clear()
        self._legend.clear()
