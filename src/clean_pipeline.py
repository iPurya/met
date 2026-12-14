"""MetObjects cleaning pipeline: numbered, logged, vectorized steps (no loops over DataFrame rows).

Run from the project root:  python src/clean_pipeline.py
Reads MetObjects.csv (never writes it). Produces outputs/{met_cleaned.parquet, met_museum.db,
pipeline_log.json} and CLEANING_REPORT.md.
"""
import hashlib
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd

import alerts as A
import transforms as T
from nuances import nuance_counts
from pipeline_log import StepLogger, records
from report import write_report
from storage import write_database, write_parquet

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "MetObjects.csv"
OUT = ROOT / "outputs"
CURRENT_YEAR = 2026
ARTIST_COLS = ["artist_display_name", "artist_role", "artist_prefix", "artist_display_bio", "artist_suffix",
               "artist_alpha_sort", "artist_nationality", "artist_begin_date", "artist_end_date",
               "artist_gender", "artist_ulan_url", "artist_wikidata_url"]
TAG_COLS = ["tags", "tags_aat_url", "tags_wikidata_url"]


def snake(name: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", "_", name).replace(" ", "_").lower()


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Pipeline:
    def __init__(self):
        self.df = pd.read_csv(RAW, dtype=str, keep_default_na=False, encoding="utf-8-sig", low_memory=False)
        self.df.columns = [snake(c) for c in self.df.columns]
        self.df["object_id"] = self.df["object_id"].astype("int64")
        self.raw = self.df.copy()  # copy-on-write: cheap until a column is replaced
        self.log = StepLogger(OUT / "pipeline_log.json", self.raw)
        self.stats = {"rows": len(self.df), "raw_columns": self.df.shape[1]}
        self.tables = {}

    def step(self, **kwargs):
        self.log.run(self.df, **kwargs)

    def text_columns(self) -> list:
        return [c for c in self.df.columns if pd.api.types.is_string_dtype(self.df[c])]

    def transform_text(self, func, columns: list):
        """Apply `func(series, column)` to each column; return new columns and a changed-cell frame."""
        new = {c: func(self.df[c], c) for c in columns}
        changed = pd.DataFrame({c: new[c].ne(self.df[c]) for c in columns})
        return new, changed

    def assign(self, **columns):
        for name, values in columns.items():
            self.df[name] = values

    # ---------------------------------------------------------------- text hygiene
    def load_and_preserve_literals(self):
        df = self.df
        cols = {"Title": "title", "Dimensions": "dimensions", "Credit Line": "credit_line"}
        naive = pd.read_csv(RAW, usecols=list(cols), low_memory=False).rename(columns=cols)
        lost = pd.DataFrame({c: naive[c].isna() & df[c].isin(["None", "N/A"]) for c in cols.values()})
        self.step(
            name="BOM-safe load and literal 'None' / 'N/A' preservation",
            problem="The header starts with a UTF-8 byte-order mark, and default read_csv turns the literal text "
                    "'None' and 'N/A' into NaN.",
            cause="The export adds a BOM; pandas treats those strings as missing-value markers by default.",
            nuance="'None' is a real catalogue title here. Loading with keep_default_na=False keeps what was written; "
                   "true blanks are converted to missing later, explicitly.",
            funcs=["read_csv(encoding='utf-8-sig', keep_default_na=False, low_memory=False)", "rename", "isin"],
            mask=lost.any(axis=1), columns=["title", "dimensions", "credit_line"], fix=lambda: None,
            prefer=lost["title"],
            before_fn=lambda idx: records(naive.loc[idx, ["title", "dimensions", "credit_line"]]))

    def linebreaks(self):
        new, changed = self.transform_text(
            lambda s, c: T.normalize_linebreaks(s, T.PART_SEP if c == "dimensions" else " "), self.text_columns())
        self.step(
            name="Embedded line breaks normalized (part boundaries kept)",
            problem="Cells contain CR/LF inside quoted fields, which breaks line-based tools and display.",
            cause="Free-text fields were typed as multi-line entries in the collection system.",
            nuance="In Dimensions a line break separates physical parts (Overall, Lid, Mount). It becomes '¦' so the "
                   "boundary survives for parsing; elsewhere it becomes a space.",
            funcs=["Series.str.replace"], mask=changed.any(axis=1), columns=["dimensions", "medium", "credit_line"],
            prefer=changed["dimensions"], fix=lambda: self.assign(**new))

    def html(self):
        new, changed = self.transform_text(lambda s, c: T.strip_html(s), self.text_columns())
        self.step(
            name="HTML tags stripped",
            problem="Italics markup such as <i>Wakizashi</i> is stored inside text fields.",
            cause="Web-formatted text was copied into the catalogue export.",
            nuance="Only known formatting tags are removed, so a literal '<' or '>' in a measurement is not eaten.",
            funcs=["Series.str.replace"], mask=changed.any(axis=1), columns=["object_name", "medium", "dimensions"],
            prefer=changed["object_name"], fix=lambda: self.assign(**new))

    def whitespace(self):
        new, changed = self.transform_text(lambda s, c: T.normalize_whitespace(s), self.text_columns())
        self.step(
            name="Fixed-width padding and whitespace-only cells normalized",
            problem="Artist years are padded to 10 characters ('1794      ') and many cells hold only a space.",
            cause="Fixed-width fields in the source system were concatenated without trimming.",
            nuance="A single space counts as non-null in pandas, which overstates completeness. Trimming happens "
                   "around each pipe so artist positions stay aligned.",
            funcs=["Series.str.replace", "Series.str.strip"], mask=changed.any(axis=1),
            columns=["artist_begin_date", "artist_end_date", "artist_suffix"],
            prefer=changed["artist_begin_date"], fix=lambda: self.assign(**new))

    # ---------------------------------------------------------------- artist years
    def artist_open_end(self):
        new = T.drop_year_segments(self.df["artist_end_date"], T.OPEN_YEAR)
        mask = new.ne(self.df["artist_end_date"])
        self.step(
            name="Artist End Date 9999 sentinel removed",
            problem="9999 is used for living artists and unknown death dates.",
            cause="A sentinel stands in for an open-ended date range.",
            nuance="Averaging 9999 would wreck lifespans. The value becomes empty, the pipe stays, and "
                   "has_open_ended_artist records that the range was open.",
            funcs=["Series.str.replace", "Series.ne"], mask=mask, columns=["artist_end_date", "artist_display_name"],
            after_columns=["artist_end_date", "artist_display_name", "has_open_ended_artist"],
            fix=lambda: self.assign(artist_end_date=new, has_open_ended_artist=mask))

    def artist_placeholders(self):
        new, changed = self.transform_text(
            lambda s, c: T.drop_year_segments(T.drop_year_segments(s, T.FUTURE_YEAR), T.ZERO_YEAR),
            ["artist_begin_date", "artist_end_date"])
        self.step(
            name="Future and zero artist-year placeholders removed",
            problem="Artist years such as 2050, 2099, 2999 and 0 are not real dates.",
            cause="Placeholder years entered for firms and artists with unknown end dates.",
            nuance="These are not caught by a 9999-only rule. Anything after 2026 cannot be an observed life date.",
            funcs=["Series.str.replace", "DataFrame.any"], mask=changed.any(axis=1),
            columns=["artist_end_date", "artist_begin_date", "artist_display_name"],
            prefer=changed["artist_end_date"], fix=lambda: self.assign(**new))

    # ---------------------------------------------------------------- object dates
    def object_years(self):
        df = self.df
        r = T.clean_object_years(df["object_begin_date"], df["object_end_date"], df["object_date"])
        self.stats.update(year_sentinel_rows=int(r["sentinel"].sum()), zero_boundary_rows=int(r["zero_boundary"].sum()))
        self.step(
            name="Year 0 sentinel separated from real BCE/CE years",
            problem="0 marks 'unknown', values like 5000 and 9999 mark 'open', yet negative years are real BCE dates.",
            cause="Numeric year fields must be filled, so unknowns were given numbers.",
            nuance="Negative years are kept. 0 survives only when the other bound and the date text show a real "
                   "BCE/CE boundary ('1st century CE' = 0-99). fillna(0) would do the opposite of this.",
            funcs=["to_numeric", "Series.str.contains", "Series.mask", "astype('Int32')"], mask=r["sentinel"],
            columns=["object_begin_date", "object_end_date", "object_date"],
            fix=lambda: self.assign(object_begin_date=r["begin"], object_end_date=r["end"],
                                    year_zero_boundary=r["zero_boundary"]))
        self.stats["bce_rows"] = int(df["object_begin_date"].lt(0).sum())

    def bce_sign(self):
        mask = T.bce_sign_suspect(self.df["object_date"], self.df["object_begin_date"])
        self.step(
            name="BCE sign errors flagged",
            problem="The text says BCE only, but the numeric begin year is positive.",
            cause="Manual entry dropped the minus sign, or the text mixes two eras.",
            nuance="Flagged, not flipped: some entries legitimately combine eras ('3rd century BCE or 14th century?').",
            funcs=["Series.str.contains", "Series.gt"], mask=mask,
            columns=["object_date", "object_begin_date", "object_end_date"],
            after_columns=["object_date", "object_begin_date", "bce_sign_suspect"],
            fix=lambda: self.assign(bce_sign_suspect=mask))

    def date_text(self):
        precision = T.date_precision(self.df["object_date"])
        self.step(
            name="Free-text Object Date classified by precision",
            problem="Object Date holds tens of thousands of formats: ca., centuries, ranges, '?', n.d.",
            cause="Art-historical dating is deliberately imprecise.",
            nuance="The text is kept as written. A precision class lets charts separate exact years from "
                   "century-wide estimates instead of treating both as points.",
            funcs=["Series.str.contains", "np.select"], mask=self.df["object_date"].ne(""), columns=["object_date"],
            after_columns=["object_date", "date_precision"], fix=lambda: self.assign(date_precision=precision))

    # ---------------------------------------------------------------- accession
    def accession_format(self):
        s = self.df["accession_year"]
        year = pd.to_numeric(s.str.extract(r"^(\d{4})")[0], errors="coerce").astype("Float64").astype("Int16")
        full_date = s.str.contains(r"^\d{4}-\d\d-\d\d", regex=True)
        self.step(
            name="AccessionYear parsed to a nullable integer",
            problem="The column mixes years, full dates (YYYY-MM-DD) and blanks, giving mixed types on load.",
            cause="Different entry conventions in one field.",
            nuance="A nullable Int16 keeps unknown years missing rather than 0 or a float like 1979.0.",
            funcs=["Series.str.extract", "to_numeric", "astype('Int16')"], mask=full_date,
            columns=["accession_year"], fix=lambda: self.assign(accession_year=year))

    def accession_autofill(self):
        text = self.df["accession_year"].astype("str").fillna("")
        year, fixed = T.fix_accession_year(text, self.df["object_number"], CURRENT_YEAR)
        self.stats["autofill_rows"] = int(fixed.sum())
        self.autofill_mask = fixed
        self.step(
            name="AccessionYear autofill error repaired",
            problem="Objects numbered 2024.626.x carry accession years climbing from 2027 to 2056.",
            cause="Looks like a spreadsheet fill-down: one year per row from 2027 to 2055, then 194 rows all reading 2056.",
            nuance="The Object Number prefix and Credit Line both say 2024, so the year is restored, not dropped. "
                   "accession_year_corrected keeps the change auditable.",
            funcs=["Series.str.extract", "Series.mask"], mask=fixed,
            columns=["accession_year", "object_number", "credit_line"],
            after_columns=["accession_year", "object_number", "accession_year_corrected"],
            fix=lambda: self.assign(accession_year=year, accession_year_corrected=fixed))

    def credit_line(self):
        df = self.df
        cy = pd.to_numeric(df["credit_line"].str.extract(r"^.*\b(18[7-9]\d|19\d\d|20[0-2]\d)\b")[0], errors="coerce")
        cy = cy.astype("Float64").astype("Int16")
        differs = (df["accession_year"].ne(cy)).fillna(False).astype(bool)
        prefix = df["object_number"].str.extract(r"^(\d{2,4})\.")[0]
        number = pd.to_numeric(prefix, errors="coerce").astype("Float64")
        number = number.mask((prefix.str.len().eq(2)).fillna(False),
                             number + np.where(number.ge(70).fillna(False), 1800, 1900))
        checkable = differs & number.between(1870, CURRENT_YEAR).fillna(False).astype(bool)
        backs = (number.eq(df["accession_year"])).fillna(False)[checkable].mean()
        self.stats.update(credit_mismatch=int(differs.sum()), objnum_backs_accession_pct=round(float(backs) * 100, 1))
        self.step(
            name="Credit Line year cross-checked against AccessionYear",
            problem="The year printed in the Credit Line often differs from AccessionYear.",
            cause="A credit line records the year of the gift, bequest or fund, which can precede accession.",
            nuance="Not an error to overwrite: Object Number years side with AccessionYear. The difference is "
                   "flagged and both values are kept.",
            funcs=["Series.str.extract", "Series.ne"], mask=differs,
            columns=["accession_year", "credit_line", "object_number"],
            after_columns=["accession_year", "credit_line_year", "credit_line_year_differs"],
            fix=lambda: self.assign(credit_line_year=cy, credit_line_year_differs=differs))

    def date_conflicts(self):
        df = self.df
        as_bool = lambda s: s.fillna(False).astype(bool)
        birth = pd.to_numeric(df["artist_begin_date"].str.extract(r"^(-?\d{3,4})")[0], errors="coerce").astype("Float64")
        flags = {
            "date_order_error": as_bool(df["object_begin_date"].gt(df["object_end_date"])),
            "made_after_acquired": as_bool(df["object_begin_date"].gt(df["accession_year"])),
            "artist_born_after_object": as_bool(birth.gt(df["object_end_date"])),
        }
        self.step(
            name="Cross-column date conflicts flagged (Begin > End and others)",
            problem="Some objects begin after they end, were made after being acquired, or predate their first "
                    "artist's birth.",
            cause="Entry errors, BCE ranges typed in the wrong order, and firms listed by founding year.",
            nuance="Silently swapping or deleting would hide the problem. Each conflict is a flag that feeds alerts.",
            funcs=["Series.gt", "Series.str.extract", "DataFrame.any"],
            mask=pd.DataFrame(flags).any(axis=1),
            columns=["object_date", "object_begin_date", "object_end_date", "accession_year"],
            after_columns=["object_begin_date", "object_end_date", *flags], prefer=flags["date_order_error"],
            fix=lambda: self.assign(**flags))

    # ---------------------------------------------------------------- artists
    def artists(self):
        df = self.df
        pipes = df["artist_display_name"].str.count(r"\|")
        multi = pipes.gt(0)
        long = T.explode_artists(df, ARTIST_COLS)  # raises if any row is misaligned
        self.tables["artist_long"] = long
        count = (pipes + 1).where(df["artist_display_name"].ne(""), 0).astype("int16")

        def after(idx):
            ids = df.loc[idx, "object_id"].tolist()
            hit = long[long["object_id"].isin(ids)]
            text = (hit["position"].astype("str") + ". " + hit["artist_display_name"] + " [" + hit["artist_role"] + "]")
            joined = text.groupby(hit["object_id"]).agg("; ".join)
            return [{"artists": joined[i], "constituent_id": "dropped"} for i in ids]

        def fix():
            df["artist_count"] = count
            df.pop("constituent_id")

        self.step(
            name="Multi-artist pipes aligned into one row per artist; broken Constituent ID dropped",
            problem="Twelve artist columns are pipe-delimited in parallel, while Constituent ID lost its delimiter "
                    "('16254216254').",
            cause="A one-to-many relationship was flattened into single cells.",
            nuance="All twelve columns are exploded together so position N stays the same artist. Dropping empty "
                   "segments would shift roles and genders onto the wrong person.",
            funcs=["Series.str.split", "Series.str.count", "DataFrame.explode", "groupby().cumcount"],
            mask=multi, columns=["artist_display_name", "artist_role", "constituent_id"],
            prefer=pipes.eq(1) & df["artist_display_name"].str.startswith("Louis C. Tiffany")
            | pipes.between(1, 2) & df["artist_role"].str.contains("Publisher", regex=False),
            after_fn=after, fix=fix)

    def gender(self):
        df = self.df
        has_artist = df["artist_display_name"].ne("")
        long = self.tables["artist_long"]
        labelled = df["object_id"].map(T.gender_labels(long)).fillna("").astype("str")
        female = df["artist_gender"].str.contains("Female", regex=False)
        missing = has_artist & ~female
        self.stats.update(female_objects=int(female.sum()), no_female_artist_objects=int(missing.sum()))
        long["gender_recorded"] = np.where(long["artist_gender"].eq("Female"), "Female", "Not recorded")
        self.step(
            name="Artist gender recoded as recorded / not recorded",
            problem="The only gender value anywhere is 'Female'; blank means male OR unknown.",
            cause="The museum records gender only for women.",
            nuance="Filling blanks with 'Male' would fabricate data for most artists. No gender ratio is derivable.",
            funcs=["Series.where", "groupby().agg", "Series.map", "Series.str.contains", "np.where"], mask=missing,
            columns=["artist_gender", "artist_display_name"],
            after_columns=["artist_gender", "female_artist_recorded"],
            prefer=df["artist_gender"].str.contains("|", regex=False),
            fix=lambda: self.assign(artist_gender=labelled, female_artist_recorded=female))

    # ---------------------------------------------------------------- dimensions
    def mm_typo(self):
        new, _, _ = T.fix_mm_typo(self.df["dimensions"])
        mask = new.ne(self.df["dimensions"])
        self.stats["mm_typo_rows"] = int(mask.sum())
        self.step(
            name="Centimetre values mislabelled 'mm' corrected",
            problem="Entries such as '25 3/16 in. (64 mm)' are off by a factor of ten.",
            cause="Unit typo: the metric value is in centimetres.",
            nuance="Each measurement is tested against its own inch value (ratio ≈ 2.54), because the same cell can "
                   "also hold true millimetre values such as chain-link diameters.",
            funcs=["Series.str.contains", "Series.str.replace(repl=callable)"], mask=mask, columns=["dimensions"],
            fix=lambda: self.assign(dimensions=new))

    def dimensions(self):
        df = self.df
        indexed = pd.Series(df["dimensions"].array, index=pd.Index(df["object_id"], name="object_id"))
        parts = T.parse_dimensions(indexed)
        best = T.primary_dimensions(parts)
        self.tables["dimensions"] = parts
        cols = {"height_cm": "height_cm", "width_cm": "width_cm", "depth_cm": "depth_cm",
                "diameter_cm": "diameter_cm", "area_cm2": "area_cm2", "area_method": "area_method",
                "dimension_part": "label"}
        new = {name: df["object_id"].map(best[source]) for name, source in cols.items()}
        mask = df["object_id"].isin(best.index)
        several = df["object_id"].isin(parts.loc[parts["part_index"].gt(1), "object_id"])
        self.stats.update(multi_part_objects=int(several.sum()), cm_objects=int(mask.sum()),
                          cm_missing=int((df["dimensions"].ne("") & ~mask).sum()))
        self.step(
            name="Label-aware centimetre extraction from Dimensions",
            problem="Sizes are free text mixing inches, fractions, cm, mm, 'x' and '×', several parts and labels.",
            cause="One descriptive field holds every measurement of every component.",
            nuance="Taking the first number often measures a mount or lid. Parts are stored separately and one is "
                   "chosen by label: Overall > Sheet > Image/Plate > other > Frame/Mount.",
            funcs=["Series.str.split", "Series.explode", "Series.str.extract", "groupby().first", "np.select",
                   "Series.map"],
            mask=mask, columns=["dimensions"],
            after_columns=["dimension_part", "height_cm", "width_cm", "diameter_cm", "area_cm2"],
            prefer=several & df["dimensions"].str.contains("Sheet:", regex=False)
            & df["dimensions"].str.contains("Mount", regex=False),
            fix=lambda: self.assign(**new))

    # ---------------------------------------------------------------- categories
    def culture(self):
        clean, hedged = T.normalize_culture(self.df["culture"])
        mask = self.df["culture"].ne("") & clean.ne(self.df["culture"]).fillna(True)
        self.step(
            name="Culture normalized to a primary value with a hedge flag",
            problem="Thousands of variants: 'Japan' vs 'Japanese', 'probably French', 'Greek, Attic'.",
            cause="Free-text attribution with qualifiers and sub-regions.",
            nuance="The original text is kept. 'probably' is scholarship, not noise, so it becomes culture_hedged "
                   "instead of vanishing.",
            funcs=["Series.str.contains", "Series.str.replace", "Series.replace"], mask=mask, columns=["culture"],
            after_columns=["culture", "culture_primary", "culture_hedged"], prefer=hedged,
            fix=lambda: self.assign(culture_primary=clean, culture_hedged=hedged))

    def tags(self):
        df = self.df
        has = df["tags"].ne("")
        wanted = df["tags"].str.count(r"\|")
        padded = df[["object_id", *TAG_COLS]].copy()
        for col in TAG_COLS[1:]:  # an entirely blank URL cell still needs one empty slot per tag
            blank = has & padded[col].eq("")
            padded.loc[blank, col] = pd.Series("|", index=padded.index[blank]).str.repeat(wanted[blank].tolist())
        long = T.explode_artists(padded, TAG_COLS)
        self.tables["tags"] = long.rename(columns={"tags": "term", "tags_aat_url": "aat_url",
                                                   "tags_wikidata_url": "wikidata_url"})

        def after(idx):
            ids = df.loc[idx, "object_id"].tolist()
            hit = long[long["object_id"].isin(ids)]
            joined = hit.groupby("object_id")["tags"].agg(list)
            return [{"tag_rows": joined[i]} for i in ids]

        self.step(
            name="Tags and their authority URLs split into aligned rows",
            problem="Tags, AAT URLs and Wikidata URLs are three parallel pipe lists.",
            cause="Many-to-many tagging flattened into one row.",
            nuance="The three lists are exploded together so each term keeps its own vocabulary link.",
            funcs=["Series.str.split", "DataFrame.explode", "Series.str.repeat"], mask=has,
            columns=["tags", "tags_aat_url"], prefer=wanted.between(1, 2), after_fn=after, fix=lambda: None)

    def classification(self):
        primary = self.df["classification"].str.replace(r"\|.*$", "", regex=True)
        mask = self.df["classification"].str.contains("|", regex=False)
        self.step(
            name="Primary Classification extracted from pipe lists",
            problem="Classification can list several categories in one cell.",
            cause="Multiple classification assignments.",
            nuance="Grouping on the raw string would create a separate category per combination. The full list is kept.",
            funcs=["Series.str.replace", "Series.str.contains"], mask=mask, columns=["classification"],
            after_columns=["classification", "classification_primary"],
            fix=lambda: self.assign(classification_primary=primary))

    # ---------------------------------------------------------------- missingness, duplicates, types
    def missing_values(self):
        df = self.df
        cols = self.text_columns()
        blank = pd.DataFrame({c: df[c].eq("").fillna(False).astype(bool) | df[c].isna() for c in cols})
        by_dept = blank.drop(columns="department").groupby(df["department"]).mean().mul(100).round(2)
        self.tables["department_sparsity"] = (by_dept.rename_axis(columns="column_name").stack()
                                              .rename("missing_pct").reset_index())
        self.step(
            name="Blanks turned into true missing values, with no imputation",
            problem="Many columns are 90-100% empty in some departments and complete in others.",
            cause="Departments catalogue different things: coins have no artist, costumes no dimensions text.",
            nuance="This sparsity is information. Nothing is filled and no row or column is dropped; the "
                   "per-department rates are saved for the dashboard.",
            funcs=["Series.mask", "groupby().mean", "DataFrame.stack"], mask=blank.any(axis=1),
            columns=["department", "culture", "period", "artist_display_name"],
            prefer=blank["culture"],
            fix=lambda: self.assign(**{c: df[c].mask(blank[c]) for c in cols}))

    def duplicates(self):
        df, raw = self.df, self.raw
        ids = ["object_id", "object_number", "link_resource", "object_wikidata_url", "metadata_date"]
        key = pd.util.hash_pandas_object(raw.drop(columns=ids), index=False)
        identical = key.map(key.value_counts()).astype("int32")
        shared = raw["object_number"].duplicated(keep=False)
        self.step(
            name="Sets and shared numbers flagged instead of de-duplicated",
            problem="Many records look identical, and some Object Numbers repeat.",
            cause="Sets and series are catalogued item by item; numbering is only unique within a department.",
            nuance="No Object ID or full row is duplicated, so drop_duplicates on descriptions would delete real "
                   "objects. Group sizes are recorded instead.",
            funcs=["util.hash_pandas_object", "Series.value_counts", "Series.duplicated"],
            mask=identical.gt(1) | shared, columns=["title", "object_number", "department"],
            after_columns=["title", "object_number", "identical_description_count", "object_number_shared"],
            fix=lambda: self.assign(identical_description_count=identical, object_number_shared=shared))

    def final_types(self):
        df = self.df
        bools = {c: df[c].eq("True").fillna(False).astype(bool)
                 for c in ["is_highlight", "is_timeline_work", "is_public_domain"]}
        stamp = pd.to_datetime(df["metadata_date"], format="%m/%d/%Y %I:%M:%S %p", errors="coerce")
        counted = ["date_order_error", "made_after_acquired", "artist_born_after_object", "bce_sign_suspect",
                   "accession_year_corrected"]
        score = df[counted].sum(axis=1).astype("int8")
        self.step(
            name="Final data types and per-object quality flag count",
            problem="Booleans and timestamps are still text, and flags are spread over several columns.",
            cause="CSV has no types.",
            nuance="Typed columns are smaller and safer. quality_flag_count lets a dashboard filter suspect records "
                   "without removing them.",
            funcs=["Series.eq", "to_datetime", "DataFrame.sum", "astype"], mask=pd.Series(True, index=df.index),
            columns=["is_highlight", "is_public_domain", "metadata_date"],
            after_columns=["is_highlight", "is_public_domain", "metadata_date", "quality_flag_count"],
            prefer=bools["is_highlight"],
            fix=lambda: self.assign(**bools, metadata_date=stamp, quality_flag_count=score))

    # ---------------------------------------------------------------- outputs
    def build_alerts(self) -> pd.DataFrame:
        df = self.df
        found = [
            A.spike_alerts(df),
            A.rule_alerts(df, "accession_year_in_future", df["accession_year_corrected"], "high",
                          "AccessionYear was in the future; restored from Object Number"),
            A.rule_alerts(df, "begin_after_end", df["date_order_error"], "medium", "Object begin year is after end year"),
            A.rule_alerts(df, "bce_sign_suspect", df["bce_sign_suspect"], "medium", "BCE text with a positive year"),
            A.rule_alerts(df, "made_after_acquired", df["made_after_acquired"], "low",
                          "Object begin year is after accession year"),
            A.dataset_alert("constituent_id_unsplittable", int((df["artist_count"] > 1).sum()), "high",
                            "Constituent ID has no delimiter in multi-artist rows"),
            A.dataset_alert("unit_typo_mm", self.stats["mm_typo_rows"], "low",
                            "Centimetre values labelled mm in Dimensions"),
        ]
        out = A.combine(found)
        self.stats["alerts_by_rule"] = out["rule"].value_counts().to_dict()
        return out

    def database_tables(self, alerts: pd.DataFrame) -> dict:
        df, long = self.df, self.tables["artist_long"]
        key = (long["artist_ulan_url"].mask(long["artist_ulan_url"].eq(""))
               .fillna(long["artist_wikidata_url"].mask(long["artist_wikidata_url"].eq("")))
               .fillna(long["artist_display_name"].str.casefold() + "|" + long["artist_begin_date"]))
        long = long.assign(artist_id=pd.factorize(key)[0] + 1)
        person = ["artist_display_name", "artist_alpha_sort", "artist_display_bio", "artist_nationality",
                  "artist_begin_date", "artist_end_date", "artist_ulan_url", "artist_wikidata_url"]
        filled = long[["artist_id", *person]].copy()
        filled[person] = filled[person].mask(filled[person].eq(""))
        artists = filled.groupby("artist_id", sort=True)[person].first()
        artists["gender_recorded"] = np.where(long["gender_recorded"].eq("Female").groupby(long["artist_id"]).max(),
                                              "Female", "Not recorded")
        for col in ["artist_begin_date", "artist_end_date"]:
            artists[col.replace("date", "year")] = pd.to_numeric(
                artists.pop(col).str.extract(r"^(-?\d{1,4})")[0], errors="coerce").astype("Float64").astype("Int16")
        links = long[["object_id", "position", "artist_id", "artist_role", "artist_prefix", "artist_suffix"]]
        objects = df.drop(columns=[*ARTIST_COLS, *TAG_COLS])
        objects = objects.assign(metadata_date=objects["metadata_date"].dt.strftime("%Y-%m-%d %H:%M:%S"))
        tags = self.tables["tags"]
        return {"objects": objects, "artists": artists.reset_index(), "object_artists": links,
                "dimensions": self.tables["dimensions"],
                "tags": tags.mask(tags.eq("")) if len(tags) else tags,
                "quality_alerts": alerts, "department_sparsity": self.tables["department_sparsity"],
                "summary_nuances": nuance_counts(self.raw, df)}

    def run(self):
        start = time.perf_counter()
        self.stats["raw_sha256"] = sha256(RAW)
        self.stats["dropna_survivors"] = len(self.raw.mask(self.raw.eq("")).dropna())
        for method in [
            self.load_and_preserve_literals, self.linebreaks, self.html, self.whitespace,
            self.artist_open_end, self.artist_placeholders,
            self.object_years, self.bce_sign, self.date_text,
            self.accession_format, self.accession_autofill, self.credit_line, self.date_conflicts,
            self.artists, self.gender, self.mm_typo, self.dimensions,
            self.culture, self.tags, self.classification,
            self.missing_values, self.duplicates, self.final_types,
        ]:
            method()
        alerts = self.build_alerts()
        self.stats["clean_columns"] = self.df.shape[1]
        print("writing parquet ...", flush=True)
        write_parquet(self.df, OUT / "met_cleaned.parquet")
        print("writing sqlite + summary tables ...", flush=True)
        write_database(OUT / "met_museum.db", self.database_tables(alerts))
        if sha256(RAW) != self.stats["raw_sha256"]:
            raise RuntimeError("MetObjects.csv changed during the run")
        write_report(ROOT / "CLEANING_REPORT.md", self.log.entries, self.stats)
        print("alerts:", self.stats["alerts_by_rule"])
        print(f"done in {time.perf_counter() - start:.0f}s: {len(self.log.entries)} steps, "
              f"{len(self.df):,} rows x {self.df.shape[1]} columns")


if __name__ == "__main__":
    Pipeline().run()
