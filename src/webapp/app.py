"""FastAPI application: four pages plus a JSON API backed live by outputs/met_museum.db."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from webapp import queries as Q

HERE = Path(__file__).parent
PAGES = [("/", "pipeline", "Pipeline walkthrough"), ("/dashboard", "dashboard", "Story dashboard"),
         ("/explorer", "explorer", "Object explorer"), ("/alerts", "alerts", "Alerts")]


class StatusIn(BaseModel):
    status: Literal["open", "acknowledged", "resolved"]


class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    metric: Literal["acquisitions_per_year", "quality_flags"]
    flag: Optional[Literal["any", "date_order_error", "made_after_acquired", "artist_born_after_object",
                           "bce_sign_suspect", "accession_year_corrected", "date_text_conflict"]] = None
    department: Optional[str] = Field(default=None, max_length=80)
    threshold: int = Field(ge=0, le=10_000_000)

    @model_validator(mode="after")
    def flag_matches_metric(self):
        if self.metric == "quality_flags" and not self.flag:
            raise ValueError("choose which quality flag to watch")
        if self.metric == "acquisitions_per_year":
            self.flag = None
        return self


def create_app(db_path: Path, outputs_dir: Path, allowed_hosts: tuple[str, ...] = ()) -> FastAPI:
    db_path, outputs_dir = Path(db_path), Path(outputs_dir)
    app = FastAPI(title="Met Open Access, cleaned", docs_url="/api/docs", redoc_url=None)
    # Refuse Host headers that are not local (or explicitly allowed) so a web page cannot reach it through DNS rebinding.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", *allowed_hosts])
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")

    @contextmanager
    def db(write: bool = False):
        # One short-lived connection per request, so a pipeline rebuild can swap the file between requests.
        con = sqlite3.connect(f"file:{db_path.as_posix()}?mode={'rw' if write else 'ro'}", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        try:
            yield con
            if write:
                con.commit()
        finally:
            con.close()

    def read_output(name: str):
        path = outputs_dir / name
        if not path.exists():
            raise HTTPException(404, f"{name} not found. Run the pipeline first.")
        return json.loads(path.read_text(encoding="utf-8"))

    def page(path: str, key: str):
        def view(request: Request):
            return templates.TemplateResponse(request, f"{key}.html", {"pages": PAGES, "active": path})
        app.get(path, include_in_schema=False)(view)

    for path, key, _ in PAGES:
        page(path, key)

    # ---- pipeline walkthrough
    @app.get("/api/pipeline")
    def pipeline():
        return read_output("pipeline_log.json")

    @app.get("/api/benchmark")
    def benchmark():
        return read_output("parquet_benchmark.json")

    @app.get("/api/overview")
    def overview():
        with db() as con:
            totals = Q.kpis(con)
        parquet = outputs_dir / "met_cleaned.parquet"
        return {"objects": totals["objects"], "db_mb": round(db_path.stat().st_size / 1e6, 1),
                "parquet_mb": round(parquet.stat().st_size / 1e6, 1) if parquet.exists() else None}

    @app.get("/api/samples")
    def samples():
        return read_output("record_samples.json")

    @app.get("/samples/raw.csv", include_in_schema=False)
    def sample_csv():
        path = outputs_dir / "sample_raw.csv"
        if not path.exists():
            raise HTTPException(404, "sample_raw.csv not found. Run the pipeline first.")
        return FileResponse(path, media_type="text/csv", filename="sample_raw.csv")

    @app.get("/api/db/schema")
    def db_schema():
        with db() as con:
            return Q.schema(con)

    # ---- dashboard
    @app.get("/api/departments")
    def departments():
        with db() as con:
            return Q.departments(con)

    @app.get("/api/cultures")
    def cultures():
        with db() as con:
            return Q.cultures(con)

    @app.get("/api/dashboard/kpis")
    def kpis(department: Optional[str] = None):
        with db() as con:
            return Q.kpis(con, department)

    @app.get("/api/dashboard/heatmap")
    def heatmap(department: Optional[str] = None):
        with db() as con:
            return Q.heatmap(con, department)

    @app.get("/api/dashboard/scatter")
    def scatter(department: Optional[str] = None):
        with db() as con:
            return Q.scatter(con, department)

    @app.get("/api/dashboard/area")
    def area(department: Optional[str] = None):
        with db() as con:
            return Q.area(con, department)

    @app.get("/api/dashboard/cultures")
    def culture_stream(department: Optional[str] = None, top: int = Query(12, ge=1, le=12)):
        with db() as con:
            return Q.culture_stream(con, department, top)

    @app.get("/api/dashboard/nuances")
    def nuances(department: Optional[str] = None):
        with db() as con:
            return Q.nuances(con, department)

    # ---- explorer
    @app.get("/api/objects")
    def objects(department: Optional[str] = None, culture: Optional[str] = None, year_from: Optional[int] = None,
                year_to: Optional[int] = None, flagged: bool = False, q: Optional[str] = Query(None, max_length=200),
                page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100)):
        with db() as con:
            return Q.search(con, department=department, culture=culture, year_from=year_from, year_to=year_to,
                            flagged=flagged, q=q, page=page, page_size=page_size)

    # ---- alerts
    @app.get("/api/alerts")
    def alerts(alert_type: Optional[str] = None, severity: Optional[str] = None, status: Optional[str] = None,
               department: Optional[str] = None, page: int = Query(1, ge=1)):
        with db() as con:
            return Q.alerts(con, alert_type=alert_type, severity=severity, status=status, department=department,
                            page=page)

    @app.patch("/api/alerts/{alert_id}")
    def update_alert(alert_id: int, body: StatusIn):
        with db(write=True) as con:
            row = Q.set_alert_status(con, alert_id, body.status)
        if row is None:
            raise HTTPException(404, "No alert with that id")
        return row

    @app.get("/api/rules")
    def rules():
        with db() as con:
            return Q.list_rules(con)

    @app.post("/api/rules", status_code=201)
    def add_rule(body: RuleIn):
        with db(write=True) as con:
            return Q.create_rule(con, **body.model_dump())

    @app.delete("/api/rules/{rule_id}", status_code=204)
    def remove_rule(rule_id: int):
        with db(write=True) as con:
            found = Q.delete_rule(con, rule_id)
        if not found:
            raise HTTPException(404, "No rule with that id")
        return Response(status_code=204)

    return app
