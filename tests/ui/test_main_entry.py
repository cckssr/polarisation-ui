"""Tests for the ``main.py`` entry point wiring (no window is shown)."""

from __future__ import annotations

import pytest

from polarisation_ui import main as app_main


class _FakeLauncher:
    created: list[dict[str, object]] = []

    def __init__(self, **kwargs: object) -> None:
        _FakeLauncher.created.append(kwargs)

    def start(self) -> None:
        pass


class _FakeApp:
    def exec(self) -> int:
        return 0


@pytest.mark.parametrize(("simulate", "persist"), [(True, False), (False, True)])
def test_simulated_bench_never_persists(
    monkeypatch: pytest.MonkeyPatch, simulate: bool, persist: bool
) -> None:
    _FakeLauncher.created = []
    monkeypatch.setattr(app_main, "Launcher", _FakeLauncher)

    with pytest.raises(SystemExit):
        app_main._run_main(_FakeApp(), profile="expert", simulate=simulate)  # type: ignore[arg-type]

    assert _FakeLauncher.created[0]["simulate"] is simulate
    assert _FakeLauncher.created[0]["persist"] is persist
