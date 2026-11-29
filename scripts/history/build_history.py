#!/usr/bin/env python3
"""Step 2 of the sentiment data refresh: turn the saved source tables into tidy series.

Reads data/history/raw/*.csv (written by run.py, plus a few files entered by
hand) and writes one small CSV per series to data/history/series/. No network
access is needed, so this can be re-run anywhere:

    python scripts/history/build_history.py
"""
import calendar
import csv
import datetime as dt
import email.utils
import os
import re
import statistics as st
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RAW = os.path.join(ROOT, "data", "history", "raw")
OUT = os.path.join(ROOT, "data", "history", "series")
os.makedirs(OUT, exist_ok=True)

MONTHS = {m: i for i, m in enumerate(calendar.month_name) if m}
MON3 = {m: i for i, m in enumerate(calendar.month_abbr) if m}
NOTES = []


# presidential terms, used to tell whose approval a poll measured
TERMS = [(dt.date(2001, 1, 20), "George W. Bush"), (dt.date(2009, 1, 20), "Barack Obama"),
         (dt.date(2017, 1, 20), "Donald Trump"), (dt.date(2021, 1, 20), "Joe Biden"),
         (dt.date(2025, 1, 20), "Donald Trump")]


def note(msg):
    print("  note:", msg)
    NOTES.append(msg)


def raw(name):
    path = os.path.join(RAW, name)
    if not os.path.exists(path):
        raise FileNotFoundError(name)
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.reader(f))


def raw_dicts(name):
    path = os.path.join(RAW, name)
    if not os.path.exists(path):
        raise FileNotFoundError(name)
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def num(x):
    try:
        x = str(x).strip()
        if x in ("", ".", "--", "n/a", "#N/A"):
            return None
        if x == "*":            # Gallup: less than 0.5%
            return 0.0
        return float(x)
    except ValueError:
        return None


def write(name, header, rows, date_col=0):
    rows = sorted(rows, key=lambda r: (str(r[date_col]), [str(c) for c in r]))
    with open(os.path.join(OUT, name), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    span = "%s to %s" % (rows[0][date_col], rows[-1][date_col]) if rows else "empty"
    print("wrote %-28s %5d rows  %s" % (name, len(rows), span))
    return rows


def mid(a, b):
    return a + (b - a) / 2


def ols(pairs):
    xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
    mx, my = st.mean(xs), st.mean(ys)
    b = sum((x - mx) * (y - my) for x, y in pairs) / sum((x - mx) ** 2 for x in xs)
    r = sum((x - mx) * (y - my) for x, y in pairs) / (
        (sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys)) ** 0.5)
    return my - b * mx, b, r


def gallup_range(text):
    """'2026 Oct 1-19', '2022 Nov 9-Dec 2', '1978 Jul', '1992 Jun 12-14 #' -> (start, end)."""
    s = re.sub(r"[#^*†‡@]", "", text).strip()
    m = re.match(r"^(\d{4})\s+([A-Z][a-z]{2})[a-z]*\.?\s*(\d{1,2})?"
                 r"(?:\s*-\s*(?:([A-Z][a-z]{2})[a-z]*\.?\s*)?(\d{1,2}))?$", s)
    if not m:
        return None
    y, mo, d1, mo2, d2 = m.groups()
    y, mo = int(y), MON3[mo]
    if d1 is None:                       # month only
        return dt.date(y, mo, 1), dt.date(y, mo, calendar.monthrange(y, mo)[1])
    a = dt.date(y, mo, int(d1))
    if d2 is None:
        return a, a
    m2 = MON3[mo2] if mo2 else mo
    return a, dt.date(y + 1 if m2 < mo else y, m2, int(d2))


def gallup_table(name, first_data_row=2):
    """Rows of a Gallup trend table as (start, end, [numbers...])."""
    out = []
    for r in raw(name)[first_data_row:]:
        if not r or r[0].startswith("<b>") or not any(c.strip() for c in r[1:]):
            continue
        rng = gallup_range(r[0])
        if not rng:
            note("%s: could not read the date %r" % (name, r[0]))
            continue
        out.append((rng[0], rng[1], [num(c) for c in r[1:]]))
    return out


