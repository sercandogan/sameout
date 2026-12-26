"""Shared Pydantic model configuration."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class SameoutModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class FrozenModel(SameoutModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)
