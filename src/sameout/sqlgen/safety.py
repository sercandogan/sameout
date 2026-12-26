"""Parse-time SELECT-only and non-determinism guards."""

from __future__ import annotations

from sqlglot import exp, parse
from sqlglot.errors import ParseError

from sameout.common.errors import UnverifiedError, UsageError

ALLOWED_ROOTS = (
    exp.Select,
    exp.Union,
    exp.Except,
    exp.Intersect,
    exp.Subquery,
)

FORBIDDEN_KEYS = {
    "alter",
    "altercolumn",
    "analyze",
    "attach",
    "command",
    "commit",
    "copy",
    "create",
    "delete",
    "detach",
    "drop",
    "export",
    "grant",
    "insert",
    "into",
    "load",
    "merge",
    "pragma",
    "revoke",
    "rollback",
    "set",
    "transaction",
    "truncatetable",
    "truncate",
    "update",
    "use",
    "vacuum",
}

NONDET_KEYS = {
    "currentdate",
    "currentdatetime",
    "currenttime",
    "currenttimestamp",
    "currenttimestampltz",
    "localtime",
    "localtimestamp",
    "rand",
    "uuid",
}

NONDET_NAMES = {
    "current_catalog",
    "current_database",
    "current_date",
    "current_datetime",
    "current_role",
    "current_schema",
    "current_time",
    "current_timestamp",
    "current_user",
    "gen_random_uuid",
    "generate_uuid",
    "getdate",
    "getutcdate",
    "localtime",
    "localtimestamp",
    "newid",
    "now",
    "rand",
    "random",
    "random_normal",
    "sysdate",
    "systimestamp",
    "uuid",
    "uuid4",
    "uuidv4",
    "uuidv7",
    "uuid_generate_v1",
    "uuid_generate_v1mc",
    "uuid_generate_v4",
    "uuid_string",
}


def strip_sql(sql: str) -> str:
    """Drop trailing whitespace, comments, and statement terminators.

    Semicolons and comment markers inside quotes or dollar-quotes are preserved.
    Internal statement separators stay in place so multi-statement input is refused.
    """
    text = sql.strip()
    if not text:
        return ""
    return text[: _code_end(text)].rstrip()


def parse_query(sql: str, dialect: str) -> exp.Expression:
    text = strip_sql(sql)
    if not text:
        raise UsageError("SQL is empty")
    try:
        statements = parse(text, read=dialect)
    except ParseError as exc:
        raise UsageError(f"SQL parse error: {exc}") from exc
    parsed = [
        stmt
        for stmt in statements
        if stmt is not None and not isinstance(stmt, exp.Semicolon)
    ]
    if len(parsed) > 1:
        raise UnverifiedError("exactly one SQL statement is required")
    if len(parsed) != 1:
        raise UsageError("exactly one SQL statement is required")
    tree = parsed[0]
    if not isinstance(tree, exp.Expression):
        raise UsageError("SQL parse error: expected an expression")
    _assert_select_only(tree)
    return tree


def _assert_select_only(tree: exp.Expression) -> None:
    root = tree
    if isinstance(root, exp.With):
        inner = root.this
        if inner is None:
            raise UnverifiedError("WITH statement has no query body")
        root = inner
    if not isinstance(root, ALLOWED_ROOTS) and root.key not in {
        "select",
        "union",
        "except",
        "intersect",
        "with",
    }:
        raise UnverifiedError(
            f"refusing non-SELECT statement ({root.key}); only SELECT/WITH queries are allowed"
        )
    for node in tree.walk():
        if node.key in FORBIDDEN_KEYS:
            raise UnverifiedError(
                f"refusing write or DDL/DML construct ({node.key}); only SELECT/WITH queries are allowed"
            )


def find_nondeterministic(tree: exp.Expression) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for node in tree.walk():
        label: str | None = None
        if node.key in NONDET_KEYS:
            label = node.key
        elif isinstance(node, exp.Anonymous):
            name = (node.name or "").lower()
            if name in NONDET_NAMES:
                label = name
        elif isinstance(node, exp.Func):
            name = (node.sql_name() or node.key or "").lower()
            if name in NONDET_NAMES:
                label = name
        if label and label not in seen:
            seen.add(label)
            found.append(label)
    return found


def guard_sql(sql: str, dialect: str, *, allow_nondeterministic: bool) -> exp.Expression:
    tree = parse_query(sql, dialect)
    flags = find_nondeterministic(tree)
    if flags and not allow_nondeterministic:
        joined = ", ".join(flags)
        raise UnverifiedError(
            f"non-deterministic SQL ({joined}); pass allow_nondeterministic to override"
        )
    return tree


def _code_end(text: str) -> int:
    i = 0
    n = len(text)
    last = 0
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if text.startswith("--", i):
            newline = text.find("\n", i + 2)
            i = n if newline < 0 else newline + 1
            continue
        if text.startswith("/*", i):
            close = text.find("*/", i + 2)
            if close < 0:
                return n
            i = close + 2
            continue
        if ch in {"'", '"', "`"}:
            i = _skip_quoted(text, i, ch)
            last = i
            continue
        dollar = _dollar_quote_end(text, i)
        if dollar is not None:
            i = dollar
            last = i
            continue
        if ch == ";":
            if _only_trivia(text, i + 1):
                return last
            last = i + 1
            i += 1
            continue
        last = i + 1
        i += 1
    return last


def _only_trivia(text: str, start: int) -> bool:
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace() or ch == ";":
            i += 1
            continue
        if text.startswith("--", i):
            newline = text.find("\n", i + 2)
            i = n if newline < 0 else newline + 1
            continue
        if text.startswith("/*", i):
            close = text.find("*/", i + 2)
            if close < 0:
                return False
            i = close + 2
            continue
        return False
    return True


def _skip_quoted(text: str, start: int, quote: str) -> int:
    i = start + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == quote:
            if i + 1 < n and text[i + 1] == quote:
                i += 2
                continue
            return i + 1
        i += 1
    return n


def _dollar_quote_end(text: str, start: int) -> int | None:
    if text[start] != "$":
        return None
    n = len(text)
    j = start + 1
    while j < n and (text[j].isalnum() or text[j] == "_"):
        j += 1
    if j >= n or text[j] != "$":
        return None
    tag = text[start : j + 1]
    close = text.find(tag, j + 1)
    if close < 0:
        return n
    return close + len(tag)
