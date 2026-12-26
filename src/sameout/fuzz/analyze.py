"""Extract tables, join keys, and literal predicates to bias fuzz generators."""

from __future__ import annotations

from typing import Any

from pydantic import ConfigDict, Field
from sqlglot import exp

from sameout.common.model import SameoutModel
from sameout.sqlgen.safety import parse_query


class QueryHints(SameoutModel):
    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    tables: set[str] = Field(default_factory=set)
    join_columns: set[str] = Field(default_factory=set)
    literals: dict[str, list[Any]] = Field(default_factory=dict)
    aliases: dict[str, str] = Field(default_factory=dict)

    def add_literal(self, column: str, value: Any) -> None:
        key = column.lower()
        bucket = self.literals.setdefault(key, [])
        if value not in bucket:
            bucket.append(value)


def analyze_queries(old_sql: str, new_sql: str, *, dialect: str = "duckdb") -> QueryHints:
    hints = QueryHints()
    for sql in (old_sql, new_sql):
        tree = parse_query(sql, dialect)
        _collect(tree, hints)
    return hints


def _collect(tree: exp.Expr, hints: QueryHints) -> None:
    for table in tree.find_all(exp.Table):
        name = table.name
        if not name:
            continue
        hints.tables.add(name.lower())
        alias = table.alias_or_name
        hints.aliases[alias.lower()] = name.lower()
        hints.aliases[name.lower()] = name.lower()
    for join in tree.find_all(exp.Join):
        on = join.args.get("on")
        if on is not None:
            _collect_join_eq(on, hints)
        using = join.args.get("using")
        if using:
            for item in using:
                name = getattr(item, "name", None) or str(item)
                if name:
                    hints.join_columns.add(str(name).lower())
    _collect_predicates(tree, hints)


def _collect_join_eq(node: exp.Expr, hints: QueryHints) -> None:
    for eq in node.find_all(exp.EQ):
        left, right = eq.left, eq.right
        if isinstance(left, exp.Column) and isinstance(right, exp.Column):
            hints.join_columns.add(left.name.lower())
            hints.join_columns.add(right.name.lower())


def _collect_predicates(node: exp.Expr, hints: QueryHints) -> None:
    for pred in node.walk():
        if isinstance(pred, exp.EQ | exp.NEQ | exp.GT | exp.GTE | exp.LT | exp.LTE):
            _literal_pair(pred.left, pred.right, hints)
            _literal_pair(pred.right, pred.left, hints)
        elif isinstance(pred, exp.In):
            column = pred.this
            if isinstance(column, exp.Column):
                for item in pred.expressions:
                    value = _literal_value(item)
                    if value is not None:
                        hints.add_literal(column.name, value)
        elif isinstance(pred, exp.Between):
            column = pred.this
            if isinstance(column, exp.Column):
                for key in ("low", "high"):
                    value = _literal_value(pred.args.get(key))
                    if value is not None:
                        hints.add_literal(column.name, value)


def _literal_pair(column_side: exp.Expr | None, literal_side: exp.Expr | None, hints: QueryHints) -> None:
    if not isinstance(column_side, exp.Column):
        return
    value = _literal_value(literal_side)
    if value is not None:
        hints.add_literal(column_side.name, value)


def _literal_value(node: exp.Expr | None) -> Any:
    if node is None:
        return None
    if isinstance(node, exp.Literal):
        if node.is_string:
            return node.this
        text = str(node.this)
        try:
            if any(ch in text for ch in ".eE"):
                return float(text)
            return int(text)
        except ValueError:
            return text
    if isinstance(node, exp.Boolean):
        return bool(node.this)
    if isinstance(node, exp.Null):
        return None
    if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal):
        inner = _literal_value(node.this)
        if isinstance(inner, (int, float)):
            return -inner
    if isinstance(node, exp.Cast):
        return _literal_value(node.this)
    if isinstance(node, exp.Anonymous | exp.Func):
        # DATE '2024-06-01' can also appear as a typed constructor.
        for child in node.iter_expressions():
            value = _literal_value(child)
            if value is not None:
                return value
    return None
