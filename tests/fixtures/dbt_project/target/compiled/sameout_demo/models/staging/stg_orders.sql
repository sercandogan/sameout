select
    order_id,
    customer_id,
    amount,
    status
from raw.orders
where status = 'paid'
