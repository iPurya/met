"""Before/after counts behind the dashboard's nuance charts. Vectorized; one row per (nuance, stage, bucket, department)."""
import numpy as np
import pandas as pd

CURRENT_YEAR = 2026


def _count(nuance: str, stage: str, bucket: pd.Series, department: pd.Series, order: pd.Series) -> pd.DataFrame:
    frame = pd.DataFrame({"bucket": bucket.astype("str"), "bucket_order": order, "department": department})
    out = frame.groupby(["bucket", "bucket_order", "department"]).size().rename("n").reset_index()
    out.insert(0, "stage", stage)
    out.insert(0, "nuance", nuance)
    return out


def _tokens(column: pd.Series, has_artist: pd.Series) -> pd.Series:
    """One entry per artist position; the object's row index is preserved."""
    return column[has_artist].fillna("").str.split("|", regex=False).explode().astype("str").str.strip()


def _end_year_class(tokens: pd.Series):
    year = pd.to_numeric(tokens.str.extract(r"^(-?\d{1,4})")[0], errors="coerce").astype("float64").to_numpy()
    conditions = [np.isnan(year), year == 9999, year > CURRENT_YEAR, year == 0]
    labels = ["no year", "9999 living/unknown", "future placeholder", "zero"]
    bucket = np.select(conditions, labels, default="real year")
    order = np.select(conditions, [4, 1, 2, 3], default=0)
    return pd.Series(bucket, index=tokens.index), pd.Series(order, index=tokens.index)


def nuance_counts(raw: pd.DataFrame, clean: pd.DataFrame) -> pd.DataFrame:
    """`raw` and `clean` share an index: the as-loaded frame and the cleaned frame."""
    out = []
    before_year = pd.to_numeric(raw["accession_year"].str.extract(r"^(\d{4})")[0], errors="coerce")
    for stage, years in [("before", before_year), ("after", clean["accession_year"])]:
        recent = years.ge(2018).fillna(False).astype(bool)
        year = years[recent].astype("int64")
        out.append(_count("accession_year", stage, year, clean.loc[recent, "department"], year))

    has_artist = raw["artist_display_name"].ne("").fillna(False).astype(bool)
    for stage, frame in [("before", raw), ("after", clean)]:
        tokens = _tokens(frame["artist_end_date"], has_artist)
        bucket, order = _end_year_class(tokens)
        out.append(_count("artist_end", stage, bucket, clean.loc[tokens.index, "department"], order))

    raw_gender = _tokens(raw["artist_gender"], has_artist)
    for stage, tokens, other in [("naive", raw_gender, "Male (fabricated)"),
                                 ("pipeline", _tokens(clean["artist_gender"], has_artist), "Not recorded")]:
        female = tokens.eq("Female")
        bucket = tokens.where(female, other)
        out.append(_count("gender", stage, bucket, clean.loc[tokens.index, "department"], (~female).astype("int64")))
    return pd.concat(out, ignore_index=True)
