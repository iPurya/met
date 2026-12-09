"""Audit of MetObjects.csv. Vectorized pandas; loops are over columns/patterns only, never rows.

Usage: python audit_metobjects.py [integrity quality bench story]   (default: all)
"""
import os, sys, time, tempfile, warnings
import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
warnings.filterwarnings("ignore", "This pattern is interpreted")
NUM = r"(\d+(?:\.\d+)?)"
CM_RE = rf"{NUM}(?:\s*[x×X]\s*{NUM})?(?:\s*[x×X]\s*{NUM})?\s*cm\b"  # no parentheses required
PATH = sys.argv[0].replace("audit_metobjects.py", "") + "MetObjects.csv"
SECTIONS = sys.argv[1:] or ["integrity", "quality", "bench", "story", "followup"]


def h(title):
    print(f"\n=== {title} ===")


def pct(n, d):
    return f"{int(n):,} ({100 * n / d:.2f}%)" if d else "0"


def ex(s, mask, k=3, width=110):
    v = s[mask].drop_duplicates().head(k)
    return [x[:width] for x in v]


def load_raw():
    return pd.read_csv(PATH, dtype=str, keep_default_na=False, encoding="utf-8-sig")


if "integrity" in SECTIONS:
    h("INTEGRITY")
    raw = open(PATH, "rb").read()
    print("size bytes", len(raw), f"= {len(raw)/1e6:.1f} MB / {len(raw)/2**20:.1f} MiB")
    print("LFS pointer:", raw[:100].startswith(b"version https://git-lfs"), "| BOM:", raw[:3] == b"\xef\xbb\xbf")
    print("CRLF", raw.count(b"\r\n"), "| all LF", raw.count(b"\n"), "| all CR", raw.count(b"\r"))
    try:
        txt = raw.decode("utf-8")
        print("strict UTF-8: OK | U+FFFD:", txt.count("�"), "| NBSP:", txt.count("\xa0"),
              "| mojibake 'Ã©':", txt.count("Ã©"), "'â€':", txt.count("â€"))
        del txt
    except UnicodeDecodeError as e:
        print("UTF-8 FAIL", e)
    del raw
    for kw in ({}, {"low_memory": False}):
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            t = time.perf_counter()
            d = pd.read_csv(PATH, **kw)
            print(f"\nread_csv({kw}) {time.perf_counter()-t:.1f}s shape={d.shape} mem={d.memory_usage(deep=True).sum()/1e6:.0f} MB")
            for x in w:
                print("  WARN", x.category.__name__, str(x.message)[:600])
    print(d.dtypes.astype(str).value_counts().to_dict())
    print("mixed py types:", {c: d[c].dropna().map(type).value_counts().to_dict()
                              for c in d.columns if d[c].dtype == object and d[c].dropna().map(type).nunique() > 1})
    r = load_raw()
    na_tokens = ["NA", "N/A", "n/a", "None", "null", "NULL", "nan", "NaN", "-NaN", "#N/A", "<NA>"]
    hit = r.isin(na_tokens)
    print("literal strings pandas silently turns into NaN:", {c: r.loc[hit[c], c].value_counts().to_dict() for c in r.columns[hit.any()]})

