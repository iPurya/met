"""Write the typed Parquet file and the SQLite database, ending with the dashboard's summary tables."""
import os
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

ROW_GROUP = 25_000
ALL = "(All departments)"
# Creation-year columns of the density chart: everything before 3000 BCE, then 100-, 25- and 5-year bins.
HEAT_EDGES = np.concatenate([[-10**7], np.arange(-3000, 1500, 100), np.arange(1500, 1800, 25),
                             np.arange(1800, 2031, 5)])
ACQ_BIN = 5
SCATTER_N = 50_000
FLAGS = ["date_order_error", "made_after_acquired", "artist_born_after_object", "bce_sign_suspect",
         "accession_year_corrected", "date_text_conflict"]
OWNED = "ownership = 'owned'"  # acquisition charts count what the museum owns, not loans or promised gifts


def write_parquet(df: pd.DataFrame, path: Path) -> None:
    # Sorted by department so row-group min/max statistics let readers skip whole groups.
    df.sort_values(["department", "object_id"]).to_parquet(
        path, engine="pyarrow", compression="snappy", index=False, row_group_size=ROW_GROUP)


def _sql_type(s: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(s) or pd.api.types.is_integer_dtype(s):
        return "INTEGER"
    return "REAL" if pd.api.types.is_float_dtype(s) else "TEXT"


KEYS = {
    "objects": ("PRIMARY KEY (object_id)", ""),
    "artists": ("PRIMARY KEY (artist_id)", ""),
    "object_artists": ("PRIMARY KEY (object_id, position)",
                       "FOREIGN KEY (object_id) REFERENCES objects, FOREIGN KEY (artist_id) REFERENCES artists"),
    "dimensions": ("PRIMARY KEY (object_id, part_index)", "FOREIGN KEY (object_id) REFERENCES objects"),
    "tags": ("PRIMARY KEY (object_id, position)", "FOREIGN KEY (object_id) REFERENCES objects"),
    "quality_alerts": ("PRIMARY KEY (alert_id)", "FOREIGN KEY (object_id) REFERENCES objects"),
    "department_sparsity": ("PRIMARY KEY (department, column_name)", ""),
    "summary_nuances": ("PRIMARY KEY (nuance, stage, bucket, department)", ""),
}

INDEXES = {
    "objects": ["department", "accession_year", "object_begin_date", "culture_primary", "object_number",
                "department, accession_year", "department, object_begin_date"],
    "artists": ["artist_display_name"],
    "object_artists": ["artist_id"],
    "tags": ["term"],
    "quality_alerts": ["alert_type, rule", "object_id", "department, year", "status, severity"],
}

WATCH_RULES_DDL = """
CREATE TABLE watch_rules (
    rule_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    metric TEXT NOT NULL CHECK (metric IN ('acquisitions_per_year', 'quality_flags')),
    flag TEXT,
    department TEXT,
    threshold INTEGER NOT NULL CHECK (threshold >= 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)"""


def _carry_over_user_state(con: sqlite3.Connection, old: Path) -> None:
    """A rebuild must not wipe what users did in the app: watch rules and alert statuses."""
    if not old.exists():
        return
    con.commit()
    con.execute("ATTACH DATABASE ? AS old", (str(old),))
    try:
        present = {r[0] for r in con.execute("SELECT name FROM old.sqlite_master WHERE type='table'")}
        if "watch_rules" in present:
            con.execute("INSERT INTO watch_rules SELECT * FROM old.watch_rules")
        columns = {r[1] for r in con.execute("PRAGMA old.table_info(quality_alerts)")}
        if "status" in columns:
            con.execute("""
                UPDATE quality_alerts SET status = o.status, updated_at = o.updated_at
                FROM old.quality_alerts AS o
                WHERE o.status <> 'open' AND o.rule = quality_alerts.rule
                  AND o.object_id IS quality_alerts.object_id
                  AND o.department IS quality_alerts.department AND o.year IS quality_alerts.year""")
        con.commit()
    finally:
        con.execute("DETACH DATABASE old")


def _save(con: sqlite3.Connection, name: str, frame: pd.DataFrame) -> None:
    frame.to_sql(name, con, index=False)


def build_summaries(con: sqlite3.Connection) -> None:
    """Pre-aggregate everything the dashboard draws, so each request is a small indexed query."""
    con.execute("""
        CREATE TABLE summary_kpis AS SELECT department,
            COUNT(*) AS objects,
            COUNT(accession_year) AS with_accession,
            COUNT(object_begin_date) AS with_begin,
            SUM(object_begin_date IS NOT NULL AND accession_year IS NOT NULL AND ownership = 'owned') AS with_both,
            SUM(COALESCE(area_cm2, 0) > 0) AS with_area,
            COUNT(culture_primary) AS with_culture,
            SUM(culture_primary IS NOT NULL AND accession_year IS NOT NULL AND ownership = 'owned') AS with_culture_year,
            SUM(ownership <> 'owned') AS not_owned,
            SUM(size_unit_source = 'inches') AS size_from_inches,
            SUM(quality_flag_count > 0) AS flagged,
            SUM(is_public_domain) AS public_domain,
            SUM(is_highlight) AS highlights,
            SUM(artist_count > 0) AS with_artist,
            SUM(female_artist_recorded) AS female_recorded
        FROM objects GROUP BY department""")

    both = pd.read_sql("SELECT department, object_begin_date AS made, accession_year AS acquired FROM objects "
                       f"WHERE object_begin_date IS NOT NULL AND accession_year IS NOT NULL AND {OWNED}", con)
    both["x_index"] = np.clip(np.searchsorted(HEAT_EDGES, both["made"], side="right") - 1, 0, len(HEAT_EDGES) - 2)
    both["y_start"] = both["acquired"] // ACQ_BIN * ACQ_BIN
    heat = both.groupby(["department", "x_index", "y_start"]).size().rename("n").reset_index()
    heat["x_start"] = pd.array(HEAT_EDGES[heat["x_index"]], dtype="Int64")
    heat.loc[heat["x_index"].eq(0), "x_start"] = pd.NA
    heat["x_end"] = HEAT_EDGES[heat["x_index"] + 1]
    _save(con, "summary_hexbin", heat)
    # A fixed random sample for the "what a scatter plot would show" view: enough points to overplot, small to send.
    sample = both.sample(n=min(SCATTER_N, len(both)), random_state=0)
    _save(con, "summary_scatter", sample[["department", "made", "acquired"]])

    # How long after it was made did an object reach the museum? Quartiles per department, for the story text.
    gap = pd.concat([both, both.assign(department=ALL)]).assign(gap=lambda d: d["acquired"] - d["made"])
    gap = gap[gap["gap"].ge(0)]  # a negative gap is the made_after_acquired flag, not a waiting time
    grouped = gap.groupby("department")
    gaps = grouped["gap"].quantile([0.25, 0.5, 0.75]).unstack().rename(columns={0.25: "q1", 0.5: "median", 0.75: "q3"})
    gaps = gaps.join(grouped["gap"].size().rename("n")).join(grouped["made"].median().rename("median_made"))
    gaps = gaps.join(grouped["acquired"].median().rename("median_acquired"))
    gaps = gaps.join(gap["gap"].le(25).groupby(gap["department"]).mean().rename("within_25_years"))
    _save(con, "summary_gap", gaps.reset_index())

    area = pd.read_sql("SELECT department, area_cm2 FROM objects WHERE area_cm2 > 0", con)
    area["log_area"] = np.log10(area["area_cm2"])
    everything = pd.concat([area, area.assign(department=ALL)])
    quantiles = everything.groupby("department")["log_area"].quantile(np.linspace(0, 1, 201))
    quantiles = quantiles.rename_axis(["department", "q"]).reset_index()
    _save(con, "summary_department_area", quantiles)

    con.execute("""
        CREATE TABLE summary_culture_decade AS
        SELECT department, accession_year / 10 * 10 AS decade, culture_primary AS culture, COUNT(*) AS n
        FROM objects WHERE culture_primary IS NOT NULL AND accession_year IS NOT NULL AND ownership = 'owned'
        GROUP BY department, decade, culture""")
    con.execute("""
        CREATE TABLE summary_cultures AS SELECT culture_primary AS culture, COUNT(*) AS n
        FROM objects WHERE culture_primary IS NOT NULL GROUP BY culture_primary""")
    con.execute("""
        CREATE TABLE summary_acquisitions AS SELECT department, accession_year AS year, COUNT(*) AS n
        FROM objects WHERE accession_year IS NOT NULL AND ownership = 'owned' GROUP BY department, accession_year""")
    measures = {**{flag: flag for flag in FLAGS}, "any": "quality_flag_count > 0"}
    union = " UNION ALL ".join(
        f"SELECT department, '{name}' AS flag, SUM({expr}) AS n FROM objects GROUP BY department HAVING SUM({expr}) > 0"
        for name, expr in measures.items())
    con.execute(f"CREATE TABLE summary_quality AS {union}")

    for table, spec in [("summary_kpis", "department"), ("summary_hexbin", "department"),
                        ("summary_department_area", "department, q"), ("summary_culture_decade", "department"),
                        ("summary_cultures", "n"), ("summary_acquisitions", "department, year"),
                        ("summary_acquisitions", "n"), ("summary_quality", "flag, n"),
                        ("summary_nuances", "nuance, department"), ("summary_gap", "department"),
                        ("summary_scatter", "department")]:
        con.execute(f"CREATE INDEX ix_{table}_{spec.replace(', ', '_')} ON {table} ({spec})")

    # Keyword search over titles and artist names (prefix matching, accent-insensitive).
    con.execute("CREATE VIRTUAL TABLE object_search USING fts5(title, artists, "
                "tokenize='unicode61 remove_diacritics 2')")
    con.execute("""
        INSERT INTO object_search(rowid, title, artists)
        SELECT o.object_id, o.title, a.names FROM objects AS o
        LEFT JOIN (
            SELECT object_id, group_concat(name, '; ') AS names FROM (
                SELECT oa.object_id, ar.artist_display_name AS name
                FROM object_artists AS oa JOIN artists AS ar USING (artist_id)
                ORDER BY oa.object_id, oa.position)
            GROUP BY object_id) AS a ON a.object_id = o.object_id""")


def write_database(path: Path, tables: dict) -> None:
    """Build into a temp file, then swap in, so a failed run never leaves a half-written DB."""
    tmp = path.with_suffix(".db.tmp")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    try:
        for name, frame in tables.items():
            cols = ", ".join(f'"{c}" {_sql_type(frame[c])}' for c in frame.columns)
            if name == "quality_alerts":
                cols += ", status TEXT NOT NULL DEFAULT 'open', updated_at TEXT"
            keys = ", ".join(k for k in KEYS[name] if k)
            con.execute(f"CREATE TABLE {name} ({cols}, {keys})")
            frame.to_sql(name, con, if_exists="append", index=False, chunksize=20_000)
        for table, specs in INDEXES.items():
            for spec in specs:
                if table == "quality_alerts" or spec.split(", ")[0] in tables[table].columns:
                    con.execute(f"CREATE INDEX ix_{table}_{spec.replace(', ', '_')} ON {table} ({spec})")
        con.execute("CREATE INDEX ix_objects_flagged ON objects (department, object_id) WHERE quality_flag_count > 0")
        con.execute(WATCH_RULES_DDL)
        _carry_over_user_state(con, path)
        build_summaries(con)  # final step: everything the web app reads
        con.execute("ANALYZE")
        con.commit()
    finally:
        con.close()
    os.replace(tmp, path)
