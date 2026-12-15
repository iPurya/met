"""MetObjects cleaning pipeline: numbered, logged, vectorized steps (no loops over DataFrame rows).

Run from the project root:  python src/clean_pipeline.py
Reads MetObjects.csv (never writes it). Produces outputs/{met_cleaned.parquet, met_museum.db,
pipeline_log.json} and CLEANING_REPORT.md.
"""
import hashlib
import json
import inspect
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd

import alerts as A
import transforms as T
from nuances import nuance_counts
from pipeline_log import StepLogger, code_snippet, record_samples, records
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
# Category columns whose spelling variants are merged (free text such as titles is never touched).
CATEGORY_COLS = ["object_name", "medium", "culture_primary", "classification_primary", "period", "dynasty", "reign",
                 "geography_type", "city", "state", "county", "country", "region", "subregion"]
FLAG_COLS = ["date_order_error", "made_after_acquired", "artist_born_after_object", "bce_sign_suspect",
             "accession_year_corrected", "date_text_conflict"]


def snake(name: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", "_", name).replace(" ", "_").lower()


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pipe_years(s: pd.Series) -> pd.Series:
    """Every year in a pipe list as a number (one entry per artist credit)."""
    return pd.to_numeric(s.str.split("|", regex=False).explode(), errors="coerce")


def n(value) -> str:
    return f"{int(value):,}"


class Pipeline:
    def __init__(self):
        self.df = pd.read_csv(RAW, dtype=str, keep_default_na=False, encoding="utf-8-sig", low_memory=False)
        self.header = list(self.df.columns)  # the CSV's own column names, for the raw sample file
        self.df.columns = [snake(c) for c in self.df.columns]
        self.df["object_id"] = self.df["object_id"].astype("int64")
        self.raw = self.df.copy()  # copy-on-write: cheap until a column is replaced
        self.log = StepLogger(OUT / "pipeline_log.json", self.raw)
        self.stats = {"rows": len(self.df), "raw_columns": self.df.shape[1]}
        self.tables = {}

    def step(self, **kwargs):
        caller = inspect.currentframe().f_back.f_code.co_name
        self.log.run(self.df, code=code_snippet(getattr(Pipeline, caller), T), **kwargs)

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
            impact=f"A default read_csv would silently erase {n(lost['title'].sum())} real titles reading 'None' and "
                   f"{n(lost[['dimensions', 'credit_line']].sum().sum())} 'N/A' values, and without utf-8-sig the "
                   "first column is named '\\ufeffObject Number', so df['Object Number'] raises KeyError.",
            nuance="'None' is a real catalogue title here. Loading with keep_default_na=False keeps what was written; "
                   "true blanks are converted to missing later, explicitly.",
            funcs=["read_csv(encoding='utf-8-sig', keep_default_na=False, low_memory=False)", "rename", "isin"],
            mask=lost.any(axis=1), columns=["title", "dimensions", "credit_line"], fix=lambda: None,
            prefer=lost["title"],
            before_fn=lambda idx: records(naive.loc[idx, ["title", "dimensions", "credit_line"]]))

    def linebreaks(self):
        new, changed = self.transform_text(
            lambda s, c: T.normalize_linebreaks(s, T.PART_SEP if c == "dimensions" else " "), self.text_columns())
        extra = sum(int(self.df[c].str.count("\n").sum()) for c in self.text_columns())
        self.step(
            name="Embedded line breaks normalized (part boundaries kept)",
            problem="Cells contain CR/LF inside quoted fields, which breaks line-based tools and display.",
            cause="Free-text fields were typed as multi-line entries in the collection system.",
            impact=f"The file has {n(extra)} line breaks inside cells, so a line-based reader sees "
                   f"{n(len(self.df) + extra + 1)} lines for {n(len(self.df))} records. People on the dataset's GitHub "
                   "(issues #3 and #10) reported 'truncated lines' and 'an odd number of quotes' for this reason.",
            nuance="In Dimensions a line break separates physical parts (Overall, Lid, Mount). It becomes '¦' so the "
                   "boundary survives for parsing; elsewhere it becomes a space.",
            funcs=["Series.str.replace", "Series.str.count"], mask=changed.any(axis=1),
            columns=["dimensions", "medium", "credit_line"],
            prefer=changed["dimensions"], fix=lambda: self.assign(**new))

    def html(self):
        new, changed = self.transform_text(lambda s, c: T.strip_html(s), self.text_columns())
        names_before, names_after = self.df["object_name"].nunique(), new["object_name"].nunique()
        self.step(
            name="HTML tags stripped",
            problem="Italics markup such as <i>Wakizashi</i> is stored inside text fields.",
            cause="Web-formatted text was copied into the catalogue export.",
            impact=f"'Sword (<i>Wakizashi</i>)' and 'Sword (Wakizashi)' count as two object types; removing the tags "
                   f"merges {n(names_before - names_after)} object names, and a search for 'Wakizashi' now matches.",
            nuance="Only known formatting tags are removed, so a literal '<' or '>' in a measurement is not eaten.",
            funcs=["Series.str.replace"], mask=changed.any(axis=1), columns=["object_name", "medium", "dimensions"],
            prefer=changed["object_name"], fix=lambda: self.assign(**new))

    def invisible(self):
        new, changed = self.transform_text(lambda s, c: T.strip_invisible(s), self.text_columns())
        self.step(
            name="Invisible and control characters removed",
            problem="Some cells hold characters that do not show on screen: a C1 control byte inside 'shakud\\x8dō', "
                    "soft hyphens ('poly\\xadchrome'), left-to-right marks and a stray BOM in a title.",
            cause="Text pasted from other systems carried encoding debris and typesetting marks.",
            impact="Two values that look identical do not compare equal, so 'copper-gold alloy (shakudō)' splits into "
                   f"two media and a search for 'polychrome' misses a record. {n(changed.any(axis=1).sum())} objects "
                   "were affected.",
            nuance="Only characters with no visible form are removed (code points U+0080-009F, U+00AD, U+200B-200F, "
                   "U+202A-202E, U+2060-206F, U+FEFF). Arabic, Chinese and accented letters are untouched.",
            funcs=["Series.str.replace"], mask=changed.any(axis=1), columns=["medium", "title", "artist_display_bio"],
            prefer=changed["medium"], fix=lambda: self.assign(**new))

    def whitespace(self):
        new, changed = self.transform_text(lambda s, c: T.normalize_whitespace(s), self.text_columns())
        suffix_before = self.df["artist_suffix"].ne("").mean() * 100
        suffix_after = new["artist_suffix"].str.contains(r"[^|]", regex=True).mean() * 100  # pipes alone are empty
        bencharong = "Porcelain painted in overglaze polychrome enamels (Bencharong ware for Thai market"
        variants = (self.df["medium"].str.startswith(bencharong).sum(),
                    self.df["medium"].eq(bencharong + ")").sum())
        self.step(
            name="Padding, Unicode spaces and whitespace-only cells normalized",
            problem="Artist years are padded to 10 characters ('1794      '), many cells hold only a space, Chinese "
                    "titles use the ideographic space U+3000, and some values have a space before ')'.",
            cause="Fixed-width fields were concatenated without trimming, and text came from several keyboards.",
            impact=f"A single space counts as filled: artist_suffix looks {suffix_before:.1f}% complete but is "
                   f"{suffix_after:.1f}%. The space in 'Thai market )' split {n(variants[0])} Bencharong porcelain "
                   f"records into two groups ({n(variants[1])} + {n(variants[0] - variants[1])}), a typo also "
                   "reported on the dataset's GitHub (issue #62).",
            nuance="pandas' Arrow strings use the RE2 engine, whose \\s only matches ASCII spaces, so the Unicode "
                   "spaces are listed explicitly. Trimming happens around each pipe so artist positions stay aligned.",
            funcs=["Series.str.replace", "Series.str.strip"], mask=changed.any(axis=1),
            columns=["artist_begin_date", "artist_end_date", "artist_suffix", "medium"],
            prefer=changed["medium"] & self.df["medium"].str.contains("Bencharong", regex=False),
            fix=lambda: self.assign(**new))

    def truncated(self):
        cols = ["medium", "object_name"]
        new, changed = self.transform_text(lambda s, c: T.restore_truncated(s), cols)
        print_stub = self.df["object_name"].eq("rint").sum()
        self.step(
            name="Lost first letters restored ('rint' -> 'Print', 'lass' -> 'Glass')",
            problem="A few Medium and Object Name values are missing their first capital letter.",
            cause="A copy-and-paste or form-field error cut the first character.",
            impact=f"'rint' ({n(print_stub)} object) and 'Print' ({n(self.df['object_name'].eq('Print').sum())}) are "
                   "different object types to groupby, so the stub becomes its own category in every chart.",
            nuance="A value is restored only if it starts lowercase, has no capitalised twin ('tool' stays, 'Tool' "
                   "exists, so it is a case variant, not a cut), and the full form is at least five times as common. "
                   "Titles are not touched: a title can legitimately start lowercase.",
            funcs=["Series.value_counts", "Series.str.slice", "Series.isin", "Series.map"],
            mask=changed.any(axis=1), columns=cols,
            after_columns=[*cols, "first_letter_restored"],
            fix=lambda: self.assign(**new, first_letter_restored=changed.any(axis=1)))

    # ---------------------------------------------------------------- artist years
    def artist_open_end(self):
        new = T.drop_year_segments(self.df["artist_end_date"], T.OPEN_YEAR)
        mask = new.ne(self.df["artist_end_date"])
        mean_before = pipe_years(self.df["artist_end_date"]).mean()
        mean_after = pipe_years(new).mean()
        self.step(
            name="Artist End Date 9999 sentinel removed",
            problem="9999 is used for living artists and unknown death dates.",
            cause="A sentinel stands in for an open-ended date range.",
            impact=f"The mean artist end year is {mean_before:,.0f} with 9999 kept and {mean_after:,.0f} without it: "
                   "every lifespan or 'active until' statistic would be off by centuries.",
            nuance="Averaging 9999 would wreck lifespans. The value becomes empty, the pipe stays, and "
                   "has_open_ended_artist records that the range was open.",
            funcs=["Series.str.replace", "Series.ne"], mask=mask, columns=["artist_end_date", "artist_display_name"],
            after_columns=["artist_end_date", "artist_display_name", "has_open_ended_artist"],
            fix=lambda: self.assign(artist_end_date=new, has_open_ended_artist=mask))

    def artist_placeholders(self):
        new, changed = self.transform_text(
            lambda s, c: T.drop_year_segments(T.drop_year_segments(s, T.FUTURE_YEAR), T.ZERO_YEAR),
            ["artist_begin_date", "artist_end_date"])
        end = pipe_years(self.df["artist_end_date"])
        self.step(
            name="Future and zero artist-year placeholders removed",
            problem="Artist years such as 2050, 2099, 2999 and 0 are not real dates.",
            cause="Placeholder years entered for firms and artists with unknown end dates.",
            impact=f"After the 9999 fix the latest artist end year is still {end.max():,.0f}; "
                   f"{n(end.gt(CURRENT_YEAR).sum())} credits claim a death after {CURRENT_YEAR}, and a birth year of 0 "
                   "would place a 19th-century firm in antiquity.",
            nuance="These are not caught by a 9999-only rule. Anything after 2026 cannot be an observed life date.",
            funcs=["Series.str.replace", "DataFrame.any"], mask=changed.any(axis=1),
            columns=["artist_end_date", "artist_begin_date", "artist_display_name"],
            prefer=changed["artist_end_date"], fix=lambda: self.assign(**new))

    # ---------------------------------------------------------------- object dates
    def object_years(self):
        df = self.df
        r = T.clean_object_years(df["object_begin_date"], df["object_end_date"], df["object_date"])
        self.stats.update(year_sentinel_rows=int(r["sentinel"].sum()), zero_boundary_rows=int(r["zero_boundary"].sum()))
        begin = pd.to_numeric(df["object_begin_date"], errors="coerce")
        self.step(
            name="Year 0 sentinel separated from real BCE/CE years",
            problem="0 marks 'unknown', values like 5000 and 9999 mark 'open', yet negative years are real BCE dates.",
            cause="Numeric year fields must be filled, so unknowns were given numbers.",
            impact=f"{n(begin.eq(0).sum())} objects begin in year 0, so every timeline shows a false spike at the BCE/CE "
                   f"boundary; the latest begin year, {begin.max():,.0f}, would stretch the axis 3,000 years into the "
                   "future.",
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
            impact=f"{n(mask.sum())} objects that the text dates BCE plot in the CE era instead: 'ca. 600 BCE' is "
                   "stored as 600, twelve centuries from where it belongs.",
            nuance="Flagged, not flipped: some entries legitimately combine eras ('3rd century BCE or 14th century?').",
            funcs=["Series.str.contains", "Series.gt"], mask=mask,
            columns=["object_date", "object_begin_date", "object_end_date"],
            after_columns=["object_date", "object_begin_date", "bce_sign_suspect"],
            fix=lambda: self.assign(bce_sign_suspect=mask))

    def date_text(self):
        precision = T.date_precision(self.df["object_date"])
        share = precision.value_counts(normalize=True).mul(100)
        self.step(
            name="Free-text Object Date classified by precision",
            problem="Object Date holds tens of thousands of formats: ca., centuries, ranges, '?', n.d.",
            cause="Art-historical dating is deliberately imprecise.",
            impact=f"Only {share.get('exact_year', 0):.0f}% of dated objects have an exact year. Plotting begin year "
                   f"alone turns '19th century' ({share.get('century', 0):.0f}% of objects are century-level) into a "
                   "fake point in 1800.",
            nuance="The text is kept as written. A precision class lets charts separate exact years from "
                   "century-wide estimates instead of treating both as points.",
            funcs=["Series.str.contains", "np.select"], mask=self.df["object_date"].ne(""), columns=["object_date"],
            after_columns=["object_date", "date_precision"], fix=lambda: self.assign(date_precision=precision))

    def date_text_range(self):
        df = self.df
        conflict = T.date_text_conflict(df["object_date"], df["object_begin_date"], df["object_end_date"])
        exact = df["object_date"].str.fullmatch(r"\d{4}")
        year = pd.to_numeric(df["object_date"].where(exact), errors="coerce")
        padded = (exact & ~conflict & (year.ne(df["object_begin_date"]) | year.ne(df["object_end_date"]))).fillna(False)
        self.stats.update(date_padded=int(padded.sum()), date_text_conflict=int(conflict.sum()))
        self.step(
            name="Exact-year text cross-checked against the numeric range",
            problem="Object Date says one year ('1927') but Object Begin/End Date say something else (1929-1929).",
            cause="The text and the numbers are typed separately, and the numbers are also widened for search.",
            impact=f"{n(conflict.sum())} objects have a text year outside their own numeric range, so the chart and the "
                   "label on the same object disagree.",
            nuance=f"{n(padded.sum())} more objects differ but are not errors: the Met widens an exact year by about "
                   "five years for search (1808 becomes 1803-1813), mostly in Drawings and Prints. Only a text year "
                   "outside the range is flagged; neither value is overwritten.",
            funcs=["Series.str.fullmatch", "to_numeric", "Series.lt", "Series.gt"], mask=conflict,
            columns=["object_date", "object_begin_date", "object_end_date"],
            after_columns=["object_date", "object_begin_date", "object_end_date", "date_text_conflict"],
            fix=lambda: self.assign(date_text_conflict=conflict))

    # ---------------------------------------------------------------- accession
    def accession_format(self):
        s = self.df["accession_year"]
        year = pd.to_numeric(s.str.extract(r"^(\d{4})")[0], errors="coerce").astype("Float64").astype("Int16")
        full_date = s.str.contains(r"^\d{4}-\d\d-\d\d", regex=True)
        self.step(
            name="AccessionYear parsed to a nullable integer",
            problem="The column mixes years, full dates (YYYY-MM-DD) and blanks, giving mixed types on load.",
            cause="Different entry conventions in one field.",
            impact=f"astype(int) fails on the {n(full_date.sum())} full dates and on blanks, and as text '2005' and "
                   "'2005-02-15' are two different years in every group-by.",
            nuance="A nullable Int16 keeps unknown years missing rather than 0 or a float like 1979.0.",
            funcs=["Series.str.extract", "to_numeric", "astype('Int16')"], mask=full_date,
            columns=["accession_year"], fix=lambda: self.assign(accession_year=year))

    def accession_autofill(self):
        text = self.df["accession_year"].astype("str").fillna("")
        year, fixed = T.fix_accession_year(text, self.df["object_number"], CURRENT_YEAR)
        self.stats["autofill_rows"] = int(fixed.sum())
        self.autofill_mask = fixed
        top = self.df.loc[fixed, "accession_year"].value_counts()
        self.step(
            name="AccessionYear autofill error repaired",
            problem="Objects numbered 2024.626.x carry accession years climbing from 2027 to 2056.",
            cause="Looks like a spreadsheet fill-down: one year per row from 2027 to 2055, then 194 rows all reading 2056.",
            impact=f"{n(fixed.sum())} objects would plot as acquired in 30 years that have not happened yet, and the "
                   f"single year {top.index[0]} would show {n(top.iloc[0])} acquisitions.",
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
            impact=f"Trusting the Credit Line would move {n(differs.sum())} objects to another acquisition year, and "
                   f"the Object Number contradicts that move in {backs * 100:.1f}% of the cases it can check.",
            nuance="The Met's API documentation says the credit line holds 'the year the object was acquired', so a "
                   "match is expected. The data disagrees for 8% of objects, and the Object Number, an independent "
                   "third source, sides with AccessionYear. Both values are kept and the difference is flagged.",
            funcs=["Series.str.extract", "Series.ne"], mask=differs,
            columns=["accession_year", "credit_line", "object_number"],
            after_columns=["accession_year", "credit_line_year", "credit_line_year_differs"],
            fix=lambda: self.assign(credit_line_year=cy, credit_line_year_differs=differs))

    def ownership(self):
        df = self.df
        owner = T.ownership(df["credit_line"], df["object_number"])
        counts = owner.value_counts()
        pwap = df["credit_line"].str.contains("Public Works of Art Project", regex=False) & owner.eq("loan")
        self.stats.update(loans=int(counts.get("loan", 0)), promised=int(counts.get("promised_gift", 0)))
        self.step(
            name="Loans and promised gifts separated from owned objects",
            problem="Some records are not owned by the Met: 'Lent by the United States Government' or 'Promised gift "
                    "of ...'. Yet they carry an AccessionYear like any purchase.",
            cause="The catalogue holds everything the museum manages, not only what it owns.",
            impact=f"{n(counts.get('loan', 0))} loans and {n(counts.get('promised_gift', 0))} promised gifts would be "
                   f"counted as acquisitions; {n(pwap.sum())} government loans alone sit in 1934.",
            nuance="Wording is the evidence: 'Loan', 'Lent by' or an 'L.' object number is a loan; 'Promised gift' "
                   "(also 'Partial and Promised Gift') is not yet fully owned. 'Courtesy of the Department of "
                   "Antiquities of Jordan, Purchase' is a purchase: 'courtesy' thanks whoever allowed it. Nothing is "
                   "removed; acquisition charts use ownership = 'owned'.",
            funcs=["Series.str.contains", "Series.str.startswith", "np.select"], mask=owner.ne("owned"),
            columns=["credit_line", "object_number", "accession_year"],
            after_columns=["credit_line", "ownership"], prefer=owner.eq("promised_gift"),
            fix=lambda: self.assign(ownership=owner))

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
            cause="Entry errors, BCE ranges typed in the wrong order, and firms listed by founding year (the API "
                  "documentation calls Artist Begin Date 'the year the artist was born', even for companies).",
            impact=f"{n(flags['date_order_error'].sum())} objects have a negative duration, which breaks any "
                   f"'how long did it take' calculation; {n(flags['made_after_acquired'].sum())} were 'made after "
                   "they were acquired'.",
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
            impact=f"{n(multi.sum())} objects name several artists in one cell, so a group-by on artist counts "
                   "'Louis C. Tiffany|Tiffany Studios' as a third artist. The Constituent ID that should link them "
                   "reads '16254216254': two IDs glued together with no way to tell where one ends.",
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
        male_share = long["gender_recorded"].ne("Female").mean() * 100
        self.step(
            name="Artist gender recoded as recorded / not recorded",
            problem="The only gender value anywhere is 'Female'; blank means male OR unknown.",
            cause="The museum records gender only for women; its API documentation says the field 'currently "
                  "contains female designations only'.",
            impact=f"Filling blanks with 'Male' would report {male_share:.0f}% of artist credits as men, including "
                   "workshops, factories and 'Anonymous', with no evidence for any of them.",
            nuance="Filling blanks with 'Male' would fabricate data for most artists. No gender ratio is derivable.",
            funcs=["Series.where", "groupby().agg", "Series.map", "Series.str.contains", "np.where"], mask=missing,
            columns=["artist_gender", "artist_display_name"],
            after_columns=["artist_gender", "female_artist_recorded"],
            prefer=df["artist_gender"].str.contains("|", regex=False),
            fix=lambda: self.assign(artist_gender=labelled, female_artist_recorded=female))

    # ---------------------------------------------------------------- dimensions
    def mm_typo(self):
        new, cm_label, shifted = T.fix_mm_typo(self.df["dimensions"])
        mask = new.ne(self.df["dimensions"])
        self.stats.update(mm_typo_rows=int(cm_label.sum()), mm_shift_rows=int(shifted.sum()))
        self.step(
            name="Metric unit typos repaired by checking each value against its own inches",
            problem="Some metric values do not match the inch value printed next to them: '25 3/16 in. (64 mm)' "
                    "should be 64 cm, and 'Cal. .45 in. (114 mm)' should be 11.4 mm.",
            cause="Two typing errors: the unit 'cm' was typed as 'mm', or the decimal point of a millimetre value "
                  "was dropped.",
            impact=f"{n(cm_label.sum())} objects have a size ten times too small (area a hundred times too small), and "
                   f"{n(shifted.sum())} firearm calibres are ten times too large.",
            nuance="The ratio metric / inches decides: about 25.4 is a correct millimetre value and is left alone; "
                   "about 2.54 means centimetres; about 254 means a lost decimal point. A first version of this "
                   "step read '.45 in.' as 45 inches and wrongly turned correct calibres into centimetres, so the "
                   "inch value is now parsed with its decimal point. A calibre with ratio 2.54 ('Cal. 5 in. (12.6 "
                   "mm)') lost the decimal point in its inches, not its unit, so it is left alone.",
            funcs=["Series.str.split(regex with group)", "Series.explode", "Series.str.extract", "Series.mask",
                   "groupby().agg(''.join)"], mask=mask, columns=["dimensions"],
            prefer=shifted, fix=lambda: self.assign(dimensions=new))

    def dimensions(self):
        df = self.df
        indexed = pd.Series(df["dimensions"].array, index=pd.Index(df["object_id"], name="object_id"))
        parts = T.parse_dimensions(indexed)
        best = T.primary_dimensions(parts)
        self.tables["dimensions"] = parts
        cols = {"height_cm": "height_cm", "width_cm": "width_cm", "depth_cm": "depth_cm",
                "diameter_cm": "diameter_cm", "area_cm2": "area_cm2", "area_method": "area_method",
                "dimension_part": "label", "size_unit_source": "unit_source"}
        new = {name: df["object_id"].map(best[source]) for name, source in cols.items()}
        mask = df["object_id"].isin(best.index)
        several = df["object_id"].isin(parts.loc[parts["part_index"].gt(1), "object_id"])
        from_inches = best["unit_source"].eq("inches").sum()
        unitless = (df["dimensions"].str.contains(r"\d", regex=True)
                    & ~df["dimensions"].str.contains(r"(?i)\d\s*(?:cm|mm|in\b|inches|\"|ft\b)", regex=True))
        self.stats.update(multi_part_objects=int(several.sum()), cm_objects=int(mask.sum()),
                          cm_missing=int((df["dimensions"].ne("") & ~mask).sum()), from_inches=int(from_inches),
                          unitless=int(unitless.sum()))
        self.step(
            name="Label-aware size extraction from Dimensions (cm, mm and inch-only values)",
            problem="Sizes are free text mixing inches, fractions, cm, mm, 'x' and '×', several parts and labels; "
                    "some objects give inches only, and some give numbers with no unit at all.",
            cause="One descriptive field holds every measurement of every component. The structured "
                  "'measurements' field exists in the Met's API but is not part of the CSV.",
            impact=f"{n(several.sum())} objects list more than one part, so 'first number wins' often measures a "
                   f"mount or a lid. {n(from_inches)} objects stated only inches and would have no size at all.",
            nuance="Parts are stored separately and one is chosen by label: Overall > Sheet > Image/Plate > other > "
                   "Frame/Mount; an unlabelled line is the whole object only if it comes first ('cut 2 x 1 mm within "
                   "platemark' is a detail). Inches convert at exactly 2.54 and are marked size_unit_source = "
                   f"'inches'. A number with no unit ('L 5 x W 4.5 x H 1.5', {n(unitless.sum())} objects) has no "
                   "conversion factor: it could be inches or centimetres, so it stays missing rather than guessed.",
            funcs=["Series.str.split", "Series.explode", "Series.str.extract", "groupby().first", "np.select",
                   "Series.map"],
            mask=mask, columns=["dimensions"],
            after_columns=["dimension_part", "height_cm", "width_cm", "area_cm2", "size_unit_source"],
            prefer=df["object_id"].isin(best.index[best["unit_source"].eq("inches")]),
            fix=lambda: self.assign(**new))

    # ---------------------------------------------------------------- categories
    def culture(self):
        clean, hedged = T.normalize_culture(self.df["culture"])
        mask = self.df["culture"].ne("") & clean.ne(self.df["culture"]).fillna(True)
        self.step(
            name="Culture normalized to a primary value with a hedge flag",
            problem="Thousands of variants: 'Japan' vs 'Japanese', 'probably French', 'Greek, Attic'.",
            cause="Free-text attribution with qualifiers and sub-regions.",
            impact=f"{n(self.df['culture'].nunique())} distinct raw cultures become {n(clean.nunique())} primary "
                   "cultures; without this a chart of the top cultures shows 'Japan' and 'Japanese' as rivals.",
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
            impact=f"{n(has.sum())} objects carry {n(len(long))} tags. Counting objects per tag on the raw string "
                   "treats 'Birds|Coins' as one tag; splitting each list on its own would pair 'Birds' with the "
                   "Coins vocabulary link whenever a URL is missing.",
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
            impact=f"Grouping on the raw string gives {n(self.df['classification'].nunique())} categories, one per "
                   f"combination; the primary value gives {n(primary.nunique())}.",
            nuance="Grouping on the raw string would create a separate category per combination. The full list is kept.",
            funcs=["Series.str.replace", "Series.str.contains"], mask=mask, columns=["classification"],
            after_columns=["classification", "classification_primary"],
            fix=lambda: self.assign(classification_primary=primary))

    def spelling(self):
        new, changed = self.transform_text(lambda s, c: T.canonical_spelling(s), CATEGORY_COLS)
        distinct = pd.DataFrame({"before": self.df[CATEGORY_COLS].nunique(),
                                 "after": pd.DataFrame(new).nunique()})
        merged = int((distinct["before"] - distinct["after"]).sum())
        self.stats["spelling_merged"] = merged
        self.step(
            name="Spelling variants of category values merged",
            problem="One category is written several ways: 'Central Coast' / 'Central coast', 'Calima-Yotoco' / "
                    "'Calima (Yotoco)', an unclosed 'China (Henan Province'.",
            cause="Many cataloguers over decades, with no controlled vocabulary for these fields.",
            impact=f"{n(merged)} values across {len(CATEGORY_COLS)} category columns are duplicates of another "
                   f"spelling (Object Name {n(distinct.loc['object_name', 'before'])} -> "
                   f"{n(distinct.loc['object_name', 'after'])}); each would be its own bar, filter option or group.",
            nuance="Variants share a key that ignores case and turns punctuation into a space, so 'Dynasty 1–2' "
                   "stays apart from 'Dynasty 12'. '?' and square brackets are kept: both mean an uncertain "
                   "attribution, so '[Nuremberg]' and 'Peru?' never merge with 'Nuremberg' and 'Peru'. The most "
                   "common spelling wins, so there is no hand-made mapping to maintain. Titles and credit lines are "
                   "free text and are left as written.",
            funcs=["Series.value_counts", "Series.str.casefold", "groupby().transform('first')", "Series.map"],
            mask=changed.any(axis=1), columns=["culture_primary", "object_name", "period", "country"],
            prefer=changed["culture_primary"], fix=lambda: self.assign(**new))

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
            impact=f"dropna() would keep {n(self.stats['dropna_survivors'])} of {n(len(df))} rows: every row has at "
                   "least one blank column. Left as '' the blanks also count as present in count() and notna().",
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
        lost = int(key.duplicated().sum())
        self.step(
            name="Sets and shared numbers flagged instead of de-duplicated",
            problem="Many records look identical, and some Object Numbers repeat.",
            cause="Sets and series are catalogued item by item; the API documentation says Accession Number is "
                  "'not always unique'.",
            impact=f"drop_duplicates() on the descriptive columns would delete {n(lost)} real objects, such as the "
                   "other coins of a set that share a title, date and medium.",
            nuance="No Object ID or full row is duplicated, so drop_duplicates on descriptions would delete real "
                   "objects. Group sizes are recorded instead.",
            funcs=["util.hash_pandas_object", "Series.value_counts", "Series.duplicated"],
            mask=identical.gt(1) | shared, columns=["title", "object_number", "department"],
            after_columns=["title", "object_number", "identical_description_count", "object_number_shared"],
            fix=lambda: self.assign(identical_description_count=identical, object_number_shared=shared))

    def final_types(self):
        df = self.df
        bool_cols = ["is_highlight", "is_timeline_work", "is_public_domain"]
        bools = {c: df[c].eq("True").fillna(False).astype(bool) for c in bool_cols}
        stamp = pd.to_datetime(df["metadata_date"], format="%m/%d/%Y %I:%M:%S %p", errors="coerce")
        score = df[FLAG_COLS].sum(axis=1).astype("int8")
        text_mb = df[bool_cols].memory_usage(deep=True, index=False).sum() / 1e6
        bool_mb = pd.DataFrame(bools).memory_usage(deep=True, index=False).sum() / 1e6
        self.step(
            name="Final data types and per-object quality flag count",
            problem="Booleans and timestamps are still text, and flags are spread over several columns.",
            cause="CSV has no types.",
            impact=f"As text, df['is_highlight'].sum() concatenates strings instead of counting, and 'False' is a "
                   f"truthy value. The three flag columns shrink from {text_mb:.1f} MB to {bool_mb:.1f} MB.",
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
        owned = df[df["ownership"].eq("owned")]
        found = [
            A.spike_alerts(owned),
            A.rule_alerts(df, "accession_year_in_future", df["accession_year_corrected"], "high",
                          "AccessionYear was in the future; restored from Object Number"),
            A.rule_alerts(df, "begin_after_end", df["date_order_error"], "medium", "Object begin year is after end year"),
            A.rule_alerts(df, "bce_sign_suspect", df["bce_sign_suspect"], "medium", "BCE text with a positive year"),
            A.rule_alerts(df, "made_after_acquired", df["made_after_acquired"], "low",
                          "Object begin year is after accession year"),
            A.rule_alerts(df, "date_text_conflict", df["date_text_conflict"], "low",
                          "Exact year in Object Date lies outside the numeric begin/end range"),
            A.dataset_alert("constituent_id_unsplittable", int((df["artist_count"] > 1).sum()), "high",
                            "Constituent ID has no delimiter in multi-artist rows"),
            A.dataset_alert("unit_typo_mm", self.stats["mm_typo_rows"] + self.stats["mm_shift_rows"], "low",
                            "Metric unit typos in Dimensions (cm labelled mm, or a lost decimal point)"),
        ]
        out = A.combine(found)
        self.stats["alerts_by_rule"] = out["rule"].value_counts().to_dict()
        return out

    def write_samples(self):
        """A whole record per problem, raw against clean, for the pipeline page; the raw rows also go to a CSV."""
        samples, raw_rows = record_samples(self.log.entries, self.raw, self.df)
        (OUT / "record_samples.json").write_text(
            json.dumps(samples, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        raw_rows.set_axis(self.header, axis=1).to_csv(OUT / "sample_raw.csv", index=False, encoding="utf-8-sig")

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
            self.load_and_preserve_literals, self.linebreaks, self.html, self.invisible, self.whitespace,
            self.truncated,
            self.artist_open_end, self.artist_placeholders,
            self.object_years, self.bce_sign, self.date_text, self.date_text_range,
            self.accession_format, self.accession_autofill, self.credit_line, self.ownership, self.date_conflicts,
            self.artists, self.gender, self.mm_typo, self.dimensions,
            self.culture, self.tags, self.classification, self.spelling,
            self.missing_values, self.duplicates, self.final_types,
        ]:
            method()
        alerts = self.build_alerts()
        self.write_samples()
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
