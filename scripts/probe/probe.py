"""Temporary probe: General Social Survey download links, file size and terms."""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "history"))
from common import SESSION, allowed, get, log  # noqa: E402


def text_of(html):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t)


r = get("https://gss.norc.org/us/en/gss/get-the-data/stata.html")
links = sorted(set(re.findall(r'href="([^"]+)"', r.text)))
zips = [h for h in links if re.search(r"(?i)\.zip|\.dta", h)]
for h in zips:
    log("link", h)
t = text_of(r.text)
i = t.find("STATA")
log("\nSTATA PAGE TEXT:", t[i:i + 1800])
for u in zips:
    full = u if u.startswith("http") else "https://gss.norc.org" + u
    try:
        h = SESSION.head(full, timeout=60, allow_redirects=True)
        log("HEAD", full, allowed(full), h.status_code, h.headers.get("content-length"), h.headers.get("last-modified"))
    except Exception as e:  # noqa: BLE001
        log("failed", full, repr(e)[:200])

r = get("https://gss.norc.org/us/en/gss/terms-and-conditions.html")
t = text_of(r.text)
i = t.find("Terms")
log("\nTERMS TEXT:", t[i:i + 6000])
