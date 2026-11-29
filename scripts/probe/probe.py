"""Temporary probe: tabulate two General Social Survey questions by year."""
import io
import os
import re
import sys
import zipfile

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "history"))
from common import get, log  # noqa: E402


def text_of(html):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t)


r = get("https://gss.norc.org/content/dam/gss/get-the-data/documents/stata/GSS_stata.zip", timeout=300)
log("downloaded bytes", len(r.content))
z = zipfile.ZipFile(io.BytesIO(r.content))
for n in z.namelist():
    log("member", n, z.getinfo(n).file_size)
dta = [n for n in z.namelist() if n.lower().endswith(".dta")][0]
z.extract(dta, "/tmp/gss")
path = os.path.join("/tmp/gss", dta)

rd = pd.io.stata.StataReader(path)
with rd:
    names = list(rd.variable_labels().keys())
    labels = rd.variable_labels()
log("variables", len(names))
want = ["year", "id", "satfin", "finalter", "finrela", "joblose", "goodlife", "dateintv",
        "wtssall", "wtssnr", "wtssps", "wtssnrps", "wtss", "ballot", "form", "sample", "oversamp", "mode"]
have = [w for w in want if w in names]
log("have", have, "| missing", [w for w in want if w not in names])
for w in have:
    log("  label", w, "=", labels.get(w))
vl = {}
with pd.io.stata.StataReader(path) as rd2:
    try:
        allv = rd2.value_labels()
        for w in ("satfin", "finalter", "mode"):
            for k, v in allv.items():
                if k.lower() in (w, w + "lbl", "lab" + w) or w in k.lower():
                    log("  values", w, k, v)
    except Exception as e:  # noqa: BLE001
        log("value labels failed", repr(e)[:200])

parts = []
for chunk in pd.read_stata(path, columns=have, convert_categoricals=False, chunksize=10000):
    parts.append(chunk)
df = pd.concat(parts, ignore_index=True)
log("rows", len(df), "years", sorted(df["year"].dropna().astype(int).unique().tolist()))
for w in ("wtssall", "wtssnr", "wtssps", "wtssnrps"):
    if w in df:
        log("weight", w, "non-missing by year:", df.groupby("year")[w].apply(lambda s: int(s.notna().sum())).to_dict())
log("dateintv non-missing by year:", df.groupby("year")["dateintv"].apply(lambda s: int(s.notna().sum())).to_dict())
log("dateintv median by year:", df.groupby("year")["dateintv"].median().to_dict())
if "mode" in df:
    log("mode by year:")
    log(pd.crosstab(df["year"], df["mode"].fillna(-1)).to_string())

wcol = "wtssps" if "wtssps" in df else "wtssall"
for q in ("finalter", "satfin"):
    log("\n==", q, "weighted by", wcol, "(and unweighted)")
    for y, g in df.groupby("year"):
        g = g[g[q].isin([1, 2, 3])]
        if not len(g):
            continue
        w = g[wcol].fillna(g["wtssall"] if "wtssall" in g else 1.0).fillna(1.0)
        tot = w.sum()
        sh = {k: round(100 * w[g[q] == k].sum() / tot, 1) for k in (1, 2, 3)}
        un = {k: round(100 * (g[q] == k).mean(), 1) for k in (1, 2, 3)}
        log(int(y), "n=%d" % len(g), "weighted", sh, "unweighted", un)

log("\n== joblose (1 very likely, 2 fairly likely, 3 not too likely, 4 not likely)")
for y, g in df.groupby("year"):
    g = g[g["joblose"].isin([1, 2, 3, 4])]
    if not len(g):
        continue
    w = g[wcol].fillna(1.0)
    tot = w.sum()
    log(int(y), "n=%d" % len(g), {k: round(100 * w[g["joblose"] == k].sum() / tot, 1) for k in (1, 2, 3, 4)})
