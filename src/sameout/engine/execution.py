"""Choose reusable inputs independently for the old and new query."""

from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager

from sqlglot import exp

from sameout.adapters.base import Adapter
from sameout.adapters.temporary import temporary_table
from sameout.common.errors import UsageError
from sameout.config.settings import ExecutionSettings
from sameout.sqlgen.dialects import get_dialect
from sameout.sqlgen.safety import strip_sql


@contextmanager
def comparison_inputs(
    adapter: Adapter,
    settings: ExecutionSettings,
    old: str,
    new: str,
    trees: tuple[exp.Expression, exp.Expression],
    names: Sequence[str],
) -> Iterator[tuple[str, str]]:
    strategy = settings.strategy
    can_create = getattr(adapter, "supports_temporary", False)
    if strategy == "temporary" and not can_create:
        raise UsageError(f"temporary execution is unavailable on this {adapter.dialect} connection")
    estimate = getattr(adapter, "prefers_temporary", None)
    if strategy == "inline" or (strategy == "auto" and (not can_create or estimate is None or old == new)):
        yield old, new
        return

    d = get_dialect(adapter.dialect)
    projection = ", ".join(d.q(name) for name in dict.fromkeys(names))
    with ExitStack() as stack:

        def prepare(sql: str, tree: exp.Expression) -> str:
            # Project after filtering/sampling. Keys may also be excluded from row encoding.
            query = f"SELECT {projection} FROM (\n{strip_sql(sql)}\n) AS sameout_input"
            if strategy == "auto" and (estimate is None or tree.find(exp.Group) is None or not estimate(query)):
                return sql
            return stack.enter_context(temporary_table(adapter, query))

        yield prepare(old, trees[0]), prepare(new, trees[1])
