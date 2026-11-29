#!/usr/bin/env python3
"""Build data/sentiment.json for sentiment.html.

Pulls consumer-survey series from FRED, recession contracts from Kalshi and
Polymarket, and reads the hand-maintained files data/polls.csv and
data/manual_series.csv. Standard library only, so it runs anywhere:

    python scripts/update_sentiment.py

If a source cannot be reached, the last saved copy of that source is reused
and a warning is written into the output file.
"""
import csv
import io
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

# ----------------------------------------------------------------- settings
BASELINE_START = date(1978, 1, 1)   # index = 100 at the average since this date
DISPLAY_START = date(1952, 11, 1)   # first Michigan reading; earliest date shown
DAILY_FROM = date(2025, 1, 1)       # daily points from here; twice a month before
TREND_DAYS = 14                     # trailing moving average on the composite
MARKET_SMOOTH_DAYS = 7              # trailing average on prediction-market odds
POLL_HALF_LIFE = 14                 # days for a poll's weight to halve
POLL_WINDOW = 45                    # polls older than this drop out of the average
POLL_MIN = 3                        # polls needed before an average is reported
MAX_STALE_DAYS = 100                # a monthly series older than this drops out
LONG_COVERAGE = 0.5                 # share of the baseline a series must cover
                                    # to be standardized on its own history
MIN_GROUPS = 1                      # types of source needed for a headline value
GROUP_WEIGHTS = {"surveys": 1.0, "polls": 1.0, "markets": 1.0}

