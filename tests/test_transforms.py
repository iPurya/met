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


def test_mm_typo_fixed_per_measurement_and_true_mm_untouched():
    out, cm, shifted = T.fix_mm_typo(S("H. 25 3/16 in. (64 mm); Diam. 13/32 in. (9.9 mm)", "11/16 in. (17 mm)"))
    assert list(out) == ["H. 25 3/16 in. (64 cm); Diam. 13/32 in. (9.9 mm)", "11/16 in. (17 mm)"]
    assert cm.tolist() == [True, False] and shifted.tolist() == [False, False]


def test_calibre_decimals_are_read_and_lost_decimal_points_restored():
    raw = S("L. 57 1/4 in. (145.4 cm); Cal. .45 in. (114 mm)",  # 0.45 in = 11.4 mm: decimal point lost
            "Cal. .5 in. (12.7 mm)",  # correct: must not become cm (the bug in the first version)
            "Cal. 5 in. (12.6 mm)",  # the inches lost their decimal point, the mm are right
            "each .5 in. (13 mm)")
    out, cm, shifted = T.fix_mm_typo(raw)
    assert list(out) == ["L. 57 1/4 in. (145.4 cm); Cal. .45 in. (11.4 mm)", "Cal. .5 in. (12.7 mm)",
                         "Cal. 5 in. (12.6 mm)", "each .5 in. (13 mm)"]
    assert cm.tolist() == [False] * 4 and shifted.tolist() == [True, False, False, False]


def test_fractions_become_decimals():
    got = T.fractions_to_decimal(S("2 1/2 x 4 1/4 in.", "5-1/2 in.", "13/16 in.", "8 x 10 in."))
    assert got.tolist() == ["2.5 x 4.25 in.", "5.5 in.", "0.8125 in.", "8 x 10 in."]


def dims(*values):
    return T.parse_dimensions(pd.Series(list(values), index=pd.Index(range(1, len(values) + 1), name="object_id"), dtype="str"))


def test_dimensions_labelled_pair_and_axis_lines():
    parts = dims("H. 11 × W. 3.8 × D. 2.7 cm (4 5/16 × 1 1/2 × 1 1/16 in.)",
                 "Height: 2 1/8 in. (5.4 cm) ¦ Diameter: 4 7/8 in. (12.4 cm)")
    p = T.primary_dimensions(parts)
    assert (p.loc[1, "height_cm"], p.loc[1, "width_cm"], p.loc[1, "depth_cm"]) == (11.0, 3.8, 2.7)
    assert (p.loc[2, "height_cm"], p.loc[2, "diameter_cm"]) == (5.4, 12.4)


def test_mm_values_are_scaled_to_cm():
    p = T.primary_dimensions(dims("(22 × 189 mm)", "Diam. (9.9 mm)"))
    assert (p.loc[1, "height_cm"], p.loc[1, "width_cm"], p.loc[2, "diameter_cm"]) == (2.2, 18.9, 0.99)


def test_inch_only_sizes_converted_and_unitless_left_missing():
    p = T.primary_dimensions(dims("8 x 10 in.", "Height 2 1/2 in.", "L 5 x W 4.5 x H 1.5", "H. 4 in. (10 cm)"))
    assert (p.loc[1, "height_cm"], p.loc[1, "width_cm"], p.loc[1, "unit_source"]) == (20.32, 25.4, "inches")
    assert p.loc[2, "height_cm"] == 6.35 and 3 not in p.index
    assert (p.loc[4, "height_cm"], p.loc[4, "unit_source"]) == (10.0, "metric")


def test_later_unlabelled_detail_does_not_beat_a_labelled_part():
    p = T.primary_dimensions(dims("Plate: 3 x 2 in. (9.3 × 6.2 cm) ¦ cut c. 2 x 1 mm within platemark"))
    assert (p.loc[1, "label"], p.loc[1, "height_cm"]) == ("plate", 9.3)


def test_dimensions_prefers_sheet_over_mount_and_overall_over_part():
    parts = dims("Mount: 20 x 30 in. (50 x 76 cm) ¦ Sheet: 4 x 6 in. (10 x 15 cm)",
                 "Lid: 2 x 2 in. (5 x 5 cm) ¦ Overall: 4 x 4 in. (10 x 10 cm)",
                 "Dimensions unavailable")
    p = T.primary_dimensions(parts)
    assert p.loc[1, "area_cm2"] == 150 and p.loc[2, "area_cm2"] == 100 and 3 not in p.index


def test_invisible_characters_and_unicode_spaces_removed():
    assert T.strip_invisible(S("shakud\x8dō", "poly\xadchrome", "a\ufeffb")).tolist() == ["shakudō", "polychrome", "ab"]
    got = T.normalize_whitespace(S("清\u3000佚名", "(Bencharong ware for Thai market )", "Afghanistan ( Hadda)", "x\xa0y"))
    assert got.tolist() == ["清 佚名", "(Bencharong ware for Thai market)", "Afghanistan (Hadda)", "x y"]