if "quality" in SECTIONS:
    df = load_raw()
    N = len(df)
    h("SHAPE")
    print(df.shape, list(df.columns))
    strip = df.apply(lambda s: s.str.strip())
    blank = strip.eq("")

    h("MISSING (empty or whitespace-only), %")
    print((blank.mean() * 100).round(2).to_string())
    print("constant non-blank columns:", {c: df[c].iat[0] for c in df.columns if df[c].nunique() == 1})

    h("WHITESPACE")
    ws_only = blank & df.ne("")
    pad = df.ne(strip) & ~blank
    brk = df.apply(lambda s: s.str.contains(r"[\r\n]", regex=True))
    dbl = df.apply(lambda s: s.str.contains("  ", regex=False))
    for name, m in [("whitespace-only", ws_only), ("padded", pad), ("embedded CR/LF", brk), ("double space", dbl)]:
        c = m.sum()
        c = c[c > 0].sort_values(ascending=False)
        print(f"{name}: cells={int(c.sum()):,} rows={pct(m.any(axis=1).sum(), N)} cols={len(c)}")
        print("  ", c.head(12).to_dict())
        for col in c.head(3).index:
            print("   ex", col, [repr(x) for x in ex(df[col], m[col], 3, 70)])

    h("PIPES")
    pipes = df.apply(lambda s: s.str.count(r"\|"))
    has = pipes.gt(0)
    print((has.sum()[has.any()]).sort_values(ascending=False).to_string())
    art = ["Constituent ID", "Artist Role", "Artist Prefix", "Artist Display Name", "Artist Display Bio", "Artist Suffix",
           "Artist Alpha Sort", "Artist Nationality", "Artist Begin Date", "Artist End Date", "Artist Gender",
           "Artist ULAN URL", "Artist Wikidata URL"]
    multi = has["Artist Display Name"]
    print("multi-artist rows:", pct(multi.sum(), N), "max artists:", int(pipes["Artist Display Name"].max()) + 1)
    present = ~blank[art]
    diff = pipes[art].ne(pipes["Artist Display Name"], axis=0) & present
    print("rows where >=1 non-blank artist column's pipe count != Display Name:", pct((diff.any(axis=1) & multi).sum(), multi.sum()), "of multi")
    print(diff[multi].sum().to_string())
    nocid = diff.drop(columns="Constituent ID").any(axis=1) & multi
    print("same, ignoring Constituent ID (uses ',' or other):", pct(nocid.sum(), multi.sum()))
    for i in df.index[nocid][:2]:  # display only
        print("   ex", {c: df.at[i, c][:90] for c in ["Object ID", "Artist Display Name", "Artist Gender", "Artist ULAN URL", "Artist Begin Date"]})
    print("blank pipe segments ex:", [repr(x) for x in ex(df["Artist Gender"], has["Artist Gender"])])
    t, u = pipes["Tags"], pipes["Tags AAT URL"]
    print("Tags vs AAT URL count mismatch:", int(((t != u) & ~blank["Tags"]).sum()), "of", int((~blank["Tags"]).sum()))

    h("SENTINELS")
    for c in ["Artist Begin Date", "Artist End Date"]:
        tok = df.loc[~blank[c], c].str.split("|").explode().str.strip()
        print(c, "tokens", len(tok), "| raw padded tokens", int(df.loc[~blank[c], c].str.split("|").explode().str.contains(r"^\s|\s$").sum()))
        print("  9999:", int(tok.eq("9999").sum()), "rows", tok[tok.eq("9999")].index.nunique(),
              "| 0:", int(tok.isin(["0", "0000"]).sum()), "| blank:", int(tok.eq("").sum()))
        print("  format:", tok.str.replace(r"\d", "9", regex=True).value_counts().head(10).to_dict())
        y = pd.to_numeric(tok.str.extract(r"^(-?\d{1,4})(?:-\d\d-\d\d)?$")[0], errors="coerce")
        print("  >2026 & !=9999:", int(((y > 2026) & (y != 9999)).sum()), ex(tok, (y > 2026) & (y != 9999)))
    b = pd.to_numeric(strip["Object Begin Date"], errors="coerce")
    e = pd.to_numeric(strip["Object End Date"], errors="coerce")
    for n, s, c in [("Begin", b, "Object Begin Date"), ("End", e, "Object End Date")]:
        print(f"Object {n} Date: min={s.min()} max={s.max()} non-numeric={int((s.isna() & ~blank[c]).sum())} "
              f"==0:{int(s.eq(0).sum())} <0:{pct(s.lt(0).sum(), N)} >2026:{int(s.gt(2026).sum())} <-10000:{int(s.lt(-10000).sum())}")
    both0 = b.eq(0) & e.eq(0)
    print("both 0:", pct(both0.sum(), N), "| Object Date of those:", df.loc[both0, "Object Date"].value_counts().head(6).to_dict())
    print(">2026 ex:", df.loc[b.gt(2026) | e.gt(2026), ["Object ID", "Object Date", "Object Begin Date", "Object End Date"]].head(4).values.tolist())
    print("very old ex:", df.loc[b.lt(-100000), ["Object ID", "Object Date", "Object Begin Date"]].head(3).values.tolist(), int(b.lt(-100000).sum()))

    h("GENDER")
    g = strip["Artist Gender"]
    print("cell values:", g.value_counts().head(8).to_dict(), "distinct", g.nunique())
    print("blank:", pct(g.eq("").sum(), N), "| exactly Female:", pct(g.eq("Female").sum(), N), "| contains Female:", pct(g.str.contains("Female").sum(), N))
    has_artist = ~blank["Artist Display Name"]
    tok = df.loc[has_artist, "Artist Gender"].str.split("|").explode().str.strip()
    print("artist-level tokens:", len(tok), tok.value_counts().to_dict())
    print("rows with artist but no gender info:", pct((has_artist & ~g.str.contains("[A-Za-z]")).sum(), has_artist.sum()))

    h("OBJECT DATE free text")
    od = strip["Object Date"]
    nn = od.ne("")
    pats = {
        "plain year": r"^\d{4}$", "ca./circa": r"(?i)\bca\.|circa", "century": r"(?i)century|\bcent\.",
        "BC/BCE": r"B\.C\.|\bBCE?\b", "A.D./CE": r"A\.D\.|\bCE\b", "range dash": r"\d\s*[–—-]\s*\d",
        "en/em dash": r"[–—]", "uncertain ?": r"\?", "or": r"\bor\b", "decade 1870s": r"\d0s\b",
        "qualifier early/late/mid": r"(?i)\b(early|late|mid)\b", "before/after": r"(?i)\b(before|after)\b",
        "period/dynasty words": r"(?i)dynasty|period|reign|era\b", "n.d./unknown": r"(?i)^n\.?d\.?$|unknown|undated|date uncertain",
        "no digit at all": r"^\D+$",
    }
    for k, p in pats.items():
        m = nn & od.str.contains(p, regex=True)
        print(f"{k}: {pct(m.sum(), nn.sum())} {ex(od, m, 3, 50)}")
    print("non-null", int(nn.sum()), "distinct", od[nn].nunique())

    h("DIMENSIONS")
    dim = strip["Dimensions"]
    dn = dim.ne("")
    num = r"(\d+(?:\.\d+)?)"
    cm = rf"\(\s*(?:[^()]*?\s)?{num}(?:\s*[x×X]\s*{num})?(?:\s*[x×X]\s*{num})?\s*cm\.?\s*\)"
    strict = rf"\(\s*{num}(?:\s*[x×]\s*{num}){{0,2}}\s*cm\s*\)"
    ms = dim.str.contains(strict, regex=True)
    ext = dim.str.extract(cm)
    ml = ext[0].notna()
    print("non-null:", pct(dn.sum(), N))
    print("strict regex match:", pct((ms & dn).sum(), dn.sum()), "fail:", pct((dn & ~ms).sum(), dn.sum()))
    print("lenient regex match:", pct((ml & dn).sum(), dn.sum()), "fail:", pct((dn & ~ml).sum(), dn.sum()))
    fx = dim.str.extract(CM_RE)
    print("FINAL regex (no paren requirement) match:", pct((fx[0].notna() & dn).sum(), dn.sum()), "fail:", pct((dn & fx[0].isna()).sum(), dn.sum()))
    print("  final fails ex:", [repr(x) for x in ex(dim, dn & fx[0].isna(), 6, 80)])
    fail = dn & ~ml
    for k, p in {"mm": r"\bmm\b", "cm w/o parentheses match": r"cm", "weight only (g/kg/oz)": r"\b(g|kg|oz|lb)\b",
                 "unavailable": r"(?i)unavailable|not available|variable|various|unknown", "no digits": r"^\D+$",
                 "inches only": r"\bin\.|inch"}.items():
        m = fail & dim.str.contains(p, regex=True)
        print(f"  fail~{k}: {int(m.sum()):,} {[repr(x) for x in ex(dim, m, 3, 80)]}")
    for k, p in {"multiple cm groups": None, "Sheet:": r"(?i)sheet", "Frame": r"(?i)fram", "Diam": r"(?i)diam", "Image/Plate": r"(?i)image|plate:",
                 "Mount": r"(?i)mount", "unicode ×": "×", "ascii x": r"\d\s*x\s", "fraction": r"\d+/\d+|[¼½¾⅛⅜⅝⅞]|⁄", "multi-line": r"[\r\n]"}.items():
        m = dn & (dim.str.count(r"cm\)").gt(1) if p is None else dim.str.contains(p, regex=True))
        print(f"{k}: {pct(m.sum(), dn.sum())} {[repr(x) for x in ex(dim, m, 2, 90)]}")

    h("CROSS-COLUMN")
    ay_s = strip["AccessionYear"]
    print("AccessionYear blank:", pct(ay_s.eq("").sum(), N), "formats:", ay_s.str.replace(r"\d", "9", regex=True).value_counts().head(8).to_dict())
    ay = pd.to_numeric(ay_s.str.extract(r"^(\d{4})")[0], errors="coerce")
    print("AccessionYear min/max:", ay.min(), ay.max(), "| <1870:", int(ay.lt(1870).sum()), ex(ay_s, ay.lt(1870)))
    cl = strip["Credit Line"]
    cy = pd.to_numeric(cl.str.extract(r"^.*\b(18[7-9]\d|19\d\d|20[0-2]\d)\b")[0], errors="coerce")
    cmpm = ay.notna() & cy.notna()
    mm = cmpm & ay.ne(cy)
    d = (ay - cy)[mm]
    print("comparable:", int(cmpm.sum()), "mismatch:", pct(mm.sum(), cmpm.sum()), "|diff|==1:", int(d.abs().eq(1).sum()), ">1:", int(d.abs().gt(1).sum()), ">10:", int(d.abs().gt(10).sum()))
    print("  ex", df.loc[mm & (ay - cy).abs().gt(10), ["Object ID", "AccessionYear", "Credit Line"]].head(3).values.tolist())
    inv = b.gt(e)
    print("Begin > End:", int(inv.sum()), df.loc[inv, ["Object ID", "Object Date", "Object Begin Date", "Object End Date"]].head(3).values.tolist())
    late = b.gt(ay) & b.ne(0)
    print("Object Begin > AccessionYear:", int(late.sum()), df.loc[late, ["Object ID", "AccessionYear", "Object Date", "Object Begin Date"]].head(3).values.tolist())
    span = e - b
    print("span >500y:", int(span.gt(500).sum()), ">2000y:", int(span.gt(2000).sum()))
    ab = pd.to_numeric(strip["Artist Begin Date"].str.extract(r"^\s*(-?\d{3,4})")[0], errors="coerce")
    born = ab.gt(e) & ab.ne(9999) & e.ne(0)
    print("first artist born after object end:", int(born.sum()), df.loc[born, ["Object ID", "Artist Display Name", "Artist Begin Date", "Object End Date"]].head(3).values.tolist())
    pdm = strip["Is Public Domain"].eq("True") & ~blank["Rights and Reproduction"]
    print("Public Domain=True but Rights text present:", int(pdm.sum()))

    h("DUPLICATES")
    print("exact full-row:", int(df.duplicated().sum()), "| dup Object ID:", int(df["Object ID"].duplicated().sum()),
          "| Object ID non-int:", int((~df["Object ID"].str.fullmatch(r"\d+")).sum()))
    on = strip["Object Number"]
    dn_ = on.duplicated(keep=False) & on.ne("")
    print("dup Object Number rows:", int(dn_.sum()), "distinct numbers:", on[dn_].nunique(), ex(on, dn_),
          "| case/space-insensitive:", int(on.str.upper().duplicated(keep=False).sum()))
    content = [c for c in df.columns if c not in ("Object ID", "Object Number", "Link Resource", "Object Wikidata URL", "Metadata Date")]
    cd = df.duplicated(subset=content, keep=False)
    print("rows identical on all descriptive cols (ids excluded):", pct(cd.sum(), N), "extra copies:", int(df.duplicated(subset=content).sum()))

    h("DEPARTMENT SPARSITY (% blank)")
    dept = strip["Department"]
    print(dept.value_counts().to_string())
    by = blank.drop(columns="Department").groupby(dept).mean() * 100
    swing = by.columns[(by.max() >= 90) & (by.min() <= 50)]
    print("columns >=90% blank in some dept and <=50% in another:", len(swing))
    for c in swing:
        print(f"  {c}: {by[c].idxmax()} {by[c].max():.1f}% vs {by[c].idxmin()} {by[c].min():.1f}%")

    h("NAIVE-CLEANING BLAST RADIUS")
    asna = df.mask(blank)
    print("rows surviving dropna():", len(asna.dropna()), "| columns surviving dropna(axis=1):", asna.dropna(axis=1).shape[1])
    print("mean Begin Date incl/excl zeros:", round(b.mean(), 1), round(b[b != 0].mean(), 1), "| median", b.median())

    h("OTHER / NEW")
    for c in ["Department", "Culture", "Country", "Classification", "Object Name", "Medium", "Period", "Geography Type"]:
        v = strip[c][strip[c] != ""]
        print(f"{c}: distinct={v.nunique()} casefold_distinct={v.str.casefold().nunique()} with'?'={int(v.str.contains(r'[?]').sum())} "
              f"hedged={int(v.str.contains(r'(?i)probably|possibly|presumably|present-day').sum())}")
    print("Culture hedged ex:", ex(strip["Culture"], strip["Culture"].str.contains(r"\?|probably|possibly")))
    print("Country ex:", ex(strip["Country"], strip["Country"].str.contains(r"\||\?|present|probably")))
    print("HTML tags/entities:", {c: int(n) for c, n in df.apply(lambda s: s.str.contains(r"</?[a-z]+>|&amp;|&quot;|&#\d+;", regex=True).sum()).items() if n})
    print("Is Highlight:", strip["Is Highlight"].value_counts().to_dict(), "| Public Domain:", strip["Is Public Domain"].value_counts().to_dict())

