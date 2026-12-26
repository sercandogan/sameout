"""Pure checks use aggregate metrics only. No warehouse fixtures are needed."""

import pytest

from sameout.config.settings import Config, StatisticalChecks
from sameout.engine import checks
from sameout.engine.models import ColumnReport, Finding, KeyMetrics, RowMetrics

ROWS = RowMetrics(old_n=10, new_n=11)
FLOAT = ColumnReport(name="amount", kind="float", null_rate_delta=0.1, nonfinite_rate_delta=0.1, psi=0.2)
TEXT = ColumnReport(name="status", kind="string", psi=0.2, js=0.0)
KEY = KeyMetrics(name="id", old_groups=10, new_groups=9, old_dups=0, new_dups=1, old_max=1, new_max=2)


def test_row_count_boundary() -> None:
    assert checks.row_count(ROWS, Config.for_test(row_count_pct=0.1)) is None
    finding = checks.row_count(ROWS, Config.for_test())
    assert finding and finding.pct == 0.1
    assert checks.row_count(RowMetrics(old_n=0, new_n=1), Config.for_test()) is not None


def test_rate_thresholds_are_independent() -> None:
    cfg = Config.for_test(null_rate_delta=0.1, nonfinite_rate_delta=0.05)
    assert checks.null_rate(FLOAT, cfg) is None
    assert checks.nonfinite_rate(FLOAT, cfg) is not None
    assert checks.nonfinite_rate(FLOAT, Config.for_test(null_rate_delta=0.1)) is None
    assert checks.null_rate(TEXT, Config.for_test()) is None


def test_numeric_drift_preserves_precision_and_ks_details() -> None:
    column = ColumnReport(name="id", kind="int", old_max=2**53, new_max=2**53 + 1, psi=0.0, ks_pvalue_bh=0.5)
    finding = checks.numeric_drift(column, Config.for_test())
    assert finding and finding.new_max == 2**53 + 1 and finding.ks_pvalue_bh == 0.5
    assert checks.numeric_drift(TEXT, Config.for_test()) is None
    assert checks.numeric_drift(FLOAT, Config.for_test(numeric_psi=0.3)) is None
    assert checks.numeric_drift(FLOAT, Config.for_test(psi=0.2)) is not None


def test_categorical_drift_uses_either_threshold() -> None:
    assert checks.categorical_drift(FLOAT, Config.for_test()) is None
    assert checks.categorical_drift(TEXT, Config.for_test(categorical_psi=0.3)) is None
    assert checks.categorical_drift(TEXT, Config.for_test(psi=0.2)) is not None
    assert checks.categorical_drift(TEXT.model_copy(update={"js": 0.1}), Config.for_test(psi=0.3)) is not None


def test_key_checks_are_independent() -> None:
    assert checks.fanout(KEY) is not None
    assert checks.key_groups(KEY) is not None
    unchanged = KEY.model_copy(update={"new_groups": 10, "new_max": 1, "new_dups": 0})
    assert checks.fanout(unchanged) is None
    assert checks.key_groups(unchanged) is None
    cfg = Config.for_test(checks=StatisticalChecks(fanout="off"))
    mismatch = Finding(code="keyed_mismatch", message="different", key="id")
    verdict, findings = checks.evaluate(mismatch, ROWS, [], KEY, cfg)
    assert verdict == "changed"
    assert {f.code for f in findings} == {"keyed_mismatch", "key_groups", "row_count"}


@pytest.mark.parametrize("code", ["row_count", "null_rate", "nonfinite_rate", "numeric_drift", "categorical_drift"])
def test_only_configured_statistical_check_blocks(code: str) -> None:
    actions = dict.fromkeys(["row_count", "null_rate", "nonfinite_rate", "numeric_drift", "categorical_drift"], "info")
    mismatch = Finding(code="row_mismatch", message="different", severity="info")
    for action, expected in [("info", "equivalent"), ("error", "drifted")]:
        actions[code] = action
        cfg = Config.for_test(mode="statistical", checks=StatisticalChecks.model_validate(actions))
        verdict, findings = checks.evaluate(mismatch, ROWS, [FLOAT, TEXT], None, cfg)
        assert verdict == expected
        assert [f.code for f in findings if f.severity == "error"] == ([code] if action == "error" else [])
