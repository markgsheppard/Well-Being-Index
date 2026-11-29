#!/usr/bin/env python3
"""Build data/sentiment.json for sentiment.html.

Step 3 of the daily refresh. Combines long-running surveys and polls (tidy
series in data/history/series, written by scripts/history/), a hand-kept list
of current polls (data/polls.csv) and live recession contracts from Kalshi and
Polymarket into one composite index. Standard library only:

    python scripts/update_sentiment.py

If a live source cannot be reached, the last saved copy of it is reused and a
note is written into the output file.
"""
import csv
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "sentiment.json")
POLLS_CSV = os.path.join(ROOT, "data", "polls.csv")
MANUAL_CSV = os.path.join(ROOT, "data", "manual_series.csv")
SERIES_DIR = os.path.join(ROOT, "data", "history", "series")
COVERAGE_CSV = os.path.join(ROOT, "data", "history", "coverage_by_year.csv")

# ----------------------------------------------------------------- settings
BASELINE_START = date(1978, 1, 1)   # 100 = the average since this date; 10 points = one standard deviation
DISPLAY_START = date(1952, 11, 15)  # first Michigan reading; the index starts here
DAILY_FROM = date(2025, 1, 1)       # daily points from here; monthly before, to keep the file small
TREND_DAYS = 14                     # trailing moving average on the composite
MARKET_SMOOTH_DAYS = 7              # trailing average on prediction-market odds
RAMP_DAYS = 180                     # a source joining the index is phased in over this many days
POLL_SMOOTH_DAYS = 7                # how fast the poll average forgets when polls are frequent: a week or two
POLL_FRESH = 45                     # the poll average counts in full within this many days of a poll
POLL_REACH = 200                    # and not at all beyond this many
HOUSE_MIN_POLLS = 8                 # polls needed before a pollster's usual lean is corrected
MARKET_FRESH = 7                    # a market price counts in full for this many days without a trade
MARKET_STALE = 30                   # and drops out at this age

# Presidential terms. A poll about one president says nothing about the next,
# so the approval average starts afresh at each of these dates. Add a line at
# each inauguration.
TERMS = [(date(2001, 1, 20), "George W. Bush"), (date(2009, 1, 20), "Barack Obama"),
         (date(2017, 1, 20), "Donald Trump"), (date(2021, 1, 20), "Joe Biden"),
         (date(2025, 1, 20), "Donald Trump")]

GROUPS = {"surveys": "Consumer surveys",
          "approval": "Economic approval",
          "recession": "Recession expectations"}

