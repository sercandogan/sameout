from __future__ import annotations

from sameout.engine.models import CheckResult
from sameout.engine.report import format_markdown, format_text
from sameout.fuzz.search import FuzzResult, format_fuzz_text


def test_text_and_markdown_are_scannable() -> None:
    result = CheckResult(
        verdict="changed",
        dialect="duckdb",
        rows={"old_n": 120, "new_n": 300},
        findings=[
            {
                "code": "fanout",
                "message": "join fan-out or duplicate keys increased",
                "severity": "error",
            }
        ],
        stages_run=[1, 2, 3],
    )
    text = format_text(result)
    assert "verdict: changed" in text
    assert "delta=+180" in text
    assert "failing checks:" in text
    markdown = format_markdown(result, title="orders.sql")
    assert "**Verdict:** `changed`" in markdown
    assert "### Failing checks" in markdown
    assert "+180" in markdown


def test_fuzz_text_aligns_counterexample_table() -> None:
    result = FuzzResult(
        verdict="changed",
        examples_run=4,
        seed=0,
        max_examples=50,
        counterexample={
            "tables": {
                "orders": [
                    {"order_id": 1, "status": "paid"},
                    {"order_id": 2, "status": None},
                ]
            },
            "old_n": 1,
            "new_n": 2,
            "old_result": [[1]],
            "new_result": [[1], [2]],
        },
    )
    text = format_fuzz_text(result)
    assert "orders (2 rows):" in text
    assert "order_id | status" in text
    assert "NULL" in text


def test_numeric_note_shows_signed_changes_without_losing_precision() -> None:
    result = CheckResult(
        verdict="changed",
        findings=[
            {
                "code": "numeric_drift",
                "column": "amount",
                "severity": "info",
                "message": "shift",
                "old_min": None,
                "new_min": 0,
                "old_mean": 5.25,
                "new_mean": 4,
                "old_max": "9007199254740992.01",
                "new_max": "9007199254740992.02",
            }
        ],
    )
    text = " ".join(format_text(result).split())
    assert "numeric_drift [amount]" in text
    assert "Metric Before After Delta" in text
    assert "Min NULL 0 n/a" in text
    assert "Mean 5.25 4 -1.25" in text
    assert "Max 9007199254740992.01 9007199254740992.02 +0.01" in text
    assert "Metric" not in format_markdown(result)


def test_rate_and_key_changes_use_column_and_key_metrics() -> None:
    result = CheckResult(
        verdict="changed",
        columns=[{"name": "amount", "old_null_rate": 0.25, "new_null_rate": 0.1}],
        findings=[
            {"code": "null_rate", "column": "amount", "message": "shift"},
            {"code": "key_groups", "key": "id", "message": "shift", "old_groups": 4, "new_groups": 3},
            {"code": "categorical_drift", "column": "status", "message": "shift", "psi": 0.5, "js": 0.2},
        ],
    )
    text = " ".join(format_text(result).split())
    assert "NULL rate 25% 10% -15 pp" in text
    assert "Key groups 4 3 -1" in text
    assert "PSI=0.5" in text and "JS=0.2" in text


def test_delta_is_computed_before_display_rounding() -> None:
    result = CheckResult(
        verdict="changed",
        findings=[
            {
                "code": "numeric_drift",
                "message": "shift",
                "column": "price",
                "old_mean": 1.000000049,
                "new_mean": 1.000000051,
            }
        ],
    )
    assert "+0.000000002" in format_text(result)
