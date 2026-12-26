"""Model settings work with ordinary SQL files and dbt projects alike."""

import json
from pathlib import Path

import pytest

from sameout.cli import main
from sameout.common.errors import UsageError
from sameout.config.settings import load_config
from tests.test_git_check import _git, _init_repo

OLD = "SELECT * FROM (VALUES (1, 10), (2, 20)) t(id, amount)"
NEW = "SELECT * FROM (VALUES (1, 20), (2, 10)) t(id, amount)"


def test_plain_git_models_and_zero_config(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SAMEOUT_CONFIG", raising=False)
    repo, db = _init_repo(tmp_path)
    monkeypatch.chdir(repo)
    Path("reports").mkdir()
    models = ["reports/orders.sql", "customers.sql", "daily.sql", "other.sql"]
    for path in models:
        Path(path).write_text(OLD)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "models")
    for path in models:
        Path(path).write_text(NEW)
    args = ["check", "--base", "HEAD", "--db", str(db), "--format", "json"]
    assert main(args) == 1
    assert all(c["verdict"] == "changed" for c in json.loads(capsys.readouterr().out)["checks"])

    Path("sameout.toml").write_text(
        '[models.orders]\nkey = ["id", "amount"]\n[models.customers]\nkey = "id"\n'
        '[models.daily]\nmode = "statistical"\n'
    )
    assert main(args) == 1
    reports = {c["path"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    assert reports["reports/orders.sql"]["findings"][0]["key"] == ["id", "amount"]
    assert reports["customers.sql"]["findings"][0]["key"] == "id"
    assert reports["daily.sql"]["verdict"] == "equivalent"
    assert reports["other.sql"]["verdict"] == "changed"
    assert main([*args, "daily.sql", "--mode", "strict"]) == 1


def test_query_matches_new_filename_and_cli_overrides(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("base.sql").write_text(OLD)
    Path("orders.sql").write_text(NEW)
    Path("sameout.toml").write_text('[models.orders]\nkey = ["id", "missing"]\n')
    args = ["query", "--old", "base.sql", "--new", "orders.sql", "--db", ":memory:", "--format", "json"]
    assert main(args) == 2
    assert "missing" in capsys.readouterr().err
    assert main([*args, "--key", "id", "--key", "amount"]) == 1
    assert json.loads(capsys.readouterr().out)["findings"][0]["key"] == ["id", "amount"]


def test_composite_key_groups_and_fanout(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("base.sql").write_text('SELECT * FROM (VALUES (1, NULL), (1, 2), (2, 2)) t("order id", item)')
    Path("items.sql").write_text('SELECT * FROM (VALUES (1, NULL), (1, NULL), (2, 2)) t("order id", item)')
    Path("sameout.toml").write_text('[models.items]\nkey = ["order id", "item"]\n')
    pair = ["--old", "base.sql", "--new", "items.sql"]
    assert main(["query", *pair, "--db", ":memory:", "--format", "json"]) == 1
    findings = {f["code"]: f for f in json.loads(capsys.readouterr().out)["findings"]}
    assert findings["fanout"]["old_dup_keys"] == 0
    assert findings["fanout"]["new_dup_keys"] == 1
    assert findings["key_groups"]["old_groups"] == 3
    assert findings["key_groups"]["new_groups"] == 2
    assert main(["sql", *pair, "--dialect", "duckdb"]) == 0
    assert 'GROUP BY "order id", "item"' in capsys.readouterr().out


def test_model_overrides_merge_only_explicit_settings(tmp_path: Path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text(
        '[stats.margins]\nfloat_decimals = 2\n[checks]\nnull_rate = "info"\n'
        '[models.daily]\nmode = "statistical"\n[models.daily.checks]\nrow_count = "info"\n'
    )
    cfg = load_config(path)
    daily = cfg.for_model("reports/daily.sql")
    assert daily.float_decimals == 2 and daily.mode == "statistical"
    assert daily.checks.row_count == daily.checks.null_rate == "info"
    assert cfg.checks.row_count == "error" and cfg.mode == "strict"


@pytest.mark.parametrize("value", ["key = []", 'key = ["id", " "]', 'key = ["id", "id"]', 'kee = "id"'])
def test_invalid_model_config_is_rejected(tmp_path: Path, value: str) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text("[models.orders]\n" + value)
    with pytest.raises(UsageError, match="models.orders"):
        load_config(path)


def test_second_key_component_is_exact_even_when_values_round_equal(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("old.sql").write_text("SELECT 1 AS id, 1.001::DOUBLE AS part")
    Path("items.sql").write_text("SELECT 1 AS id, 1.002::DOUBLE AS part")
    Path("sameout.toml").write_text('[models.items]\nkey = ["id", "part"]\nfloat_decimals = 2\n')
    args = ["query", "--old", "old.sql", "--new", "items.sql", "--db", ":memory:"]
    assert main(args) == 1
    assert "keyed_mismatch" in capsys.readouterr().out
    assert main([*args, "--key", "id"]) == 0


def test_empty_global_key_remains_unkeyed(tmp_path: Path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text('key = ""')
    assert load_config(path).key is None


@pytest.mark.parametrize(
    "flags",
    [
        ["--key", "order_id,product_id"],
        ["--key", "order_id, product_id"],
        ["--key", "order_id", "--key", "product_id"],
    ],
)
def test_composite_key_cli_syntax(flags):
    from sameout.cli.parser import build_parser
    from sameout.cli.validate import validate_namespace

    parser = build_parser()
    for command in (["check", "--base", "HEAD"], ["query", "--old", "a", "--new", "b"], ["sql", "a", "--base", "HEAD"]):
        options = validate_namespace(parser.parse_args([*command, *flags]))
        assert options.key == ("order_id", "product_id")


@pytest.mark.parametrize("key", ["id,", ",id", "id, ,amount", "id, id"])
def test_invalid_comma_keys_are_usage_errors(key, capsys):
    assert main(["query", "--old", "a", "--new", "b", "--key", key]) == 2
    assert "key" in capsys.readouterr().err
