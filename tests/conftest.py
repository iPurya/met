"""A tiny database with the real schema, so API and storage tests never touch outputs/."""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def make_tables() -> dict:
    n = pd.NA
    objects = pd.DataFrame({
        "object_id": [1, 2, 3, 4],
        "object_number": ["10.1", "2024.626.1", "89.4", "50.2"],
        "department": pd.array(["Arms", "Arms", "Egypt", "Egypt"], dtype="str"),
        "title": pd.array(["Bronze sword", "<b>Print</b>", "Scarab", n], dtype="str"),
        "object_name": pd.array(["Sword", "Print", "Scarab", "Bowl"], dtype="str"),
        "culture": pd.array(["Japan", "French", "Egyptian", n], dtype="str"),
        "culture_primary": pd.array(["Japanese", "French", "Egyptian", n], dtype="str"),
        "medium": pd.array(["Steel", "Paper", "Faience", n], dtype="str"),
        "dimensions": pd.array(["L. 1 cm", n, n, n], dtype="str"),
        "credit_line": pd.array(["Gift", "Gift, 2024", "Purchase", n], dtype="str"),
        "object_date": pd.array(["1850", "1999", "ca. 5000 BCE", n], dtype="str"),
        "object_begin_date": pd.array([1850, 1999, -5000, n], dtype="Int32"),
        "object_end_date": pd.array([1850, 1999, -4900, n], dtype="Int32"),
        "accession_year": pd.array([1910, 2024, 1889, n], dtype="Int16"),
        "classification_primary": pd.array(["Swords", "Prints", n, n], dtype="str"),
        "link_resource": pd.array(["http://x/1", "http://x/2", "http://x/3", "http://x/4"], dtype="str"),
        "is_public_domain": [True, False, True, True],
        "is_highlight": [True, False, False, False],
        "area_cm2": [100.0, 1000.0, 10.0, float("nan")],
        "artist_count": pd.array([1, 0, 0, 0], dtype="int16"),
        "female_artist_recorded": [False, False, False, False],
        "quality_flag_count": pd.array([0, 1, 0, 0], dtype="int8"),
        "date_order_error": [False] * 4,
        "made_after_acquired": [False] * 4,
        "artist_born_after_object": [False] * 4,
        "bce_sign_suspect": [False] * 4,
        "accession_year_corrected": [False, True, False, False],
        "date_text_conflict": [False] * 4,
        "ownership": pd.array(["owned", "owned", "owned", "loan"], dtype="str"),
        "size_unit_source": pd.array(["metric", n, "inches", n], dtype="str"),
    })
    artists = pd.DataFrame({"artist_id": [1], "artist_display_name": pd.array(["Masamune"], dtype="str"),
                            "gender_recorded": pd.array(["Not recorded"], dtype="str")})
    links = pd.DataFrame({"object_id": [1], "position": [1], "artist_id": [1],
                          "artist_role": pd.array(["Maker"], dtype="str")})
    dims = pd.DataFrame({"object_id": [1], "part_index": [1], "height_cm": [1.0]})
    tags = pd.DataFrame({"object_id": [1], "position": [1], "term": pd.array(["Swords"], dtype="str")})
    alerts = pd.DataFrame({
        "alert_id": [1, 2], "alert_type": ["acquisition_spike", "data_quality"],
        "rule": ["dept_year_spike", "accession_year_in_future"], "severity": ["high", "medium"],
        "department": ["Arms", "Arms"], "year": pd.array([1910, 2024], dtype="Int64"),
        "object_id": pd.array([n, 2], dtype="Int64"), "observed": pd.array([1500, n], dtype="Int64"),
        "baseline": pd.array([10.0, n], dtype="Float64"), "message": ["spike", "future year"],
    })
    sparsity = pd.DataFrame({"department": ["Arms"], "column_name": ["culture"], "missing_pct": [0.0]})
    nuances = pd.DataFrame({"nuance": ["gender", "gender"], "stage": ["naive", "pipeline"],
                            "bucket": ["Male (fabricated)", "Not recorded"], "bucket_order": [1, 1],
                            "department": ["Arms", "Arms"], "n": [1, 1]})
    return {"objects": objects, "artists": artists, "object_artists": links, "dimensions": dims, "tags": tags,
            "quality_alerts": alerts, "department_sparsity": sparsity, "summary_nuances": nuances}


@pytest.fixture
def small_db(tmp_path):
    from storage import write_database
    path = tmp_path / "small.db"
    write_database(path, make_tables())
    return path
