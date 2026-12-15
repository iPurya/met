"""Summary tables, rebuild behaviour and nuance counts."""
import sqlite3

import pandas as pd
from conftest import make_tables


def rows(path, sql, *args):
    con = sqlite3.connect(path)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def test_kpis_are_pre_aggregated_per_department(small_db):
    got = rows(small_db, "select department, objects, with_accession, with_area, flagged from summary_kpis order by 1")
    assert got == [("Arms", 2, 2, 2, 1), ("Egypt", 2, 1, 1, 0)]


def test_heatmap_bins_clip_deep_bce_into_first_column(small_db):
    got = rows(small_db, "select x_index, x_start, y_start, n from summary_hexbin where department='Egypt'")
    assert got == [(0, None, 1885, 1)]
    assert rows(small_db, "select x_start, x_end from summary_hexbin where department='Arms' order by 1") == [
        (1850, 1855), (1995, 2000)]


def test_area_quantiles_and_culture_decades(small_db):
    assert rows(small_db, "select min(log_area), max(log_area), count(*) from summary_department_area "
                          "where department='Arms'") == [(2.0, 3.0, 201)]
    assert rows(small_db, "select decade, culture, n from summary_culture_decade where department='Arms' "
                          "order by 1") == [(1910, "Japanese", 1), (2020, "French", 1)]


def test_acquisition_summaries_count_only_owned_objects(tmp_path):
    from storage import write_database
    tables = make_tables()
    tables["objects"].loc[2, "ownership"] = "loan"  # the scarab, acquired 1889, becomes a loan
    path = tmp_path / "loan.db"
    write_database(path, tables)
    assert rows(path, "select count(*) from summary_hexbin where department='Egypt'") == [(0,)]
    assert rows(path, "select count(*) from summary_culture_decade where department='Egypt'") == [(0,)]
    assert rows(path, "select not_owned, with_both from summary_kpis where department='Egypt'") == [(2, 0)]
    assert rows(path, "select n, median from summary_gap where department='Arms'") == [(2, 42.5)]


def test_keyword_index_covers_title_and_artist(small_db):
    q = "select rowid from object_search where object_search match ?"
    assert rows(small_db, q, '"masam"*') == [(1,)] and rows(small_db, q, '"scarab"*') == [(3,)]


def test_rebuild_keeps_user_alert_status_and_watch_rules(small_db):
    from storage import write_database
    con = sqlite3.connect(small_db)
    con.execute("update quality_alerts set status='resolved' where alert_id=1")
    con.execute("insert into watch_rules(name, metric, threshold) values ('big years','acquisitions_per_year',5)")
    con.commit()
    con.close()
    write_database(small_db, make_tables())
    assert rows(small_db, "select status from quality_alerts order by alert_id") == [("resolved",), ("open",)]
    assert rows(small_db, "select name, threshold from watch_rules") == [("big years", 5)]


def test_nuance_counts_compare_raw_with_cleaned():
    from nuances import nuance_counts
    s = lambda *v: pd.Series(list(v), dtype="str")
    raw = pd.DataFrame({"department": s("A", "A"), "accession_year": s("2030", "1910"),
                        "artist_end_date": s("1900      |9999      ", "2050"),
                        "artist_gender": s("|Female", ""), "artist_display_name": s("x|y", "z")})
    clean = pd.DataFrame({"department": s("A", "A"), "accession_year": pd.array([2024, 1910], dtype="Int16"),
                          "artist_end_date": s("1900|", None), "artist_gender": s("Not recorded|Female", "Not recorded"),
                          "artist_display_name": s("x|y", "z")})
    got = nuance_counts(raw, clean).groupby(["nuance", "stage", "bucket"])["n"].sum().to_dict()
    assert got[("accession_year", "before", "2030")] == 1 and got[("accession_year", "after", "2024")] == 1
    assert got[("artist_end", "before", "9999 living/unknown")] == 1
    assert got[("artist_end", "before", "future placeholder")] == 1
    assert got[("artist_end", "after", "no year")] == 2
    assert got[("gender", "naive", "Male (fabricated)")] == 2
    assert got[("gender", "pipeline", "Not recorded")] == 2


def test_scatter_sample_holds_owned_objects_with_both_years(small_db):
    sample = rows(small_db, "select department, made, acquired from summary_scatter order by made")
    assert len(sample) == rows(small_db, "select sum(with_both) from summary_kpis")[0][0]  # fewer than 50,000: all
    assert all(m is not None and a is not None for _, m, a in sample)
