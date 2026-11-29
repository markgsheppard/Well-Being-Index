"""Step 1 of the sentiment data refresh: save source tables as plain CSV extracts.

Each extract keeps the numbers exactly as the source publishes them; cleaning
and combining happen in build_history.py so that every step can be re-run.
Sources that change monthly or less often are only re-read on Mondays (or when
their file is missing, or when FORCE=1 is set), to keep requests to a minimum.
"""
import csv
import datetime as dt
import io
import json
import os
import re

import openpyxl
from bs4 import BeautifulSoup

from common import get, log, SESSION

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "data", "history", "raw")
os.makedirs(OUT, exist_ok=True)
FORCE = os.environ.get("FORCE") == "1" or dt.datetime.utcnow().weekday() == 0
FAILED = []


def due(*names):
    """True when a slow-moving source should be read again."""
    return FORCE or not all(os.path.exists(os.path.join(OUT, n)) for n in names)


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
        FAILED.append(label)
        log("  FAILED (the previous copy is kept):", str(e)[:400])


# ------------------------------------------------------------------ Gallup
# page -> (tag, caption fragments of the tables to keep, read daily?)
GALLUP = {
    "https://news.gallup.com/poll/1609/consumer-views-economy.aspx":
        ("economy", ["Economic Confidence Index Graph", "Economy MIP Net Mentions Graph",
                     "Historical Current Economic Conditions Table", "Historical Economic Outlook Table"], True),
    "https://news.gallup.com/poll/1726/presidential-ratings-issues-approval.aspx":
        ("issues", ["Economy Foreign Affairs Table"], False),
    "https://news.gallup.com/poll/1621/personal-financial-situation.aspx":
        ("finances", ["Financial Situation Year Ago Table"], False),
    "https://news.gallup.com/poll/1669/general-mood-country.aspx":
        ("satisfaction", ["Satisfaction U.S. Table"], False),
    # monthly averages from the last year of Gallup's daily tracking
    "https://news.gallup.com/poll/151088/Economic-Confidence-Index-Monthly.aspx":
        ("eci_monthly", [""], False),
}


