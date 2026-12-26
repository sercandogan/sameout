from __future__ import annotations

from pathlib import Path

from sameout.cli import main
from sameout.config.settings import DEFAULT_CONFIG_NAME, starter_toml
from sameout.engine.models import CheckResult, RowMetrics
from sameout.engine.plain import format_plain


def test_init_writes_starter(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    text = Path(DEFAULT_CONFIG_NAME).read_text(encoding="utf-8")
    assert 'preset = "balanced"' in text
    assert main(["init"]) == 2
    assert main(["init", "--force"]) == 0


def test_starter_detects_dbt(tmp_path) -> None:
    (tmp_path / "dbt_project.yml").write_text("name: demo\n")
    assert "[dbt]" in starter_toml(dbt=True)


def test_plain_output_verbose(capsys) -> None:
    from sameout.config.settings import Config

    cfg = Config(preset="balanced")
    result = CheckResult(verdict="equivalent", dialect="duckdb", rows=RowMetrics(old_n=100, new_n=100))
    quiet = format_plain(result, cfg, verbose=False)
    assert "PASS" in quiet
    assert "PSI" not in quiet
    loud = format_plain(result, cfg, verbose=True)
    assert "verbose:" in loud
