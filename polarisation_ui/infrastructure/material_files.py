"""Read optical-constant tables (wavelength, n, k) for the ellipsometry substrate model."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from polarisation_ui.core.spectro_ellipsometry import parse_nk_table


def load_nk_table(
    path: Path | str,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """Wavelengths (nm), n and k of a material text file (see ``parse_nk_table``).

    Raises:
        ValueError: if the file cannot be read or holds fewer than two data rows.
    """
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ValueError(str(exc)) from exc
    return parse_nk_table(text)
