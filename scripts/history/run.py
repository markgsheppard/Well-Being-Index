"""Reachability check for the candidate historical sources."""
import re
from bs4 import BeautifulSoup
from common import get, log, allowed

URLS = [
    "https://news.gallup.com/poll/1609/consumer-views-economy.aspx",
    "https://news.gallup.com/poll/1726/presidential-ratings-issues-approval.aspx",
    "https://news.gallup.com/poll/1675/most-important-problem.aspx",
    "https://news.gallup.com/poll/1621/personal-financial-situation.aspx",
    "https://news.gallup.com/poll/1669/general-mood-country.aspx",
    "https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/survey-of-professional-forecasters/anxious-index/anxious_index_chart.xlsx?sc_lang=en&hash=F37832E6C1773B9E856855A288F99934",
    "https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/survey-of-professional-forecasters/data-files/files/Mean_RECESS_Level.xlsx?sc_lang=en&hash=177B473A08F05FE5EF62292B36352526",
    "https://www.sca.isr.umich.edu/tables.html",
    "https://www.sca.isr.umich.edu/files/tbmics.csv",
    "https://www.sca.isr.umich.edu/files/tbmiccice.csv",
    "https://www.sca.isr.umich.edu/files/tbmpx1px5.csv",
    "https://data.sca.isr.umich.edu/tables.php",
    "https://data.sca.isr.umich.edu/subset/subset.php",
    "https://data.sca.isr.umich.edu/data-archive/mine.php",
    "https://williamslaro.github.io/mipdata.html",
    "https://comparativeagendas.s3.amazonaws.com/datasetfiles/Gallups_Most_Important_Problem.csv",
    "https://www.comparativeagendas.net/us",
    "https://www.realclearpolling.com/polls/approval/donald-trump/issues/economy",
    "https://www.realclearpolling.com/polls/approval/joe-biden/issues/economy",
    "https://www.realclearpolitics.com/epolls/other/president_obama_job_approval_economy-2820.html",
    "https://www.realclearpolitics.com/epolls/json/2820_historical.js",
    "https://fred.stlouisfed.org/data/UMCSENT.txt",
    "https://www.presidency.ucsb.edu/statistics/data/presidential-job-approval-all-data",
]

for u in URLS:
    log("\n==", u)
    try:
        ok = allowed(u)
        log("robots allows:", ok)
        if not ok:
            continue
        r = get(u, tries=1, timeout=40)
        ct = r.headers.get("content-type", "")
        log("status", r.status_code, "| type", ct, "| bytes", len(r.content), "| final", r.url[:120])
        if "html" in ct:
            soup = BeautifulSoup(r.text, "lxml")
            log("title:", (soup.title.string or "").strip()[:100] if soup.title else None)
            tables = soup.find_all("table")
            log("tables:", len(tables))
            for i, t in enumerate(tables[:40]):
                rows = t.find_all("tr")
                cap = t.find("caption")
                head = " | ".join(c.get_text(" ", strip=True)[:22] for c in (rows[0].find_all(["th", "td"]) if rows else []))[:150]
                log("  t%02d rows=%d cap=%r head=%s" % (i, len(rows), (cap.get_text(' ', strip=True)[:70] if cap else None), head))
            links = sorted({a.get("href") for a in soup.find_all("a", href=True)
                            if re.search(r"\.(csv|xlsx?|dta|zip)(\?|$)", a.get("href"), re.I)})
            log("data links:", len(links))
            for l in links[:60]:
                log("   ", l)
        else:
            log("head:", r.text[:300].replace("\n", " | ") if "text" in ct or "csv" in ct or "json" in ct or "javascript" in ct else r.content[:40])
    except Exception as e:  # noqa: BLE001
        log("FAILED:", str(e)[:300])