# weight:    3 for the two headline confidence indexes, 2 for other measures of
#            public opinion, 1 for forecasters, prediction markets and the General
#            Social Survey (which reports only every year or two).
# direction: +1 when a higher number means better sentiment, -1 when worse.
# anchor:    True for sources with a full record since 1978. These define the
#            scale; every other source is matched to them where they overlap.
# max_gap:   readings up to this many days apart are joined by a straight line.
# fresh:     the newest reading counts in full for this many days ...
# stale:     ... and then fades, dropping out at this age.
SOURCES = [
    {"id": "umich_sentiment", "file": "umich_ics.csv", "group": "surveys", "weight": 3, "direction": 1,
     "anchor": True, "max_gap": 200, "fresh": 75, "stale": 150, "ramp": False, "unit": "index",
     "label": "Michigan Consumer Sentiment", "short": "Michigan sentiment",
     "source": "University of Michigan Surveys of Consumers",
     "source_url": "https://www.sca.isr.umich.edu/tables.html",
     "note": "Index, 1966 = 100. Two or three readings a year until 1959, quarterly to 1977, monthly since."},
    {"id": "gallup_eci", "file": "gallup_eci.csv", "group": "surveys", "weight": 3, "direction": 1,
     "anchor": False, "max_gap": 400, "fresh": 75, "stale": 150, "unit": "index",
     "label": "Gallup Economic Confidence Index", "short": "Gallup confidence",
     "source": "Gallup", "source_url": "https://news.gallup.com/poll/1609/consumer-views-economy.aspx",
     "note": "Scale from -100 to +100, worked out from Gallup's ratings of current conditions and the "
             "outlook. No readings from 1993 to 1995. Monthly averages from Gallup's daily tracking, "
             "2008 to 2017, are raised 9 points to match its stand-alone polls."},
    {"id": "gallup_finances", "file": "gallup_finances.csv", "group": "surveys", "weight": 2, "direction": 1,
     "anchor": False, "max_gap": 600, "fresh": 200, "stale": 400, "unit": "points",
     "label": "Better Off Than a Year Ago, Net", "short": "Finances, past year",
     "source": "Gallup", "source_url": "https://news.gallup.com/poll/1621/personal-financial-situation.aspx",
     "note": "Share saying they are financially better off than a year ago minus the share worse off. "
             "Asked about once a year."},
    {"id": "gss_finances", "file": "gss_finances.csv", "group": "surveys", "weight": 1, "direction": 1,
     "anchor": False, "max_gap": 915, "fresh": 200, "stale": 400, "unit": "points",
     "label": "Finances Getting Better, Net", "short": "Finances, past few years",
     "source": "NORC General Social Survey", "source_url": "https://gss.norc.org/",
     "note": "Share saying their financial situation has been getting better over the last few years "
             "minus the share saying worse. Asked once a year from 1972, every other year since 1994."},
    {"id": "umich_inflation_exp", "file": "umich_px1.csv", "group": "surveys", "weight": 2, "direction": -1,
     "anchor": True, "max_gap": 200, "fresh": 75, "stale": 150, "unit": "percent",
     "label": "Expected Inflation, Next 12 Months", "short": "Expected inflation",
     "source": "University of Michigan Surveys of Consumers",
     "source_url": "https://www.sca.isr.umich.edu/tables.html",
     "note": "Median expected price change; counted as negative for sentiment. Before 1978 the survey "
             "published only the mean, restated here on the median's scale."},
    {"id": "mip_economy", "file": "mip_economy.csv", "group": "surveys", "weight": 2, "direction": -1,
     "anchor": True, "max_gap": 560, "fresh": 75, "stale": 150, "unit": "percent",
     "label": "Economy Named the Most Important Problem", "short": "Economy as top problem",
     "source": "Gallup; Most Important Problem Dataset",
     "source_url": "https://news.gallup.com/poll/1675/most-important-problem.aspx",
     "note": "Share naming an economic issue as the country's most important problem; counted as negative. "
             "Before 2001 it comes from the Most Important Problem Dataset, restated on Gallup's scale."},
    {"id": "umich_govt", "file": "umich_govt.csv", "group": "approval", "weight": 2, "direction": 1,
     "anchor": True, "max_gap": 200, "fresh": 75, "stale": 150, "unit": "index",
     "label": "Rating of Government Economic Policy", "short": "Government economic policy",
     "source": "University of Michigan Surveys of Consumers",
     "source_url": "https://data.sca.isr.umich.edu/tables.php",
     "note": "Share saying the government is doing a good job on economic policy minus the share "
             "saying a poor job, plus 100."},
    {"id": "econ_approval", "kind": "approval", "group": "approval", "weight": 2, "direction": 1,
     "anchor": False, "unit": "points",
     "label": "Net Approval of the President on the Economy", "short": "Economy approval polls",
     "source": "Gallup, AP-NORC, Quinnipiac and other polls; RealClearPolitics averages",
     "source_url": "https://news.gallup.com/poll/1726/presidential-ratings-issues-approval.aspx",
     "note": "Approve minus disapprove, for the president in office. The line is RealClearPolitics' published "
             "average for 2012 to January 2025 and an average of individual polls otherwise, corrected for "
             "each pollster's usual lean, so it need not run through the middle of the dots."},
    {"id": "umich_unemployment_exp", "file": "umich_umex.csv", "group": "recession", "weight": 2,
     "direction": -1, "anchor": True, "max_gap": 200, "fresh": 75, "stale": 150, "unit": "points",
     "label": "Expecting More Unemployment, Net", "short": "Unemployment expectations",
     "source": "University of Michigan Surveys of Consumers",
     "source_url": "https://data.sca.isr.umich.edu/tables.php",
     "note": "Share expecting more unemployment in the year ahead minus the share expecting less; "
             "counted as negative."},
    {"id": "spf_anxious", "file": "spf_anxious.csv", "group": "recession", "weight": 1, "direction": -1,
     "anchor": True, "max_gap": 200, "fresh": 110, "stale": 200, "unit": "percent",
     "label": "Forecasters' Odds of a Downturn Next Quarter", "short": "Forecaster recession odds",
     "source": "Federal Reserve Bank of Philadelphia, Survey of Professional Forecasters",
     "source_url": "https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/anxious-index",
     "note": "The 'anxious index': the average probability forecasters give to a fall in real GDP in "
             "the quarter after the survey; counted as negative."},
]
MARKET_WEIGHT = 1
# A series added by hand in data/manual_series.csv joins the index when it is listed here.
MANUAL_SOURCES = {
    "conference_board_cci": {"group": "surveys", "weight": 3, "direction": 1, "anchor": False,
                             "max_gap": 200, "fresh": 75, "stale": 150, "unit": "index",
                             "label": "Conference Board Consumer Confidence", "short": "Conference Board",
                             "source": "The Conference Board", "source_url": "",
                             "note": "Index, 1985 = 100. Entered by hand."},
}

KALSHI_API = "https://api.elections.kalshi.com/trade-api/v2"
KALSHI_SERIES = ["KXRECSSNBER"]
POLY_GAMMA = "https://gamma-api.polymarket.com"
POLY_CLOB = "https://clob.polymarket.com"
POLY_SLUGS = ["us-recession-by-end-of-2026",
              "us-recession-by-end-of-2027-20260807185409760"]
POLY_PATTERN = re.compile(r"^US recession (?:in|by end of) (\d{4})\?$", re.I)

TODAY = datetime.now(timezone.utc).date()
WARNINGS = []


def warn(msg):
    print("WARNING:", msg, file=sys.stderr)
    WARNINGS.append(msg)


# ----------------------------------------------------------------- helpers
def http_get(url, params=None, tries=3, timeout=40):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (compatible; well-being-index/1.0)",
                "Accept": "application/json, text/csv, */*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError("%s -> %s" % (url.split("?")[0], last))


def get_json(url, params=None):
    return json.loads(http_get(url, params))


def d2s(d):
    return d.isoformat()


def s2d(s):
    return date.fromisoformat(str(s)[:10])


def daterange(a, b):
    while a <= b:
        yield a
        a += timedelta(days=1)