if "bench" in SECTIONS:
    h("PARQUET BENCHMARK (median of 3, warm cache)")
    tmp = os.path.join(tempfile.gettempdir(), "metobjects_audit.parquet")
    d = load_raw()
    d["Object ID"] = d["Object ID"].astype("int32")
    for c in ["Object Begin Date", "Object End Date"]:
        d[c] = pd.to_numeric(d[c], errors="coerce").astype("Int32")
    t = time.perf_counter()
    d.to_parquet(tmp, engine="pyarrow", index=False, row_group_size=50_000)
    print(f"write {time.perf_counter()-t:.1f}s")
    csv_mb, pq_mb = os.path.getsize(PATH) / 1e6, os.path.getsize(tmp) / 1e6
    print(f"CSV {csv_mb:.1f} MB | Parquet {pq_mb:.1f} MB | ratio {csv_mb/pq_mb:.1f}x")
    cols = ["Object ID", "Department", "Object Begin Date", "Culture"]
    flt = [("Department", "==", "Egyptian Art")]
    n_eg = int(d["Department"].eq("Egyptian Art").sum())
    del d

    def bench(label, fn):
        ts = []
        for _ in range(3):
            t = time.perf_counter()
            out = fn()
            ts.append(time.perf_counter() - t)
        print(f"{label}: {np.median(ts):.3f}s shape={out.shape}")

    bench("read_csv full", lambda: pd.read_csv(PATH, low_memory=False))
    bench("read_csv usecols=4 + filter", lambda: pd.read_csv(PATH, usecols=cols, low_memory=False).query("Department == 'Egyptian Art'"))
    bench("read_parquet full", lambda: pd.read_parquet(tmp))
    bench("read_parquet 4 cols", lambda: pd.read_parquet(tmp, columns=cols))
    bench("read_parquet 4 cols + 1 dept", lambda: pd.read_parquet(tmp, columns=cols, filters=flt))
    print("Egyptian Art rows", n_eg)
    os.remove(tmp)

