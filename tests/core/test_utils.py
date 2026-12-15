"""core.utils: the windowed average a tab stores a point with."""

from __future__ import annotations

import math

import pytest

from polarisation_ui.core.models import Frame
from polarisation_ui.core.utils import windowed_average_intensity


def _frame(ts_ms: int, intensity: float, gain: int = 2, detector: str = "pdtia") -> Frame:
    return Frame(
        ts_ms=ts_ms,
        sample_angle=0.0,
        detector_angle=0.0,
        intensity=intensity,
        pdtia_gain=gain,
        detector=detector,
    )


def test_the_trailing_window_is_averaged() -> None:
    frames = [_frame(0, 9.0), _frame(600, 1.0), _frame(800, 3.0)]
    avg, latest = windowed_average_intensity(frames, 500)
    assert avg == pytest.approx(2.0)
    assert latest is frames[-1]


def test_frames_of_an_earlier_gain_stage_are_left_out() -> None:
    # an AUTO switch from gain 3 to gain 2 inside the window: 2.4 V at gain 3 is not 0.24 V
    frames = [_frame(100, 2.4, gain=3), _frame(200, 2.4, gain=3), _frame(300, 0.24, gain=2)]
    avg, latest = windowed_average_intensity(frames, 500)
    assert avg == pytest.approx(0.24)
    assert latest.pdtia_gain == 2


def test_frames_of_another_detector_are_left_out() -> None:
    frames = [_frame(100, 0.5), _frame(200, float("nan"), detector="pm400")]
    avg, _ = windowed_average_intensity(frames, 500)
    assert math.isnan(avg)


def test_no_frames_give_nan() -> None:
    avg, latest = windowed_average_intensity([], 500)
    assert math.isnan(avg) and latest is None