def gallup():
    for url, (tag, wanted, daily) in GALLUP.items():
        have = [f for f in os.listdir(OUT) if f.startswith("gallup_%s__" % tag)]
        if not daily and have and not FORCE:
            log("  %s: kept (re-read on Mondays)" % tag)
            continue
        soup = BeautifulSoup(get(url).text, "lxml")
        for i, t in enumerate(soup.find_all("table")):
            cap = t.find("caption")
            cap = cap.get_text(" ", strip=True) if cap else "table%d" % i
            if not any(w in cap for w in wanted):
                continue
            slug = re.sub(r"[^a-z0-9]+", "_", cap.split(">")[-1].lower()).strip("_")[:60]
            rows = [[c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                    for tr in t.find_all("tr")]
            rows = [r for r in rows if any(r)]
            if len(rows) < 5:
                raise RuntimeError("%s: table %r came back nearly empty" % (tag, cap))
            save_rows("gallup_%s__%s.csv" % (tag, slug), rows)


# ------------------------------------------------------------------ Michigan
UMICH_FILES = ["tbmics", "tbmiccice", "tbmpx1px5"]


def umich_files():
    for f in UMICH_FILES:
        r = get("https://www.sca.isr.umich.edu/files/%s.csv" % f)
        txt = r.content.decode("utf-8", "replace")
        if txt.count("\n") < 100 or "YYYY" not in txt[:60]:
            raise RuntimeError("%s did not look like the usual table" % f)
        with open(os.path.join(OUT, "umich_%s.csv" % f), "w", encoding="utf-8", newline="") as fh:
            fh.write(txt.replace("\r\n", "\n"))
        log("  saved umich_%s.csv lines=%d" % (f, txt.count("\n")))


# ------------------------------------------------------------------ Philadelphia Fed
PHILLY = {
    "spf_mean_recess": "https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/survey-of-professional-forecasters/data-files/files/Mean_RECESS_Level.xlsx?sc_lang=en&hash=177B473A08F05FE5EF62292B36352526",
}


def philly():
    if not due("spf_mean_recess__mean_level.csv"):
        log("  kept (re-read on Mondays)")
        return
    for name, url in PHILLY.items():
        wb = openpyxl.load_workbook(io.BytesIO(get(url).content), data_only=True, read_only=True)
        for ws in wb.worksheets:
            rows = [[("" if c is None else c) for c in row] for row in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if any(str(c).strip() for c in r)]
            save_rows("%s__%s.csv" % (name, re.sub(r"[^a-z0-9]+", "_", ws.title.lower()).strip("_")), rows)


# ------------------------------------------------------------------ Livingston Survey
LIVINGSTON = "https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/livingston-survey/historical-data/"
LIV_FILES = {"livingston_medians": ("medians.xlsx", "?sc_lang=en&hash=CD0870EE8D175A251D5321627B6040C7"),
             "livingston_growth": ("MedianGrowthRate.xlsx", "?sc_lang=en&hash=B2EA848F3A660081D8F427DE535C3C97")}


def livingston():
    """Economists' forecasts since 1946, published twice a year by the Philadelphia Fed."""
    have = [f for f in os.listdir(OUT) if f.startswith("livingston_")]
    if have and not FORCE:
        log("  kept (re-read on Mondays)")
        return
    for name, (fname, query) in LIV_FILES.items():
        try:
            content = get(LIVINGSTON + fname, tries=1).content
        except Exception:  # noqa: BLE001
            content = get(LIVINGSTON + fname + query).content
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        log("  %s sheets: %s" % (fname, [ws.title for ws in wb.worksheets]))
        for ws in wb.worksheets:
            rows = [[("" if c is None else c) for c in row] for row in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if any(str(c).strip() for c in r)]
            if not rows:
                continue
            save_rows("%s__%s.csv" % (name, re.sub(r"[^a-z0-9]+", "_", ws.title.lower()).strip("_")), rows)
            log("     head: %s" % rows[:3])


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


# ------------------------------------------------------------------ Michigan time-series archive
# all-household columns for the questions used here or likely to be useful
UMICH_KEEP = re.compile(r"^(ics_all|icc_all|ice_all|(pago|pexp|bago|bexp|bus12|bus5|umex|govt|rinc|ratex)_[a-z]+_all|"
                        r"news_[fur]_all|px[15]_(mean|med)_all|(dur|veh|hom)_r_all)$")


def umich_series():
    """All tables for all households, at each frequency, from the data archive form."""
    if not due("umich_archive_month.csv", "umich_archive_quarter.csv"):
        log("  kept (re-read on Mondays)")
        return
    base = "https://data.sca.isr.umich.edu/data-archive/mine.php"
    for qorm, name, start in (("M", "month", 1978), ("Q", "quarter", 1960)):
        r = SESSION.post(base, data={"table": "all", "year": str(start), "qorm": qorm, "order": "asc",
                                     "format": "Comma-Separated (CSV)"},
                         headers={"Referer": base}, timeout=180)
        if r.status_code != 200 or "csv" not in r.headers.get("content-type", ""):
            raise RuntimeError("archive %s -> %s %s" % (qorm, r.status_code, r.headers.get("content-type")))
        lines = r.content.decode("utf-8", "replace").replace("\r", "").split("\n")
        rows = list(csv.reader([l for l in lines[1:] if l.strip()]))   # line 0 is the title
        head = rows[0]
        keep = [i for i, h in enumerate(head) if i < 2 or UMICH_KEEP.match(h)]
        out = [[r_[i] if i < len(r_) else "" for i in keep] for r_ in rows]
        save_rows("umich_archive_%s.csv" % name, out)
        log("     columns kept: %d of %d; first=%s last=%s" % (len(keep), len(head), out[1][:3], out[-1][:3]))


# ------------------------------------------------------------------ Most Important Problem Dataset
def mipd():
    """Survey-level aggregate file of the MIPD (Heffington, Park & Williams 2019; Yildirim & Williams 2024)."""
    name = "mipd_v2_survey_economy.csv"
    if os.path.exists(os.path.join(OUT, name)):
        log("  already saved (the dataset ends in 2018)")
        return
    url = "https://raw.githubusercontent.com/williamslaro/williamslaro.github.io/main/files/MIPDV2-All-Survey.csv"
    rows = list(csv.DictReader(io.StringIO(get(url).content.decode("utf-8", "replace"))))
    out = []
    for r in rows:
        econ = sum(float(r[k] or 0) for k in r if k.startswith("mipde"))
        out.append([r["studyid"], r["fw_start"], r["fw_end"], r["sample"], r["mipid"], r["respondents"],
                    "%.4f" % float(r["mipd1"]), "%.4f" % float(r["cap1"]), "%.4f" % econ])
    save_rows(name, out, ["studyid", "fw_start", "fw_end", "sample", "mipid", "respondents",
                          "economy_general", "cap_macroeconomics", "economic_categories"])


step("Gallup trend tables", gallup)
step("Michigan summary files", umich_files)
step("Michigan table archive", umich_series)
step("Philadelphia Fed recession probabilities", philly)
step("Philadelphia Fed Livingston Survey", livingston)
step("RealClearPolitics economy-approval averages", rcp)
step("Most Important Problem Dataset", mipd)
log("\nDone. Sources that could not be read this time:", FAILED or "none")
