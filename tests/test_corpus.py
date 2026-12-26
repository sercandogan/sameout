from __future__ import annotations

from sameout.adapters.duckdb import DuckDBAdapter
from sameout.config.settings import Config
from sameout.engine.check import check_equivalence
from tests.corpus.cases import CASES


def test_corpus_has_enough_pairs() -> None:
    assert len(CASES) >= 30
    kinds = {c["kind"] for c in CASES}
    assert "regression" in kinds
    assert "equivalent" in kinds


def test_corpus_catch_rate_and_no_false_alarms(adapter: DuckDBAdapter) -> None:
    misses: list[str] = []
    false_alarms: list[str] = []
    for case in CASES:
        cfg = Config.for_test(preset="exact", key=case.get("key"))
        result = check_equivalence(case["old"], case["new"], adapter, cfg)
        expect = case["expect"]
        if case["kind"] == "equivalent":
            if result.verdict not in {"identical", "equivalent"}:
                false_alarms.append(f"{case['id']}: {result.verdict} {result.findings} {result.message}")
        else:
            if result.verdict != "changed":
                misses.append(f"{case['id']}: {result.verdict} {result.findings} {result.message}")
        if expect == "identical" and result.verdict != "identical":
            false_alarms.append(f"{case['id']} expected identical, got {result.verdict}")
        if expect == "changed" and result.verdict != "changed":
            misses.append(f"{case['id']} expected changed, got {result.verdict}")
    assert not misses, "missed regressions:\n" + "\n".join(misses)
    assert not false_alarms, "false alarms:\n" + "\n".join(false_alarms)
