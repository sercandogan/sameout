select
    o.order_id,
    c.region,
    o.amount
from staging.stg_orders as o
join staging.stg_customers as c
    on c.customer_id = o.customer_id
