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


@pytest.mark.parametrize("path", ["/", "/dashboard", "/explorer", "/static/common.js"])
def test_pages_render(client, path):
    assert client.get(path).status_code == 200


def test_pipeline_benchmark_and_live_schema(client):
    assert client.get("/api/pipeline").json() == [{"step_number": 1}]
    assert client.get("/api/benchmark").json() == {"seconds": {}}
    tables = {t["name"]: t for t in client.get("/api/db/schema").json()}
    assert tables["objects"]["rows"] == 4 and "summary_hexbin" in tables
    assert "object_search_data" not in tables


def test_dashboard_follows_department_filter(client):
    assert client.get("/api/dashboard/kpis").json()["objects"] == 4
    assert client.get("/api/dashboard/kpis", params={"department": "Egypt"}).json()["objects"] == 2
    heat = client.get("/api/dashboard/heatmap", params={"department": "Arms"}).json()
    assert sum(c["n"] for c in heat["cells"]) == 2 and heat["coverage"] == {"used": 2, "total": 2}
    area = client.get("/api/dashboard/area").json()
    assert {g["department"] for g in area["groups"]} == {"Arms", "Egypt"}
    nu = client.get("/api/dashboard/nuances").json()
    assert {(r["stage"], r["bucket"]) for r in nu["gender"]} == {("naive", "Male (fabricated)"), ("pipeline", "Not recorded")}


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
