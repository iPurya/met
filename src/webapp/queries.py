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
