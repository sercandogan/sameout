{{ config(materialized='table', schema='marts', tags=['finance']) }}

select
    o.order_id,
    c.region,
    o.amount
from {{ ref('stg_orders') }} as o
join {{ ref('stg_customers') }} as c
    on c.customer_id = o.customer_id
