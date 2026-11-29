# Historical data behind the sentiment index

This folder holds every long-running series used on
[sentiment.html](https://markgsheppard.github.io/Well-Being-Index/sentiment.html),
with the tables they were built from.

| Folder or file | What it is |
|---|---|
| `raw/` | Source tables saved as plain CSV, numbers exactly as published. Written by `scripts/history/run.py`, except the two files entered by hand (listed below). One file, `gss_personal_finances.csv`, is tabulated from a survey's public data file because that survey publishes no trend table. |
| `series/` | One tidy file per source: a date and a value, plus the columns needed to check it. Written by `scripts/history/build_history.py`. |
| `coverage_by_year.csv` | Readings per year for each source, 1952 to now. Written by `scripts/update_sentiment.py`. |
| `build_notes.txt` | The two fitted relationships used to restate older data (see below). |

The daily job runs three steps: save the source tables, build the tidy series,
then add the live prediction markets and compute the index
(`data/sentiment.json`). Tables that change monthly or less often are re-read
only on Mondays. The fetch identifies itself honestly, obeys each site's
robots.txt, and never disguises itself as a browser; a source that refuses it
is entered by hand instead.

## Sources in the index

Weight is 3 for the two headline confidence indexes, 2 for other measures of
public opinion, and 1 for forecasters, prediction markets and the General
Social Survey, which reports only every year or two and asks about a span of
several years.

| Source | File | Starts | Frequency | Weight | Counted as |
|---|---|---|---|---|---|
| Michigan Index of Consumer Sentiment | `umich_ics.csv` | Nov 1952 | 2–3 a year to 1959, quarterly to 1977, monthly since | 3 | positive |
| Gallup Economic Confidence Index | `gallup_eci.csv` | Jan 1992 | irregular at first; none 1993–95; about monthly since 2001 | 3 | positive |
| Gallup: better off than a year ago, net | `gallup_finances.csv` | Sep 1976 | about yearly | 2 | positive |
| General Social Survey: finances getting better, net | `gss_finances.csv` | Mar 1972 | yearly to 1994 (three years skipped), every two years since | 1 | positive |
| Michigan expected inflation, next 12 months | `umich_px1.csv` | Feb 1960 | quarterly to 1977, monthly since | 2 | negative |
| Economy named the most important problem | `mip_economy.csv` | Jan 1939 (used from 1952) | several a year, monthly since 2001 | 2 | negative |
| Michigan rating of government economic policy | `umich_govt.csv` | Aug 1970 | quarterly to 1977, monthly since | 2 | positive |
| Approval of the president on the economy | `econ_approval_polls.csv`, `econ_approval_rcp.csv`, `../polls.csv` | Feb 2001 | individual polls; daily average 2012–Jan 2025 | 2 | positive |
| Michigan: expecting more unemployment, net | `umich_umex.csv` | Nov 1960 | quarterly to 1977, monthly since | 2 | negative |
| Philadelphia Fed "anxious index" | `spf_anxious.csv` | Nov 1968 | quarterly | 1 | negative |
| Kalshi recession contracts | fetched live | Jul 2025 | daily | 1 | negative |
| Polymarket recession contracts | fetched live | Sep 2025 | daily | 1 | negative |

Two more files are built for context and are not in the index:
`gallup_conditions.csv` (the current-conditions half of Gallup's index) and
`gallup_satisfaction.csv` (satisfaction with the way things are going in the
country, from 1979, which is about more than the economy).

### How many sources stand behind each year

| Years | Sources with data | Which |
|---|---|---|
| 1952–1959 | 2 | Michigan sentiment; economy as most important problem |
| 1960–1967 | 4 | adds expected inflation and unemployment expectations |
| 1968–1971 | 5–6 | adds forecasters (1968) and the government policy rating (1970) |
| 1972–1977 | 7–8 | adds the General Social Survey (1972) and Gallup personal finances (1976) |
| 1978–1991 | 7–8 | the Michigan series become monthly |
| 1992–2000 | 6–9 | adds Gallup confidence (with a gap, 1993–95) |
| 2001–2024 | 9–10 | adds approval of the president on the economy |
| 2025–now | 11 | adds the two prediction markets |

The full year-by-year table is `coverage_by_year.csv`.

## Where each series comes from, and what was done to it

**Michigan Surveys of Consumers.** University of Michigan, Survey Research
Center. The sentiment index comes from the summary table `tbmics.csv`; expected
inflation from `tbmpx1px5.csv` and the table archive; the government-policy and
unemployment questions from the table archive (`data-archive/mine.php`, all
households). Each reading is dated the 15th of its survey month, or of the
middle month of its quarter. Two adjustments:

- *Expected inflation before 1978.* The survey published only the mean then.
  It is restated on the median's scale using the relationship between the two
  in the quarters since 1978 where both exist: median = −0.032 + 0.790 × mean
  (r = 0.95).
- *Unemployment expectations* are the share expecting more unemployment in the
  coming year minus the share expecting less.

**Gallup Economic Confidence Index.** Computed from the two trend tables on
Gallup's economy page: ((excellent + good − poor) + (getting better − getting
worse)) / 2, dated at the midpoint of fieldwork. Where the result can be
compared with the index Gallup publishes, the two agree to within half a point
on average. From 2008 to 2017 Gallup ran the index from daily tracking and its
trend tables hold only an occasional stand-alone poll, so that period is filled
with monthly tracking averages: the 2017 ones from Gallup's monthly page, and
78 earlier ones quoted in the text of Gallup's own articles, entered by hand in
`raw/gallup_eci_tracking_quoted.csv` with the article for each. The tracking
averages run lower than the stand-alone polls taken in the same months (a
median gap of 9 points over the seven months with both), so they are raised by
that amount to put the whole series on one basis; the `published` column keeps
the figure as Gallup reported it.

