"""Pure, vectorized transforms used by the pipeline. No loops over DataFrame rows.

Text inputs are string Series where "" means "nothing recorded" (the loader keeps
empty cells as "" so literal "None" / "N/A" survive).
"""
import re

import numpy as np
import pandas as pd

PART_SEP = " ¦ "  # marks an original line break inside Dimensions

OPEN_YEAR = r"9999"
FUTURE_YEAR = r"202[7-9]|20[3-9]\d|2[1-9]\d\d|[3-9]\d{3}"
ZERO_YEAR = r"0|0000"

BCE_RE = r"B\.C\.|\bBCE?\b"
CE_RE = r"A\.D\.|\bCE\b"

NUM = r"(\d+(?:\.\d+)?)"
_LAB = r"(?:[A-Za-z]+\.?\s*)?"
_X = r"\s*[x×X]\s*"
PAIR_RE = rf"{NUM}{_X}{_LAB}{NUM}(?:{_X}{_LAB}{NUM})?\s*cm\b"

CULTURE_FORMS = {"Japan": "Japanese", "China": "Chinese", "India": "Indian", "Iran": "Iranian",
                 "Korea": "Korean", "Tibet": "Tibetan", "Nepal": "Nepalese", "Thailand": "Thai"}


def normalize_linebreaks(s: pd.Series, sep: str = " ") -> pd.Series:
    s = s.str.replace(r"^[\r\n]+|[\r\n]+$", "", regex=True)
    return s.str.replace(r"[ \t]*[\r\n]+[ \t]*", sep, regex=True)


def strip_html(s: pd.Series) -> pd.Series:
    s = s.str.replace(r"(?i)<br\s*/?>", " ", regex=True)
    return s.str.replace(r"(?i)</?(?:i|b|em|strong|u|sup|sub|p)\s*>", "", regex=True)


def normalize_whitespace(s: pd.Series) -> pd.Series:
    """Collapse runs of space/tab/NBSP, trim the cell and trim around every pipe."""
    s = s.str.replace("[ \t ]+", " ", regex=True).str.strip()
    return s.str.replace(r" ?\| ?", "|", regex=True)


def drop_year_segments(s: pd.Series, year_re: str) -> pd.Series:
    """Blank whole pipe segments that are a matching year, keeping every pipe in place."""
    doubled = s.str.replace("|", "||", regex=False)  # gives each segment its own delimiters
    doubled = doubled.str.replace(rf"(^|\|)(?:{year_re})(?:-\d\d-\d\d)?(\||$)", r"\1\2", regex=True)
    return doubled.str.replace("||", "|", regex=False)


def _number(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce").astype("Float64")


def clean_object_years(begin: pd.Series, end: pd.Series, text: pd.Series) -> pd.DataFrame:
    """Year 0 is kept only as a real BCE/CE boundary; negatives are kept; >=2100 is a sentinel."""
    b, e = _number(begin), _number(end)
    era = text.str.contains(rf"{BCE_RE}|{CE_RE}|century", regex=True)
    real_b0 = (b.eq(0) & e.gt(0)).fillna(False).astype(bool) & era
    real_e0 = (e.eq(0) & b.lt(0)).fillna(False).astype(bool) & era
    bad_b = ((b.eq(0).fillna(False) & ~real_b0) | b.ge(2100).fillna(False)).astype(bool)
    bad_e = ((e.eq(0).fillna(False) & ~real_e0) | e.ge(2100).fillna(False)).astype(bool)
    return pd.DataFrame({"begin": b.mask(bad_b).astype("Int32"), "end": e.mask(bad_e).astype("Int32"),
                         "zero_boundary": real_b0 | real_e0, "sentinel": bad_b | bad_e})


def fix_accession_year(acc: pd.Series, object_number: pd.Series, max_year: int):
    """Future AccessionYear is replaced by the year prefix of the Object Number."""
    year = _number(acc.str.extract(r"^(\d{4})")[0])
    prefix = _number(object_number.str.extract(r"^(\d{4})\.")[0])
    fixed = (year.gt(max_year) & prefix.le(max_year)).fillna(False).astype(bool)
    year = year.mask(fixed, prefix)
    year = year.mask(year.gt(max_year).fillna(False).astype(bool))
    return year.astype("Int16"), fixed


def bce_sign_suspect(text: pd.Series, begin: pd.Series) -> pd.Series:
    bce_only = text.str.contains(BCE_RE, regex=True) & ~text.str.contains(CE_RE, regex=True)
    return bce_only & begin.gt(0).fillna(False).astype(bool)


def date_precision(s: pd.Series) -> pd.Series:
    has = lambda p: s.str.contains(p, regex=True).to_numpy(bool)
    out = np.select(
        [has(r"(?i)^n\. ?d\.?$|unknown|undated|date uncertain"), has(r"\?"), has(r"(?i)\bca\.|circa"),
         has(r"^\d{4}$"), has(r"(?i)century"), has(r"\d\s*[–—-]\s*\d")],
        ["unknown", "uncertain", "circa", "exact_year", "century", "range"], default="other")
    return pd.Series(out, index=s.index, dtype="str").mask(s.eq(""))
