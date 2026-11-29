"""Historical backfill, step 1: save source tables as plain CSV extracts.

Each extract keeps the numbers exactly as the source publishes them; cleaning
and combining happen in build_history.py so that every step can be re-run.
"""
import csv
import io
import json
import os
import re

import openpyxl
from bs4 import BeautifulSoup

from common import get, log, SESSION, allowed

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "data", "history", "raw")
os.makedirs(OUT, exist_ok=True)


def save_rows(name, rows, header=None):
    path = os.path.join(OUT, name)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if header:
            w.writerow(header)
        w.writerows(rows)
    log("  saved %-48s rows=%d" % (name, len(rows)))


def step(label, fn):
    log("\n##", label)
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        log("  FAILED:", str(e)[:400])


# ------------------------------------------------------------------ Gallup
GALLUP = {
    "https://news.gallup.com/poll/1609/consumer-views-economy.aspx": "economy",
    "https://news.gallup.com/poll/1726/presidential-ratings-issues-approval.aspx": "issues",
    "https://news.gallup.com/poll/1675/most-important-problem.aspx": "mip",
    "https://news.gallup.com/poll/1621/personal-financial-situation.aspx": "finances",
    "https://news.gallup.com/poll/1669/general-mood-country.aspx": "satisfaction",
    # monthly averages from Gallup's 2008-2017 daily tracking, which the topic page omits
    "https://news.gallup.com/poll/151088/Economic-Confidence-Index-Monthly.aspx": "eci_monthly",
}


