"""Every number the web app shows comes from these parameterized queries on met_museum.db."""
import re
import sqlite3

from storage import ALL, HEAT_EDGES

FTS_SHADOW = ("_data", "_idx", "_content", "_docsize", "_config")
FLAG_NAMES = ["date_order_error", "made_after_acquired", "artist_born_after_object", "bce_sign_suspect",
              "accession_year_corrected"]
KPI_COLUMNS = ["objects", "with_accession", "with_begin", "with_both", "with_area", "with_culture",
               "with_culture_year", "flagged", "public_domain", "highlights", "with_artist", "female_recorded"]


def rows(con: sqlite3.Connection, sql: str, args=()) -> list:
    return [dict(r) for r in con.execute(sql, args)]


def _where(clauses: list) -> str:
    return f" WHERE {' AND '.join(clauses)}" if clauses else ""


def _dept(department, column: str = "department"):
    return ([f"{column} = ?"], [department]) if department else ([], [])


def schema(con) -> list:
    tables = rows(con, "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                       "ORDER BY name")
    out = []
    for t in tables:
        name = t["name"]
        if name.startswith("object_search_") and name.endswith(FTS_SHADOW):
            continue
        out.append({
            "name": name,
            "kind": "summary" if name.startswith("summary_") else "search" if name == "object_search" else "core",
            "rows": con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0],
            "columns": [{"name": c["name"], "type": c["type"], "pk": bool(c["pk"])}
                        for c in rows(con, f'PRAGMA table_info("{name}")')],
            "indexes": [r["name"] for r in rows(con, f'PRAGMA index_list("{name}")')
                        if not r["name"].startswith("sqlite_")],
        })
    return out


def departments(con) -> list:
    return rows(con, "SELECT department, objects FROM summary_kpis ORDER BY objects DESC")


def cultures(con, limit: int = 300) -> list:
    return [r["culture"] for r in rows(con, "SELECT culture FROM summary_cultures ORDER BY n DESC LIMIT ?", [limit])]


def kpis(con, department=None) -> dict:
    where, args = _dept(department)
    sums = ", ".join(f"COALESCE(SUM({c}), 0) AS {c}" for c in KPI_COLUMNS)
    return rows(con, f"SELECT {sums} FROM summary_kpis{_where(where)}", args)[0]


def heatmap(con, department=None) -> dict:
    where, args = _dept(department)
    cells = rows(con, f"SELECT x_index, y_start, SUM(n) AS n FROM summary_hexbin{_where(where)} "
                      "GROUP BY x_index, y_start", args)
    totals = kpis(con, department)
    return {"cells": cells, "edges": [None, *(int(e) for e in HEAT_EDGES[1:])],
            "coverage": {"used": totals["with_both"], "total": totals["objects"]}}


def area(con, department=None) -> dict:
    wanted = [department, ALL] if department else None
    where, args = ([f"department IN ({', '.join('?' * len(wanted))})"], wanted) if wanted else ([], [])
    points = rows(con, f"SELECT department, log_area FROM summary_department_area{_where(where)} "
                       "ORDER BY department, q", args)
    stats = {r["department"]: r for r in rows(con, "SELECT department, objects, with_area FROM summary_kpis")}
    groups = {}
    for p in points:
        groups.setdefault(p["department"], []).append(round(p["log_area"], 4))
    if not department:
        groups.pop(ALL, None)
    out = [{"department": name, "values": values,
            "n": stats.get(name, {}).get("with_area"), "total": stats.get(name, {}).get("objects")}
           for name, values in groups.items()]
    totals = kpis(con, department)
    return {"groups": out,
            "without_area": [n for n, s in stats.items() if not s["with_area"] and department in (None, n)],
            "coverage": {"used": totals["with_area"], "total": totals["objects"]}}


def culture_stream(con, department=None, top: int = 12) -> dict:
    where, args = _dept(department)
    ranked = rows(con, f"SELECT culture, SUM(n) AS n FROM summary_culture_decade{_where(where)} "
                       "GROUP BY culture ORDER BY n DESC, culture LIMIT ?", [*args, top])
    names = [r["culture"] for r in ranked]
    # Stable colour identity: a culture's rank across the whole collection, whatever the filter.
    global_rank = [r["culture"] for r in rows(con, "SELECT culture, SUM(n) AS n FROM summary_culture_decade "
                                                  "GROUP BY culture ORDER BY n DESC, culture LIMIT ?", [top])]
    case = f"CASE WHEN culture IN ({', '.join('?' * len(names))}) THEN culture ELSE 'Other' END" if names else "'Other'"
    cells = rows(con, f"SELECT {case} AS name, decade, SUM(n) AS n FROM summary_culture_decade{_where(where)} "
                      "GROUP BY name, decade", [*names, *args])
    decades = sorted({c["decade"] for c in cells})
    lookup = {(c["name"], c["decade"]): c["n"] for c in cells}
    others = ["Other"] if any(c["name"] == "Other" for c in cells) else []
    totals = kpis(con, department)
    return {"decades": decades, "global_rank": global_rank,
            "series": [{"culture": n, "values": [lookup.get((n, d), 0) for d in decades]} for n in [*names, *others]],
            "coverage": {"used": totals["with_culture_year"], "total": totals["objects"]}}


def nuances(con, department=None) -> dict:
    where, args = _dept(department)
    data = rows(con, f"SELECT nuance, stage, bucket, bucket_order, SUM(n) AS n FROM summary_nuances{_where(where)} "
                     "GROUP BY nuance, stage, bucket, bucket_order ORDER BY nuance, stage, bucket_order", args)
    return {name: [r for r in data if r["nuance"] == name] for name in ["accession_year", "artist_end", "gender"]}


def search(con, *, department=None, culture=None, year_from=None, year_to=None, flagged=False, q=None,
           page=1, page_size=25) -> dict:
    where, args = _dept(department, "o.department")
    for clause, value in [("o.culture_primary = ?", culture or None), ("o.object_begin_date >= ?", year_from),
                          ("o.object_begin_date <= ?", year_to)]:
        if value is not None:
            where.append(clause)
            args.append(value)
    if flagged:
        where.append("o.quality_flag_count > 0")
    tokens = re.findall(r"\w+", q or "")
    if tokens:  # only word characters reach FTS, each quoted and prefix-matched
        where.append("o.object_id IN (SELECT rowid FROM object_search WHERE object_search MATCH ?)")
        args.append(" ".join(f'"{t}"*' for t in tokens[:8]))
    total = con.execute(f"SELECT COUNT(*) FROM objects AS o{_where(where)}", args).fetchone()[0]
    columns = ["object_id", "object_number", "title", "object_name", "department", "culture_primary", "object_date",
               "object_begin_date", "object_end_date", "accession_year", "medium", "dimensions", "area_cm2",
               "credit_line", "classification_primary", "link_resource", "quality_flag_count", *FLAG_NAMES]
    page_rows = rows(con, f"""
        WITH hit AS (SELECT o.object_id FROM objects AS o{_where(where)} ORDER BY o.object_id LIMIT ? OFFSET ?)
        SELECT {', '.join('o.' + c for c in columns)}, s.artists
        FROM hit JOIN objects AS o USING (object_id) LEFT JOIN object_search AS s ON s.rowid = o.object_id
        ORDER BY o.object_id""", [*args, page_size, (page - 1) * page_size])
    for row in page_rows:
        row["flags"] = [f for f in FLAG_NAMES if row.pop(f)]
    return {"total": total, "page": page, "page_size": page_size, "rows": page_rows}
