-- Build a local DuckDB warehouse from Jaffle Shop seeds and compiled staging models.

CREATE OR REPLACE TABLE raw_customers AS
SELECT
  CAST(id AS INTEGER) AS id,
  first_name,
  last_name
FROM read_csv('examples/seeds/raw_customers.csv', header = true);

CREATE OR REPLACE TABLE raw_orders AS
SELECT
  CAST(id AS INTEGER) AS id,
  CAST(user_id AS INTEGER) AS user_id,
  CAST(order_date AS DATE) AS order_date,
  status
FROM read_csv('examples/seeds/raw_orders.csv', header = true);

CREATE OR REPLACE TABLE raw_payments AS
SELECT
  CAST(id AS INTEGER) AS id,
  CAST(order_id AS INTEGER) AS order_id,
  payment_method,
  CAST(amount AS INTEGER) AS amount
FROM read_csv('examples/seeds/raw_payments.csv', header = true);

-- Compiled from models/staging/stg_customers.sql
CREATE OR REPLACE TABLE stg_customers AS
SELECT
  id AS customer_id,
  first_name,
  last_name
FROM raw_customers;

-- Compiled from models/staging/stg_orders.sql
CREATE OR REPLACE TABLE stg_orders AS
SELECT
  id AS order_id,
  user_id AS customer_id,
  order_date,
  status
FROM raw_orders;

-- Compiled from models/staging/stg_payments.sql
CREATE OR REPLACE TABLE stg_payments AS
SELECT
  id AS payment_id,
  order_id,
  payment_method,
  amount / 100 AS amount
FROM raw_payments;
