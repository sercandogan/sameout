from types import SimpleNamespace
from unittest.mock import MagicMock

from sameout.adapters.postgres import PostgresAdapter
from sameout.sqlgen.dialects import classify_type, get_dialect


def test_postgres_describe_resolves_driver_type_codes() -> None:
    adapter = PostgresAdapter.__new__(PostgresAdapter)
    adapter._conn = MagicMock()
    cursor = adapter._conn.cursor.return_value.__enter__.return_value
    types = {23: "int4", 1700: "numeric", 701: "float8", 25: "text", 16: "bool", 1082: "date"}
    cursor.description = [SimpleNamespace(name=name, type_code=oid) for oid, name in types.items()]
    adapter._conn.adapters.types.get.side_effect = lambda oid: SimpleNamespace(name=types[oid])
    described = adapter.describe("SELECT * FROM orders")
    assert [classify_type(t) for _, t in described] == ["int", "float", "float", "string", "bool", "temporal"]


def test_postgres_hash_is_integer_for_bit_xor() -> None:
    dialect = get_dialect("postgres")
    assert dialect.row_hash("enc").endswith("::bigint)")
    assert "NUMERIC" in dialect.sum_wide("h1")
