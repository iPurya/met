"""Structured step logger: writes outputs/pipeline_log.json after every cleaning step."""
import inspect
import json
import re
import textwrap
from pathlib import Path

import pandas as pd

MAX_CHARS = 3000


def code_snippet(method, helpers) -> str:
    """The step's own logic (everything before its self.step(...) call) plus the transforms it calls."""
    source = textwrap.dedent(inspect.getsource(method))
    logic = source.split("self.step(")[0].rstrip()
    names = dict.fromkeys(re.findall(r"\bT\.(\w+)", logic))  # ordered, unique
    used = [textwrap.dedent(inspect.getsource(getattr(helpers, n))).rstrip() for n in names
            if inspect.isfunction(getattr(helpers, n, None))]
    return "\n\n".join([*used, logic])


def _clip(value):
    if isinstance(value, str):
        return value if len(value) <= MAX_CHARS else value[:MAX_CHARS] + "…"
    return value


def records(frame: pd.DataFrame) -> list:
    """Three-row sample -> JSON-safe dicts (missing values become null)."""
    obj = frame.astype(object).where(frame.notna(), None)
    return [{k: _clip(v) for k, v in row.items()} for row in obj.to_dict("records")]


def pick(df: pd.DataFrame, mask: pd.Series, column: str, prefer: pd.Series = None) -> pd.Index:
    """Index of 3 affected rows, favouring `prefer` rows and distinct values of `column`."""
    order = df.index[mask]
    if prefer is not None:
        first = df.index[mask & prefer.fillna(False).astype(bool)]
        order = first.append(order.difference(first, sort=False))
    head = df.loc[order[:20000], column].astype(str)
    distinct = head[~head.duplicated()].index[:3]
    return distinct.append(order.difference(distinct, sort=False)[:3 - len(distinct)])


class StepLogger:
    def __init__(self, path: Path, raw: pd.DataFrame):
        self.path, self.raw, self.entries = path, raw, []
        path.parent.mkdir(parents=True, exist_ok=True)

    def run(self, df, *, name, problem, cause, impact, nuance, funcs, mask, columns, fix, code="",
            after_columns=None, prefer=None, before_fn=None, after_fn=None):
        """Sample 3 affected rows, apply `fix()` (mutates df), sample the same rows again, persist."""
        mask = mask.fillna(False).astype(bool)
        idx = pick(df, mask, columns[0], prefer)
        ids = df.loc[idx, "object_id"].tolist()
        raw_cols = [c for c in columns if c in self.raw.columns]
        values = before_fn(idx) if before_fn else records(df.loc[idx, columns])
        before = [{"object_id": i, "values": v, "raw": r}
                  for i, v, r in zip(ids, values, records(self.raw.loc[idx, raw_cols]))]  # 3 samples, not rows
        fix()
        values = after_fn(idx) if after_fn else records(df.loc[idx, after_columns or columns])
        after = [{"object_id": i, "values": v} for i, v in zip(ids, values)]
        entry = {
            "step_number": len(self.entries) + 1, "step_name": name, "problem_description": problem,
            "cause": cause, "impact": impact, "nuance_explanation": nuance, "pandas_functions_used": funcs,
            "code_snippet": code, "rows_affected": int(mask.sum()), "before_samples": before, "after_samples": after,
        }
        self.entries.append(entry)
        self.path.write_text(json.dumps(self.entries, ensure_ascii=False, indent=2,
                                        default=lambda o: o.item() if hasattr(o, "item") else str(o)),
                             encoding="utf-8")
        print(f"step {entry['step_number']:>2} | {entry['rows_affected']:>7,} rows | {name}", flush=True)
