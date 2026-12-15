"""Dropbox folder names: German two-letter weekday, independent of the system locale."""

from __future__ import annotations

from datetime import date

import pytest

from polarisation_ui.infrastructure.config import load_config
from polarisation_ui.infrastructure.utils import create_dropbox_foldername

WEEKDAYS = load_config().get("save.weekday_names")


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 12, 7), "Mo"),
        (date(2026, 12, 8), "Di"),
        (date(2026, 12, 9), "Mi"),
        (date(2026, 12, 10), "Do"),
        (date(2026, 12, 11), "Fr"),
        (date(2026, 12, 12), "Sa"),
        (date(2026, 12, 13), "So"),
    ],
)
def test_the_folder_starts_with_the_german_two_letter_weekday(day: date, expected: str) -> None:
    name = create_dropbox_foldername("A", "TK41", weekday_names=WEEKDAYS, today=day)
    assert name == f"{expected}ATK41"


def test_the_team_is_appended_after_a_hyphen() -> None:
    name = create_dropbox_foldername(
        "B", "TK41", "Team_Rot", weekday_names=WEEKDAYS, today=date(2026, 12, 9)
    )
    assert name == "MiBTK41-Team_Rot"


def test_a_wrong_number_of_weekday_names_is_rejected() -> None:
    with pytest.raises(ValueError, match="7 weekday names"):
        create_dropbox_foldername("A", "TK41", weekday_names=["Mo", "Di"])