# ------------------------------------------------------------------ Michigan
def michigan():
    # Index of Consumer Sentiment: survey month -> the 15th
    rows = []
    for r in raw_dicts("umich_tbmics.csv"):
        v = num(r.get("ICS_ALL"))
        if v is not None:
            rows.append([dt.date(int(r["YYYY"]), MONTHS[r["Month"].strip()], 15).isoformat(), v])
    write("umich_ics.csv", ["date", "value"], rows)

    month = raw_dicts("umich_archive_month.csv")
    quarter = raw_dicts("umich_archive_quarter.csv")
    latest = raw_dicts("umich_tbmpx1px5.csv")

    def mdate(r):
        return dt.date(int(r["yyyy"]), int(r["Month"]), 15)

    def qdate(r):
        return dt.date(int(r["yyyy"]), 3 * int(r["Quarter"]) - 1, 15)   # middle month of the quarter

    # Expected price change, next 12 months. The median exists from 1978; for
    # 1960-77 only the mean was tabulated, so it is restated on the median's
    # scale using the two series' relationship in the quarters where both exist.
    a, b, r_ = ols([(num(r["px1_mean_all"]), num(r["px1_med_all"])) for r in quarter
                    if num(r["px1_mean_all"]) is not None and num(r["px1_med_all"]) is not None])
    note("expected inflation before 1978: median = %.3f + %.3f x mean (r = %.2f over 1978 on)" % (a, b, r_))
    rows = [[qdate(r).isoformat(), round(a + b * num(r["px1_mean_all"]), 2), "mean, restated"]
            for r in quarter if int(r["yyyy"]) < 1978 and num(r["px1_mean_all"]) is not None]
    seen = set()
    for r in latest:                     # the summary file carries the newest month first
        v = num(r.get("PX_MD"))
        if v is not None:
            d = dt.date(int(r["YYYY"]), MONTHS[r["Month"].strip()], 15).isoformat()
            rows.append([d, v, "median"])
            seen.add(d)
    for r in month:
        v = num(r["px1_med_all"])
        if v is not None and mdate(r).isoformat() not in seen:
            rows.append([mdate(r).isoformat(), v, "median"])
    write("umich_px1.csv", ["date", "value", "basis"], rows)

    # Opinions about the government's economic policy: good job minus poor job, plus 100
    rows = [[qdate(r).isoformat(), num(r["govt_r_all"])] for r in quarter
            if 1970 <= int(r["yyyy"]) < 1978 and num(r["govt_r_all"]) is not None]
    rows += [[mdate(r).isoformat(), num(r["govt_r_all"])] for r in month if num(r["govt_r_all"]) is not None]
    write("umich_govt.csv", ["date", "value"], rows)

    # Expected unemployment in the year ahead: share expecting more minus share expecting less
    def net_more(r):
        more, less = num(r["umex_u_all"]), num(r["umex_f_all"])
        return None if more is None or less is None else more - less

    rows = [[qdate(r).isoformat(), net_more(r), num(r["umex_u_all"]), num(r["umex_f_all"])] for r in quarter
            if 1960 <= int(r["yyyy"]) < 1978 and net_more(r) is not None]
    rows += [[mdate(r).isoformat(), net_more(r), num(r["umex_u_all"]), num(r["umex_f_all"])] for r in month
             if net_more(r) is not None]
    write("umich_umex.csv", ["date", "value", "more", "less"], rows)


# ------------------------------------------------------------------ Gallup
def gallup_confidence():
    cond = gallup_table("gallup_economy__historical_current_economic_conditions_table.csv")
    outl = {(a, b): v for a, b, v in gallup_table("gallup_economy__historical_economic_outlook_table.csv")}
    rows = []
    for a, b, v in cond:
        o = outl.get((a, b))
        if o is None or None in v[:4] or None in o[:2]:
            continue
        current = v[0] + v[1] - v[3]          # excellent + good - poor
        outlook = o[0] - o[1]                 # getting better - getting worse
        rows.append([mid(a, b).isoformat(), round((current + outlook) / 2, 1), a.isoformat(), b.isoformat(),
                     "poll", current, outlook])
    # Monthly averages from Gallup's daily tracking, 2008 to 2017: the 2017 ones from
    # its monthly page, the earlier ones as quoted in the text of its own articles
    # (it no longer publishes them as a table).
    try:
        t = raw("gallup_eci_monthly__table0.csv")
    except FileNotFoundError:
        t = []
        for f in sorted(os.listdir(RAW)):
            if f.startswith("gallup_eci_monthly__"):
                t = raw(f)
                break
    track = {}
    for r in t:
        m = re.match(r"^(\d{1,2})/(\d{1,2})-(\d{1,2})/(\d{4})$", (r[0] if r else "").strip())
        v = num(r[1]) if len(r) > 1 else None
        if m and v is not None:
            mo, _, _, y = (int(x) for x in m.groups())
            track["%04d-%02d" % (y, mo)] = (v, "monthly tracking average")
    if not track:
        note("Gallup's 2017 monthly tracking averages were not available")
    try:
        for q in raw_dicts("gallup_eci_tracking_quoted.csv"):
            track.setdefault(q["month"], (float(q["value"]), "monthly tracking average, quoted in a Gallup article"))
    except FileNotFoundError:
        pass
    # The tracking averages run lower than Gallup's stand-alone polls taken in the
    # same months. They are raised by the usual gap so the series reads on one basis.
    by_month = {}
    for r in rows:
        by_month.setdefault(r[2][:7], []).append(r[1])
    gaps = sorted(st.mean(by_month[m]) - v for m, (v, _) in track.items() if m in by_month)
    offset = round(st.median(gaps), 1) if len(gaps) >= 5 else 0.0
    note("Gallup tracking averages raised by %.1f points: the median gap from stand-alone polls in the %d months "
         "with both (gaps: %s)" % (offset, len(gaps), ", ".join("%+.1f" % g for g in gaps)))
    rows = [r + [r[1]] for r in rows]
    for month, (v, basis) in sorted(track.items()):
        y, mo = (int(x) for x in month.split("-"))
        a, b = dt.date(y, mo, 1), dt.date(y, mo, calendar.monthrange(y, mo)[1])
        rows.append([mid(a, b).isoformat(), round(v + offset, 1), a.isoformat(), b.isoformat(), basis, "", "", v])
    write("gallup_eci.csv", ["date", "value", "start", "end", "basis", "current", "outlook", "published"], rows)

    # the "rate the economy" question on its own goes back further than the index
    rows = [[mid(a, b).isoformat(), v[0] + v[1] - v[3], a.isoformat(), b.isoformat()]
            for a, b, v in cond if None not in v[:4]]
    write("gallup_conditions.csv", ["date", "value", "start", "end"], rows)


