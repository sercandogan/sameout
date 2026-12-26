from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from sameout.adapters.duckdb import DuckDBAdapter

WAREHOUSE_SQL = """
CREATE TABLE customers (
  customer_id INTEGER,
  name VARCHAR,
  region VARCHAR
);
CREATE TABLE orders (
  order_id INTEGER,
  customer_id INTEGER,
  amount DOUBLE,
  status VARCHAR,
  discount DOUBLE,
  ordered_at TIMESTAMP,
  is_priority BOOLEAN
);
CREATE TABLE order_items (
  item_id INTEGER,
  order_id INTEGER,
  product_id INTEGER,
  qty INTEGER,
  price DOUBLE
);
CREATE TABLE products (
  product_id INTEGER,
  category VARCHAR,
  name VARCHAR
);

INSERT INTO customers
SELECT i, 'c' || i, CASE WHEN i % 3 = 0 THEN 'west' WHEN i % 3 = 1 THEN 'east' ELSE 'north' END
FROM range(1, 41) r(i);

INSERT INTO orders
SELECT
  i,
  1 + (i % 40),
  CAST(10 + (i % 17) AS DOUBLE) + 0.25,
  CASE WHEN i % 11 = 0 THEN NULL WHEN i % 5 = 0 THEN 'refund' ELSE 'paid' END,
  CASE WHEN i % 9 = 0 THEN NULL ELSE CAST((i % 4) AS DOUBLE) END,
  TIMESTAMP '2024-01-01 08:00:00' + (i * INTERVAL 1 DAY),
  (i % 2 = 0)
FROM range(1, 121) r(i);

INSERT INTO products
SELECT i, CASE WHEN i % 2 = 0 THEN 'hardware' ELSE 'software' END, 'p' || i
FROM range(1, 16) r(i);

INSERT INTO order_items
SELECT
  i,
  1 + (i % 120),
  1 + (i % 15),
  1 + (i % 4),
  CAST(3 + (i % 8) AS DOUBLE)
FROM range(1, 301) r(i);
"""


def build_warehouse(path: Path) -> None:
    if path.exists():
        path.unlink()
    con = duckdb.connect(str(path))
    con.execute(WAREHOUSE_SQL)
    con.close()


@pytest.fixture(scope="session")
def warehouse_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("wh") / "warehouse.duckdb"
    build_warehouse(path)
    return path


@pytest.fixture
def adapter(warehouse_path: Path) -> DuckDBAdapter:
    adp = DuckDBAdapter(warehouse_path, timeout_s=30)
    try:
        yield adp
    finally:
        adp.close()
