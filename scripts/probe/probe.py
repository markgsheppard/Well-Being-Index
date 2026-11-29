"""Temporary probe: where is the General Social Survey cumulative file, and how big is it?"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "history"))
from common import SESSION, allowed, get, log  # noqa: E402

r = get("https://gss.norc.org/us/en/gss/get-the-data.html")
links = sorted(set(re.findall(r'href="([^"]+)"', r.text)))
for h in links:
    if re.search(r"(?i)stata|sas|spss|\.zip|\.dta|cumulative|citation|cite|faq|terms|get-the-data", h):
        log("link", h)
txt = re.sub(r"<script.*?</script>|<style.*?</style>", " ", r.text, flags=re.S)
txt = re.sub(r"<[^>]+>", " ", txt)
txt = re.sub(r"\s+", " ", txt)
i = txt.find("Get the Data")
log("\nTEXT:", txt[i:i + 3000])
for u in links:
    if u.endswith(".zip") and "stata" in u.lower():
        full = u if u.startswith("http") else "https://gss.norc.org" + u
        log("\nHEAD", full, allowed(full))
        try:
            h = SESSION.head(full, timeout=60, allow_redirects=True)
            log(h.status_code, h.headers.get("content-length"), h.headers.get("content-type"), h.headers.get("last-modified"))
        except Exception as e:  # noqa: BLE001
            log("failed", repr(e)[:200])