def gallup_finances():
    rows = []
    for a, b, v in gallup_table("gallup_finances__financial_situation_year_ago_table.csv"):
        if v[0] is None or v[1] is None:
            continue
        rows.append([mid(a, b).isoformat(), v[0] - v[1], a.isoformat(), b.isoformat(), v[0], v[1]])
    write("gallup_finances.csv", ["date", "value", "start", "end", "better_off", "worse_off"], rows)


def gss_finances():
    """General Social Survey: share whose finances have been getting better minus the share getting worse."""
    rows = []
    for r in raw_dicts("gss_personal_finances.csv"):
        year = int(r["year"])
        if r["median_interview_date"]:
            day, basis = r["median_interview_date"], "median interview date"
        else:   # 1972 to 1974: the file has no interview dates; fieldwork then ran February to April
            day, basis = dt.date(year, 3, 10).isoformat(), "assumed mid-March"
        better, worse = float(r["better"]), float(r["worse"])
        rows.append([day, "%.1f" % (better - worse), year, r["respondents"], r["better"], r["worse"],
                     r["stayed_same"], r["pretty_well_satisfied"], r["not_satisfied_at_all"], basis])
    write("gss_finances.csv", ["date", "value", "survey_year", "respondents", "better", "worse", "stayed_same",
                               "satisfied", "not_satisfied", "date_basis"], rows)


def gallup_satisfaction():
    rows = []
    for a, b, v in gallup_table("gallup_satisfaction__satisfaction_u_s_table.csv"):
        if v[0] is not None:
            rows.append([mid(a, b).isoformat(), v[0], a.isoformat(), b.isoformat()])
    write("gallup_satisfaction.csv", ["date", "value", "start", "end"], rows)


def most_important_problem():
    """Share naming an economic problem as the country's most important.

    2001 on: Gallup's published "net economic mentions". Before 2001: the Most
    Important Problem Dataset (many pollsters, first mention only), restated on
    Gallup's scale using the months where both exist.
    """
    gallup = []
    for r in raw("gallup_economy__economy_mip_net_mentions_graph.csv")[1:]:
        try:
            d = dt.datetime.strptime(r[0].strip(), "%b %d %Y").date()
        except ValueError:
            continue
        if num(r[1]) is not None:
            gallup.append((d, num(r[1])))
    by_month = {(d.year, d.month): v for d, v in gallup}
    surveys = []
    for r in raw_dicts("mipd_v2_survey_economy.csv"):
        try:
            a = dt.datetime.strptime(r["fw_start"], "%d%b%Y").date()
            b = dt.datetime.strptime(r["fw_end"], "%d%b%Y").date()
        except ValueError:
            continue
        surveys.append((mid(a, b), float(r["economic_categories"]), a, b, r["studyid"]))
    pairs = [(v, by_month[(d.year, d.month)]) for d, v, _, _, _ in surveys if (d.year, d.month) in by_month]
    a0, b0, r0 = ols(pairs)
    note("most important problem before 2001: Gallup scale = %.2f + %.3f x dataset share "
         "(r = %.2f over %d overlapping surveys)" % (a0, b0, r0, len(pairs)))
    rows = [[d.isoformat(), round(a0 + b0 * v, 1), "dataset, restated", round(v, 1), s]
            for d, v, _, _, s in surveys if d < dt.date(2001, 1, 1)]
    rows += [[(d + dt.timedelta(days=7)).isoformat(), v, "Gallup", v, ""] for d, v in gallup]
    write("mip_economy.csv", ["date", "value", "basis", "published_share", "study"], rows)


