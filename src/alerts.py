"""Batch alerting: acquisition spikes per department-year and row-level data-quality rules.

The dataset is a static snapshot, so alerts are computed once per pipeline run.
"""
import numpy as np
import pandas as pd

ALERT_COLUMNS = ["alert_type", "rule", "severity", "department", "year", "object_id", "observed", "baseline", "message"]


def detect_spikes(years: pd.Series, departments: pd.Series, window: int = 10,
                  min_count: int = 1000, ratio: float = 5.0) -> pd.DataFrame:
    """Department-years with >= min_count objects AND > ratio x the trailing-window median."""
    ok = years.notna()
    counts = pd.crosstab(years[ok].astype("int64"), departments[ok])
    counts = counts.reindex(range(int(counts.index.min()), int(counts.index.max()) + 1), fill_value=0)
    baseline = counts.shift(1).rolling(window, min_periods=window).median()
    hit = (counts >= min_count) & (counts > ratio * baseline.clip(lower=1))
    long = pd.DataFrame({"observed": counts.where(hit).stack(), "baseline": baseline.where(hit).stack()}).dropna()
    long.index.names = ["year", "department"]
    return long.reset_index().astype({"year": "int64", "observed": "int64"})


def spike_alerts(df: pd.DataFrame) -> pd.DataFrame:
    s = detect_spikes(df["accession_year"], df["department"])
    times = s["observed"] / s["baseline"].clip(lower=1)
    return pd.DataFrame({
        "alert_type": "acquisition_spike", "rule": "dept_year_spike",
        "severity": np.where(times >= 20, "high", "medium"),
        "department": s["department"], "year": s["year"], "object_id": pd.NA,
        "observed": s["observed"], "baseline": s["baseline"],
        "message": s["department"].astype("str") + " acquired " + s["observed"].astype("str") + " objects in "
                   + s["year"].astype("str") + " (10-year median " + s["baseline"].astype("str") + ")",
    })


def rule_alerts(df: pd.DataFrame, rule: str, mask: pd.Series, severity: str, message: str) -> pd.DataFrame:
    """One data-quality alert per flagged object."""
    hit = df.loc[mask.fillna(False).astype(bool), ["object_id", "department", "accession_year"]]
    return pd.DataFrame({
        "alert_type": "data_quality", "rule": rule, "severity": severity,
        "department": hit["department"], "year": hit["accession_year"], "object_id": hit["object_id"],
        "observed": pd.NA, "baseline": pd.NA, "message": message,
    })


def dataset_alert(rule: str, count: int, severity: str, message: str) -> pd.DataFrame:
    return pd.DataFrame([{"alert_type": "data_quality", "rule": rule, "severity": severity,
                          "observed": count, "message": message}], columns=ALERT_COLUMNS)


def combine(frames: list) -> pd.DataFrame:
    out = pd.concat([f.reindex(columns=ALERT_COLUMNS).astype(object) for f in frames], ignore_index=True)
    out = out.astype({"year": "Int64", "object_id": "Int64", "observed": "Int64", "baseline": "Float64"})
    out.insert(0, "alert_id", np.arange(1, len(out) + 1))
    return out
