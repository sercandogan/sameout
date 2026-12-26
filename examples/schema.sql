-- Staging tables used by the compiled Jaffle Shop orders model.
-- Column names match dbt-labs/jaffle_shop_duckdb models/staging.

CREATE TABLE stg_orders (
  order_id INTEGER,
  customer_id INTEGER,
  order_date DATE,
  status VARCHAR
);

CREATE TABLE stg_payments (
  payment_id INTEGER,
  order_id INTEGER,
  payment_method VARCHAR,
  amount DOUBLE
);