def mean(xs):
    return sum(xs) / len(xs)


def stdev(xs):
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def months_between(a, b):
    return max((b - a).days, 0) / 30.4375


def to_prob(v):
    """Kalshi prices arrive as dollars ('0.2300') or cents (23)."""
    if v is None or v == "":
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v / 100.0 if v > 1 else v


def pick(d, name):
    if not isinstance(d, dict):
        return None
    for k in (name + "_dollars", name):
        p = to_prob(d.get(k))
        if p is not None:
            return p
    return None


# ----------------------------------------------------------------- Kalshi
def fetch_kalshi():
    """Returns a list of contracts: {year, ticker, title, open, history[[d,p]]}."""
    contracts = []
    for series in KALSHI_SERIES:
        js = get_json(KALSHI_API + "/events",
                      {"series_ticker": series, "with_nested_markets": "true", "limit": 50})
        for ev in js.get("events", []):
            for m in ev.get("markets") or []:
                tk = m.get("ticker", "")
                mm = re.search(r"-(\d{2})$", tk)
                if not mm:
                    continue
                year = 2000 + int(mm.group(1))
                if year < BASELINE_START.year:
                    continue
                opened = s2d(m.get("open_time") or d2s(BASELINE_START))
                hist = {}
                start = max(opened, BASELINE_START - timedelta(days=30))
                try:
                    cs = get_json("%s/series/%s/markets/%s/candlesticks" % (KALSHI_API, series, tk),
                                  {"start_ts": int(datetime(start.year, start.month, start.day,
                                                            tzinfo=timezone.utc).timestamp()),
                                   "end_ts": int(time.time()), "period_interval": 1440})
                    for c in cs.get("candlesticks", []):
                        ts = c.get("end_period_ts")
                        if ts is None:
                            continue
                        day = datetime.fromtimestamp(ts - 1, timezone.utc).date()
                        bid, ask = pick(c.get("yes_bid"), "close"), pick(c.get("yes_ask"), "close")
                        p = None
                        if bid is not None and ask is not None and 0 < ask - bid <= 0.10:
                            p = (bid + ask) / 2
                        if p is None:
                            p = pick(c.get("price"), "close")
                        if p is None and bid is not None and ask is not None:
                            p = (bid + ask) / 2
                        if p is not None:
                            hist[day] = p
                except Exception as e:  # noqa: BLE001
                    warn("Kalshi history for %s unavailable: %s" % (tk, e))
                if m.get("status") in ("active", "open"):
                    bid, ask = pick(m, "yes_bid"), pick(m, "yes_ask")
                    p = (bid + ask) / 2 if bid is not None and ask is not None and ask - bid <= 0.10 \
                        else pick(m, "last_price")
                    if p is not None:
                        hist[TODAY] = p
                if hist:
                    contracts.append({
                        "year": year, "ticker": tk, "title": m.get("title") or ev.get("title"),
                        "open": d2s(min(hist)), "kind": "in_year",
                        "url": "https://kalshi.com/markets/%s" % series.lower(),
                        "history": [[d2s(d), round(hist[d], 4)] for d in sorted(hist)]})
    if not contracts:
        raise RuntimeError("no Kalshi recession contracts found")
    return contracts


# ----------------------------------------------------------------- Polymarket
def fetch_polymarket():
    markets = {}
    for slug in POLY_SLUGS:
        try:
            for m in get_json(POLY_GAMMA + "/markets", {"slug": slug}):
                markets[m.get("slug")] = m
        except Exception as e:  # noqa: BLE001
            warn("Polymarket market %s unavailable: %s" % (slug, e))
    try:
        js = get_json(POLY_GAMMA + "/public-search",
                      {"q": "US recession by end of", "limit_per_type": 20})
        for ev in js.get("events", []) or []:
            for m in ev.get("markets") or []:
                markets.setdefault(m.get("slug"), m)
    except Exception as e:  # noqa: BLE001
        print("Polymarket search skipped: %s" % e, file=sys.stderr)

    contracts = []
    for slug, m in markets.items():
        mm = POLY_PATTERN.match((m.get("question") or "").strip())
        if not mm:
            continue
        year = int(mm.group(1))
        if year < BASELINE_START.year:
            continue
        try:
            tokens = m.get("clobTokenIds")
            tokens = json.loads(tokens) if isinstance(tokens, str) else tokens
            js = get_json(POLY_CLOB + "/prices-history",
                          {"market": tokens[0], "interval": "max", "fidelity": 1440})
            hist = {}
            for pt in js.get("history", []):
                hist[datetime.fromtimestamp(pt["t"], timezone.utc).date()] = float(pt["p"])
            if not m.get("closed"):
                prices = m.get("outcomePrices")
                prices = json.loads(prices) if isinstance(prices, str) else prices
                if prices:
                    hist[TODAY] = float(prices[0])
            if hist:
                contracts.append({
                    "year": year, "ticker": slug, "title": m.get("question"),
                    "open": d2s(min(hist)), "kind": "by_end",
                    "url": "https://polymarket.com/event/%s" % slug,
                    "history": [[d2s(d), round(hist[d], 4)] for d in sorted(hist)]})
        except Exception as e:  # noqa: BLE001
            warn("Polymarket history for %s unavailable: %s" % (slug, e))
    if not contracts:
        raise RuntimeError("no Polymarket recession contracts found")
    return contracts


