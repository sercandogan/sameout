"""User-facing preset names and default tolerances."""

from __future__ import annotations

from typing import Literal

Preset = Literal["exact", "tight", "balanced", "loose"]

PRESET_TOLERANCE: dict[Preset, float | None] = {
    "exact": None,
    "tight": 0.001,
    "balanced": 0.005,
    "loose": 0.02,
}


def tolerance_label(rel: float | None) -> str:
    if rel is None:
        return "exact row match"
    pct = rel * 100
    if pct >= 1:
        return f"±{pct:g}%"
    return f"±{pct:.4g}%" if pct < 0.1 else f"±{pct:g}%"
