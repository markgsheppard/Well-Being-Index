#!/usr/bin/env python3
"""Build data/sentiment.json for sentiment.html.

Combines long-running surveys and polls (tidy series in data/history/series,
produced by scripts/history/), a hand-kept list of current polls
(data/polls.csv) and live recession contracts from Kalshi and Polymarket into
one composite index. Standard library only:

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

# ----------------------------------------------------------------- settings
BASELINE_START = date(1978, 1, 1)   # index = 100 where a source sits at its average since this date
DISPLAY_START = date(1952, 11, 1)   # first Michigan reading; earliest date shown
DAILY_FROM = date(2025, 1, 1)       # daily points from here; monthly before, to keep the file small
TREND_DAYS = 14                     # trailing moving average on the composite
MARKET_SMOOTH_DAYS = 7              # trailing average on prediction-market odds
POLL_MIN_BW = 14                    # days: narrowest smoothing window for the poll average
POLL_MAX_BW = 120                   # days: widest
POLL_NEIGHBORS = 3                  # the window widens until it holds this many polls
POLL_REACH = 200                    # no average is reported further than this from any poll

GROUPS = {"surveys": "Consumer surveys",
          "approval": "Economic approval",
          "recession": "Recession expectations"}

# weight: 3 for the two headline confidence indexes, 2 for other measures of
#         public opinion, 1 for forecasters and prediction markets.
# direction: +1 when a higher number means better sentiment, -1 when worse.
# anchor: True for sources with a full record since 1978; these define the
#         scale, and every other source is matched to them where they overlap.
# max_gap: readings further apart than this many days are not joined up.
# stale: days the newest reading is carried forward before the source drops out.
SOURCES = [
    {"id": "umich_sentiment", "file": "umich_ics.csv", "group": "surveys", "weight": 3, "direction": 1,
     "anchor": True, "max_gap": 200, "stale": 75, "unit": "index",
     "label": "Michigan Consumer Sentiment", "short": "Michigan sentiment",
     "source": "University of Michigan Surveys of Consumers",
     "source_url": "https://www.sca.isr.umich.edu/tables.html",
     "note": "Higher means more confident. A few readings a year until 1978, monthly since."},
    {"id": "gallup_eci", "file": "gallup_eci.csv", "group": "surveys", "weight": 3, "direction": 1,
     "anchor": False, "max_gap": 400, "stale": 100, "unit": "index",
     "label": "Gallup Economic Confidence Index", "short": "Gallup confidence",
     "source": "Gallup", "source_url": "https://news.gallup.com/poll/1609/consumer-views-economy.aspx",
     "note": "Scale from -100 to +100, computed from Gallup's two published questions. "
             "Readings are sparse from 2009 to 2016."},
    {"id": "gallup_finances", "file": "gallup_finances.csv", "group": "surveys", "weight": 2, "direction": 1,
     "anchor": False, "max_gap": 560, "stale": 400, "unit": "points",
     "label": "Better Off Than a Year Ago, Net", "short": "Personal finances",
     "source": "Gallup", "source_url": "https://news.gallup.com/poll/1621/personal-financial-situation.aspx",
     "note": "Share saying they are financially better off than a year ago minus the share worse off."},
    {"id": "umich_inflation_exp", "file": "umich_px1.csv", "group": "surveys", "weight": 2, "direction": -1,
     "anchor": True, "max_gap": 200, "stale": 75, "unit": "percent",
     "label": "Expected Inflation, Next 12 Months", "short": "Expected inflation",
     "source": "University of Michigan Surveys of Consumers",
     "source_url": "https://www.sca.isr.umich.edu/tables.html",
     "note": "Median expected price change; counted as negative for sentiment. "
             "Before 1978 the survey's mean is restated on the median's scale."},
    {"id": "mip_economy", "file": "mip_economy.csv", "group": "surveys", "weight": 2, "direction": -1,
     "anchor": True, "max_gap": 560, "stale": 100, "unit": "percent",
     "label": "Economy Named the Most Important Problem", "short": "Economy as top problem",
     "source": "Gallup; Most Important Problem Dataset",
     "source_url": "https://news.gallup.com/poll/1675/most-important-problem.aspx",
     "note": "Share naming an economic issue as the country's top problem; counted as negative. "
             "Before 2001 it comes from the Most Important Problem Dataset, restated on Gallup's scale."},
    {"id": "umich_govt", "file": "umich_govt.csv", "group": "approval", "weight": 2, "direction": 1,
     "anchor": True, "max_gap": 200, "stale": 75, "unit": "index",
     "label": "Rating of Government Economic Policy", "short": "Government economic policy",
     "source": "University of Michigan Surveys of Consumers",
     "source_url": "https://data.sca.isr.umich.edu/tables.php",
     "note": "Share saying the government is doing a good job on economic policy minus the share "
             "saying a poor job, plus 100."},
    {"id": "econ_approval", "kind": "approval", "group": "approval", "weight": 2, "direction": 1,
     "anchor": False, "unit": "points",
     "label": "Net Approval of the President on the Economy", "short": "Economy approval polls",
     "source": "Gallup; RealClearPolitics averages; data/polls.csv",
     "source_url": "https://news.gallup.com/poll/1726/presidential-ratings-issues-approval.aspx",
     "note": "Approve minus disapprove. Gallup polls from 2001, RealClearPolitics' averages for "
             "2012 to January 2025, and a hand-kept list of polls since."},
    {"id": "umich_unemployment_exp", "file": "umich_umex.csv", "group": "recession", "weight": 2,
     "direction": -1, "anchor": True, "max_gap": 200, "stale": 75, "unit": "points",
     "label": "Expecting More Unemployment, Net", "short": "Unemployment expectations",
     "source": "University of Michigan Surveys of Consumers",
     "source_url": "https://data.sca.isr.umich.edu/tables.php",
     "note": "Share expecting more unemployment in the year ahead minus the share expecting less; "
             "counted as negative."},
    {"id": "spf_anxious", "file": "spf_anxious.csv", "group": "recession", "weight": 1, "direction": -1,
     "anchor": True, "max_gap": 200, "stale": 150, "unit": "percent",
     "label": "Forecasters' Odds of a Downturn Next Quarter", "short": "Forecaster recession odds",
     "source": "Federal Reserve Bank of Philadelphia, Survey of Professional Forecasters",
     "source_url": "https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/anxious-index",
     "note": "The 'anxious index': the average probability forecasters give to falling real GDP in "
             "the quarter after the survey; counted as negative."},
]
MARKET_WEIGHT = 1
# Series added by hand in data/manual_series.csv join the index when listed here.
MANUAL_SOURCES = {
    "conference_board_cci": {"group": "surveys", "weight": 3, "direction": 1, "anchor": False,
                             "max_gap": 200, "stale": 75, "unit": "index",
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
    contract hands over to the next.
    """
    series, used = {}, {}
    hists = [(c, {s2d(d): p for d, p in c["history"]}) for c in contracts]
    first = min(min(h) for _, h in hists)
    last_seen = {}
    for day in daterange(max(first, BASELINE_START - timedelta(days=30)), TODAY):
        options = []
        for c, h in hists:
            if day in h:
                last_seen[c["ticker"]] = (day, h[day])
            seen = last_seen.get(c["ticker"])
            if not seen or (day - seen[0]).days > 5:
                continue
            end = date(c["year"], 12, 31)
            start = max(day, date(c["year"], 1, 1)) if c["kind"] == "in_year" else day
            m_left = months_between(start, end)
            if m_left < 1:
                continue
            p = min(max(seen[1], 0.001), 0.999)
            annual = 1 - (1 - p) ** (12.0 / m_left)
            weight = min(max((m_left - 3.0) / 6.0, 0.0), 1.0)
            options.append((weight, m_left, annual, c))
        if not options:
            continue
        if sum(o[0] for o in options) <= 0:
            options = [(1.0,) + max(options, key=lambda o: o[1])[1:]]
        wsum = sum(o[0] for o in options)
        series[day] = sum(o[0] * o[2] for o in options) / wsum
        used[day] = max(options, key=lambda o: o[0])[3]["ticker"]
    return series, used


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