def implied_12m(contracts):
    """Blend year-specific contracts into one annualized recession probability.

    A 'recession in 2027' contract covers a shrinking window as 2027 goes on, so
    its price falls for mechanical reasons. Each contract's price is restated as
    a constant-hazard annual probability, 1 - (1 - p) ** (12 / months_left), and
    contracts are cross-faded: full weight with nine or more months of exposure
    left, fading to zero at three months, so the series does not jump when one
    contract hands over to the next. Returns the series, the main contract in
    use each day, and the age in days of the newest price behind each value.
    """
    series, used, age = {}, {}, {}
    hists = [(c, {s2d(d): p for d, p in c["history"]}) for c in contracts]
    first = min(min(h) for _, h in hists)
    last_seen = {}
    for day in daterange(max(first, BASELINE_START - timedelta(days=30)), TODAY):
        options = []
        for c, h in hists:
            if day in h:
                last_seen[c["ticker"]] = (day, h[day])
            seen = last_seen.get(c["ticker"])
            if not seen or (day - seen[0]).days >= MARKET_STALE:
                continue
            end = date(c["year"], 12, 31)
            start = max(day, date(c["year"], 1, 1)) if c["kind"] == "in_year" else day
            m_left = months_between(start, end)
            if m_left < 1:
                continue
            p = min(max(seen[1], 0.001), 0.999)
            annual = 1 - (1 - p) ** (12.0 / m_left)
            weight = min(max((m_left - 3.0) / 6.0, 0.0), 1.0)
            options.append((weight, m_left, annual, c, (day - seen[0]).days))
        if not options:
            continue
        if sum(o[0] for o in options) <= 0:
            best = max(options, key=lambda o: o[1])
            options = [(1.0,) + best[1:]]
        wsum = sum(o[0] for o in options)
        series[day] = sum(o[0] * o[2] for o in options) / wsum
        used[day] = max(options, key=lambda o: o[0])[3]["ticker"]
        age[day] = min(o[4] for o in options if o[0] > 0)
    return series, used, age


# ----------------------------------------------------------------- series from files
def read_series(name, value_col="value"):
    """Readings from data/history/series as (date, value), oldest first."""
    path = os.path.join(SERIES_DIR, name)
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                out.append((s2d(r["date"]), float(r[value_col])))
            except (KeyError, ValueError):
                continue
    out.sort()
    return out


def monthly_means(points):
    """Average readings that fall in the same calendar month."""
    buckets = {}
    for d, v in points:
        buckets.setdefault((d.year, d.month), []).append((d, v))
    out = []
    for key in sorted(buckets):
        ds = [d.toordinal() for d, _ in buckets[key]]
        out.append((date.fromordinal(int(round(mean(ds)))), mean([v for _, v in buckets[key]])))
    return out


def daily_path(points, max_gap, fresh, stale, ramp=True):
    """A value and a weight share for every day a source has something to say.

    Readings up to max_gap days apart are joined by a straight line. A reading
    with nothing after it is held: it counts in full for `fresh` days and then
    fades, dropping out at `stale` days. A source that starts, or returns after
    dropping out, is phased in over RAMP_DAYS.
    """
    values, share = {}, {}
    run_start = None                        # first reading of the current unbroken run
    for i, (d, v) in enumerate(points):
        if run_start is None:
            run_start = d
        nxt = points[i + 1] if i + 1 < len(points) else None
        if nxt and (nxt[0] - d).days <= max_gap:
            gap = (nxt[0] - d).days
            for k in range(gap):
                day = d + timedelta(days=k)
                values[day] = v + (nxt[1] - v) * k / float(gap)
                share[day] = 1.0
            continue
        end = min(d + timedelta(days=stale - 1), TODAY)
        if nxt:
            end = min(end, nxt[0] - timedelta(days=1))
        for day in daterange(d, end):
            age = (day - d).days
            values[day] = v
            share[day] = 1.0 if age <= fresh else max(0.0, (stale - age) / float(stale - fresh))
        if ramp and RAMP_DAYS:              # the run is over: phase in its first days
            for k in range(RAMP_DAYS):
                day = run_start + timedelta(days=k)
                if day > end:
                    break
                share[day] *= (k + 1) / float(RAMP_DAYS)
        run_start = None
    return values, share


def ramp_daily(days):
    """Weight shares for a daily series: phased in at the start of each unbroken run."""
    share, run = {}, 0
    prev = None
    for day in sorted(days):
        run = run + 1 if prev is not None and (day - prev).days == 1 else 1
        share[day] = min(1.0, run / float(RAMP_DAYS)) if RAMP_DAYS else 1.0
        prev = day
    return share


def read_manual():
    series = {}
    if not os.path.exists(MANUAL_CSV):
        return series
    with open(MANUAL_CSV, newline="", encoding="utf-8") as f:
        for i, r in enumerate(csv.DictReader(f), start=2):
            try:
                if not (r.get("series") or "").strip():
                    continue
                series.setdefault(r["series"].strip(), []).append((s2d(r["date"].strip()), float(r["value"])))
            except Exception as e:  # noqa: BLE001
                warn("manual_series.csv line %d skipped: %s" % (i, e))
    for v in series.values():
        v.sort()
    return series


