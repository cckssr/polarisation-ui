"""Dark-current tare over every PD-TIA gain stage in one run.

The dark offset of the PD-TIA depends on the gain stage, so one tare measures all of them: switch
to a stage, wait until the amplifier has settled, average a number of readings, go on to the next
stage. Afterwards the offset of whichever stage is active is subtracted, and a gain change (manual
or AUTO) needs no new tare.

Pure logic without Qt or I/O: the caller switches the gain when :meth:`DarkTareRun.add` reports a
new stage and tells the run when the new stage became active.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

GAIN_STAGES: tuple[int, ...] = (1, 2, 3, 4)


@dataclass(frozen=True)
class DarkTareSettings:
    """How the tare walks the stages (``pdtia.dark_tare`` in config.json)."""

    stages: tuple[int, ...] = GAIN_STAGES
    samples_per_stage: int = 10
    settle_s: float = 0.3  # readings this soon after a gain switch are discarded

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> DarkTareSettings:
        """Build from ``{"samples_per_gain": n, "settle_ms": ms}``; missing keys keep defaults."""
        samples = data.get("samples_per_gain", cls.samples_per_stage)
        settle_ms = data.get("settle_ms", cls.settle_s * 1000.0)
        if not isinstance(samples, int) or samples < 1:
            raise ValueError(f"samples_per_gain must be a positive integer, got {samples!r}")
        if not isinstance(settle_ms, (int, float)) or settle_ms < 0:
            raise ValueError(f"settle_ms must be a non-negative number, got {settle_ms!r}")
        return cls(samples_per_stage=samples, settle_s=float(settle_ms) / 1000.0)

    @property
    def total_samples(self) -> int:
        """Readings averaged over the whole run."""
        return self.samples_per_stage * len(self.stages)


class DarkTareRun:
    """One tare run: settle, then average ``samples_per_stage`` readings, for every stage."""

    def __init__(self, settings: DarkTareSettings, now_s: float) -> None:
        """Start at the first stage; the caller has just switched to it at ``now_s``."""
        if not settings.stages:
            raise ValueError("a dark tare needs at least one gain stage")
        self.settings = settings
        self._index = 0
        self._stage_since = now_s
        self._samples: list[float] = []
        self._offsets: dict[int, float] = {}

    @property
    def stage(self) -> int | None:
        """The stage being measured, None once every stage is done."""
        stages = self.settings.stages
        return stages[self._index] if self._index < len(stages) else None

    @property
    def finished(self) -> bool:
        """True once every stage has its offset."""
        return self.stage is None

    @property
    def offsets(self) -> dict[int, float]:
        """Mean dark voltage per finished stage."""
        return dict(self._offsets)

    @property
    def progress(self) -> tuple[int, int]:
        """(readings averaged so far, readings in the whole run)."""
        done = self._index * self.settings.samples_per_stage + len(self._samples)
        return done, self.settings.total_samples

    def stage_started(self, now_s: float) -> None:
        """The gain of :attr:`stage` is active since ``now_s``: the settle time starts again."""
        self._stage_since = now_s

    def add(self, voltage: float, now_s: float) -> bool:
        """Feed one raw reading; True when the stage is complete (switch to :attr:`stage`).

        Readings during the settle time and invalid readings (NaN) are ignored.
        """
        stage = self.stage
        if stage is None or math.isnan(voltage):
            return False
        if now_s - self._stage_since < self.settings.settle_s:
            return False
        self._samples.append(voltage)
        if len(self._samples) < self.settings.samples_per_stage:
            return False
        self._offsets[stage] = sum(self._samples) / len(self._samples)
        self._samples = []
        self._index += 1
        return True
