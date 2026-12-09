"""Unit tests for the vectorized transforms, using raw strings seen in MetObjects.csv."""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import transforms as T  # noqa: E402


def S(*values):
    return pd.Series(list(values), dtype="str")


def test_line_breaks_become_visible_part_separators():
    out = T.normalize_linebreaks(S("Height: 2 in. (5 cm)\r\nDiameter: 4 in. (10 cm)", "a\nb"), sep=" ¦ ")
    assert list(out) == ["Height: 2 in. (5 cm) ¦ Diameter: 4 in. (10 cm)", "a ¦ b"]


def test_html_tags_removed_but_comparison_signs_kept():
    assert list(T.strip_html(S("sword (<i>Wakizashi</i>)", "a < b > c"))) == ["sword (Wakizashi)", "a < b > c"]


def test_whitespace_padding_inside_pipe_segments_is_removed():
    out = T.normalize_whitespace(S("1794      |1800      ", "  ", " | |", "a\xa0 b"))
    assert list(out) == ["1794|1800", "", "||", "a b"]


def test_open_ended_year_removed_without_shifting_pipe_positions():
    out = T.drop_year_segments(S("1794|9999", "9999|9999|1850", "-2050|1900", "9999-12-31"), T.OPEN_YEAR)
    assert list(out) == ["1794|", "||1850", "-2050|1900", ""]


def test_future_placeholder_years_removed_and_real_years_kept():
    out = T.drop_year_segments(S("2063|2026", "2999", "1999"), T.FUTURE_YEAR)
    assert list(out) == ["|2026", "", "1999"]


def test_year_zero_kept_only_as_real_era_boundary():
    r = T.clean_object_years(
        begin=S("0", "0", "0", "364", "-199", "-500", "2017", "2026"),
        end=S("0", "99", "1893", "0", "0", "-400", "9999", "2027"),
        text=S("n.d.", "1st century CE", "", "after 364 CE", "2nd century BCE", "ca. 450 BCE", "2017–ongoing", "fall/winter 2026–27"),
    )
    assert r["begin"].astype(object).where(r["begin"].notna(), None).tolist() == [None, 0, None, 364, -199, -500, 2017, 2026]
    assert r["end"].astype(object).where(r["end"].notna(), None).tolist() == [None, 99, 1893, None, 0, -400, None, 2027]


def test_accession_autofill_years_restored_from_object_number():
    year, fixed = T.fix_accession_year(S("2030", "1979-05-01", "", "2025"), S("2024.626.9", "1979.1", "x", "2024.1"), max_year=2026)
    assert year.astype(object).where(year.notna(), None).tolist() == [2024, 1979, None, 2025]
    assert fixed.tolist() == [True, False, False, False]


def test_bce_sign_suspect_flags_positive_begin_for_bce_only_text():
    got = T.bce_sign_suspect(S("ca. 600 BCE", "1st century BCE–1st century CE", "ca. 600 BCE"), pd.Series([600, 50, -600], dtype="Int32"))
    assert got.tolist() == [True, False, False]


def test_date_precision_categories():
    got = T.date_precision(S("1853", "ca. 1887", "19th century", "1909–27", "n.d.", "1787 (?)", ""))
    assert got.tolist()[:6] == ["exact_year", "circa", "century", "range", "unknown", "uncertain"]
    assert pd.isna(got.iloc[6])