# ----------------------------------------------------------------- economy approval
def term_of(day):
    """Which presidency a day falls in (an index into TERMS, or -1 before the first)."""
    n = -1
    for i, (start, _) in enumerate(TERMS):
        if day >= start:
            n = i
    return n


def read_polls():
    """Individual polls: the historical file plus the hand-kept current list."""
    polls = []
    for path, hand in ((os.path.join(SERIES_DIR, "econ_approval_polls.csv"), False), (POLLS_CSV, True)):
        if not os.path.exists(path):
            continue
        with open(path, newline="", encoding="utf-8") as f:
            for i, r in enumerate(csv.DictReader(f), start=2):
                try:
                    if not (r.get("pollster") or "").strip():
                        continue
                    n = (r.get("sample_size") or "").replace(",", "").strip()
                    polls.append({
                        "pollster": r["pollster"].strip(),
                        "start": d2s(s2d(r["start_date"].strip())),
                        "end": d2s(s2d(r["end_date"].strip())),
                        "n": int(float(n)) if n else None,
                        "pop": (r.get("population") or "").strip().upper(),
                        "approve": float(r["approve"]), "disapprove": float(r["disapprove"]),
                        "source": (r.get("source") or "").strip()})
                except Exception as e:  # noqa: BLE001
                    if hand:
                        warn("polls.csv line %d skipped: %s" % (i, e))
    for p in polls:
        t = term_of(s2d(p["end"]))
        p["president"] = TERMS[t][1] if t >= 0 else ""
    polls.sort(key=lambda p: (p["end"], p["pollster"]))
    return polls


def read_rcp():
    path = os.path.join(SERIES_DIR, "econ_approval_rcp.csv")
    out = {}
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                try:
                    out[s2d(r["date"])] = (float(r["approve"]), float(r["disapprove"]))
                except (KeyError, ValueError):
                    continue
    return out


def house_effects(polls, published):
    """How far each pollster usually sits from the published multi-pollster average.

    Worked out separately for each president, from that pollster's polls taken
    on days when a published average exists. Returned as the average gap in
    approve and in disapprove; a pollster with too few such polls gets none.
    """
    gaps = {}
    for p in polls:
        d = s2d(p["end"])
        t = term_of(d)
        if d in published and t >= 0:
            a, dis = published[d]
            gaps.setdefault((p["pollster"], TERMS[t][1]), []).append((p["approve"] - a, p["disapprove"] - dis))
    return {k: {"approve": round(mean([g[0] for g in v]), 2), "disapprove": round(mean([g[1] for g in v]), 2),
                "polls": len(v)}
            for k, v in gaps.items() if len(v) >= HOUSE_MIN_POLLS}


def smooth_polls(n_days, obs):
    """A smooth line through polls, from a random walk observed with noise.

    obs maps a day number to a list of (value, noise) pairs. Where polls are
    frequent each day's value is an average of nearby polls with weights that
    fade over about POLL_SMOOTH_DAYS; where they are far apart the line runs
    straight from one to the next. Standard Kalman filter and smoother.
    """
    xf, pf, xp, pp = [0.0] * n_days, [0.0] * n_days, [0.0] * n_days, [0.0] * n_days
    x, p = 0.0, 1e9
    for t in range(n_days):
        if t:
            p += 1.0                        # one day of drift
        xp[t], pp[t] = x, p
        for y, r in obs.get(t, ()):
            k = p / (p + r)
            x += k * (y - x)
            p *= (1 - k)
        xf[t], pf[t] = x, p
    xs = xf[:]
    for t in range(n_days - 2, -1, -1):
        c = pf[t] / pp[t + 1]
        xs[t] = xf[t] + c * (xs[t + 1] - xp[t + 1])
    return xs


