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


@pytest.mark.parametrize("path", ["/", "/static/common.js"])
def test_pages_render(client, path):
    assert client.get(path).status_code == 200


def test_pipeline_benchmark_and_live_schema(client):
    assert client.get("/api/pipeline").json() == [{"step_number": 1}]
    assert client.get("/api/benchmark").json() == {"seconds": {}}
    tables = {t["name"]: t for t in client.get("/api/db/schema").json()}
    assert tables["objects"]["rows"] == 4 and "summary_hexbin" in tables
    assert "object_search_data" not in tables
