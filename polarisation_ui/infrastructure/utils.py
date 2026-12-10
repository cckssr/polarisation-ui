"""Infrastructure-layer utilities — folder naming helpers for the Dropbox hierarchy."""

import re
from collections.abc import Sequence
from datetime import date


def sanitize_subterm_for_folder(subterm: str, max_length: int = 20) -> str:
    """Sanitize a subterm string for safe use in a directory name.

    Replaces whitespace with underscores, removes characters that are not
    alphanumeric, underscores, or hyphens, then truncates to *max_length*.
    """
    cleaned = re.sub(r"\s+", "_", subterm.strip())
    cleaned = re.sub(r"[^\w\-]", "", cleaned)
    return cleaned[:max_length]


def create_dropbox_foldername(
    group_letter: str,
    tk_designation: str,
    sanitized_subterm: str = "",
    *,
    weekday_names: Sequence[str],
    today: date | None = None,
) -> str:
    """Build the Dropbox folder name for a measurement group.

    Format: ``<Weekday><Group><TK>[-<Subterm>]``, e.g. ``MoATK08-Polariser``.
    ``weekday_names`` holds the seven abbreviations from Monday to Sunday (``save.weekday_names``
    in config.json): the name must not depend on the system locale. ``today`` defaults to the
    current date.
    """
    if len(weekday_names) != 7:
        raise ValueError(f"expected 7 weekday names, got {len(weekday_names)}")
    day = weekday_names[(today or date.today()).weekday()]
    base = f"{day}{group_letter}{tk_designation}"
    if sanitized_subterm:
        return f"{base}-{sanitized_subterm}"
    return base
