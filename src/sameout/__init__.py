"""sameout: zero-LLM, zero-egress SQL result-equivalence checks."""

from sameout.engine.check import check_equivalence
from sameout.engine.models import CheckResult
from sameout.fuzz.search import fuzz_equivalence

__all__ = ["CheckResult", "check_equivalence", "fuzz_equivalence"]
__version__ = "0.0.1"
