"""Temporary diagnostic: learn how the Michigan data-site downloads work."""
import re
from bs4 import BeautifulSoup
from common import get, log, SESSION

base = "https://data.sca.isr.umich.edu/data-archive/mine.php"
soup = BeautifulSoup(get(base).text, "lxml")
sel = soup.find("select", {"name": "table"})
for o in sel.find_all("option"):
    log("opt", o.get("value"), "|", o.get_text(" ", strip=True)[:110])

for fmt in ("Comma-Separated (CSV)",):
    for table, qorm, year in (("1", "M", "1950"), ("22", "Q", "1950"), ("all", "Q", "1950")):
        r = SESSION.post(base, data={"table": table, "year": year, "qorm": qorm, "order": "asc", "format": fmt},
                         headers={"Referer": base}, timeout=120)
        txt = r.content.decode("utf-8", "replace")
        log("\nPOST table=%s qorm=%s -> %s %s bytes=%d disp=%s" % (table, qorm, r.status_code,
            r.headers.get("content-type"), len(r.content), r.headers.get("content-disposition")))
        log(txt[:900].replace("\r", ""))

# the subset form, verbatim but compact
html = get("https://data.sca.isr.umich.edu/subset/subset.php").text
form = re.search(r"<form.*?</form>", html, re.S | re.I)
if form:
    f = re.sub(r"\s+", " ", form.group(0))
    f = re.sub(r"<(?!/?(form|input|label|select|option|h\d|b|strong)\b)[^>]*>", "", f)
    log("\nSUBSET FORM:", f[:5000])
scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S | re.I)
for sc in scripts:
    sc = re.sub(r"\s+", " ", sc)
    if "submit" in sc or "check" in sc:
        log("\nSCRIPT:", sc[:1500])
