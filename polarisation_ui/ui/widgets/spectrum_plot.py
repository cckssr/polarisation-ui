"""Live spectrum plot of the spectroscopic ellipsometry tab: counts over wavelength.

Shows the last spectrum, the dark spectrum it is corrected with, the evaluation band and the ADC
full scale (saturation). Builds only pyqtgraph content; labels come from ``ui.plots``.
"""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from polarisation_ui.core.spectrometer import ADC_MAX_COUNTS
from polarisation_ui.infrastructure.config import AppConfig, default_config
from polarisation_ui.ui.plot_style import plot_colors, style_plot


class SpectrumPlot(QWidget):
    """Counts vs. wavelength with dark, band and full-scale markers."""

    def __init__(self, parent: QWidget | None = None, config: AppConfig | None = None) -> None:
        """Build the plot; labels from ``config`` (default: ``default_config()``)."""
        super().__init__(parent)
        self._config: AppConfig = config if config is not None else default_config()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        colors = plot_colors()
        self._plot = pg.PlotWidget()
        self._plot.showGrid(x=True, y=True, alpha=0.3)
        self._plot.getAxis("bottom").enableAutoSIPrefix(False)
        self._plot.getAxis("left").enableAutoSIPrefix(False)
        self._legend = self._plot.addLegend(offset=(-10, 10))
        band_color = (*colors.reference, colors.band_alpha)
        self._band = pg.LinearRegionItem(
            values=(0, 1), movable=False, brush=pg.mkBrush(*band_color), pen=pg.mkPen(None)
        )
        self._band.setZValue(-10)
        self._plot.addItem(self._band)
        self._full_scale = pg.InfiniteLine(
            pos=ADC_MAX_COUNTS,
            angle=0,
            pen=pg.mkPen(colors.fit, width=1, style=Qt.PenStyle.DashLine),
        )
        # The full-scale line must not pull the auto-range up to 65535 counts.
        self._plot.addItem(self._full_scale, ignoreBounds=True)
        self._dark = self._plot.plot([], [], pen=pg.mkPen(colors.reference, width=1))
        self._spectrum = self._plot.plot([], [], pen=pg.mkPen(colors.series_color(0), width=1))
        self._apply_labels()
        style_plot(self._plot)
        layout.addWidget(self._plot)
        self._show_full_scale_range()

    def apply_config(self, config: AppConfig) -> None:
        """Take the labels from ``config``."""
        self._config = config
        self._apply_labels()

    def _apply_labels(self) -> None:
        text = self._config.text
        self._plot.setLabel(
            "bottom", text("plots.spectrum_x_label"), units=text("plots.spectrum_x_units")
        )
        self._plot.setLabel("left", text("plots.spectrum_y_label"))
        self._legend.clear()
        self._legend.addItem(self._spectrum, text("plots.spectrum_legend_signal"))
        self._legend.addItem(self._dark, text("plots.spectrum_legend_dark"))

    def set_spectrum(self, wavelengths_nm: np.ndarray, counts: np.ndarray) -> None:
        """Show the latest spectrum."""
        self._spectrum.setData(np.asarray(wavelengths_nm), np.asarray(counts))
        self._plot.enableAutoRange(axis="y")

    def set_dark(self, wavelengths_nm: np.ndarray | None, counts: np.ndarray | None) -> None:
        """Show the dark spectrum (None removes it)."""
        if wavelengths_nm is None or counts is None:
            self._dark.setData([], [])
        else:
            self._dark.setData(np.asarray(wavelengths_nm), np.asarray(counts))

    def set_band(self, low_nm: float, high_nm: float) -> None:
        """Shade the evaluation band."""
        self._band.setRegion((low_nm, high_nm))

    def clear(self) -> None:
        """Remove spectrum and dark."""
        self._spectrum.setData([], [])
        self._dark.setData([], [])
        self._show_full_scale_range()

    def _show_full_scale_range(self) -> None:
        """Without a spectrum, show the detector's whole range from zero to full scale."""
        self._plot.setYRange(0.0, ADC_MAX_COUNTS, padding=0.02)