def economy_approval():
    """Approval of the president's handling of the economy."""
    polls = []
    src = "https://news.gallup.com/poll/1726/presidential-ratings-issues-approval.aspx"
    for who, f in (("George W. Bush", "gallup_issues__bush_economy_foreign_affairs_table.csv"),
                   ("Barack Obama", "gallup_issues__obama_economy_foreign_affairs_table.csv"),
                   ("Donald Trump", "gallup_issues__trump_economy_foreign_affairs_table.csv"),
                   ("Joe Biden", "gallup_issues__biden_economy_foreign_affairs_table.csv")):
        on = False
        for r in raw(f)[2:]:
            label = r[0].replace("<b>", "").strip().lower()
            if label in ("the economy", "foreign affairs") or (label and not any(c.strip() for c in r[1:])):
                on = label == "the economy"
                continue
            if not on:
                continue
            rng = gallup_range(r[0])
            a, d = num(r[1]), num(r[2])
            if rng and a is not None and d is not None:
                polls.append([rng[1].isoformat(), "Gallup", rng[0].isoformat(), "", "A", a, d, who, src])
    polls = [[p[1], p[2], p[0], p[3], p[4], p[5], p[6], p[7], "field", p[8]] for p in polls]

    # readings entered by hand from other pollsters' own trend tables
    def in_office(day):
        who = None
        for start, name in TERMS:
            if day >= start:
                who = name
        return who

    try:
        for r in raw_dicts("econ_approval_polls_entered.csv"):
            end = dt.date.fromisoformat(r["end_date"])
            polls.append([r["pollster"], r["start_date"], r["end_date"], r["sample_size"], r["population"],
                          num(r["approve"]), num(r["disapprove"]), in_office(end), r["dates"], r["source"]])
    except FileNotFoundError:
        note("hand-entered economy-approval polls not available")
    polls.sort(key=lambda p: (p[2], p[0]))
    write("econ_approval_polls.csv", ["pollster", "start_date", "end_date", "sample_size", "population", "approve",
                                      "disapprove", "president", "dates", "source"], polls, date_col=2)
    old = os.path.join(OUT, "econ_approval_gallup.csv")
    if os.path.exists(old):
        os.remove(old)

    # RealClearPolitics' own daily averages, kept only while each president was in office
    terms = {"obama": ("Barack Obama", dt.date(2009, 1, 20), dt.date(2017, 1, 19)),
             "trump1": ("Donald Trump", dt.date(2017, 1, 20), dt.date(2021, 1, 19)),
             "biden": ("Joe Biden", dt.date(2021, 1, 20), dt.date(2025, 1, 19))}
    rows = []
    for key, (who, t0, t1) in terms.items():
        try:
            data = raw_dicts("rcp_avg_%s_economy.csv" % key)
        except FileNotFoundError:
            note("RealClearPolitics average for %s not available" % who)
            continue
        for r in data:
            d = email.utils.parsedate_to_datetime(r["date"]).date()
            a, b = num(r["approve"]), num(r["disapprove"])
            if a and b and t0 <= d <= t1:
                rows.append([d.isoformat(), a, b, who])
    write("econ_approval_rcp.csv", ["date", "approve", "disapprove", "president"], rows)


# ------------------------------------------------------------------ forecasters
def anxious_index():
    rows = []
    for r in raw_dicts("spf_mean_recess__mean_level.csv"):
        y, q, v = num(r["YEAR"]), num(r["QUARTER"]), num(r["RECESS2"])
        if y is None or q is None or v is None:
            continue
        y, q = int(y), int(q)
        rows.append([dt.date(y, 3 * q - 1, 15).isoformat(), round(v, 2), "%dQ%d" % (y, q)])
    write("spf_anxious.csv", ["date", "value", "survey"], rows)


def main():
    for fn in (michigan, gallup_confidence, gallup_finances, gss_finances, gallup_satisfaction,
               most_important_problem, economy_approval, anxious_index):
        try:
            fn()
        except FileNotFoundError as e:
            print("SKIPPED %s: missing extract %s" % (fn.__name__, e), file=sys.stderr)
    with open(os.path.join(ROOT, "data", "history", "build_notes.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(NOTES) + "\n")


if __name__ == "__main__":
    main()
