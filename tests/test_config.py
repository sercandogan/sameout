from __future__ import annotations

from pathlib import Path

import pytest

from sameout.common.errors import UsageError
from sameout.config.settings import load_config


def test_load_simple_config(tmp_path: Path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text(
        "\n".join(
            [
                'preset = "loose"',
                'key = "id"',
                "allow_nondeterministic = true",
                "timeout_s = 90",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.preset == "loose"
    assert cfg.display_tolerance == 0.02
    assert cfg.key == "id"
    assert cfg.allow_nondeterministic is True
    assert cfg.timeout_s == 90


def test_load_snowflake_and_dbt_sections(tmp_path: Path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text(
        "\n".join(
            [
                'preset = "balanced"',
                "[snowflake]",
                'account = "acct"',
                'user = "analyst"',
                "[dbt]",
                'project_dir = "warehouse"',
                "compile = false",
                'profile = "sameout"',
                'target = "dev"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.dbt.profile == "sameout"
    assert cfg.dbt.target == "dev"
    assert cfg.snowflake.account == "acct"
    assert cfg.dbt.project_dir == "warehouse"


def test_invalid_values_are_usage_errors(tmp_path: Path) -> None:
    path = tmp_path / "sameout.toml"
    for body in (
        'preset = "statistcal"',
        '[checks]\nrow_count = "info"',
        "timeout_s = 0",
    ):
        path.write_text(body)
        with pytest.raises(UsageError):
            load_config(path)


def test_personal_config_is_a_fallback(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    personal = tmp_path / "personal.toml"
    personal.write_text('preset = "balanced"\n')
    monkeypatch.setenv("SAMEOUT_CONFIG", str(personal))
    assert load_config().preset == "balanced"
    (tmp_path / "sameout.toml").write_text('preset = "exact"\n')
    assert load_config().preset == "exact"
    assert load_config(personal).preset == "balanced"
