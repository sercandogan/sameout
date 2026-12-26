"""Paired old/new SQL covering regressions and equivalent refactors."""

from __future__ import annotations

from typing import TypedDict


class Case(TypedDict, total=False):
    id: str
    kind: str
    key: str
    old: str
    new: str
    expect: str


CASES: list[Case] = [
    {
        "id": "fanout_join",
        "kind": "regression",
        "key": "order_id",
        "expect": "changed",
        "old": """
            SELECT o.order_id, o.amount
            FROM orders o
        """,
        "new": """
            SELECT o.order_id, o.amount
            FROM orders o
            JOIN order_items i ON i.order_id = o.order_id
        """,
    },
    {
        "id": "left_to_inner",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT c.customer_id, o.order_id
            FROM customers c
            LEFT JOIN orders o ON o.customer_id = c.customer_id AND o.status = 'refund'
        """,
        "new": """
            SELECT c.customer_id, o.order_id
            FROM customers c
            INNER JOIN orders o ON o.customer_id = c.customer_id AND o.status = 'refund'
        """,
    },
    {
        "id": "removed_distinct",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT DISTINCT customer_id FROM orders
        """,
        "new": """
            SELECT customer_id FROM orders
        """,
    },
    {
        "id": "moved_filter",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT o.order_id, o.amount
            FROM orders o
            JOIN customers c ON c.customer_id = o.customer_id
            WHERE c.region = 'west' AND o.amount > 15
        """,
        "new": """
            SELECT o.order_id, o.amount
            FROM orders o
            JOIN customers c ON c.customer_id = o.customer_id
            WHERE c.region = 'west' AND o.amount > 20
        """,
    },
    {
        "id": "coalesce_null_shift",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT order_id, status FROM orders
        """,
        "new": """
            SELECT order_id, COALESCE(status, 'paid') AS status FROM orders
        """,
    },
    {
        "id": "schema_drop_column",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT order_id, customer_id, amount FROM orders
        """,
        "new": """
            SELECT order_id, customer_id FROM orders
        """,
    },
    {
        "id": "extra_where",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT order_id, amount FROM orders WHERE status = 'paid'
        """,
        "new": """
            SELECT order_id, amount FROM orders WHERE status = 'paid' AND amount > 12
        """,
    },
    {
        "id": "wrong_join_key",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT o.order_id, c.region
            FROM orders o
            JOIN customers c ON c.customer_id = o.customer_id
        """,
        "new": """
            SELECT o.order_id, c.region
            FROM orders o
            JOIN customers c ON c.customer_id = o.order_id
        """,
    },
    {
        "id": "groupby_missing",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT customer_id, SUM(amount) AS total
            FROM orders
            GROUP BY customer_id
        """,
        "new": """
            SELECT customer_id, SUM(amount) AS total, status
            FROM orders
            GROUP BY customer_id, status
        """,
    },
    {
        "id": "status_filter_drop",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT order_id FROM orders WHERE status = 'paid'
        """,
        "new": """
            SELECT order_id FROM orders
        """,
    },
    {
        "id": "cte_rewrite",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT order_id, amount FROM orders WHERE status = 'paid'
        """,
        "new": """
            WITH paid AS (
              SELECT order_id, amount FROM orders WHERE status = 'paid'
            )
            SELECT order_id, amount FROM paid
        """,
    },
    {
        "id": "alias_formatting",
        "kind": "equivalent",
        "expect": "identical",
        "old": "SELECT order_id, amount FROM orders WHERE amount > 10",
        "new": """
            SELECT
              o.order_id AS order_id,
              o.amount AS amount
            FROM orders AS o
            WHERE o.amount > 10
        """,
    },
    {
        "id": "reordered_joins",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT o.order_id, c.region, p.category
            FROM orders o
            JOIN customers c ON c.customer_id = o.customer_id
            JOIN order_items i ON i.order_id = o.order_id
            JOIN products p ON p.product_id = i.product_id
        """,
        "new": """
            SELECT o.order_id, c.region, p.category
            FROM products p
            JOIN order_items i ON p.product_id = i.product_id
            JOIN orders o ON i.order_id = o.order_id
            JOIN customers c ON c.customer_id = o.customer_id
        """,
    },
    {
        "id": "subquery_vs_cte",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT order_id, amount
            FROM (SELECT order_id, amount, status FROM orders) s
            WHERE status = 'paid'
        """,
        "new": """
            WITH s AS (SELECT order_id, amount, status FROM orders)
            SELECT order_id, amount FROM s WHERE status = 'paid'
        """,
    },
    {
        "id": "predicate_order",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT order_id FROM orders WHERE status = 'paid' AND amount > 12
        """,
        "new": """
            SELECT order_id FROM orders WHERE amount > 12 AND status = 'paid'
        """,
    },
    {
        "id": "inner_join_order",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT o.order_id, c.name
            FROM orders o
            INNER JOIN customers c ON o.customer_id = c.customer_id
        """,
        "new": """
            SELECT o.order_id, c.name
            FROM customers c
            INNER JOIN orders o ON o.customer_id = c.customer_id
        """,
    },
    {
        "id": "redundant_distinct_unique_key",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT order_id, amount FROM orders
        """,
        "new": """
            SELECT DISTINCT order_id, amount FROM orders
        """,
    },
    {
        "id": "union_all_rewrite",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT order_id FROM orders WHERE status = 'paid' OR status = 'refund'
        """,
        "new": """
            SELECT order_id FROM orders WHERE status = 'paid'
            UNION ALL
            SELECT order_id FROM orders WHERE status = 'refund'
        """,
    },
    {
        "id": "window_rank_filter",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT order_id, amount
            FROM (
              SELECT order_id, amount,
                     ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY amount DESC, order_id) AS rn
              FROM orders
            ) s
            WHERE rn = 1
        """,
        "new": """
            SELECT order_id, amount
            FROM (
              SELECT order_id, amount,
                     ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY amount DESC, order_id) AS rn
              FROM orders
            ) s
            WHERE rn <= 2
        """,
    },
    {
        "id": "nested_cte_filter_drop",
        "kind": "regression",
        "expect": "changed",
        "old": """
            WITH paid AS (
              SELECT order_id, customer_id, amount FROM orders WHERE status = 'paid'
            ),
            west AS (
              SELECT p.order_id, p.amount
              FROM paid p
              JOIN customers c ON c.customer_id = p.customer_id
              WHERE c.region = 'west'
            )
            SELECT order_id, amount FROM west
        """,
        "new": """
            WITH paid AS (
              SELECT order_id, customer_id, amount FROM orders WHERE status = 'paid'
            ),
            west AS (
              SELECT p.order_id, p.amount
              FROM paid p
              JOIN customers c ON c.customer_id = p.customer_id
            )
            SELECT order_id, amount FROM west
        """,
    },
    {
        "id": "having_threshold",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT customer_id, SUM(amount) AS total
            FROM orders
            GROUP BY customer_id
            HAVING SUM(amount) > 40
        """,
        "new": """
            SELECT customer_id, SUM(amount) AS total
            FROM orders
            GROUP BY customer_id
            HAVING SUM(amount) > 80
        """,
    },
    {
        "id": "left_join_predicate_to_where",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT c.customer_id, o.order_id
            FROM customers c
            LEFT JOIN orders o
              ON o.customer_id = c.customer_id AND o.status = 'refund'
        """,
        "new": """
            SELECT c.customer_id, o.order_id
            FROM customers c
            LEFT JOIN orders o ON o.customer_id = c.customer_id
            WHERE o.status = 'refund'
        """,
    },
    {
        "id": "union_vs_union_all",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT customer_id FROM orders WHERE status = 'paid'
            UNION
            SELECT customer_id FROM orders WHERE amount > 12
        """,
        "new": """
            SELECT customer_id FROM orders WHERE status = 'paid'
            UNION ALL
            SELECT customer_id FROM orders WHERE amount > 12
        """,
    },
    {
        "id": "coalesce_discount_null_trap",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT order_id, discount FROM orders
        """,
        "new": """
            SELECT order_id, COALESCE(discount, 0) AS discount FROM orders
        """,
    },
    {
        "id": "timestamp_to_date_cast",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT order_id, ordered_at FROM orders
        """,
        "new": """
            SELECT order_id, CAST(ordered_at AS DATE) AS ordered_at FROM orders
        """,
    },
    {
        "id": "duplicate_key_fanout",
        "kind": "regression",
        "key": "order_id",
        "expect": "changed",
        "old": """
            SELECT order_id, qty FROM order_items
        """,
        "new": """
            SELECT i.order_id, i.qty
            FROM order_items i
            JOIN order_items j ON j.order_id = i.order_id
        """,
    },
    {
        "id": "where_vs_having",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT customer_id, COUNT(*) AS n
            FROM orders
            WHERE amount > 15
            GROUP BY customer_id
        """,
        "new": """
            SELECT customer_id, COUNT(*) AS n
            FROM orders
            GROUP BY customer_id
            HAVING COUNT(*) > 1
        """,
    },
    {
        "id": "boolean_flag_drop",
        "kind": "regression",
        "expect": "changed",
        "old": """
            SELECT order_id, is_priority FROM orders WHERE is_priority
        """,
        "new": """
            SELECT order_id, is_priority FROM orders
        """,
    },
    {
        "id": "window_sum_rewrite",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT order_id, customer_id,
                   SUM(amount) OVER (PARTITION BY customer_id) AS customer_total
            FROM orders
        """,
        "new": """
            SELECT o.order_id, o.customer_id, t.customer_total
            FROM orders o
            JOIN (
              SELECT customer_id, SUM(amount) AS customer_total
              FROM orders
              GROUP BY customer_id
            ) t ON t.customer_id = o.customer_id
        """,
    },
    {
        "id": "nested_cte_flatten",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            WITH paid AS (
              SELECT order_id, amount FROM orders WHERE status = 'paid'
            ),
            high AS (
              SELECT order_id, amount FROM paid WHERE amount > 15
            )
            SELECT order_id, amount FROM high
        """,
        "new": """
            SELECT order_id, amount
            FROM orders
            WHERE status = 'paid' AND amount > 15
        """,
    },
    {
        "id": "having_equivalent_filter",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT customer_id, SUM(amount) AS total
            FROM orders
            WHERE status = 'paid'
            GROUP BY customer_id
            HAVING SUM(amount) > 30
        """,
        "new": """
            WITH paid AS (
              SELECT customer_id, SUM(amount) AS total
              FROM orders
              WHERE status = 'paid'
              GROUP BY customer_id
            )
            SELECT customer_id, total FROM paid WHERE total > 30
        """,
    },
    {
        "id": "date_cast_equivalent",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT order_id, CAST(ordered_at AS DATE) AS ordered_on FROM orders
        """,
        "new": """
            SELECT order_id, ordered_at::DATE AS ordered_on FROM orders
        """,
    },
    {
        "id": "coalesce_equivalent",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT order_id, COALESCE(status, 'unknown') AS status FROM orders
        """,
        "new": """
            SELECT order_id, CASE WHEN status IS NULL THEN 'unknown' ELSE status END AS status
            FROM orders
        """,
    },
    {
        "id": "union_all_disjoint",
        "kind": "equivalent",
        "expect": "identical",
        "old": """
            SELECT order_id FROM orders WHERE status = 'paid' OR status = 'refund'
        """,
        "new": """
            SELECT order_id FROM orders WHERE status = 'refund'
            UNION ALL
            SELECT order_id FROM orders WHERE status = 'paid'
        """,
    },
]