def daily_path(points, max_gap, stale):
    """A value for every day: straight lines between readings, then carried forward.

    Readings more than max_gap days apart are not joined; the earlier one is held
    for up to `stale` days instead, as is the newest reading.
    """
    out = {}
    for i, (d, v) in enumerate(points):
        if i + 1 < len(points):
            d1, v1 = points[i + 1]
            gap = (d1 - d).days
            if gap <= max_gap:
                for k in range(gap):
                    out[d + timedelta(days=k)] = v + (v1 - v) * k / float(gap)
                continue
            last = min(d + timedelta(days=stale), d1 - timedelta(days=1))
        else:
            last = min(d + timedelta(days=stale), TODAY)
        for day in daterange(d, last):
            out[day] = v
    return out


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
def read_polls():
    """Individual polls: Gallup's back to 2001 plus the hand-kept current list."""
    polls = []
    for path, hand in ((os.path.join(SERIES_DIR, "econ_approval_gallup.csv"), False), (POLLS_CSV, True)):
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


def approval_average(polls, published):
    """Daily approve and disapprove on the economy.

    Where a published multi-pollster average exists it is used as is. Elsewhere
    the average is a smoothed mean of the polls around each day: the window
    widens until it holds a few polls, larger samples count for more, and a
    pollster with several polls close together counts for less each time.
    """
    out = []
    items = [(s2d(p["end"]), p) for p in polls]
    if not items and not published:
        return out
    first = min([d for d, _ in items] + list(published))
    for day in daterange(first, TODAY):
        if day in published:
            a, dis = published[day]
            out.append({"d": d2s(day), "approve": round(a, 2), "disapprove": round(dis, 2),
                        "net": round(a - dis, 2), "n": None})
            continue
        near = sorted(((abs((day - d).days), d, p) for d, p in items if abs((day - d).days) <= POLL_REACH),
                      key=lambda t: t[0])
        if not near:
            continue
        bw = near[min(len(near), POLL_NEIGHBORS) - 1][0]
        bw = float(min(max(bw, POLL_MIN_BW), POLL_MAX_BW))
        counts = {}
        for dist, d, p in near:
            if dist <= 30:
                counts[p["pollster"]] = counts.get(p["pollster"], 0) + 1
        wsum = a = dis = 0.0
        used = 0
        for dist, d, p in near:
            if dist > 3 * bw:
                continue
            w = math.exp(-0.5 * (dist / bw) ** 2)
            w *= math.sqrt(min(p["n"] or 600, 3000) / 600.0)
            w /= math.sqrt(max(counts.get(p["pollster"], 1), 1))
            wsum += w
            a += w * p["approve"]
            dis += w * p["disapprove"]
            used += 1
        if wsum <= 0:
            continue
        out.append({"d": d2s(day), "approve": round(a / wsum, 2), "disapprove": round(dis / wsum, 2),
                    "net": round((a - dis) / wsum, 2), "n": used})
    return out


