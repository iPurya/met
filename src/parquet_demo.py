"""Bonus: Parquet column pruning + predicate pushdown versus the raw CSV.

Standalone:  python src/parquet_demo.py
Needs MetObjects.csv and outputs/met_cleaned.parquet. Writes outputs/parquet_benchmark.json.
"""
import json
import time
from pathlib import Path
from statistics import median

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "MetObjects.csv"
PARQUET = ROOT / "outputs" / "met_cleaned.parquet"
RESULT = ROOT / "outputs" / "parquet_benchmark.json"

DEPARTMENT = "Egyptian Art"
CSV_COLUMNS = ["Object ID", "Department", "Object Begin Date", "Culture"]
PQ_COLUMNS = ["object_id", "department", "object_begin_date", "culture_primary"]
REPEATS = 3


def measure(load):
    """(median seconds, in-memory MB, rows, columns) for a loader returning a DataFrame."""
    seconds = []
    for _ in range(REPEATS):
        start = time.perf_counter()
        frame = load()
        seconds.append(time.perf_counter() - start)
    return median(seconds), frame.memory_usage(deep=True).sum() / 1e6, len(frame), frame.shape[1]


def row_groups_needed() -> tuple:
    """How many row groups can contain DEPARTMENT, judged from min/max statistics alone."""
    meta = pq.ParquetFile(PARQUET).metadata
    column = meta.schema.names.index("department")
    stats = [meta.row_group(i).column(column).statistics for i in range(meta.num_row_groups)]  # metadata only
    return sum(s.min <= DEPARTMENT <= s.max for s in stats), meta.num_row_groups


def main():
    cases = {
        "csv_full": lambda: pd.read_csv(CSV, low_memory=False),
        "csv_pruned_filtered": lambda: pd.read_csv(CSV, usecols=CSV_COLUMNS, low_memory=False)
        .loc[lambda d: d["Department"].eq(DEPARTMENT)],
        "parquet_full": lambda: pd.read_parquet(PARQUET),
        "parquet_pruned": lambda: pd.read_parquet(PARQUET, columns=PQ_COLUMNS),
        "parquet_pruned_filtered": lambda: pd.read_parquet(
            PARQUET, columns=PQ_COLUMNS, filters=[("department", "==", DEPARTMENT)]),
    }
    results = {name: measure(load) for name, load in cases.items()}
    needed, total = row_groups_needed()
    out = {
        "query": {"columns": PQ_COLUMNS, "filter": f"department == '{DEPARTMENT}'", "repeats": REPEATS},
        "environment": {"pandas": pd.__version__, "pyarrow": pa.__version__,
                        "note": "warm OS file cache; times are medians"},
        "disk_mb": {"csv": round(CSV.stat().st_size / 1e6, 1), "parquet": round(PARQUET.stat().st_size / 1e6, 1)},
        "seconds": {k: round(v[0], 4) for k, v in results.items()},
        "memory_mb": {k: round(v[1], 2) for k, v in results.items()},
        "shape": {k: [v[2], v[3]] for k, v in results.items()},
        "rows": {"csv_filtered": results["csv_pruned_filtered"][2],
                 "parquet_filtered": results["parquet_pruned_filtered"][2]},
        "row_groups": {"read": needed, "total": total},
    }
    out["speedup"] = {
        "full_read": round(results["csv_full"][0] / results["parquet_full"][0], 1),
        "pruned_filtered": round(results["csv_pruned_filtered"][0] / results["parquet_pruned_filtered"][0], 1),
    }
    RESULT.write_text(json.dumps(out, indent=2), encoding="utf-8")

    table = pd.DataFrame({"seconds": out["seconds"], "memory_MB": out["memory_mb"],
                          "rows": {k: v[0] for k, v in out["shape"].items()},
                          "cols": {k: v[1] for k, v in out["shape"].items()}})
    print(f"disk: CSV {out['disk_mb']['csv']} MB | Parquet {out['disk_mb']['parquet']} MB")
    print(table.to_string())
    print(f"row groups read: {needed} of {total} | speedup: {out['speedup']}")


if __name__ == "__main__":
    main()
