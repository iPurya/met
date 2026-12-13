# The Met, cleaned

A data analysis pipeline over the Metropolitan Museum of Art open-access catalogue:
**cleaning → SQLite database → web application**.

```
MetObjects.csv (341 MB, read only)
  └─ src/clean_pipeline.py ─ 23 logged, vectorized steps
       ├─ outputs/met_cleaned.parquet   typed, Snappy-compressed
       ├─ outputs/pipeline_log.json     problem, judgment call and before/after per step
       ├─ outputs/met_museum.db         core tables + summary tables + keyword index
       └─ CLEANING_REPORT.md
            └─ run_app.py ─ FastAPI, every chart and search queries met_museum.db
```

## Setup

Python 3.11 or newer. Put `MetObjects.csv` in the project root.

```powershell
pip install -r requirements.txt
```

## Run

Build the Parquet file, database, step log and report (about 75 seconds):

```powershell
python src/clean_pipeline.py
```

Benchmark Parquet column pruning and row filtering against the CSV:

```powershell
python src/parquet_demo.py
```

Run the tests (the output tests need the two commands above first):

```powershell
python -m pytest -q
```

Start the web app, then open <http://127.0.0.1:8000>:

```powershell
python run_app.py
```

Use `python run_app.py --port 8001` if the port is taken. The pages load Tailwind, Plotly and fonts
from public CDNs, so the browser needs an internet connection.

## Pages

| Page | What it shows |
|---|---|
| Pipeline walkthrough (`/`) | Architecture flow, all 23 steps with before/after records, Parquet benchmark, live database schema |
| Story dashboard (`/dashboard`) | Creation-year by acquisition-year density, log-area violins, culture streamgraph, three nuance charts, department filter |
| Object explorer (`/explorer`) | Paginated search by department, culture, year range, quality flag and keyword |
| Alerts (`/alerts`) | Acquisition spikes and data-quality alerts, acknowledge/resolve, custom watch rules |

API reference: <http://127.0.0.1:8000/api/docs>.

## Database

- **Core:** `objects`, `artists`, `object_artists`, `dimensions`, `tags`, `quality_alerts`, `department_sparsity`
- **Summaries** (built last by `src/storage.py`): `summary_kpis`, `summary_hexbin`, `summary_department_area`,
  `summary_culture_decade`, `summary_cultures`, `summary_acquisitions`, `summary_quality`, `summary_nuances`
- **Search:** `object_search` (SQLite FTS5 over titles and artist names)
- **User data:** `watch_rules` and alert statuses. A pipeline rebuild carries them over.

## Layout

| Path | Role |
|---|---|
| `src/clean_pipeline.py` | The numbered cleaning steps |
| `src/transforms.py` | Pure vectorized transforms |
| `src/nuances.py`, `src/alerts.py` | Before/after counts, alert rules |
| `src/storage.py` | Parquet, SQLite, indexes, summary tables |
| `src/parquet_demo.py` | Standalone Parquet benchmark |
| `src/webapp/` | FastAPI app, SQL queries, templates, JavaScript |
| `tests/` | Transform, storage, API, output and code-rule tests |
| `audit_metobjects.py` | The initial data audit |

## Rules the code follows

- No `iterrows`, `itertuples` or row-wise `apply(axis=1)` anywhere in `src/` (`tests/test_code_rules.py`).
- `MetObjects.csv` is never written; the pipeline checks its SHA-256 before and after.
- No rows are dropped and no values are imputed.

## Known limits

- `Constituent ID` has no delimiter in multi-artist rows, so artists are matched on ULAN URL,
  then Wikidata URL, then name plus birth year.
- Five departments record no culture at all (Drawings and Prints, Egyptian Art, European Paintings,
  Islamic Art, Photographs), so the culture chart is empty when you filter to them.
- Alerts run in batch on a static snapshot.
- The app is for local use: it has no user accounts.
