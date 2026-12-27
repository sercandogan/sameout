"""Load packaged SQL. Only substitute compiler-generated fragments, never raw values."""

from functools import cache
from importlib.resources import files


@cache
def _template(name: str) -> str:
    return files("sameout.sqlgen").joinpath("templates", f"{name}.sql").read_text(encoding="utf-8").rstrip()


def render(template: str, **fragments: str) -> str:
    return _template(template).format_map(fragments)