def approval_average(polls, published):
    """Daily approve and disapprove on the economy, with a weight share for each day.

    Where a published multi-pollster average exists it is used as is. Elsewhere
    the average is a smooth line through the polls about the president then in
    office, after correcting each pollster for its usual gap from the published
    average. Larger samples count for more, and a pollster with several polls
    close together counts for less each time. The further a day is from the
    nearest poll, the less it counts in the index.

    Returns (rows, house effects). Each row carries the rating of the president
    in office and, as "index", the value the composite uses: for RAMP_DAYS after
    an inauguration that is a blend running from the outgoing president's last
    rating to the new president's, so the index does not jump when the name on
    the question changes.
    """
    effects = house_effects(polls, published)
    out, prev_last = [], None
    for ti, (t0, who) in enumerate(TERMS):
        t1 = min(TERMS[ti + 1][0] - timedelta(days=1), TODAY) if ti + 1 < len(TERMS) else TODAY
        mine = [p for p in polls if t0 <= s2d(p["end"]) <= t1]
        pub = sorted(d for d in published if t0 <= d <= t1)
        if not mine and not pub:
            prev_last = None
            continue
        marks = sorted({s2d(p["end"]) for p in mine} | set(pub))     # days with fresh information
        line_a = line_d = None
        if mine:
            n_days = (t1 - t0).days + 1
            obs_a, obs_d = {}, {}
            ends = [s2d(p["end"]) for p in mine]
            for p, d in zip(mine, ends):
                same = sum(1 for q, e in zip(mine, ends) if q["pollster"] == p["pollster"] and abs((e - d).days) <= 15)
                size = min(max(p["n"] or 600, 100), 3000)
                noise = POLL_SMOOTH_DAYS ** 2 * (0.5 + 0.5 * 600.0 / size) * math.sqrt(same)
                h = effects.get((p["pollster"], who), {"approve": 0.0, "disapprove": 0.0})
                obs_a.setdefault((d - t0).days, []).append((p["approve"] - h["approve"], noise))
                obs_d.setdefault((d - t0).days, []).append((p["disapprove"] - h["disapprove"], noise))
            line_a, line_d = smooth_polls(n_days, obs_a), smooth_polls(n_days, obs_d)
        j, rows = 0, []
        for day in daterange(t0, t1):
            while j + 1 < len(marks) and abs((marks[j + 1] - day).days) <= abs((marks[j] - day).days):
                j += 1
            nearest = abs((marks[j] - day).days)
            if nearest > POLL_REACH:
                continue
            if day in published:
                a, dis = published[day]
            elif pub and day > pub[-1] and not any(s2d(p["end"]) > pub[-1] for p in mine):
                a, dis = published[pub[-1]]                       # nothing newer than the last published value
            elif line_a is not None:
                a, dis = line_a[(day - t0).days], line_d[(day - t0).days]
            else:
                continue
            share = 1.0 if nearest <= POLL_FRESH else (POLL_REACH - nearest) / float(POLL_REACH - POLL_FRESH)
            rows.append({"d": d2s(day), "approve": round(a, 2), "disapprove": round(dis, 2),
                         "net": round(a - dis, 2), "index": round(a - dis, 2), "share": round(share, 3)})
        # hand-over from the previous president
        handed = prev_last is not None and s2d(prev_last["d"]) == t0 - timedelta(days=1)
        have = {s2d(r["d"]): r for r in rows}
        if RAMP_DAYS:
            for k in range(RAMP_DAYS):
                day = t0 + timedelta(days=k)
                if day > t1:
                    break
                f = (k + 1) / float(RAMP_DAYS)
                r = have.get(day)
                if handed and r:
                    r["index"] = round((1 - f) * prev_last["net"] + f * r["net"], 2)
                    r["share"] = round((1 - f) * prev_last["share"] + f * r["share"], 3)
                elif r:
                    r["share"] = round(f * r["share"], 3)
        out.extend(rows)
        last_day = t1 if t1 < TODAY else None
        prev_last = have.get(last_day) if last_day else None
    return out, effects


# ----------------------------------------------------------------- composite
def trailing_mean(series, days):
    out = {}
    for day in series:
        vals = [series[day - timedelta(days=k)] for k in range(days)
                if (day - timedelta(days=k)) in series]
        out[day] = mean(vals)
    return out


def weighted(zmaps, comps, ids, floor=0.0):
    """Weighted average of the standardized sources available on each day."""
    num, den = {}, {}
    for cid in ids:
        w0 = float(comps[cid]["weight"])
        share = comps[cid]["share"]
        for d, z in zmaps[cid].items():
            w = w0 * share.get(d, 0.0)
            if w <= 0:
                continue
            num[d] = num.get(d, 0.0) + w * z
            den[d] = den.get(d, 0.0) + w
    return {d: num[d] / den[d] for d in num if den[d] > floor}


def standardize(comps):
    """Put every source on one scale.

    Sources with a full record since 1978 are measured against their own average
    and spread over that period. Every other source is matched to those anchors
    over the days where both exist: it is given the level the anchors showed
    then and the spread a typical anchor showed then, so that a source which
    only exists in good or bad years does not drag the index up or down.
    """
    window = list(daterange(BASELINE_START, TODAY))
    zmaps = {}
    anchors = [cid for cid, c in comps.items() if c["anchor"]]
    for cid in anchors:
        c = comps[cid]
        vals = [c["daily"][d] for d in window if d in c["daily"]]
        if len(vals) < 0.8 * len(window) or stdev(vals) == 0:
            warn("%s has too little history to anchor the index; it is matched to the others instead."
                 % c["label"])
            c["anchor"] = False
            continue
        m, s = mean(vals), stdev(vals)
        c["scale"] = {"mean": round(m, 3), "sd": round(s, 3)}
        zmaps[cid] = {d: c["direction"] * (v - m) / s for d, v in c["daily"].items()}
        c["standardized"] = "its own average since %d" % BASELINE_START.year
    anchors = [cid for cid in anchors if cid in zmaps]
    if not anchors:
        raise SystemExit("no anchor sources available")
    anchor_avg = weighted(zmaps, comps, anchors)
    for cid, c in comps.items():
        if cid in zmaps:
            continue
        days = [d for d in window if d in c["daily"] and d in anchor_avg]
        vals = [c["daily"][d] for d in days]
        if len(days) < 60 or stdev(vals) == 0:
            warn("%s has too little history to enter the index." % c["label"])
            continue
        m, s = mean(vals), stdev(vals)
        level = mean([anchor_avg[d] for d in days])
        num = den = 0.0
        for a in anchors:
            za = [zmaps[a][d] for d in days if d in zmaps[a]]
            if len(za) > 30:
                num += stdev(za) * comps[a]["weight"]
                den += comps[a]["weight"]
        spread = num / den if den else 1.0
        c["scale"] = {"mean": round(m, 3), "sd": round(s, 3), "level": round(level, 3), "spread": round(spread, 3)}
        zmaps[cid] = {d: level + spread * c["direction"] * (v - m) / s for d, v in c["daily"].items()}
        c["standardized"] = "matched to the long-running sources from %s" % d2s(min(days))
    return zmaps


