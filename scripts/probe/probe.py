"""Temporary probe: what do these archives allow, and what do they return?"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "history"))
from common import SESSION, allowed, get, log  # noqa: E402

for base in ("https://dataverse.unc.edu", "https://gss.norc.org", "https://gssdataexplorer.norc.org",
             "https://odum.unc.edu"):
    try:
        r = SESSION.get(base + "/robots.txt", timeout=30)
        log("\n== robots", base, r.status_code)
        log(r.text[:1800])
    except Exception as e:  # noqa: BLE001
        log("robots failed", base, repr(e)[:200])

TESTS = [
    "https://dataverse.unc.edu/api/search?q=economy&subtree=harris&type=dataset&per_page=5",
    "https://dataverse.unc.edu/api/dataverses/harris",
    "https://dataverse.unc.edu/dataverse/harris",
    "https://dataverse.unc.edu/dataverse/harris?q=economy",
    "https://gss.norc.org/us/en/gss/get-the-data.html",
    "https://gss.norc.org/get-the-data/stata",
]
for u in TESTS:
    ok = allowed(u)
    log("\n== allowed?", u, ok)
    if not ok:
        continue
    try:
        r = get(u)
        log(r.status_code, r.headers.get("content-type"), len(r.text))
        log(r.text[:2500])
    except Exception as e:  # noqa: BLE001
        log("failed", repr(e)[:300])
