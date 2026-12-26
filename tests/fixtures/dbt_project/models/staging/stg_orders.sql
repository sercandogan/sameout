{{ config(materialized='view', schema='staging', tags=['staging']) }}

select
    order_id,
    customer_id,
    amount,
    status
from {{ source('raw', 'orders') }}
{% if is_incremental() %}
where ordered_at > (select max(ordered_at) from {{ this }})
{% else %}
where status = '{{ var("order_status", "paid") }}'
{% endif %}