# direction: +1 when a higher number means better sentiment, -1 when worse
FRED_SERIES = [
    {"id": "umich_sentiment", "fred": "UMCSENT", "group": "surveys", "direction": 1,
     "label": "Michigan Consumer Sentiment", "unit": "index",
     "source": "University of Michigan via FRED",
     "source_url": "https://fred.stlouisfed.org/series/UMCSENT"},
    {"id": "umich_inflation_exp", "fred": "MICH", "group": "surveys", "direction": -1,
     "label": "Expected Inflation, Next 12 Months", "unit": "percent",
     "source": "University of Michigan via FRED",
     "source_url": "https://fred.stlouisfed.org/series/MICH"},
]
MANUAL_SERIES = {
    "gallup_eci": {"group": "surveys", "direction": 1, "unit": "index",
                   "label": "Gallup Economic Confidence Index", "source": "Gallup",
                   "source_url": "https://news.gallup.com/poll/1609/consumer-views-economy.aspx"},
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


# ----------------------------------------------------------------- FRED
def fetch_fred(series_id):
    """FRED API when FRED_API_KEY is set; otherwise the public CSV download.

    The CSV download often times out from cloud servers such as GitHub's, so the
    daily job needs the key (repository secret FRED_API_KEY).
    """
    obs = []
    key = os.environ.get("FRED_API_KEY")
    if key:
        js = get_json("https://api.stlouisfed.org/fred/series/observations",
                      {"series_id": series_id, "api_key": key, "file_type": "json",
                       "observation_start": "1952-01-01"})
        for o in js.get("observations", []):
            try:
                obs.append([o["date"], float(o["value"])])
            except ValueError:
                pass
    else:
        try:
            txt = http_get("https://fred.stlouisfed.org/graph/fredgraph.csv",
                           {"id": series_id, "cosd": "1952-01-01"}, tries=1, timeout=20)
        except Exception:  # noqa: BLE001
            raise RuntimeError("FRED did not respond and no FRED_API_KEY is set")
        for row in csv.reader(io.StringIO(txt)):
            if len(row) < 2 or not re.match(r"\d{4}-\d{2}-\d{2}", row[0]):
                continue
            try:
                obs.append([row[0], float(row[1])])
            except ValueError:
                pass
    if not obs:
        raise RuntimeError("no observations for " + series_id)
    return obs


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


# ----------------------------------------------------------------- polls
def read_polls():
    polls = []
    with open(POLLS_CSV, newline="", encoding="utf-8") as f:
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
                warn("polls.csv line %d skipped: %s" % (i, e))
    polls.sort(key=lambda p: (p["end"], p["pollster"]))
    return polls


def poll_average(polls):
    """Recency- and sample-weighted average, using only polls finished by each day."""
    out = []
    if not polls:
        return out
    items = [(s2d(p["end"]), p) for p in polls]
    for day in daterange(min(d for d, _ in items), TODAY):
        live = [(d, p) for d, p in items if d <= day and (day - d).days <= POLL_WINDOW]
        if len(live) < POLL_MIN:
            continue
        counts = {}
        for d, p in live:
            if (day - d).days <= 30:
                counts[p["pollster"]] = counts.get(p["pollster"], 0) + 1
        wsum = a = dis = 0.0
        for d, p in live:
            w = 0.5 ** ((day - d).days / float(POLL_HALF_LIFE))
            w *= math.sqrt(min(p["n"] or 600, 3000) / 600.0)
            w /= math.sqrt(max(counts.get(p["pollster"], 1), 1))
            wsum += w
            a += w * p["approve"]
            dis += w * p["disapprove"]
        out.append({"d": d2s(day), "approve": round(a / wsum, 2),
                    "disapprove": round(dis / wsum, 2),
                    "net": round((a - dis) / wsum, 2), "n": len(live)})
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
                series.setdefault(r["series"].strip(), []).append(
                    [d2s(s2d(r["date"].strip())), float(r["value"])])
            except Exception as e:  # noqa: BLE001
                warn("manual_series.csv line %d skipped: %s" % (i, e))
    for v in series.values():
        v.sort()
    return series


# ----------------------------------------------------------------- composite
def step_fill(obs, max_stale):
    """Carry each reading forward until the next one, up to max_stale days."""
    out = {}
    pts = [(s2d(d), v) for d, v in obs]
    for i, (d, v) in enumerate(pts):
        nxt = pts[i + 1][0] if i + 1 < len(pts) else TODAY + timedelta(days=1)
        end = min(nxt - timedelta(days=1), d + timedelta(days=max_stale), TODAY)
        for day in daterange(d, end):
            out[day] = v
    return out


def trailing_mean(series, days):
    out = {}
    for day in series:
        vals = [series[day - timedelta(days=k)] for k in range(days)
                if (day - timedelta(days=k)) in series]
        out[day] = mean(vals)
    return out


def combine(zmaps, comps, min_groups=1):
    """Average components within a group, then groups by weight."""
    days = set()
    for z in zmaps.values():
        days.update(z)
    total, groups = {}, {}
    for day in sorted(days):
        by_group = {}
        for cid, z in zmaps.items():
            if day in z:
                by_group.setdefault(comps[cid]["group"], []).append(z[day])
        num = den = 0.0
        for g, vals in by_group.items():
            gz = mean(vals)
            groups.setdefault(g, {})[day] = gz
            num += GROUP_WEIGHTS.get(g, 1.0) * gz
            den += GROUP_WEIGHTS.get(g, 1.0)
        if den and len(by_group) >= min_groups:
            total[day] = num / den
    return total, groups


def build_composite(comps):
    window = list(daterange(BASELINE_START, TODAY))
    zmaps, long_ids, short_ids = {}, [], []
    for cid, c in comps.items():
        inwin = [c["daily"][d] for d in window if d in c["daily"]]
        c["coverage"] = round(len(inwin) / float(len(window)), 3)
        if len(inwin) < 20 or stdev(inwin) == 0:
            warn("%s has too little history to enter the index" % c["label"])
            continue
        (long_ids if c["coverage"] >= LONG_COVERAGE else short_ids).append(cid)
    if not long_ids:
        long_ids, short_ids = short_ids, []
    for cid in long_ids:
        c = comps[cid]
        vals = [c["daily"][d] for d in window if d in c["daily"]]
        m, s = mean(vals), stdev(vals)
        zmaps[cid] = {d: c["direction"] * (v - m) / s
                      for d, v in c["daily"].items() if d >= DISPLAY_START}
        c["standardized"] = "own history since %s" % d2s(BASELINE_START)
    anchor, _ = combine({k: zmaps[k] for k in long_ids}, comps)
    for cid in short_ids:
        c = comps[cid]
        days = [d for d in window if d in c["daily"] and d in anchor]
        vals = [c["daily"][d] for d in days]
        m, s = mean(vals), stdev(vals)
        am = mean([anchor[d] for d in days])
        asd = stdev([anchor[d] for d in days]) or 1.0
        zmaps[cid] = {d: am + asd * c["direction"] * (v - m) / s
                      for d, v in c["daily"].items() if d >= DISPLAY_START}
        c["standardized"] = ("spliced in from %s at the level of the longer-running "
                             "components" % d2s(min(days)))
    # the headline starts once two types of source are available, so that it
    # never rests on a single series
    total, groups = combine(zmaps, comps, min_groups=MIN_GROUPS)
    if not total:
        total, groups = combine(zmaps, comps)
    return total, groups, zmaps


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

    for s in FRED_SERIES:
        load("fred:" + s["fred"], s["label"] + " (FRED)", lambda s=s: fetch_fred(s["fred"]))
    load("kalshi", "Kalshi recession contracts", fetch_kalshi)
    load("polymarket", "Polymarket recession contracts", fetch_polymarket)

    comps = {}

    def add(cid, meta, daily, points, extra=None):
        if not daily:
            return
        last = max(daily)
        comps[cid] = dict(meta, id=cid, daily=daily, points=points,
                          latest={"d": points[-1][0], "v": points[-1][1]},
                          current=(TODAY - last).days <= 3, **(extra or {}))

    for s in FRED_SERIES:
        obs = raw.get("fred:" + s["fred"])
        if obs:
            meta = {k: s[k] for k in ("group", "direction", "label", "unit", "source", "source_url")}
            pts = [o for o in obs if s2d(o[0]) >= DISPLAY_START]
            add(s["id"], meta, step_fill(obs, MAX_STALE_DAYS), pts)

    # hand-entered readings; a series fetched live above takes precedence
    fred_meta = {f["id"]: {k: f[k] for k in ("group", "direction", "label", "unit", "source", "source_url")}
                 for f in FRED_SERIES}
    manual = read_manual()
    for sid, obs in manual.items():
        if sid in comps:
            continue
        meta = fred_meta.get(sid) or MANUAL_SERIES.get(sid, {"group": "surveys", "direction": 1, "unit": "index",
                                       "label": sid, "source": "manual_series.csv",
                                       "source_url": ""})
        add(sid, dict(meta), step_fill(obs, MAX_STALE_DAYS), obs)

    for f in FRED_SERIES:
        if f["id"] in comps and ("fred:" + f["fred"]) not in raw:
            WARNINGS[:] = [w for w in WARNINGS if not w.startswith(f["label"] + " (FRED)")]
            WARNINGS.append("%s is using hand-entered readings until the FRED key is set." % f["label"])

    polls = read_polls()
    avg = poll_average(polls)
    if avg:
        add("econ_approval",
            {"group": "polls", "direction": 1, "unit": "points",
             "label": "Net Approval of the President on the Economy",
             "source": "Poll average, data/polls.csv", "source_url": ""},
            {s2d(a["d"]): a["net"] for a in avg}, [[a["d"], a["net"]] for a in avg])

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
        pts = [[d2s(d), round(daily[d], 2)] for d in sorted(daily)]
        add(key + "_recession",
            {"group": "markets", "direction": -1, "unit": "percent",
             "label": "%s: Recession Odds, Annualized" % name,
             "source": name, "source_url": contracts[-1].get("url", "")},
            daily, pts)
        market_detail.append({
            "platform": name,
            "contracts": [{k: c[k] for k in ("year", "ticker", "title", "open", "url")}
                          | {"last": c["history"][-1]} for c in contracts],
            "in_use": used.get(max(used)) if used else None})

    if not comps:
        print("No data at all; leaving the existing file untouched.", file=sys.stderr)
        sys.exit(1)

    total, groups, zmaps = build_composite(comps)
    trend = trailing_mean(total, TREND_DAYS)
    idx = lambda z: round(100 + 10 * z, 2)  # noqa: E731

    def keep(d):
        """Daily points recently, two a month further back, to keep the file small."""
        return d >= DAILY_FROM or d.day in (1, 15)

    labels = {"surveys": "Consumer surveys", "polls": "Polls", "markets": "Prediction markets"}
    out = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "baseline_start": d2s(BASELINE_START),
        "display_start": d2s(DISPLAY_START),
        "settings": {"trend_days": TREND_DAYS, "poll_half_life": POLL_HALF_LIFE,
                     "poll_window": POLL_WINDOW, "market_smooth_days": MARKET_SMOOTH_DAYS,
                     "max_stale_days": MAX_STALE_DAYS, "group_weights": GROUP_WEIGHTS},
        "composite": [{"d": d2s(d), "raw": idx(total[d]), "avg": idx(trend[d])}
                      for d in sorted(total) if keep(d)],
        "groups": [{"id": g, "label": labels.get(g, g),
                    "series": [[d2s(d), idx(z[d])] for d in sorted(z) if keep(d)]}
                   for g, z in sorted(groups.items())],
        "components": [{
            "id": c["id"], "label": c["label"], "group": c["group"], "unit": c["unit"],
            "direction": c["direction"], "source": c["source"], "source_url": c["source_url"],
            "latest": c["latest"], "in_index": c["id"] in zmaps,
            "in_index_today": c["id"] in zmaps and TODAY in zmaps[c["id"]],
            "coverage": c.get("coverage"), "standardized": c.get("standardized"),
            "index": [[d2s(d), idx(z)] for d, z in sorted(zmaps.get(c["id"], {}).items()) if keep(d)],
            "series": [p for p in c["points"] if s2d(p[0]) >= DISPLAY_START],
        } for c in comps.values()],
        "poll_average": avg,
        "polls": polls,
        "markets": market_detail,
        "warnings": WARNINGS,
        "raw": raw,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    last = out["composite"][-1] if out["composite"] else None
    print("wrote %s  components=%d  latest=%s  warnings=%d"
          % (os.path.relpath(OUT, ROOT), len(comps), last, len(WARNINGS)))


if __name__ == "__main__":
    main()
