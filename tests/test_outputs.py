"""Acceptance tests on the real pipeline outputs. Run after clean_pipeline.py and parquet_demo.py."""
import hashlib
import json
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs"
RAW_SHA256 = "99d96fda7b978afd491516022bc4ad7f1e8d8ccf2620ebdf7827457071a1d288"
ROWS = 503_713
LOG_KEYS = {"step_number", "step_name", "problem_description", "cause", "impact", "nuance_explanation",
            "pandas_functions_used", "code_snippet", "rows_affected", "before_samples", "after_samples"}


@pytest.fixture(scope="module")
def db():
    con = sqlite3.connect(f"file:{(OUT / 'met_museum.db').as_posix()}?mode=ro", uri=True)
    yield lambda q: con.execute(q).fetchall()
    con.close()


def test_raw_file_untouched():
    with open(ROOT / "MetObjects.csv", "rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == RAW_SHA256


def test_log_has_numbered_steps_with_matching_samples():
    log = json.loads((OUT / "pipeline_log.json").read_text(encoding="utf-8"))
    assert len(log) >= 15
    assert [e["step_number"] for e in log] == list(range(1, len(log) + 1))
    for e in log:
        assert LOG_KEYS <= e.keys(), e["step_name"]
        assert len(e["before_samples"]) == 3 == len(e["after_samples"]), e["step_name"]
        assert [s["object_id"] for s in e["before_samples"]] == [s["object_id"] for s in e["after_samples"]]
        assert e["rows_affected"] > 0, e["step_name"]


def test_parquet_is_typed_complete_and_clean():
    d = pd.read_parquet(OUT / "met_cleaned.parquet")
    assert len(d) == ROWS and d["object_id"].is_unique
    assert "constituent_id" not in d.columns
    assert str(d["object_begin_date"].dtype) == "Int32" and str(d["accession_year"].dtype) == "Int16"
    assert d["is_highlight"].dtype == bool
    assert d["title"].eq("None").sum() == 147
    assert d["accession_year"].max() <= 2026
    assert d["object_begin_date"].lt(0).sum() == 66_430
    assert not d["artist_end_date"].str.contains("9999", na=False).any()
    assert d["female_artist_recorded"].sum() == 15_686


def test_database_tables_counts_keys_and_indexes(db):
    tables = {r[0] for r in db("select name from sqlite_master where type='table'")}
    assert {"objects", "artists", "object_artists", "dimensions", "tags", "quality_alerts"} <= tables
    assert db("select count(*) from objects")[0][0] == ROWS
    assert db("select count(*) from object_artists")[0][0] == 479_740
    assert db("pragma foreign_key_check") == []
    assert len(db("select name from sqlite_master where type='index' and sql is not null")) >= 8
    kinds = {r[0] for r in db("select distinct alert_type from quality_alerts")}
    assert {"acquisition_spike", "data_quality"} <= kinds


def test_parquet_benchmark_recorded():
    b = json.loads((OUT / "parquet_benchmark.json").read_text(encoding="utf-8"))
    assert b["disk_mb"]["parquet"] < b["disk_mb"]["csv"]
    assert b["rows"]["csv_filtered"] == b["rows"]["parquet_filtered"] == 28_159
    assert b["seconds"]["parquet_pruned_filtered"] < b["seconds"]["csv_pruned_filtered"]


def test_report_written():
    text = (ROOT / "CLEANING_REPORT.md").read_text(encoding="utf-8")
    assert text.count("### Step ") >= 15 and "nuance" in text.lower()


def test_artist_pipe_columns_stay_aligned_in_output():
    cols = ["artist_display_name", "artist_gender", "artist_role", "artist_begin_date", "artist_end_date"]
    d = pd.read_parquet(OUT / "met_cleaned.parquet", columns=cols)
    want = d["artist_display_name"].fillna("").str.count(r"\|")
    for c in cols[1:]:
        assert int((d[c].fillna("").str.count(r"\|") != want).sum()) == 0, c


def test_repairs_from_the_audit_hold_in_the_output():
    columns = ["object_id", "dimensions", "medium", "object_name", "ownership", "size_unit_source", "culture_primary"]
    d = pd.read_parquet(OUT / "met_cleaned.parquet", columns=columns).set_index("object_id")
    assert "Cal. .5 in. (12.7 mm)" in d.loc[32434, "dimensions"]  # a correct calibre stays in millimetres
    assert "Cal. .45 in. (11.4 mm)" in d.loc[32265, "dimensions"]  # lost decimal point restored
    assert d["medium"].str.contains("market )", regex=False).sum() == 0
    assert not d["object_name"].eq("rint").any() and not d["medium"].eq("lass").any()
    assert d["medium"].str.contains(chr(0x8D), regex=False).sum() == 0
    assert set(d["ownership"].unique()) == {"owned", "loan", "promised_gift"}
    assert d["size_unit_source"].eq("inches").sum() > 1_000
    assert not d["culture_primary"].isin(["Central Coast", "Afghanistan ( Hadda)"]).any()


def test_every_step_has_impact_and_code():
    log = json.loads((OUT / "pipeline_log.json").read_text(encoding="utf-8"))
    for e in log:
        assert len(e["impact"]) > 40 and "def " in e["code_snippet"], e["step_name"]


def test_database_numbers_are_stored_as_numbers(db):
    for column in ["year", "object_id", "observed", "baseline"]:
        kinds = {r[0] for r in db(f"select distinct typeof({column}) from quality_alerts")}
        assert kinds <= {"integer", "real", "null"}, (column, kinds)


def test_log_samples_show_the_change():
    log = json.loads((OUT / "pipeline_log.json").read_text(encoding="utf-8"))
    step = next(e for e in log if "unit typos" in e["step_name"])
    assert all(b["values"] != a["values"] for b, a in zip(step["before_samples"], step["after_samples"]))
    first = log[0]["before_samples"][0], log[0]["after_samples"][0]
    assert first[0]["values"]["title"] is None and first[1]["values"]["title"] == "None"


def test_record_samples_pair_raw_rows_with_cleaned_ones():
    samples = json.loads((OUT / "record_samples.json").read_text(encoding="utf-8"))
    raw = pd.read_csv(OUT / "sample_raw.csv", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    ids = [s["object_id"] for s in samples]
    assert len(ids) == len(set(ids)) >= 20
    assert raw["Object ID"].astype(int).tolist() == ids
    for s in samples:
        fields = {f["name"]: f for f in s["fields"]}
        step = s["step_sample"]
        assert step["before"]["object_id"] == step["after"]["object_id"] == s["object_id"]
        assert step["before"]["values"] != step["after"]["values"], s["step_name"]  # the step did something
        assert not fields["object_id"]["changed"]
        row = raw.loc[raw["Object ID"].astype(int).eq(s["object_id"])].iloc[0]
        assert fields["object_number"]["raw"] == row["Object Number"]