def rescale(series):
    """Restate a combined series so its own average since 1978 is 0 and its spread is 1."""
    vals = [v for d, v in series.items() if d >= BASELINE_START]
    if len(vals) < 365 or stdev(vals) == 0:
        return dict(series), 0.0, 1.0
    m, s = mean(vals), stdev(vals)
    return {d: (v - m) / s for d, v in series.items()}, m, s


def coverage_table(comps):
    """Readings per year for each source (months with data, for the daily ones)."""
    years = list(range(DISPLAY_START.year, TODAY.year + 1))
    rows = []
    for c in comps.values():
        counts = {}
        if c.get("daily_source"):
            for ym in {(d.year, d.month) for d in c["daily"]}:
                counts[ym[0]] = counts.get(ym[0], 0) + 1
        else:
            for d, _ in c["points"]:
                counts[d.year] = counts.get(d.year, 0) + 1
        rows.append({"id": c["id"], "label": c["short"], "unit": "months" if c.get("daily_source") else "readings",
                     "counts": [counts.get(y, 0) for y in years]})
    return {"years": years, "sources": rows}


# ----------------------------------------------------------------- assemble
def assemble(raw):
    comps = {}

    def add(cid, meta, daily, share, points, **extra):
        if not daily or not points:
            return
        c = {k: meta[k] for k in ("group", "weight", "direction", "anchor", "unit", "label", "short",
                                  "source", "source_url", "note")}
        c.update(id=cid, daily=daily, share=share, points=points, **extra)
        comps[cid] = c

    # long-running series kept as files
    for s in SOURCES:
        if s.get("kind") == "approval":
            continue
        try:
            pts = monthly_means(read_series(s["file"]))
        except FileNotFoundError:
            warn("%s is missing its data file and is left out." % s["label"])
            continue
        daily, share = daily_path(pts, s["max_gap"], s["fresh"], s["stale"], s.get("ramp", True))
        add(s["id"], s, daily, share, pts, max_gap=s["max_gap"])

    # series entered by hand
    for sid, obs in read_manual().items():
        meta = MANUAL_SOURCES.get(sid)
        if not meta:
            warn("manual series %r is not configured and is left out." % sid)
            continue
        pts = monthly_means(obs)
        daily, share = daily_path(pts, meta["max_gap"], meta["fresh"], meta["stale"])
        add(sid, meta, daily, share, pts, max_gap=meta["max_gap"])

    # approval of the president's handling of the economy
    polls = read_polls()
    avg, effects = approval_average(polls, read_rcp())
    meta = next(s for s in SOURCES if s.get("kind") == "approval")
    if avg:
        daily = {s2d(a["d"]): a["index"] for a in avg}
        share = {s2d(a["d"]): a["share"] for a in avg}
        add("econ_approval", meta, daily, share, [(s2d(a["d"]), a["net"]) for a in avg], daily_source=True,
            first=min([p["end"] for p in polls] + [d2s(d) for d in read_rcp()]))

    # prediction markets
    market_detail = []
    for key, name in (("kalshi", "Kalshi"), ("polymarket", "Polymarket")):
        contracts = raw.get(key)
        if not contracts:
            continue
        p12, used, age = implied_12m(contracts)
        if not p12:
            continue
        sm = trailing_mean(p12, MARKET_SMOOTH_DAYS)
        daily = {d: 100 * v for d, v in sm.items()}
        ramp = ramp_daily(daily)
        share = {d: ramp[d] * (1.0 if age[d] <= MARKET_FRESH else
                               max(0.0, (MARKET_STALE - age[d]) / float(MARKET_STALE - MARKET_FRESH)))
                 for d in daily}
        add(key + "_recession",
            {"group": "recession", "weight": MARKET_WEIGHT, "direction": -1, "anchor": False, "unit": "percent",
             "label": "%s: Recession Odds, Annualized" % name, "short": "%s recession odds" % name,
             "source": name, "source_url": contracts[-1].get("url", ""),
             "note": "Contract prices restated as the odds of a recession starting within a year; "
                     "counted as negative."},
            daily, share, sorted(daily.items()), daily_source=True)
        market_detail.append({
            "platform": name,
            "contracts": [{k: c[k] for k in ("year", "ticker", "title", "open", "url")}
                          | {"last": c["history"][-1]} for c in contracts],
            "in_use": used.get(max(used)) if used else None})

    if not comps:
        return None

    zmaps = standardize(comps)
    ids = [cid for cid in comps if cid in zmaps]
    total, t_mean, t_sd = rescale({d: v for d, v in weighted(zmaps, comps, ids, floor=1.0).items()
                                   if d >= DISPLAY_START})
    groups = {}
    for g in GROUPS:
        z = weighted(zmaps, comps, [cid for cid in ids if comps[cid]["group"] == g], floor=0.5)
        if z:
            groups[g] = rescale({d: v for d, v in z.items() if d >= DISPLAY_START})[0]
    return {"comps": comps, "zmaps": zmaps, "ids": ids, "total": total, "scale": (t_mean, t_sd),
            "trend": trailing_mean(total, TREND_DAYS), "groups": groups, "avg": avg, "polls": polls,
            "house_effects": effects, "markets": market_detail}