# ----------------------------------------------------------------- composite
def trailing_mean(series, days):
    out = {}
    for day in series:
        vals = [series[day - timedelta(days=k)] for k in range(days)
                if (day - timedelta(days=k)) in series]
        out[day] = mean(vals)
    return out


def weighted(zmaps, comps, ids):
    """Weighted average of the standardized sources available on each day."""
    num, den = {}, {}
    for cid in ids:
        w = float(comps[cid]["weight"])
        for d, z in zmaps[cid].items():
            num[d] = num.get(d, 0.0) + w * z
            den[d] = den.get(d, 0.0) + w
    return {d: num[d] / den[d] for d in num}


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
        if len(vals) < 365 or stdev(vals) == 0:
            warn("%s has too little history to anchor the index" % c["label"])
            c["anchor"] = False
            continue
        m, s = mean(vals), stdev(vals)
        zmaps[cid] = {d: c["direction"] * (v - m) / s for d, v in c["daily"].items() if d >= DISPLAY_START}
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
            warn("%s has too little history to enter the index" % c["label"])
            continue
        m, s = mean(vals), stdev(vals)
        level = mean([anchor_avg[d] for d in days])
        spreads, weights = [], []
        for a in anchors:
            za = [zmaps[a][d] for d in days if d in zmaps[a]]
            if len(za) > 30:
                spreads.append(stdev(za) * comps[a]["weight"])
                weights.append(comps[a]["weight"])
        spread = sum(spreads) / sum(weights) if weights else 1.0
        zmaps[cid] = {d: level + spread * c["direction"] * (v - m) / s
                      for d, v in c["daily"].items() if d >= DISPLAY_START}
        c["standardized"] = "matched to the long-running sources from %s" % d2s(min(days))
    return zmaps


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

    load("kalshi", "Kalshi recession contracts", fetch_kalshi)
    load("polymarket", "Polymarket recession contracts", fetch_polymarket)

    comps = {}

    def add(cid, meta, daily, points, **extra):
        if not daily or not points:
            return
        c = {k: meta[k] for k in ("group", "weight", "direction", "anchor", "unit", "label", "short",
                                  "source", "source_url", "note")}
        c.update(id=cid, daily=daily, points=points, **extra)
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
        add(s["id"], s, daily_path(pts, s["max_gap"], s["stale"]), pts)

    # series entered by hand
    for sid, obs in read_manual().items():
        meta = MANUAL_SOURCES.get(sid)
        if not meta:
            warn("manual series %r is not configured and is left out." % sid)
            continue
        pts = monthly_means(obs)
        add(sid, meta, daily_path(pts, meta["max_gap"], meta["stale"]), pts)

    # approval of the president's handling of the economy
    polls = read_polls()
    avg = approval_average(polls, read_rcp())
    meta = next(s for s in SOURCES if s.get("kind") == "approval")
    if avg:
        add("econ_approval", meta, {s2d(a["d"]): a["net"] for a in avg}, [(s2d(a["d"]), a["net"]) for a in avg])

    # prediction markets
    market_detail = []
    for key, name in (("kalshi", "Kalshi"), ("polymarket", "Polymarket")):
        contracts = raw.get(key)
        if not contracts:
            continue
        p12, used = implied_12m(contracts)
        if not p12:
            continue
        sm = trailing_mean(p12, MARKET_SMOOTH_DAYS)
        daily = {d: 100 * v for d, v in sm.items()}
        add(key + "_recession",
            {"group": "recession", "weight": MARKET_WEIGHT, "direction": -1, "anchor": False, "unit": "percent",
             "label": "%s: Recession Odds, Annualized" % name, "short": "%s recession odds" % name,
             "source": name, "source_url": contracts[-1].get("url", ""),
             "note": "Contract prices restated as an annual probability; counted as negative."},
            daily, sorted(daily.items()))
        market_detail.append({
            "platform": name,
            "contracts": [{k: c[k] for k in ("year", "ticker", "title", "open", "url")}
                          | {"last": c["history"][-1]} for c in contracts],
            "in_use": used.get(max(used)) if used else None})

    if not comps:
        print("No data at all; leaving the existing file untouched.", file=sys.stderr)
        sys.exit(1)

    zmaps = standardize(comps)
    ids = [cid for cid in comps if cid in zmaps]
    total = weighted(zmaps, comps, ids)
    trend = trailing_mean(total, TREND_DAYS)
    groups = {g: weighted(zmaps, comps, [cid for cid in ids if comps[cid]["group"] == g]) for g in GROUPS}
    idx = lambda z: round(100 + 10 * z, 2)  # noqa: E731

    def keep(d):
        """Daily points recently, monthly further back, to keep the file small."""
        return d >= DAILY_FROM or d.day == 1 or d == TODAY

    def thin(points):
        """Readings as [date, value]; daily series are thinned like the index."""
        pts = [(d, v) for d, v in points if d >= DISPLAY_START]
        if len(pts) > 2000:
            pts = [(d, v) for d, v in pts if keep(d) or d.day == 15]
        return [[d2s(d), round(v, 2)] for d, v in pts]

    # share of the index each source carries today
    live = [cid for cid in ids if TODAY in zmaps[cid]]
    wsum = sum(comps[cid]["weight"] for cid in live) or 1.0

    out = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "baseline_start": d2s(BASELINE_START),
        "display_start": d2s(DISPLAY_START),
        "settings": {"trend_days": TREND_DAYS, "market_smooth_days": MARKET_SMOOTH_DAYS,
                     "poll_min_window": POLL_MIN_BW, "poll_max_window": POLL_MAX_BW},
        "composite": [{"d": d2s(d), "raw": idx(total[d]), "avg": idx(trend[d])}
                      for d in sorted(total) if keep(d)],
        "groups": [{"id": g, "label": GROUPS[g],
                    "series": [[d2s(d), idx(z[d])] for d in sorted(z) if keep(d)]}
                   for g, z in groups.items() if z],
        "components": [{
            "id": c["id"], "label": c["label"], "short": c["short"], "group": c["group"],
            "unit": c["unit"], "direction": c["direction"], "weight": c["weight"],
            "anchor": c["anchor"], "source": c["source"], "source_url": c["source_url"], "note": c["note"],
            "first": d2s(c["points"][0][0]),
            "latest": {"d": d2s(c["points"][-1][0]), "v": round(c["points"][-1][1], 2)},
            "in_index": c["id"] in zmaps,
            "in_index_today": c["id"] in live,
            "share_today": round(c["weight"] / wsum, 4) if c["id"] in live else 0,
            "standardized": c.get("standardized"),
            "series": thin(c["points"]),
            "index": [[d2s(d), idx(z)] for d, z in sorted(zmaps.get(c["id"], {}).items()) if keep(d)],
        } for c in comps.values()],
        "poll_average": [a for a in avg if s2d(a["d"]) >= DAILY_FROM or a["d"][8:] in ("01", "15")],
        "polls": polls,
        "markets": market_detail,
        "warnings": WARNINGS,
        "raw": raw,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    last = out["composite"][-1] if out["composite"] else None
    print("wrote %s  sources=%d  latest=%s  notes=%d"
          % (os.path.relpath(OUT, ROOT), len(comps), last, len(WARNINGS)))


if __name__ == "__main__":
    main()
