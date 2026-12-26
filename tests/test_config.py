from __future__ import annotations

from pathlib import Path

from sameout.config.settings import load_config


def test_load_config(tmp_path: Path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text(
        "\n".join(
            [
                "row_count_pct = 0.01",
                "psi = 0.2",
                "null_rate_delta = 0.05",
                "float_decimals = 4",
                'key = "id"',
                "allow_nondeterministic = true",
                "timeout_s = 90",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.row_count_pct == 0.01
    assert cfg.psi == 0.2
    assert cfg.null_rate_delta == 0.05
    assert cfg.float_decimals == 4
    assert cfg.key == "id"
    assert cfg.allow_nondeterministic is True
    assert cfg.timeout_s == 90


def test_load_snowflake_and_dbt_sections(tmp_path: Path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text(
        "\n".join(
            [
                "[stats.margins]",
                "psi_max = 0.2",
                "[snowflake]",
                'account = "acct"',
                'user = "analyst"',
                "[dbt]",
                'project_dir = "warehouse"',
                'schema = "analytics"',
                "compile = false",
                'profile = "sameout"',
                'target = "dev"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.psi == 0.2
    assert cfg.dbt.profile == "sameout"
    assert cfg.dbt.target == "dev"
    assert cfg.snowflake.account == "acct"
    assert cfg.dbt.project_dir == "warehouse"
    assert cfg.dbt.schema_name == "analytics"


def test_invalid_comparison_policy_is_usage_error(tmp_path: Path) -> None:
    import pytest

    from sameout.common.errors import UsageError

    path = tmp_path / "sameout.toml"
    for policy in (
        'mode = "statistcal"',
        '[checks]\nrow_cont = "info"',
        '[checks]\nnull_rate = "maybe"',
        "timeout_s = 0",
        "timeout_s = -1",
    ):
        path.write_text(policy)
        with pytest.raises(UsageError):
            load_config(path)


def test_personal_config_is_a_fallback(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    personal = tmp_path / "personal.toml"
    personal.write_text('mode = "statistical"')
    monkeypatch.setenv("SAMEOUT_CONFIG", str(personal))
    assert load_config().mode == "statistical"
    (tmp_path / "sameout.toml").write_text('mode = "strict"')
    assert load_config().mode == "strict"
    assert load_config(personal).mode == "statistical"
