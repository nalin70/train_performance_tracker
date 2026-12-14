# Train Punctuality Tracker: Side Project Plan

## 1. Goal

Build a small, read-only site that shows how reliably a handful of trains run on time, using real recorded data instead of averages from the timetable.

**Not in scope (for now):** booking, login, alerts, mobile app, covering all trains.

**Success looks like:** after ~6 weeks, 5 to 10 people who ride these trains say the numbers would change which train they pick or how much buffer they leave.

---

## 2. Scope

- 5 to 10 trains on one corridor you know well
- 3 to 5 key stations per train (origin, 1 to 2 midway stops, destination)
- One page per train, plus one overview page ranking the tracked trains

---

## 3. Metrics

Compute these per train, per station:

| Metric | Why it matters |
|---|---|
| % of days on time (within 15 min) | Simple headline number |
| Median delay | Typical day |
| 90th percentile delay | "9 out of 10 days it arrives by..." |
| Worst delay seen | Planning for hard deadlines |
| Cancellations / partial cancellations | Reliability beyond lateness |
| Delay buckets (on time, 15m-1h, 1-3h, 3h+) | Shows the distribution, not just the average |
| Monthly / seasonal breakdown | Fog, monsoon, festival rush |
| Weekday vs weekend | Some trains behave differently |
| 30/90-day trend | Is it getting better or worse? |

**Rule:** never show only the average. Always show the distribution.

**Plain-language line per train:**
> "9 out of 10 days this train reaches X within 2h 10m of schedule."

---

## 4. Architecture

```
[Scheduler] -> [Collector script] -> [Database] -> [Stats script] -> [Static site / small web app]
                     |
                 [Failure log]
```

- **Collector:** runs on a schedule, records scheduled vs. actual times
- **Database:** SQLite to start
- **Stats:** SQL queries or pandas, run daily
- **Frontend:** static pages generated from stats (simplest), or Flask/FastAPI plus a chart library

---

## 5. Data Model (starter)

```sql
CREATE TABLE trains (
  train_no     TEXT PRIMARY KEY,
  name         TEXT,
  origin       TEXT,
  destination  TEXT
);

CREATE TABLE observations (
  id              INTEGER PRIMARY KEY,
  train_no        TEXT,
  run_date        DATE,          -- the date the train started its journey
  station_code    TEXT,
  scheduled_arr   DATETIME,
  actual_arr      DATETIME,
  delay_minutes   INTEGER,
  status          TEXT,          -- ran / cancelled / partial / diverted / unknown
  fetched_at      DATETIME,
  UNIQUE (train_no, run_date, station_code)
);

CREATE TABLE collector_runs (
  id          INTEGER PRIMARY KEY,
  ran_at      DATETIME,
  train_no    TEXT,
  success     BOOLEAN,
  error       TEXT
);
```

**Why `collector_runs` matters:** a day the scraper failed must show as "no data," never as "on time."

---

## 6. Data Source (biggest risk, decide first)

Options, in order of preference:

1. **Official or licensed data feed**, if one exists for historical running data. Research this before anything else.
2. **Scraping a public running-status source.** Fastest to start, but fragile, may violate terms of service, and can get blocked.
3. **Crowdsourced logs** (you and friends recording trips). Fine for a tiny pilot, doesn't scale.

**If scraping:**
- Low request rate, add delays between calls
- Personal/non-commercial use only at this stage
- Cache responses, never re-fetch needlessly
- Don't build a business on it without a proper source

**Start collecting early.** Months of your own recorded history is the one asset that can't be copied quickly.

---

## 7. Timeline

### Week 1: Foundations
- [ ] Check what ixigo, RailYatri, ConfirmTkt and NTES already show; note the gaps
- [ ] Choose the corridor, trains and stations to track
- [ ] Settle the data source
- [ ] Create the database and schema
- [ ] Write the collector for one train, confirm it captures actual times correctly

### Weeks 2-3: Collection
- [ ] Extend collector to all tracked trains
- [ ] Schedule it (cron or free-tier scheduler)
- [ ] Add failure logging and a daily "did it run?" check
- [ ] Handle edge cases: cancelled trains, short-terminated, diverted, late-night runs crossing midnight

### Week 4: Stats
- [ ] Write queries for all metrics in section 3
- [ ] Sanity-check numbers against what you know about these trains
- [ ] Decide minimum sample size before showing a stat (e.g. hide percentiles under ~20 runs)

### Week 5: Frontend
- [ ] Overview page: all trains, headline on-time %
- [ ] Train page: distribution chart, key numbers, plain-language line
- [ ] Show "data from N runs since <date>" on every page so users know how much to trust it

### Week 6: Feedback
- [ ] Share with 5 to 10 regular riders of that corridor
- [ ] Ask: "Would this change which train you pick, or how much buffer you leave?"
- [ ] Decide: kill, keep as a hobby, or expand

---

## 8. Tech Stack

| Layer | Choice |
|---|---|
| Language | Python |
| Storage | SQLite (move to Postgres only if needed) |
| Scheduling | cron, GitHub Actions schedule, or a free-tier scheduler |
| Stats | SQL + pandas |
| Frontend | Static HTML + a chart library (Chart.js / Plotly), or Flask |
| Hosting | GitHub Pages / Netlify / Cloudflare Pages for static |

---

## 9. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Data source breaks or blocks you | Log failures, keep raw responses, have a backup source |
| Gaps misread as "on time" | Track collector runs; show "no data" explicitly |
| Too little data early on | Show sample size; hide stats until enough runs |
| Delay at one station misleading for another | Store and show per-station data |
| Terms-of-service / legal issues | Personal use only; find a proper data source before going public or commercial |
| Losing motivation before data accumulates | Keep it tiny; automate collection and check weekly |

---

## 10. Later Ideas (do not build yet)

- Compare two trains on the same route ("A is faster on paper, B arrives sooner 8 of 10 days")
- Buffer calculator for connections ("leave at least 2h 40m")
- Seasonality warnings (fog months)
- Alerts when a train's reliability drops
- Public API for other developers
- SEO pages per train number

---

## 11. Definition of Done for v1

- [ ] Collector has run daily for at least 4 weeks with logged failures
- [ ] Every tracked train has a page with distribution + key stats + sample size
- [ ] At least 5 real riders have seen it and given feedback
- [ ] A written decision: continue, pivot, or stop