**Gallup personal finances.** "Financially better off than a year ago" minus
"worse off", from Gallup's personal-finance trend table.

**General Social Survey.** NORC at the University of Chicago has asked the
same question in person since 1972: "During the last few years, has your
financial situation been getting better, worse, or has it stayed the same?"
The series is the share answering better minus the share answering worse.
NORC publishes the survey as one public data file and not as trend tables, so
`scripts/history/run.py` reads that file once (the 1972–2024 file, release 3a)
and saves the yearly shares in `raw/gss_personal_finances.csv`. Shares use the
survey's post-stratification weight (`WTSSPS`) and leave out people who gave
no answer. Each reading is dated at the median interview date; the file has
no interview dates for 1972 to 1974, which are dated 10 March because
fieldwork then ran from February to April. The unweighted counts behind the
1972 to 1974 shares match the counts published in the survey's documentation.
The 2021 survey was answered mostly online instead of in person, and the
surveys since then mix the two. The extract also keeps the answers to a
second question, satisfaction with one's financial situation, which is not in
the index. To pick up a new survey year, delete the extract and the next run
rebuilds it. NORC asks for this citation:

- Davern, Michael; Bautista, Rene; Freese, Jeremy; Herd, Pamela; and Morgan,
  Stephen L. General Social Survey 1972-2024. [Machine-readable data file].
  Principal Investigator, Michael Davern; Co-Principal Investigators, Rene
  Bautista, Jeremy Freese, Pamela Herd, and Stephen L. Morgan. NORC ed.
  Chicago, 2026. 1 datafile and 1 codebook (2024 Release 3a).

The General Social Survey (GSS) is a project of the independent research
organization NORC at the University of Chicago, with principal funding from
the National Science Foundation.

**Economy named the most important problem.** From 2001, Gallup's monthly net
share naming any economic problem. Before 2001, the share of answers in
economic categories in the Most Important Problem Dataset, restated on Gallup's
scale using the 300 surveys from 2001 to 2018 where both exist: Gallup scale =
10.70 + 0.959 × dataset share (r = 0.94). A low share can mean that something
else is crowding the economy out (a war, a pandemic) and not that people feel
good about it, which is one reason this series carries a middle weight. Please
cite the dataset if you reuse this file:

- Heffington, Colton, Brandon Beomseob Park and Laron K. Williams. 2019. "The
  'Most Important Problem' Dataset (MIPD): A New Dataset on American Issue
  Importance." *Conflict Management and Peace Science* 36(3): 312–335.
- Yildirim, T. Murat, and Laron K. Williams. 2024. *Journal of Elections,
  Public Opinion and Parties*. doi:10.1080/17457289.2024.2337424.

**Approval of the president on the economy.** Three pieces:

- `series/econ_approval_polls.csv`: 254 individual polls. Gallup's from its
  issue-approval trend tables (2001 on); AP-NORC's and Quinnipiac's from the
  trend tables in their own releases (Trump's two terms), entered by hand in
  `raw/econ_approval_polls_entered.csv`; and two Economist/YouGov readings from
  2026 (Source: YouGov plc, 2026, © All rights reserved). Quinnipiac's trend
  table lists release dates, so its field dates are approximated as six to two
  days before release and marked as such.
- `series/econ_approval_rcp.csv`: RealClearPolitics' own daily average for
  Obama (from February 2012), Trump's first term (from July 2017) and Biden,
  kept only while each was in office.
- `../polls.csv`: the hand-kept list of current polls (July 2026 on).

**Philadelphia Fed anxious index.** The mean probability that forecasters in
the Survey of Professional Forecasters assign to a fall in real GDP in the
quarter after the survey (`RECESS2`), dated the 15th of the survey quarter's
middle month.

**Prediction markets.** Kalshi's and Polymarket's "recession this year"
contracts, fetched by `scripts/update_sentiment.py` and kept in
`data/sentiment.json`.

## How the index is built

1. **A value for every day.** Readings in the same month are averaged. Readings
   are joined by straight lines when they are close enough to join (200 days
   for most series, longer for the sparse ones). The newest reading is held at
   full weight for as long as the source normally takes to report again, then
   fades to nothing.
2. **One scale.** Sources with a full record since 1978 are restated as
   standard deviations from their own average since 1978, with the sign flipped
   where a higher number means worse sentiment. Each other source is matched to
   those sources over the days they share: it is given the average level they
   showed then and the spread a typical one of them showed then.
3. **Weighted average** of whichever sources have data that day, using the
   weights above. A source joining the index is phased in over 180 days.
4. **Rescaling.** The result is restated so that its own average since 1978 is
   100 and its standard deviation is 10. The headline is a 14-day trailing
   average.

The approval series needs three extra rules. Polls about one president are
never averaged with polls about another. Where no published average exists, the
line through the polls is a random-walk smoother (an average with weights that
fade over a week or two when polls are frequent, a straight line between polls
when they are months apart), and each pollster is first corrected for its
average gap from the published multi-pollster average under the same president.
At the time of writing those gaps, in net approval, are about −8 points for
Gallup under Obama and Biden, 0 for Gallup under Trump, −7 for AP-NORC and −3
for Quinnipiac; the current values are in `sentiment.json` under
`house_effects`. For 180 days after an inauguration the index moves gradually
from the outgoing president's final rating to the new president's.

Each source's correlation with the rest of the index (monthly, all years) is
between 0.5 and 0.9 for the ten long-running sources. The two prediction
markets are too new to say; they are matched over little more than a year of
data, so they move the index very little.

## Examined and left out

| Source | Why it is not in the index |
|---|---|
| Conference Board Consumer Confidence (1967 on) | Licensed; the history is not published openly. `data/manual_series.csv` will accept it under the name `conference_board_cci` if you have access. |
| ABC News / Langer Consumer Comfort Index (1985 on) | Proprietary. |
| Economist/YouGov weekly trackers on the economy (2009 on) | YouGov's public data licence rules out automated collection. The tracker pages offer a manual download, which could be added by hand. |
| Roper Center iPoll (1935 on) | The richest archive of early Gallup, Roper and Harris questions on the economy, but it needs a subscription (many universities have one). |
| Louis Harris polls at the Odum Institute, University of North Carolina (1958 on) | More than a thousand polls, many free to download by hand as raw survey files. The archive's site rules out automated collection, and each poll would need its own tabulation, so a series from it is a project of its own. |
| Approval of the president on the economy before 2001 | Asked since the 1970s, but no open compilation was found; Gallup's public tables start with George W. Bush. |
| Livingston Survey of economists (1946 on) | Open data, tested and dropped. Economists' growth forecasts turn optimistic at the bottom of a recession, when sentiment is lowest: the forecast for industrial production over the next year has a correlation of 0.25 with the rest of the index (0.09 before 1978). |
| NFIB Small Business Optimism (1974 on) | Business owners, not the public, and the history is sold by subscription. |
| Overall presidential job approval (1938 on) | Not about the economy; wars and scandals move it. |
| American National Election Studies | Every two years; the Michigan surveys ask similar questions far more often. |
| Pew Research ratings of the economy | A few readings a year, with a change from phone to online panels in 2019. |
| New York Fed Survey of Consumer Expectations | Starts in 2013, so it adds no history; its licence would need separate handling. |
| Sentiment measured from newspaper text (San Francisco Fed daily index, 1980 on; research series reaching back to the 1850s) | Measures the tone of news coverage, not what people say when asked. |

## Known limits

- Before 1960 the index rests on two sources with a handful of readings a year,
  joined by straight lines. Treat single months in that period as approximate.
- Straight-line joining means a past value can change slightly when the next
  reading arrives.
- The current list of polls mixes pollsters whose usual lean cannot yet be
  measured, because no published multi-pollster average exists for this term.
- The poll average needs one line added to `TERMS` in
  `scripts/update_sentiment.py` at each inauguration.
