"""The capstone rule: no row-wise iteration over DataFrames anywhere in src/."""
import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
BANNED = {"iterrows", "itertuples", "iteritems", "applymap"}


def violations(tree: ast.AST) -> list:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in BANNED:
            found.append((node.lineno, node.attr))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "apply":
            if any(k.arg == "axis" and getattr(k.value, "value", None) in (1, "columns") for k in node.keywords):
                found.append((node.lineno, "apply(axis=1)"))
        if isinstance(node, (ast.For, ast.comprehension)):
            source = ast.unparse(node.iter)
            if ".index" in source and "df" in source or ".values" in source and "df" in source:
                found.append((node.iter.lineno, f"loop over {source}"))
    return found


def test_scanner_catches_each_banned_form():
    code = "df.iterrows()\ndf.apply(f, axis=1)\nfor i in df.index: pass"
    assert len(violations(ast.parse(code))) == 3


def test_src_has_no_row_wise_iteration():
    found = {str(p.relative_to(SRC)): violations(ast.parse(p.read_text(encoding="utf-8"))) for p in SRC.rglob("*.py")}
    assert {k: v for k, v in found.items() if v} == {}
