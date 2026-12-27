"""Session-local comparison inputs. Only the engine supplies validated SELECTs."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

from sameout.adapters.base import Adapter
from sameout.sqlgen.dialects import get_dialect


@contextmanager
def temporary_table(adapter: Adapter, query: str) -> Iterator[str]:
    d = get_dialect(adapter.dialect)
    name = d.q(f"sameout_{uuid4().hex}")
    reference = d.temporary_reference(name)
    # Never replace an existing object or attempt to drop a table we didn't create.
    adapter.execute(d.create_temporary_sql(name, query))
    try:
        yield f"SELECT * FROM {reference}"
    finally:
        adapter.execute(f"DROP TABLE {reference}")
