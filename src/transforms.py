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

INVISIBLE_RE = "[" + "".join(map(chr, [*range(0x80, 0xA0), 0xAD, *range(0x200B, 0x2010), *range(0x202A, 0x202F), *range(0x2060, 0x2070), 0xFEFF])) + "]"
SPACE_RE = "[ \t" + "".join(map(chr, [0xA0, 0x1680, *range(0x2000, 0x200B), 0x202F, 0x205F, 0x3000])) + "]+"
SEPARATOR_RE = r"[\s!\"#$%&'()*+,\-./:;<=>@\^_`{|}~" + chr(0x2010) + "-" + chr(0x201F) + "]+"


def normalize_linebreaks(s: pd.Series, sep: str = " ") -> pd.Series:
    s = s.str.replace(r"^[\r\n]+|[\r\n]+$", "", regex=True)
    return s.str.replace(r"[ \t]*[\r\n]+[ \t]*", sep, regex=True)


def strip_html(s: pd.Series) -> pd.Series:
    s = s.str.replace(r"(?i)<br\s*/?>", " ", regex=True)
    return s.str.replace(r"(?i)</?(?:i|b|em|strong|u|sup|sub|p)\s*>", "", regex=True)


def strip_invisible(s: pd.Series) -> pd.Series:
    return s.str.replace(INVISIBLE_RE, "", regex=True)


def normalize_whitespace(s: pd.Series) -> pd.Series:
    """Collapse every Unicode space (NBSP, ideographic, narrow, em...) to one space, trim the cell,
    trim around every pipe, and drop padding just inside parentheses."""
    s = s.str.replace(SPACE_RE, " ", regex=True).str.strip()
    s = s.str.replace("( ", "(", regex=False).str.replace(" )", ")", regex=False)
    return s.str.replace(r" ?\| ?", "|", regex=True)


def restore_truncated(s: pd.Series, min_support: int = 5) -> pd.Series:
    """Restore a lost first capital letter ('rint' -> 'Print') when the full form is a common value.

    Only lowercase-initial values with no capitalised twin are candidates ('tool' stays, 'Tool' exists),
    and the full form must be at least `min_support` times more common than the stub.
    """
    counts = s[s.ne("")].value_counts()
    values = counts.index.to_series(index=counts.index).astype("str")
    capital = values.str.slice(0, 1).str.upper() + values.str.slice(1)
    stub = values.str.match(r"^[a-z]") & ~capital.isin(values)
    full = counts[values.str.match(r"^[A-Z]") & counts.ge(min_support)]
    by_tail = pd.Series(full.index, index=full.index.str.slice(1))
    by_tail = by_tail[~by_tail.index.duplicated()]  # value_counts order: the most common full form wins
    target = values[stub].map(by_tail).dropna()
    support = counts.reindex(target.to_numpy()).to_numpy() >= min_support * counts[target.index].to_numpy()
    target = target[support]
    return s.map(target).fillna(s).astype(s.dtype)


def canonical_spelling(s: pd.Series) -> pd.Series:
    """Collapse spelling variants of one category to its most common written form.

    Variants share a key: case-folded, with every run of spaces and punctuation reduced to one space.
    '?' and square brackets are kept, because both mark an uncertain attribution ('[Nuremberg]'), so a hedged
    value never merges with a certain one. An unclosed '(' is closed first.
    """
    s = s.where(s.str.count(r"\(").le(s.str.count(r"\)")), s + ")")
    counts = s[s.ne("")].value_counts()
    values = counts.index.to_series(index=counts.index).astype("str")
    # Punctuation becomes a space instead of vanishing, so 'Dynasty 1–2' never collides with 'Dynasty 12'.
    key = (values.str.casefold().str.replace(SEPARATOR_RE, " ", regex=True)
           .str.strip().str.replace(" ?", "?", regex=False))
    canon = values.groupby(key.to_numpy(), sort=False).transform("first")  # first = most common spelling
    return s.map(canon).fillna(s).astype(s.dtype)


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


def _typo_cm(m: re.Match) -> str:
    whole, num, den, mm = m.groups()
    inches = float(whole or 0) + (float(num) / float(den) if num and float(den) else 0)
    if inches and abs(float(mm) / inches - 2.54) < 0.13:  # value is really centimetres
        return m.group(0)[:-3] + "cm)"
    return m.group(0)


def fix_mm_typo(s: pd.Series) -> pd.Series:
    pat = r"(?:(\d+) )?(?:(\d+)/(\d+) )?in\. ?\((\d+(?:\.\d+)?) ?mm\)"
    hit = s.str.contains("mm)", regex=False)
    out = s.copy()
    out[hit] = s[hit].str.replace(pat, _typo_cm, regex=True)
    return out


def _tenth(m: re.Match) -> str:
    numbers = re.sub(NUM, lambda n: f"{float(n.group(0)) / 10:g}", m.group(1))
    return f"{numbers}{m.group(2)}cm"


def mm_to_cm(s: pd.Series) -> pd.Series:
    hit = s.str.contains("mm", regex=False)
    out = s.copy()
    out[hit] = s[hit].str.replace(rf"((?:\d+(?:\.\d+)?{_X})*\d+(?:\.\d+)?)(\s*)mm\b", _tenth, regex=True)
    return out


