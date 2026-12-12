"""Start the web app:  python run_app.py   ->   http://127.0.0.1:8000"""
import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
DB = ROOT / "outputs" / "met_museum.db"


def ready() -> bool:
    if not DB.exists():
        return False
    con = sqlite3.connect(DB)
    try:
        return con.execute("SELECT 1 FROM sqlite_master WHERE name = 'summary_kpis'").fetchone() is not None
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not ready():
        sys.exit("outputs/met_museum.db is missing or out of date. Run:  python src/clean_pipeline.py")
    import uvicorn

    from webapp.app import create_app

    print(f"Open http://127.0.0.1:{args.port}")
    uvicorn.run(create_app(DB, ROOT / "outputs"), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
