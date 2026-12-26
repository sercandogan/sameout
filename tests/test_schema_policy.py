
from sameout.adapters.duckdb import DuckDBAdapter
from sameout.config.settings import Config, SchemaPolicy
from sameout.engine.check import check_equivalence


def test_addition_checks_existing_values(adapter: DuckDBAdapter) -> None:
    cfg = Config.for_test(
        preset="exact",
        key="id",
        schema_policy=SchemaPolicy(allow_added_columns=True),
    )
    old = "SELECT 1 AS id, 10 AS amount"
    new = "SELECT 1 AS id, 10 AS amount, 2 AS discount"
    assert check_equivalence(old, new, adapter, Config.for_test(preset="exact")).exit_code == 1
    result = check_equivalence(old, new, adapter, cfg)
    assert result.verdict == "equivalent"
    assert result.schema_changes[0].column == "discount"


def test_shared_order_and_removals(adapter: DuckDBAdapter) -> None:
    cfg = Config.for_test(
        preset="exact",
        schema_policy=SchemaPolicy(
            allow_added_columns=True,
            allow_removed_columns=True,
            allow_reordered_columns=True,
        ),
    )
    old = "SELECT 1 AS a, 2 AS b"
    new = "SELECT 2 AS b, 3 AS c, 1 AS a"
    assert check_equivalence(old, new, adapter, Config.for_test(preset="exact")).exit_code == 1
    result = check_equivalence(old, new, adapter, cfg)
    assert result.verdict == "equivalent"
    assert {c.change for c in result.schema_changes} == {"added", "order"}
