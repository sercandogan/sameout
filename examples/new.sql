-- Equivalent rewrite of the compiled Jaffle Shop orders model in old.sql.
-- Same grain, columns, and payment-method pivot; join syntax and CTE layout changed.

with order_payments as (

    select
        order_id,
        sum(case when payment_method = 'credit_card' then amount else 0 end) as credit_card_amount,
        sum(case when payment_method = 'coupon' then amount else 0 end) as coupon_amount,
        sum(case when payment_method = 'bank_transfer' then amount else 0 end) as bank_transfer_amount,
        sum(case when payment_method = 'gift_card' then amount else 0 end) as gift_card_amount,
        sum(amount) as amount

    from stg_payments

    group by order_id

)

select
    o.order_id,
    o.customer_id,
    o.order_date,
    o.status,
    p.credit_card_amount,
    p.coupon_amount,
    p.bank_transfer_amount,
    p.gift_card_amount,
    p.amount
from stg_orders as o
left join order_payments as p
    using (order_id)
