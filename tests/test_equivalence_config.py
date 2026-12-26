from __future__ import annotations

import pytest

from sameout.common.errors import UsageError
from sameout.config.settings import Config, load_config


def test_sameout_table_is_rejected(tmp_path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text("[sameout]\npreset = 'exact'\n")
    with pytest.raises(UsageError, match=r"\[sameout\]"):
        load_config(path)


def test_extra_keys_are_rejected(tmp_path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text('typo_mode = "strict"\n')
    with pytest.raises(UsageError, match="typo_mode"):
        load_config(path)


def test_deprecated_stats_section_rejected(tmp_path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text('[stats]\nconfidence = 0.9\n')
    with pytest.raises(UsageError, match="preset"):
        load_config(path)


def test_presets_and_tolerance(tmp_path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text(
        """
preset = "tight"
[models.orders]
tolerance = 0.002
ignore_drift = ["legacy_flag"]
[models.orders.columns.amount]
tolerance = 0.001
ignore_drift = true
"""
    )
    cfg = load_config(path)
    assert cfg.preset == "tight"
    orders = cfg.for_model("marts/orders.sql")
    assert orders.display_tolerance == 0.002
    assert orders.is_ignore_drift("legacy_flag")
    assert orders.column_contracts()["amount"].mean_rel_tol == 0.001


def test_default_is_balanced() -> None:
    cfg = Config()
    assert cfg.preset == "balanced"
    assert cfg.mode == "statistical"
    assert cfg.display_tolerance == 0.005


def test_exact_preset_is_strict() -> None:
    cfg = Config(preset="exact")
    assert cfg.mode == "strict"
