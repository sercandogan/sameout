from __future__ import annotations

import pytest

from sameout.common.errors import UsageError
from sameout.config.settings import Config, load_config


def test_sameout_table_is_rejected(tmp_path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text("[sameout]\nmode = 'strict'\n")
    with pytest.raises(UsageError, match="root-level"):
        load_config(path)


def test_extra_keys_are_rejected(tmp_path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text('typo_mode = "strict"\n')
    with pytest.raises(UsageError, match="typo_mode"):
        load_config(path)


def test_stats_margins_and_models_columns_merge(tmp_path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text(
        """
mode = "statistical"
[stats]
confidence = 0.9
min_rows = 50
[stats.margins]
mean_rel_tol = 0.05
[models.orders]
where = "status = 'paid'"
[models.orders.columns.amount]
ignore = false
mean_rel_tol = 0.01
"""
    )
    cfg = load_config(path)
    assert cfg.stats.confidence == 0.9
    assert cfg.stats.margins.mean_rel_tol == 0.05
    orders = cfg.for_model("marts/orders.sql")
    assert orders.mode == "statistical"
    assert orders.where == "status = 'paid'"
    assert orders.column_contracts()["amount"].mean_rel_tol == 0.01


def test_legacy_flat_margin_keys_in_constructor() -> None:
    cfg = Config(row_count_pct=0.02, psi=0.15)
    assert cfg.row_count_pct == 0.02
    assert cfg.psi == 0.15
