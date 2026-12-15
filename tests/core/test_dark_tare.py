"""Dark tare over every gain stage: settle, average, next stage."""

from __future__ import annotations

import math

import pytest

from polarisation_ui.core.dark_tare import GAIN_STAGES, DarkTareRun, DarkTareSettings


def _settings(samples: int = 3, settle_s: float = 0.5) -> DarkTareSettings:
    return DarkTareSettings(samples_per_stage=samples, settle_s=settle_s)


def test_the_settings_come_from_the_config() -> None:
    settings = DarkTareSettings.from_mapping({"samples_per_gain": 8, "settle_ms": 250})
    assert (settings.samples_per_stage, settings.settle_s) == (8, 0.25)
    assert settings.stages == GAIN_STAGES
    assert settings.total_samples == 8 * len(GAIN_STAGES)
    assert DarkTareSettings.from_mapping({}) == DarkTareSettings()


@pytest.mark.parametrize("data", [{"samples_per_gain": 0}, {"settle_ms": -1}, {"settle_ms": "x"}])
def test_invalid_settings_are_rejected(data: dict) -> None:
    with pytest.raises(ValueError):
        DarkTareSettings.from_mapping(data)


def test_each_stage_waits_for_the_settle_time_then_averages() -> None:
    run = DarkTareRun(_settings(samples=2, settle_s=0.5), now_s=0.0)
    assert run.stage == 1
    assert not run.add(9.9, 0.2)  # still settling: discarded
    assert not run.add(0.010, 0.6)
    assert run.add(0.020, 0.7)  # stage complete
    assert run.offsets == {1: pytest.approx(0.015)}
    assert run.stage == 2


def test_the_settle_time_restarts_with_every_stage() -> None:
    run = DarkTareRun(_settings(samples=1, settle_s=0.5), now_s=0.0)
    assert run.add(0.001, 1.0)
    run.stage_started(1.0)
    assert not run.add(0.5, 1.2)  # stage 2 has not settled yet
    assert run.add(0.002, 1.6)
    assert run.offsets == {1: 0.001, 2: 0.002}


def test_a_run_measures_every_stage_once_and_then_stops() -> None:
    run = DarkTareRun(_settings(samples=2, settle_s=0.0), now_s=0.0)
    t = 0.0
    switched = []
    while not run.finished:
        t += 0.1
        if run.add(0.001 * (run.stage or 0), t):
            switched.append(run.stage)
            run.stage_started(t)
    assert switched == [2, 3, 4, None]
    assert run.offsets == pytest.approx({1: 0.001, 2: 0.002, 3: 0.003, 4: 0.004})
    assert run.progress == (8, 8)
    assert not run.add(0.1, t + 1.0)  # nothing to do after the last stage


def test_invalid_readings_do_not_count() -> None:
    run = DarkTareRun(_settings(samples=1, settle_s=0.0), now_s=0.0)
    assert not run.add(math.nan, 1.0)
    assert run.progress == (0, 4)
    assert run.add(0.003, 1.1)
    assert run.progress == (1, 4)


def test_a_run_needs_a_stage() -> None:
    with pytest.raises(ValueError):
        DarkTareRun(DarkTareSettings(stages=()), now_s=0.0)
