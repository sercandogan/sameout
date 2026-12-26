"""Canonical JSON helpers for byte-identical output."""

from __future__ import annotations

import json
import math
from typing import Any

FLOAT_DIGITS = 12


def canonicalize(value: Any) -> Any:
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        rounded = round(value, FLOAT_DIGITS)
        if rounded == 0:
            return 0.0
        return rounded
    if isinstance(value, dict):
        return {str(k): canonicalize(value[k]) for k in sorted(value, key=lambda x: str(x))}
    if isinstance(value, (list, tuple)):
        return [canonicalize(v) for v in value]
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return value


def dumps(payload: Any) -> str:
    return json.dumps(canonicalize(payload), sort_keys=True, indent=2, ensure_ascii=True) + "\n"