def parse_dimensions(s: pd.Series) -> pd.DataFrame:
    """One row per dimension part holding any cm value. `s` must be indexed by object_id."""
    parts = mm_to_cm(s[s.ne("")]).str.split(PART_SEP, regex=False).explode().astype("str")
    parts = parts.rename_axis("object_id").reset_index(name="text")
    parts["part_index"] = parts.groupby("object_id").cumcount() + 1
    text = parts["text"]
    for word, short in [("height", "H."), ("width", "W."), ("length", "L."), ("depth", "D."),
                        ("diameter|diam\\.", "Diam.")]:  # axis words are not component labels
        text = text.str.replace(rf"(?i)^\s*(?:{word})\s*:", short, regex=True)
    label = text.str.extract(r"^\s*([^:;]{1,60}):\s")[0].str.strip().str.lower()

    def axis(names: str) -> pd.Series:
        return text.str.extract(rf"(?i)\b(?:{names})[^;]*?{NUM}\s*cm\b")[0].astype("float64")

    pair = text.str.extract(PAIR_RE).astype("float64")
    diam = axis(r"diam\.|diameter").fillna(text.str.extract(rf"(?i){NUM}\s*cm\s*diam")[0].astype("float64"))
    out = pd.DataFrame({
        "object_id": parts["object_id"], "part_index": parts["part_index"], "part_label": label,
        "height_cm": pair[0].fillna(axis(r"h\.|height")).fillna(axis(r"l\.|length")),
        "width_cm": pair[1].fillna(axis(r"w\.|width")),
        "depth_cm": pair[2].fillna(axis(r"d\.|depth")),
        "diameter_cm": diam,
    })
    return out.dropna(subset=["height_cm", "width_cm", "depth_cm", "diameter_cm"], how="all")


def primary_dimensions(parts: pd.DataFrame) -> pd.DataFrame:
    """Choose one component per object: overall > sheet > image/plate > other > frame/mount."""
    cols = ["height_cm", "width_cm", "depth_cm", "diameter_cm"]
    comp = (parts.assign(label=parts["part_label"].fillna(""))
            .groupby(["object_id", "label"], sort=False)[cols + ["part_index"]].first().reset_index())
    lab = comp["label"].astype("str")
    priority = np.select(
        [lab.str.contains(r"fram|mount|\bmat\b", regex=True),
         lab.isin(["", "h x w"]) | lab.str.startswith("overall"),
         lab.str.startswith("sheet"), lab.str.contains(r"^(?:image|plate)", regex=True)],
        [4, 0, 1, 2], default=3)
    rect = comp["height_cm"] * comp["width_cm"]
    upright = comp["height_cm"] * comp["diameter_cm"]  # cylinders, vases: silhouette is H x Diam
    circle = np.pi * (comp["diameter_cm"] / 2) ** 2
    comp["area_cm2"] = rect.fillna(upright).fillna(circle).where(lambda a: a > 0)
    comp["area_method"] = np.select([rect.gt(0), upright.gt(0), circle.gt(0)],
                                    ["rectangle", "height_x_diameter", "circle"], default="none")
    comp = comp.assign(no_area=comp["area_cm2"].isna(), priority=priority)
    best = comp.sort_values(["object_id", "no_area", "priority", "part_index"]).drop_duplicates("object_id")
    return best.set_index("object_id")[["label", *cols, "area_cm2", "area_method"]]


def normalize_culture(s: pd.Series):
    """Return (primary culture without hedge words, hedged flag)."""
    hedge = r"(?i)\?|\b(?:probably|possibly|presumably)\b"
    hedged = s.str.contains(hedge, regex=True)
    clean = s.str.replace(r"(?i)\(\?\)|\?|\b(?:probably|possibly|presumably)\b", "", regex=True)
    clean = clean.str.replace(r"^\s+", "", regex=True).str.replace(r"\s*[,|].*$", "", regex=True).str.strip()
    clean = clean.replace(CULTURE_FORMS)
    return clean.mask(clean.eq("")), hedged.astype(bool)


def explode_artists(df: pd.DataFrame, cols: list) -> pd.DataFrame:
    """Long table, one row per (object, artist position). cols[0] is the display name."""
    sub = df[df[cols[0]].ne("")]
    pipes = pd.DataFrame({c: sub[c].str.count(r"\|") for c in cols})
    bad = pipes.ne(pipes[cols[0]], axis=0).any(axis=1)
    if bad.any():
        raise ValueError(f"{int(bad.sum())} rows have misaligned artist pipes, e.g. object_id "
                         f"{sub.loc[bad, 'object_id'].head(3).tolist()}")
    lists = {c: sub[c].str.split("|", regex=False) for c in cols}
    long = pd.DataFrame({"object_id": sub["object_id"], **lists}).explode(cols, ignore_index=True)
    long = long.astype({c: "str" for c in cols})
    long.insert(1, "position", long.groupby("object_id").cumcount() + 1)
    return long


def gender_labels(long: pd.DataFrame) -> pd.Series:
    """'Female' / 'Not recorded' per artist, re-joined with pipes in position order (indexed by object_id)."""
    label = long["artist_gender"].where(long["artist_gender"].eq("Female"), "Not recorded")
    return label.groupby(long["object_id"], sort=False).agg("|".join)


def date_precision(s: pd.Series) -> pd.Series:
    has = lambda p: s.str.contains(p, regex=True).to_numpy(bool)
    out = np.select(
        [has(r"(?i)^n\. ?d\.?$|unknown|undated|date uncertain"), has(r"\?"), has(r"(?i)\bca\.|circa"),
         has(r"^\d{4}$"), has(r"(?i)century"), has(r"\d\s*[–—-]\s*\d")],
        ["unknown", "uncertain", "circa", "exact_year", "century", "range"], default="other")
    return pd.Series(out, index=s.index, dtype="str").mask(s.eq(""))