if "story" in SECTIONS:
    df = load_raw().apply(lambda s: s.str.strip())
    N = len(df)
    b = pd.to_numeric(df["Object Begin Date"], errors="coerce")
    e = pd.to_numeric(df["Object End Date"], errors="coerce")
    ay = pd.to_numeric(df["AccessionYear"].str.extract(r"^(\d{4})")[0], errors="coerce")
    h("STORY: hexbin")
    ok = ay.notna() & b.notna() & b.ne(0) & b.le(e)
    print("usable:", pct(ok.sum(), N), "| begin quantiles", b[ok].quantile([0, .01, .1, .5, .9, 1]).to_dict())
    h("STORY: ridgeline log area")
    num = r"(\d+(?:\.\d+)?)"
    two = df["Dimensions"].str.extract(CM_RE).iloc[:, :2].astype(float)
    area = two[0] * two[1]
    area = area[area > 0]
    g = np.log10(area).groupby(df.loc[area.index, "Department"]).describe()[["count", "25%", "50%", "75%"]]
    print("rows with 2D area:", pct(len(area), N))
    print(g.round(2).to_string())
    h("STORY: streamgraph culture x acquisition decade")
    ok = ay.notna() & df["Culture"].ne("")
    top = df.loc[ok, "Culture"].value_counts()
    print("usable:", pct(ok.sum(), N), "distinct cultures", len(top), "| top8 share", f"{100*top.head(8).sum()/top.sum():.1f}%", top.head(8).to_dict())
    dec = (ay[ok] // 10 * 10).astype(int)
    fam = df.loc[ok, "Culture"].str.extract(r"^([A-Z][a-z]+)")[0]
    keep = fam.where(fam.isin(fam.value_counts().head(8).index), "Other")
    print(pd.crosstab(dec, keep).to_string())
    h("ALERTING: acquisitions per department-year")
    ct = pd.crosstab(ay[ay.notna()].astype(int), df.loc[ay.notna(), "Department"]).reindex(range(1870, int(ay.max()) + 1), fill_value=0)
    base = ct.shift(1).rolling(10, min_periods=10)
    med = base.median()
    spike = (ct > 5 * med.clip(lower=1)) & (ct >= 500)
    print("dept-year cells:", int(ct.size), "| spikes (>5x trailing-10y median and >=500):", int(spike.sum().sum()))
    print(ct.where(spike).stack().dropna().sort_values(ascending=False).head(8).astype(int).to_dict())
    print("last 8 years totals:", ct.sum(axis=1).tail(8).to_dict())
    print("Metadata Date non-blank:", int(df["Metadata Date"].ne("").sum()) if "Metadata Date" in df else "column absent")

if "followup" in SECTIONS:
    df = load_raw().apply(lambda s: s.str.strip())
    N = len(df)
    num = lambda c: pd.to_numeric(df[c], errors="coerce")
    b, e = num("Object Begin Date"), num("Object End Date")
    ay = pd.to_numeric(df["AccessionYear"].str.extract(r"^(\d{4})")[0], errors="coerce")
    h("FOLLOWUP: impossible years")
    f = ay.gt(2026)
    print("AccessionYear >2026:", int(f.sum()), df.loc[f, ["Object ID", "Object Number", "AccessionYear", "Credit Line"]].head(4).values.tolist())
    print("Object End ==9999:", int(e.eq(9999).sum()), "| Begin/End >2026:", int((b.gt(2026) | e.gt(2026)).sum()))
    tb = df["Artist Begin Date"].str.split("|").explode().str.strip()
    te = df["Artist End Date"].str.split("|").explode().str.strip()
    ye = pd.to_numeric(te.str.extract(r"^(-?\d{1,4})")[0], errors="coerce")
    fut = ye.gt(2026) & ye.ne(9999)
    print("future artist end years:", ye[fut].value_counts().head(8).to_dict(), "| rows:", ye[fut].index.nunique())
    idx = ye[fut].index.unique()[:4]
    print("  ex", df.loc[idx, ["Artist Display Name", "Artist Display Bio", "Artist Begin Date", "Artist End Date"]].apply(lambda s: s.str[:70]).values.tolist())
    h("FOLLOWUP: Constituent ID delimiter")
    multi = df["Artist Display Name"].str.contains("|", regex=False)
    cid = df.loc[multi, "Constituent ID"]
    nn = df.loc[multi, "Artist Display Name"].str.count(r"\|")
    print("contains ',':", int(cid.str.contains(",").sum()), "| comma count == name pipe count:", pct((cid.str.count(",") == nn).sum(), multi.sum()), ex(cid, cid.ne(""), 3))
    h("FOLLOWUP: BCE sign consistency")
    bce = df["Object Date"].str.contains(r"B\.C\.|\bBCE?\b")
    print("BCE-only text (no CE) but Begin >0:", int((bce & b.gt(0) & ~df["Object Date"].str.contains(r"A\.D\.|\bCE\b")).sum()),
          df.loc[bce & b.gt(0) & ~df["Object Date"].str.contains(r"A\.D\.|\bCE\b"), ["Object ID", "Object Date", "Object Begin Date", "Object End Date"]].head(3).values.tolist())
    h("FOLLOWUP: accession mismatch tiebreak by Object Number prefix")
    cy = pd.to_numeric(df["Credit Line"].str.extract(r"^.*\b(18[7-9]\d|19\d\d|20[0-2]\d)\b")[0], errors="coerce")
    pre = df["Object Number"].str.extract(r"^(\d{2,4})\.")[0]
    oy = pd.to_numeric(pre, errors="coerce")
    oy = oy.where(pre.str.len().eq(4), oy.where(pre.str.len().ne(2), np.where(oy >= 70, 1800 + oy, 1900 + oy)))
    mm = ay.notna() & cy.notna() & ay.ne(cy) & oy.between(1870, 2026)
    print("mismatches with year-like Object Number:", int(mm.sum()), "| ObjNo agrees AccessionYear:", pct((oy == ay)[mm].sum(), mm.sum()), "| agrees Credit Line:", pct((oy == cy)[mm].sum(), mm.sum()))
    h("FOLLOWUP: duplicate Object Number")
    d = df[df["Object Number"].duplicated(keep=False) & df["Object Number"].ne("")]
    g = d.groupby("Object Number")[["Department", "Title", "Object Name", "Dimensions"]].nunique()
    print("groups", len(g), "| differ in Department", int(g.Department.gt(1).sum()), "Title", int(g.Title.gt(1).sum()), "Object Name", int(g["Object Name"].gt(1).sum()))
    print("largest groups:", d["Object Number"].value_counts().head(3).to_dict())
    print(d[["Object ID", "Object Number", "Department", "Title"]].head(4).values.tolist())
    h("FOLLOWUP: HTML, Metadata Date, mm vs cm")
    print("HTML tags:", df["Object Name"].str.extractall(r"(</?[a-z]+>)")[0].value_counts().head(5).to_dict())
    print("  ex", ex(df["Object Name"], df["Object Name"].str.contains(r"</?[a-z]+>"), 2))
    print("Metadata Date values:", df["Metadata Date"].value_counts().head(3).to_dict(), "distinct", df["Metadata Date"].nunique())
    print("fixed-width 10-char artist date segments:", pct(df["Artist Begin Date"].str.split("|").explode().str.len().gt(0).sum(), N))
    h("FOLLOWUP: first vs largest cm group")
    fx = df["Dimensions"].str.extract(CM_RE).astype(float)
    first = fx[0] * fx[1]
    al = df["Dimensions"].str.extractall(CM_RE).astype(float)
    mx = (al[0] * al[1]).groupby(level=0).max()
    both = first.notna() & mx.reindex(first.index).notna()
    bigger = both & (mx.reindex(first.index) > first * 1.5)
    print("rows with 2D area:", int(both.sum()), "| largest group >1.5x first:", pct(bigger.sum(), both.sum()))
    print("  ex", [repr(x[:160]) for x in df.loc[bigger, "Dimensions"].head(2)])

if "followup" in SECTIONS:
    h("FOLLOWUP: Constituent ID concatenation, AccessionYear drag-fill")
    name, cid = df["Artist Display Name"], df["Constituent ID"]
    single = ~name.str.contains("|", regex=False) & name.ne("") & cid.ne("")
    lut = df[single].drop_duplicates("Artist Display Name").set_index("Artist Display Name")["Constituent ID"]
    two = name.str.count(r"\|").eq(1)
    parts = name[two].str.split("|", expand=True)
    x, y = parts[0].str.strip().map(lut), parts[1].str.strip().map(lut)
    known = x.notna() & y.notna()
    print("2-artist rows with both IDs known from solo rows:", int(known.sum()), "| Constituent ID == id1+id2 glued:", pct((x[known] + y[known] == cid[two][known]).sum(), known.sum()))
    print("  ex", [[name[i][:60], cid[i], x[i], y[i]] for i in known[known].index[:3]])
    f = df["Object Number"].str.startswith("2024.626.")
    print("2024.626.* rows:", int(f.sum()), "AccessionYear range:", ay[f].min(), ay[f].max(), "| other >2026 outside it:", int((ay.gt(2026) & ~f).sum()))

if "area" in SECTIONS or "story" in SECTIONS:
    h("STORY: ridgeline, label-aware area extraction")
    d = load_raw()[["Department", "Dimensions"]]
    lab = r"(?:[A-Z][a-z]*\.?\s*)?"
    pair = d["Dimensions"].str.extract(rf"{NUM}\s*[x×X]\s*{lab}{NUM}(?:\s*[x×X]\s*{lab}{NUM})?\s*cm\b").iloc[:, :2].astype(float)
    hh = d["Dimensions"].str.extract(rf"\b(?:H|L)\.[^;\r\n]*?{NUM}\s*cm")[0].astype(float)
    ww = d["Dimensions"].str.extract(rf"\b(?:W|Diam)\.[^;\r\n]*?{NUM}\s*cm")[0].astype(float)
    area = (pair[0] * pair[1]).fillna(hh * ww)
    ok = area.gt(0)
    print("rows with area:", pct(ok.sum(), len(d)))
    cov = ok.groupby(d["Department"]).agg(["sum", "mean"])
    cov["mean"] = (cov["mean"] * 100).round(1)
    print(cov.sort_values("mean").to_string())
