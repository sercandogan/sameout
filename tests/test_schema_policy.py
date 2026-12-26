from pathlib import Path

from sameout.adapters.duckdb import DuckDBAdapter
from sameout.config.settings import Config, load_config
from sameout.engine.check import check_equivalence


def test_addition_checks_existing_values(adapter: DuckDBAdapter, tmp_path: Path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text('[models.orders]\nkey = "id"\n[models.orders.schema]\nallow_added_columns = true\n')
    cfg = load_config(path).for_model("orders.sql")
    old = "SELECT 1 AS id, 10 AS amount"
    new = "SELECT 1 AS id, 10 AS amount, 2 AS discount"
    assert check_equivalence(old, new, adapter).exit_code == 1
    result = check_equivalence(old, new, adapter, cfg)
    assert result.verdict == "equivalent"
    assert result.schema_changes[0].column == "discount"
    changed = check_equivalence(old, new.replace("10", "11"), adapter, cfg)
    assert changed.exit_code == 1
    assert changed.findings[0].code == "keyed_mismatch"
    assert changed.schema_changes == result.schema_changes


def test_shared_order_and_removals(adapter: DuckDBAdapter, tmp_path: Path) -> None:
    path = tmp_path / "sameout.toml"
    path.write_text(
        "[sameout]\n[schema]\nallow_added_columns = true\n"
        "[models.orders.schema]\nallow_removed_columns = true\nallow_reordered_columns = true\n"
    )
    cfg = load_config(path)
    old = "SELECT 1 AS a, 2 AS b"
    new = "SELECT 2 AS b, 3 AS c, 1 AS a"
    assert check_equivalence(old, new, adapter, cfg).exit_code == 1
    model = cfg.for_model("orders.sql")
    result = check_equivalence(old, new, adapter, model)
    assert result.verdict == "equivalent"
    assert {c.change for c in result.schema_changes} == {"added", "order"}
    assert check_equivalence(new, old, adapter, model).verdict == "equivalent"
    assert check_equivalence(new, "SELECT 9 AS a", adapter, model).exit_code == 1
    assert check_equivalence(old, "SELECT 1 AS c", adapter, model).exit_code == 1


def test_type_changes_compare_text_and_protect_keys(adapter: DuckDBAdapter) -> None:
    cfg = Config.model_validate({"schema": {"allow_type_changes": True}})
    old = "SELECT 12 AS amount"
    new = "SELECT '12' AS amount"
    assert check_equivalence(old, new, adapter).exit_code == 1
    assert check_equivalence(old, new, adapter, cfg).verdict == "equivalent"
    assert check_equivalence(old, new.replace("12", "012"), adapter, cfg).exit_code == 1
    assert check_equivalence(old, new, adapter, cfg.merged(key="amount")).exit_code == 1
