"""FastAPI endpoints against the small fixture database."""
import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(small_db, tmp_path):
    from webapp.app import create_app
    (tmp_path / "pipeline_log.json").write_text(json.dumps([{"step_number": 1}]), encoding="utf-8")
    (tmp_path / "parquet_benchmark.json").write_text(json.dumps({"seconds": {}}), encoding="utf-8")
    return TestClient(create_app(small_db, tmp_path), base_url="http://127.0.0.1:8000")


@pytest.mark.parametrize("path", ["/", "/dashboard", "/explorer", "/alerts", "/static/common.js"])
def test_pages_render(client, path):
    assert client.get(path).status_code == 200


def test_pipeline_benchmark_and_live_schema(client):
    assert client.get("/api/pipeline").json() == [{"step_number": 1}]
    assert client.get("/api/benchmark").json() == {"seconds": {}}
    tables = {t["name"]: t for t in client.get("/api/db/schema").json()}
    assert tables["objects"]["rows"] == 4 and "summary_hexbin" in tables
    assert "object_search_data" not in tables


def test_record_samples_endpoint(client, tmp_path):
    assert client.get("/api/samples").status_code == 404

    samples = [{"object_id": 2, "step_number": 1,
                "fields": [{"name": "title", "raw": "Vase\u200b", "clean": "Vase", "changed": True}]}]
    (tmp_path / "record_samples.json").write_text(json.dumps(samples, ensure_ascii=False), encoding="utf-8")
    response = client.get("/api/samples")
    assert response.status_code == 200
    assert response.json() == samples


def test_raw_sample_csv_download(client, tmp_path):
    assert client.get("/samples/raw.csv").status_code == 404

    content = 'Object ID,Title\r\n2,"Vase, blue"\r\n'.encode("utf-8-sig")
    (tmp_path / "sample_raw.csv").write_bytes(content)
    response = client.get("/samples/raw.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == "text/csv"
    assert response.headers["content-disposition"] == 'attachment; filename="sample_raw.csv"'
    assert response.content == content


def test_dashboard_follows_department_filter(client):
    assert client.get("/api/dashboard/kpis").json()["objects"] == 4
    assert client.get("/api/dashboard/kpis", params={"department": "Egypt"}).json()["objects"] == 2
    heat = client.get("/api/dashboard/heatmap", params={"department": "Arms"}).json()
    assert sum(c["n"] for c in heat["cells"]) == 2 and heat["coverage"] == {"used": 2, "total": 2}
    area = client.get("/api/dashboard/area").json()
    assert {g["department"] for g in area["groups"]} == {"Arms", "Egypt"}
    nu = client.get("/api/dashboard/nuances").json()
    assert {(r["stage"], r["bucket"]) for r in nu["gender"]} == {("naive", "Male (fabricated)"), ("pipeline", "Not recorded")}


def test_scatter_pairs_years_and_filters_by_department(client):
    points = client.get("/api/dashboard/scatter").json()
    assert points["population"] == 3
    assert sorted(zip(points["made"], points["acquired"], strict=True)) == [
        (-5000, 1889), (1850, 1910), (1999, 2024),
    ]

    egypt = client.get("/api/dashboard/scatter", params={"department": "Egypt"}).json()
    assert egypt == {"made": [-5000], "acquired": [1889], "population": 1}


def test_cultures_fold_tail_into_other(client):
    got = client.get("/api/dashboard/cultures", params={"top": 1}).json()
    assert [s["culture"] for s in got["series"]][-1] == "Other"
    assert sum(sum(s["values"]) for s in got["series"]) == got["coverage"]["used"] == 3


@pytest.mark.parametrize("params,ids", [
    ({}, [1, 2, 3, 4]), ({"department": "Egypt"}, [3, 4]), ({"culture": "French"}, [2]),
    ({"year_from": -6000, "year_to": 0}, [3]), ({"flagged": True}, [2]), ({"q": "masamune"}, [1]),
    ({"q": "scar"}, [3]), ({"q": "\"'; drop table objects;--"}, []), ({"q": "***"}, [1, 2, 3, 4]),
])
def test_object_search(client, params, ids):
    got = client.get("/api/objects", params=params).json()
    assert [r["object_id"] for r in got["rows"]] == ids and got["total"] == len(ids)


def test_object_search_paginates(client):
    got = client.get("/api/objects", params={"page": 2, "page_size": 3}).json()
    assert [r["object_id"] for r in got["rows"]] == [4] and got["total"] == 4
    assert client.get("/api/objects", params={"page_size": 10_000}).status_code == 422


def test_alert_status_update(client):
    assert client.patch("/api/alerts/1", json={"status": "acknowledged"}).json()["status"] == "acknowledged"
    listed = client.get("/api/alerts", params={"status": "open"}).json()
    assert [a["alert_id"] for a in listed["rows"]] == [2] and listed["counts"]["acknowledged"] == 1
    assert client.patch("/api/alerts/99", json={"status": "resolved"}).status_code == 404
    assert client.patch("/api/alerts/1", json={"status": "gone"}).status_code == 422


def test_watch_rule_create_evaluate_delete(client):
    made = client.post("/api/rules", json={"name": "Any year", "metric": "acquisitions_per_year", "threshold": 0})
    assert made.status_code == 201 and made.json()["match_count"] == 3
    rule_id = made.json()["rule_id"]
    flags = client.post("/api/rules", json={"name": "Repairs", "metric": "quality_flags",
                                            "flag": "accession_year_corrected", "threshold": 0}).json()
    assert flags["matches"] == [{"department": "Arms", "year": None, "value": 1}]
    assert len(client.get("/api/rules").json()) == 2
    assert client.delete(f"/api/rules/{rule_id}").status_code == 204
    assert client.delete(f"/api/rules/{rule_id}").status_code == 404


@pytest.mark.parametrize("body", [
    {"name": "", "metric": "acquisitions_per_year", "threshold": 1},
    {"name": "x", "metric": "sql", "threshold": 1},
    {"name": "x", "metric": "quality_flags", "threshold": 1},
    {"name": "x", "metric": "acquisitions_per_year", "threshold": -1},
])
def test_watch_rule_rejects_bad_input(client, body):
    assert client.post("/api/rules", json=body).status_code == 422


def test_foreign_host_header_is_refused(client):
    assert client.get("/api/rules", headers={"host": "evil.example"}).status_code == 400