# ----------------------------------------------------------------- main
def main():
    try:
        with open(OUT, encoding="utf-8") as f:
            prev = json.load(f)
    except Exception:  # noqa: BLE001
        prev = {}
    cache = prev.get("raw", {})
    raw = {}

    def load(key, name, fn):
        try:
            raw[key] = fn()
            print("ok  %-22s" % key)
        except Exception as e:  # noqa: BLE001
            print("FAILED %s: %s" % (key, e), file=sys.stderr)
            if key in cache:
                raw[key] = cache[key]
                warn("%s could not be refreshed today; showing the last saved readings." % name)
            else:
                warn("%s could not be loaded and is left out." % name)

    if os.environ.get("SENTIMENT_OFFLINE") == "1":      # rebuild from the saved market data only
        raw = dict(cache)
    else:
        load("kalshi", "Kalshi recession contracts", fetch_kalshi)
        load("polymarket", "Polymarket recession contracts", fetch_polymarket)

    built = assemble(raw)
    if not built:
        print("No data at all; leaving the existing file untouched.", file=sys.stderr)
        sys.exit(1)
    comps, zmaps, ids = built["comps"], built["zmaps"], built["ids"]
    total, trend, groups, avg = built["total"], built["trend"], built["groups"], built["avg"]
    idx = lambda z: round(100 + 10 * z, 2)  # noqa: E731

    def keep(d):
        """Daily points recently, monthly further back, to keep the file small."""
        return d >= DAILY_FROM or d.day == 1 or d in (TODAY, DISPLAY_START)

    def thin(c):
        """Readings as [date, value]; daily series are thinned to twice a month before 2025."""
        pts = [(d, v) for d, v in c["points"] if d >= date(1939, 1, 1)]
        if c.get("daily_source"):
            pts = [(d, v) for d, v in pts if keep(d) or d.day == 15]
        return [[d2s(d), round(v, 2)] for d, v in pts]

    # share of the index each source carries today
    eff = {cid: comps[cid]["weight"] * comps[cid]["share"].get(TODAY, 0.0) for cid in ids}
    wsum = sum(eff.values()) or 1.0
    cov = coverage_table(comps)

    out = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "baseline_start": d2s(BASELINE_START),
        "display_start": d2s(DISPLAY_START),
        "settings": {"trend_days": TREND_DAYS, "market_smooth_days": MARKET_SMOOTH_DAYS,
                     "ramp_days": RAMP_DAYS, "poll_smooth_days": POLL_SMOOTH_DAYS,
                     "poll_fresh": POLL_FRESH, "poll_reach": POLL_REACH},
        "scale": {"mean": round(built["scale"][0], 4), "sd": round(built["scale"][1], 4)},
        "group_labels": GROUPS,
        "terms": [{"start": d2s(t0), "president": who} for t0, who in TERMS],
        "composite": [{"d": d2s(d), "raw": idx(total[d]), "avg": idx(trend[d])}
                      for d in sorted(total) if keep(d)],
        "groups": [{"id": g, "label": GROUPS[g],
                    "series": [[d2s(d), idx(z[d])] for d in sorted(z) if keep(d)]}
                   for g, z in groups.items()],
        "components": [{
            "id": c["id"], "label": c["label"], "short": c["short"], "group": c["group"],
            "unit": c["unit"], "direction": c["direction"], "weight": c["weight"],
            "anchor": c["anchor"], "source": c["source"], "source_url": c["source_url"], "note": c["note"],
            "first": c.get("first") or d2s(c["points"][0][0]),
            "readings": len(c["points"]),
            "daily": bool(c.get("daily_source")),
            "max_gap": c.get("max_gap", 45),
            "latest": {"d": d2s(c["points"][-1][0]), "v": round(c["points"][-1][1], 2)},
            "in_index": c["id"] in zmaps,
            "share_today": round(eff.get(c["id"], 0.0) / wsum, 4),
            "standardized": c.get("standardized"),
            "scale": c.get("scale"),
            "series": thin(c),
            "index": [[d2s(d), idx(z)] for d, z in sorted(zmaps.get(c["id"], {}).items())
                      if d >= DISPLAY_START and c["share"].get(d, 0) > 0 and (d.day == 1 or d == TODAY)],
        } for c in comps.values()],
        "poll_average": [{k: a[k] for k in ("d", "approve", "disapprove", "net")} for a in avg
                         if s2d(a["d"]) >= DAILY_FROM or a["d"][8:] in ("01", "15")],
        "polls": built["polls"],
        "house_effects": [{"pollster": k[0], "president": k[1], **v}
                          for k, v in sorted(built["house_effects"].items())],
        "markets": built["markets"],
        "coverage": cov,
        "warnings": WARNINGS,
        "raw": raw,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    with open(COVERAGE_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["year"] + [s["id"] for s in cov["sources"]] + ["sources_with_data"])
        for i, y in enumerate(cov["years"]):
            row = [s["counts"][i] for s in cov["sources"]]
            w.writerow([y] + row + [sum(1 for v in row if v)])
    last = out["composite"][-1] if out["composite"] else None
    print("wrote %s  sources=%d  latest=%s  notes=%d"
          % (os.path.relpath(OUT, ROOT), len(comps), last, len(WARNINGS)))


if __name__ == "__main__":
    main()
