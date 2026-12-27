"""Measure full comparisons on deterministic local fixtures. See docs/execution.md."""

import argparse
import json
import statistics
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from sameout.adapters.duckdb import DuckDBAdapter
from sameout.config.settings import Config
from sameout.engine.check import check_equivalence


class Meter(DuckDBAdapter):
    def __init__(self, conn):
        super().__init__(":memory:", connection=conn)
        self.statements = []
        self.profile = None
        self.source_scans = 0

    def _run(self, sql):
        self.statements.append(sql.split()[0].upper())
        self.collect_profile()
        return super()._run(sql)

    def collect_profile(self):
        if self.profile and self.profile.exists():
            self.record(json.loads(self.profile.read_text()))
            self.profile.unlink()

    def record(self, node):
        if node.get("operator_type", node.get("type")) == "TABLE_SCAN":
            table = node["extra_info"].get("Table", "").split(".")[-1]
            if table in ("facts", "dim"):
                self.source_scans += 1
        for child in node.get("children", node.get("operator", [])):
            self.record(child)


def scenarios():
    simple = "SELECT id, amount, tax FROM facts WHERE id < 1000"
    wide = "SELECT id, amount, tax, amount + tax AS gross, amount - tax AS net, amount * 2 AS doubled FROM facts"
    rollup = """SELECT customer AS id, SUM(amount * weight) AS amount, SUM(tax) AS tax
                FROM facts JOIN dim USING (customer) GROUP BY customer"""
    for name, old in [("simple", simple), ("wide", wide), ("rollup", rollup)]:
        for changed in [False, True]:
            new = f"SELECT * REPLACE (amount + 1 AS amount) FROM ({old}) t" if changed else old
            yield name, changed, old, new


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=250000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--strategy", choices=["baseline", "auto", "inline", "temporary"], default="auto")
    parser.add_argument("--case", choices=["simple", "wide", "rollup"])
    parser.add_argument("--equivalent", action="store_true", help="Compare different SQL returning identical rows")
    args = parser.parse_args()
    if args.strategy == "baseline" and "execution" in Config.model_fields:
        parser.error("Use PYTHONPATH pointing at the baseline src directory")
    settings = {} if args.strategy == "baseline" else {"execution": {"strategy": args.strategy}}
    cfg = Config.model_validate({"key": "id", **settings})
    with duckdb.connect(":memory:", config={"threads": 2}) as conn, TemporaryDirectory() as tmp:
        conn.execute(f"""CREATE TABLE facts AS SELECT i AS id, i%2000 AS customer,
                     i%499 AS amount, i%19 AS tax FROM range({args.rows}) t(i)""")
        conn.execute("CREATE TABLE dim AS SELECT i AS customer, i%13+1 AS weight FROM range(2000) t(i)")
        adapter = Meter(conn)
        print(f"DuckDB {duckdb.__version__}, rows={args.rows}, repeats={args.repeats}, {args.strategy}", flush=True)
        for name, changed, old, new in scenarios():
            if args.case and args.case != name:
                continue

            if args.equivalent:
                if changed:
                    continue
                new = f"SELECT * REPLACE (amount + 0 AS amount) FROM ({old}) t"

            def run(old=old, new=new, changed=changed):
                adapter.statements.clear()
                start = time.perf_counter()
                result = check_equivalence(old, new, adapter, cfg)
                elapsed = 1000 * (time.perf_counter() - start)
                assert result.verdict == ("changed" if changed else "identical"), result
                assert result.stages_run == ([1, 2, 3] if changed else [1]), result.message
                return elapsed

            run()
            durations = [run() for _ in range(args.repeats)]
            # Profile a separate execution so collecting the query plans is outside the timings.
            adapter.source_scans = 0
            adapter.profile = Path(tmp) / "profile.txt"
            conn.execute(f"SET profiling_output = '{adapter.profile}'")
            conn.execute("SET profiling_coverage = 'ALL'")
            conn.execute("SET enable_profiling = 'json'")
            run()
            adapter.collect_profile()
            conn.execute("PRAGMA disable_profiling")
            adapter.profile = None
            print(
                name,
                "equivalent" if args.equivalent else "changed" if changed else "identical",
                f"{statistics.median(durations):.1f} ms",
                f"source scans={adapter.source_scans}",
                " ".join(adapter.statements),
                flush=True,
            )


if __name__ == "__main__":
    main()