def gallup():
    for url, tag in GALLUP.items():
        soup = BeautifulSoup(get(url).text, "lxml")
        for i, t in enumerate(soup.find_all("table")):
            cap = t.find("caption")
            cap = cap.get_text(" ", strip=True) if cap else "table%d" % i
            slug = re.sub(r"[^a-z0-9]+", "_", cap.split(">")[-1].lower()).strip("_")[:60]
            rows = [[c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                    for tr in t.find_all("tr")]
            rows = [r for r in rows if any(r)]
            save_rows("gallup_%s__%s.csv" % (tag, slug), rows)
            # footnotes and question wording sit just outside the table
            note = t.find_next_sibling()
            log("     note:", (note.get_text(" ", strip=True)[:200] if note else None))


# ------------------------------------------------------------------ Michigan
UMICH_FILES = ["tbmics", "tbmiccice", "tbmpx1px5", "tbqics", "tbqiccice", "tbqpx1px5",
               "tbyics", "tbyiccice", "tbypx1px5"]


def umich_files():
    for f in UMICH_FILES:
        r = get("https://www.sca.isr.umich.edu/files/%s.csv" % f)
        txt = r.content.decode("utf-8", "replace")
        with open(os.path.join(OUT, "umich_%s.csv" % f), "w", encoding="utf-8", newline="") as fh:
            fh.write(txt.replace("\r\n", "\n"))
        log("  saved umich_%s.csv lines=%d" % (f, txt.count("\n")))


def umich_forms():
    for url in ["https://data.sca.isr.umich.edu/subset/subset.php",
                "https://data.sca.isr.umich.edu/data-archive/mine.php",
                "https://data.sca.isr.umich.edu/tables.php"]:
        soup = BeautifulSoup(get(url).text, "lxml")
        log("  --", url)
        for form in soup.find_all("form"):
            log("   form action=%r method=%r" % (form.get("action"), form.get("method")))
            for el in form.find_all(["input", "select", "button"]):
                if el.name == "select":
                    opts = [(o.get("value"), o.get_text(strip=True)[:40]) for o in el.find_all("option")]
                    log("     select name=%r n=%d first=%s last=%s" % (el.get("name"), len(opts), opts[:4], opts[-2:]))
                else:
                    log("     %s name=%r type=%r value=%r id=%r" % (el.name, el.get("name"), el.get("type"),
                                                                  (el.get("value") or "")[:40], el.get("id")))
        hrefs = [a.get("href") for a in soup.find_all("a", href=True)]
        keep = [h for h in hrefs if re.search(r"(table|get-|csv|chart|data)", h, re.I)]
        log("   links:", len(hrefs), "matching:", len(keep))
        for h in keep[:70]:
            log("      ", h[:150])
        if url.endswith("subset.php"):
            labels = [l.get_text(" ", strip=True)[:70] for l in soup.find_all("label")]
            log("   labels:", len(labels))
            for l in labels[:160]:
                log("      ", l)


# ------------------------------------------------------------------ Philadelphia Fed
PHILLY = {
    "spf_anxious_index": "https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/survey-of-professional-forecasters/anxious-index/anxious_index_chart.xlsx?sc_lang=en&hash=F37832E6C1773B9E856855A288F99934",
    "spf_mean_recess": "https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/survey-of-professional-forecasters/data-files/files/Mean_RECESS_Level.xlsx?sc_lang=en&hash=177B473A08F05FE5EF62292B36352526",
}


def philly():
    for name, url in PHILLY.items():
        wb = openpyxl.load_workbook(io.BytesIO(get(url).content), data_only=True, read_only=True)
        for ws in wb.worksheets:
            rows = [[("" if c is None else c) for c in row] for row in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if any(str(c).strip() for c in r)]
            save_rows("%s__%s.csv" % (name, re.sub(r"[^a-z0-9]+", "_", ws.title.lower()).strip("_")), rows)


# ------------------------------------------------------------------ FRED
def fred():
    for sid in ["UMCSENT", "MICH", "UMCSENT1"]:
        soup = BeautifulSoup(get("https://fred.stlouisfed.org/data/%s.txt" % sid).text, "lxml")
        best = max(soup.find_all("table"), key=lambda t: len(t.find_all("tr")))
        rows = [[c.get_text(strip=True) for c in tr.find_all(["th", "td"])] for tr in best.find_all("tr")]
        save_rows("fred_%s.csv" % sid, [r for r in rows if len(r) == 2])


# ------------------------------------------------------------------ RealClearPolitics averages
RCP = {"obama": 2820, "trump1": 6182, "biden": 7321}


def rcp():
    for who, pid in RCP.items():
        if os.path.exists(os.path.join(OUT, "rcp_avg_%s_economy.csv" % who)):
            log("  %s: already saved (the series ended when the term did)" % who)
            continue
        url = "https://www.realclearpolitics.com/epolls/json/%d_historical.js" % pid
        try:
            txt = get(url, tries=1).text
        except Exception as e:  # noqa: BLE001
            log("  %s: %s" % (who, str(e)[:150]))
            continue
        js = json.loads(txt[txt.index("(") + 1: txt.rindex(")")])
        poll = js.get("poll", {})
        log("  %s keys=%s title=%r" % (who, list(poll.keys()), poll.get("title")))
        rows = []
        for d in poll.get("rcp_avg", []):
            vals = {c.get("name"): c.get("value") for c in d.get("candidate", [])}
            rows.append([d.get("date"), vals.get("Approve"), vals.get("Disapprove")])
        save_rows("rcp_avg_%s_economy.csv" % who, rows, ["date", "approve", "disapprove"])
        log("     first=%s last=%s" % (rows[-1] if rows else None, rows[0] if rows else None))


# ------------------------------------------------------------------ Policy Agendas (most important problem)
def agendas():
    for url in ["https://www.comparativeagendas.net/datasets_codebooks",
                "https://www.comparativeagendas.net/us"]:
        r = get(url)
        hits = sorted(set(re.findall(r"https?://[^\"'<> ]*(?:Gallup|Most_Important|MIP)[^\"'<> ]*", r.text, re.I)))
        log("  %s bytes=%d hits=%d" % (url, len(r.text), len(hits)))
        for h in hits[:40]:
            log("     ", h)
        files = sorted(set(re.findall(r"https?://comparativeagendas\.s3[^\"'<> ]+", r.text)))
        log("  s3 files:", len(files))
        for h in files[:15]:
            log("     ", h)



# ------------------------------------------------------------------ Michigan time-series archive
def umich_series():
    """All tables for all households, at each frequency, from the data archive form."""
    base = "https://data.sca.isr.umich.edu/data-archive/mine.php"
    for qorm, name, start in (("M", "month", 1978), ("Q", "quarter", 1960), ("Y", "year", 1960)):
        r = SESSION.post(base, data={"table": "all", "year": str(start), "qorm": qorm, "order": "asc",
                                     "format": "Comma-Separated (CSV)"},
                         headers={"Referer": base}, timeout=180)
        if r.status_code != 200 or "csv" not in r.headers.get("content-type", ""):
            raise RuntimeError("archive %s -> %s %s" % (qorm, r.status_code, r.headers.get("content-type")))
        lines = r.content.decode("utf-8", "replace").replace("\r", "").split("\n")
        rows = list(csv.reader([l for l in lines[1:] if l.strip()]))   # line 0 is the title
        head = rows[0]
        keep = [i for i, h in enumerate(head) if i < 2 or h.endswith("_all")]
        out = [[r_[i] if i < len(r_) else "" for i in keep] for r_ in rows]
        save_rows("umich_archive_%s.csv" % name, out)
        log("     columns kept: %d of %d; first=%s last=%s" % (len(keep), len(head), out[1][:3], out[-1][:3]))


# ------------------------------------------------------------------ Policy Agendas Project
def agendas_mip():
    if os.path.exists(os.path.join(OUT, "policy_agendas_gallup_mip.csv")):
        log("  already saved")
        return
    url = "https://minio.la.utexas.edu/compagendas/datasetfiles/US-Public-Gallups_Most_Important_Problem-21.3.csv"
    txt = get(url).content.decode("utf-8", "replace")
    with open(os.path.join(OUT, "policy_agendas_gallup_mip.csv"), "w", encoding="utf-8", newline="") as fh:
        fh.write(txt.replace("\r\n", "\n"))
    log("  saved policy_agendas_gallup_mip.csv lines=%d head=%s" % (txt.count("\n"), txt[:200].replace("\n", " | ")))


step("Gallup trend tables", gallup)
step("Michigan summary files", umich_files)
step("Philadelphia Fed recession probabilities", philly)
step("FRED table pages", fred)
step("RealClearPolitics economy-approval averages", rcp)
step("Michigan time-series archive", umich_series)
step("Policy Agendas most-important-problem file", agendas_mip)
