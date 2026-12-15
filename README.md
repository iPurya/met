# Met Open Access, cleaned

A data analysis pipeline over the Metropolitan Museum of Art open-access catalogue:
**cleaning → SQLite database → web application**.

```
MetObjects.csv (341 MB, read only)
  └─ src/clean_pipeline.py ─ 28 logged, vectorized steps
       ├─ outputs/met_cleaned.parquet   typed, Snappy-compressed
       ├─ outputs/pipeline_log.json     problem, impact, judgment call, code and before/after per step
       ├─ outputs/record_samples.json   one whole record per step: raw CSV fields against the cleaned row
       ├─ outputs/sample_raw.csv        those records exactly as in MetObjects.csv (a small messy sample)
       ├─ outputs/met_museum.db         core tables + summary tables + keyword index
       └─ CLEANING_REPORT.md
            └─ run_app.py ─ FastAPI, every chart and search queries met_museum.db
```

## Setup

Python 3.11 or newer. Put `MetObjects.csv` in the project root. The pipeline was built on the snapshot of
14 December 2026 from [metmuseum/openaccess](https://github.com/metmuseum/openaccess) (commit `db75f33`,
SHA-256 `99d96fda…`). The museum republishes the file every week, so a newer copy gives different counts.
That exact copy can be downloaded directly (`git lfs clone` of that repository leaves a 134-byte pointer,
see its issue #66):

```powershell
curl.exe -L -o MetObjects.csv https://media.githubusercontent.com/media/metmuseum/openaccess/db75f3399deff7274a286bee74f7eb966af0411a/MetObjects.csv
```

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
| Pipeline walkthrough (`/`) | Architecture flow, one messy record per problem (raw CSV against cleaned, invisible characters shown), all 28 steps with problem, impact, judgment call, code and before/after records, Parquet benchmark, live database schema |
| Story dashboard (`/dashboard`) | Creation-year by acquisition-year density (with a scatter view of a 50,000-object sample, to show why density), log-area violins, culture streamgraph, three nuance charts, department filter |
| Object explorer (`/explorer`) | Paginated search by department, culture, year range, quality flag and keyword |
| Alerts (`/alerts`) | Acquisition spikes and data-quality alerts, acknowledge/resolve, custom watch rules |

API reference: <http://127.0.0.1:8000/api/docs>.

## Database

- **Core:** `objects`, `artists`, `object_artists`, `dimensions`, `tags`, `quality_alerts`, `department_sparsity`
- **Summaries** (built last by `src/storage.py`): `summary_kpis`, `summary_hexbin`, `summary_department_area`,
  `summary_culture_decade`, `summary_cultures`, `summary_acquisitions`, `summary_quality`, `summary_nuances`,
  `summary_gap` (years from making to acquisition, owned objects only), `summary_scatter` (fixed random sample of
  50,000 owned objects for the scatter view)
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
- No rows are dropped and no values are imputed. Repairs (accession autofill, unit typos, lost first letters) are
  backed by a second source in the same record and leave a flag or a log entry.

## Known limits

- `Constituent ID` has no delimiter in multi-artist rows, so artists are matched on ULAN URL,
  then Wikidata URL, then name plus birth year.
- Five departments record no culture at all (Drawings and Prints, Egyptian Art, European Paintings,
  Islamic Art, Photographs), so the culture chart is empty when you filter to them.
- Alerts run in batch on a static snapshot.
- A few sizes are physically impossible (a print sheet typed as 18 x 24 m). A statistical outlier flag was tried
  and rejected because it flagged real installations as often as errors; see "Fixes we tried and rejected" in
  `CLEANING_REPORT.md`.

## Data source and license

The Metropolitan Museum of Art Open Access CSV, released under CC0. This project's outputs are a cleaned and
modified copy of that data; they are not affiliated with or endorsed by The Metropolitan Museum of Art.
- The app is for local use: it has no user accounts.
