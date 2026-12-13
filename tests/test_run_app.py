"""Exercise the web app launcher without starting a server."""
import sys
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient


def test_allow_host_extends_local_hosts(small_db, monkeypatch):
    monkeypatch.syspath_prepend(Path(__file__).resolve().parents[1])
    import run_app

    monkeypatch.setattr(run_app, "DB", small_db)
    monkeypatch.setattr(sys, "argv", ["run_app.py", "--allow-host", "met.example", "--allow-host", "demo.example"])
    with patch("uvicorn.run") as serve:
        run_app.main()

    client = TestClient(serve.call_args.args[0])
    for host in ("localhost", "127.0.0.1", "met.example", "demo.example"):
        assert client.get("/api/departments", headers={"host": host}).status_code == 200
    assert client.get("/api/departments", headers={"host": "other.example"}).status_code == 400