def test_lost_first_letter_restored_only_with_strong_support():
    s = S(*(["Print"] * 10), "rint", "tool", "Tool", *(["Glass"] * 3), "lass")
    got = T.restore_truncated(s).tolist()
    assert got[10:13] == ["Print", "tool", "Tool"] and got[-1] == "lass"  # Glass is too rare to trust


def test_spelling_variants_merge_to_most_common_form_but_hedges_stay():
    got = T.canonical_spelling(S("Central coast", "Central coast", "Central Coast", "Calima (Yotoco)", "Calima-Yotoco",
                                 "China (Henan Province", "French?", "French", "French", "清 佚名", "明 丁雲鵬",
                                 "Dynasty 12", "Dynasty 12", "Dynasty 1–2", "Nuremberg", "Nuremberg", "[Nuremberg]",
                                 "Peru (?)", "Peru?", "Peru?"))
    assert got.tolist() == ["Central coast"] * 3 + ["Calima (Yotoco)"] * 2 + [
        "China (Henan Province)", "French?", "French", "French", "清 佚名", "明 丁雲鵬",
        "Dynasty 12", "Dynasty 12", "Dynasty 1–2", "Nuremberg", "Nuremberg", "[Nuremberg]", "Peru?", "Peru?", "Peru?"]


def test_ownership_reads_loans_and_promised_gifts():
    got = T.ownership(S("Loan, lent by the US Government, 1934", "Promised gift of Y", "Partial and Promised Gift of Z",
                        "Courtesy of the Department of Antiquities of Jordan, Purchase, 1978", "Gift, 1990"),
                      S("1.2", "2.3", "3.4", "1978.1", "L.2001.1"))
    assert got.tolist() == ["loan", "promised_gift", "promised_gift", "owned", "loan"]


def test_exact_year_text_outside_range_is_a_conflict_but_padding_is_not():
    got = T.date_text_conflict(S("1808", "1927", "ca. 1800", ""), pd.Series([1803, 1929, 1700, None], dtype="Int32"),
                               pd.Series([1813, 1929, 1900, None], dtype="Int32"))
    assert got.tolist() == [False, True, False, False]


def test_culture_hedges_stripped_and_country_form_unified():
    clean, hedged = T.normalize_culture(S("Japan", "probably French", "British, possibly", "Greek, Attic", "Chinese (?)", ""))
    assert clean.tolist()[:5] == ["Japanese", "French", "British", "Greek", "Chinese"]
    assert hedged.tolist() == [False, True, True, False, True, False]
    assert pd.isna(clean.iloc[5])


def test_artist_explode_keeps_positions_aligned():
    df = pd.DataFrame({"object_id": [1, 2, 3], "artist_display_name": S("A|B", "C", ""),
                       "artist_gender": S("|Female", "", ""), "artist_role": S("Maker|Designer", "Maker", "")})
    long = T.explode_artists(df, ["artist_display_name", "artist_gender", "artist_role"])
    assert long[["object_id", "position", "artist_display_name", "artist_gender"]].values.tolist() == [
        [1, 1, "A", ""], [1, 2, "B", "Female"], [2, 1, "C", ""]]


def test_artist_explode_rejects_misaligned_pipes():
    df = pd.DataFrame({"object_id": [1], "artist_display_name": S("A|B"), "artist_role": S("Maker")})
    with pytest.raises(ValueError):
        T.explode_artists(df, ["artist_display_name", "artist_role"])


def test_date_precision_categories():
    got = T.date_precision(S("1853", "ca. 1887", "19th century", "1909–27", "n.d.", "1787 (?)", ""))
    assert got.tolist()[:6] == ["exact_year", "circa", "century", "range", "unknown", "uncertain"]
    assert pd.isna(got.iloc[6])


def test_spike_alert_needs_both_volume_and_jump_over_baseline():
    from alerts import detect_spikes
    years = pd.Series([y for y in range(2000, 2011) for _ in range(10)] + [2011] * 1500 + [2012] * 60, dtype="Int16")
    got = detect_spikes(years, pd.Series(["Arms"] * len(years), dtype="str"))
    assert got[["year", "department", "observed", "baseline"]].values.tolist() == [[2011, "Arms", 1500, 10.0]]


def test_gender_labels_keep_one_entry_per_artist():
    long = pd.DataFrame({"object_id": [1, 1, 1, 2, 3, 3], "artist_gender": S("", "Female", "", "", "Female", "")})
    got = T.gender_labels(long)
    assert got.to_dict() == {1: "Not recorded|Female|Not recorded", 2: "Not recorded", 3: "Female|Not recorded"}


def test_height_with_diameter_gives_height_by_diameter_area():
    p = T.primary_dimensions(dims("H. 10 in. (20 cm); Diam. 2 in. (5 cm)", "Diam. 1 in. (2 cm)"))
    assert p.loc[1, "area_cm2"] == 100 and p.loc[1, "area_method"] == "height_x_diameter"
    assert p.loc[2, "area_method"] == "circle"
