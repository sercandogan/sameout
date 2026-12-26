{{ config(materialized='view', tags=['staging']) }}

select
    customer_id,
    region
from {{ source('raw', 'customers') }}
