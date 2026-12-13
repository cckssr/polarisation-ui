"""Live plots for the Laser-Drift (power drift) tab.

Two independent pyqtgraph widgets — one for intensity, one for both encoder
angles — plotted against elapsed time in minutes.  Each carries a fixed
60-minute ``InfiniteLine`` marker so students can see at a glance when the
standard 1-hour warm-up/observation window elapses.
"""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from polarisation_ui.infrastructure.config import AppConfig, default_config
from polarisation_ui.ui.plot_style import plot_colors, style_plot

_ONE_HOUR_MIN: float = 60.0


def _hour_marker(config: AppConfig) -> pg.InfiniteLine:
    """Build a vertical dashed reference line at the 60-minute mark."""
    colour = plot_colors().reference
    return pg.InfiniteLine(
        pos=_ONE_HOUR_MIN,
        angle=90,
        movable=False,
        pen=pg.mkPen(color=colour, width=1, style=Qt.PenStyle.DashLine),
        label=config.text("plots.power_drift_hour_marker"),
        labelOpts={"color": colour, "position": 0.97},
    )


class PowerDriftIntensityPlot(QWidget):
    """Rolling intensity-vs-elapsed-time plot with a 60 min reference marker."""

    def __init__(self, parent: QWidget | None = None, config: AppConfig | None = None) -> None:
        """Build the pyqtgraph plot widget with an empty intensity curve.

        Axis labels and legend names come from ``ui.plots`` (default: ``default_config()``).
        """
        super().__init__(parent)
        self._config: AppConfig = config if config is not None else default_config()
        self._power = False  # plotting optical power (W) instead of the PD-TIA voltage
        self._setup_plot()

    def _setup_plot(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        colors = plot_colors()
        self._plot_widget = pg.PlotWidget()
        self._plot_widget.showGrid(x=True, y=True, alpha=0.3)
        self._plot_widget.addLegend(offset=(-10, 10))

        self._curve = self._plot_widget.plot(
            [],
            [],
            pen=pg.mkPen(color=colors.series_color(0), width=2),
            name=self._config.text("plots.power_drift_legend_intensity"),
        )
        self._marker = _hour_marker(self._config)
        self._plot_widget.addItem(self._marker)
        self._apply_labels()

        style_plot(self._plot_widget)
        layout.addWidget(self._plot_widget)

    def apply_config(self, config: AppConfig) -> None:
        """Take axis labels and legend names from ``config``."""
        self._config = config
        self._apply_labels()

    def _apply_labels(self) -> None:
        text = self._config.text
        self._marker.label.setText(text("plots.power_drift_hour_marker"))
        self._plot_widget.setLabel(
            "bottom",
            text("plots.power_drift_time_label"),
            units=text("plots.power_drift_time_units"),
        )
        quantity = "power" if self._power else "intensity"
        self._plot_widget.setLabel(
            "left",
            text(f"plots.power_drift_{quantity}_label"),
            units=text(f"plots.power_drift_{quantity}_units"),
        )
        self._plot_widget.plotItem.legend.getLabel(self._curve).setText(
            text(f"plots.power_drift_legend_{quantity}")
        )

    def set_power_mode(self, power: bool) -> None:
        """Label the curve as optical power (W) or as PD-TIA voltage (V)."""
        if power != self._power:
            self._power = power
            self._apply_labels()

    def set_data(self, t_min: list[float], intensity: list[float]) -> None:
        """Replace the plotted curve with new (time, value) samples; gaps (NaN) stay open."""
        self._curve.setData(t_min, intensity, connect="finite")

    def clear(self) -> None:
        """Remove all plotted data."""
        self._curve.setData([], [])


class PowerDriftAnglesPlot(QWidget):
    """Rolling sample/detector-angle-vs-elapsed-time plot with a 60 min marker."""

    def __init__(self, parent: QWidget | None = None, config: AppConfig | None = None) -> None:
        """Build the pyqtgraph plot widget with empty angle curves.

        Axis labels and legend names come from ``ui.plots`` (default: ``default_config()``).
        """
        super().__init__(parent)
        self._config: AppConfig = config if config is not None else default_config()
        self._setup_plot()

    def _setup_plot(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        colors = plot_colors()
        self._plot_widget = pg.PlotWidget()
        self._plot_widget.showGrid(x=True, y=True, alpha=0.3)
        self._plot_widget.addLegend(offset=(-10, 10))

        self._curve_sample = self._plot_widget.plot(
            [],
            [],
            pen=pg.mkPen(color=colors.series_color(1), width=1.5, style=Qt.PenStyle.DashLine),
            name=self._config.text("plots.power_drift_legend_sample"),
        )
        self._curve_detector = self._plot_widget.plot(
            [],
            [],
            pen=pg.mkPen(color=colors.series_color(2), width=1.5, style=Qt.PenStyle.DotLine),
            name=self._config.text("plots.power_drift_legend_detector"),
        )
        self._marker = _hour_marker(self._config)
        self._plot_widget.addItem(self._marker)
        self._apply_labels()

        style_plot(self._plot_widget)
        layout.addWidget(self._plot_widget)

    def apply_config(self, config: AppConfig) -> None:
        """Take axis labels and legend names from ``config``."""
        self._config = config
        self._apply_labels()

    def _apply_labels(self) -> None:
        text = self._config.text
        self._marker.label.setText(text("plots.power_drift_hour_marker"))
        self._plot_widget.setLabel(
            "bottom",
            text("plots.power_drift_time_label"),
            units=text("plots.power_drift_time_units"),
        )
        self._plot_widget.setLabel(
            "left",
            text("plots.power_drift_angle_label"),
            units=text("plots.power_drift_angle_units"),
        )
        legend = self._plot_widget.plotItem.legend
        legend.getLabel(self._curve_sample).setText(text("plots.power_drift_legend_sample"))
        legend.getLabel(self._curve_detector).setText(text("plots.power_drift_legend_detector"))

    def set_data(
        self,
        t_min: list[float],
        sample_angle: list[float],
        detector_angle: list[float],
    ) -> None:
        """Replace the plotted angle curves with new (time, angle) samples."""
        self._curve_sample.setData(t_min, sample_angle)
        self._curve_detector.setData(t_min, detector_angle)

    def clear(self) -> None:
        """Remove all plotted data."""
        self._curve_sample.setData([], [])
        self._curve_detector.setData([], [])
