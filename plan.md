# Working Plan & Notes

What we've decided, what we've learned, what's broken, and what comes next.
The product requirements live in [prd.md](prd.md); this file is how we get there.

**This is a living document.** Whenever we learn something new (an API behaviour, a decision,
a bug, a finished step), update the relevant section here and the date below.

Last updated: 2026-12-17.

---

## 1. Where we are

**Built (on `main`):**
- MySQL database: trains, key stations, observations, collector runs (every attempt, success or failure)
- Collector that only fetches finished runs, skips complete ones, logs every attempt
- Stats: on-time %, median, 90th percentile, worst, cancellations, delay buckets, monthly, weekday/weekend, 30/90-day windows, "9 out of 10 days…" line
- Static site generator: overview ranking + one page per train
- Sources: hand-logged CSV import, and a demo (fake data) source
- RailRadar API client, `probe` command, and `serve` (local site + live train search)
- Guards: `collect` never uses demo data unless asked; demo and real data can't share a database
- 13 tests passing

**Not done yet:**
- No real data collected. The RailRadar collector (the `live` source) isn't written.
- No scheduling, no hosting, no backup.
- README is out of date (missing `serve`, `probe`, `.env`).

---

## 2. Decisions made

| Decision | Choice | Why |
|---|---|---|
| Data source | **RailRadar API** (free plan) | No official Indian Railways API exists. RailRadar covers any train, gives finished runs up to 30 days back. |
| Language / deps | Python, **standard library only** | Nothing to install; pandas wasn't available. |
| Storage | MySQL (was SQLite until 2026-12-18, §3i) | API only keeps 30 days; history must be ours. |
| Frontend | Static HTML + Chart.js (CDN) | Free hosting, visitors never touch the API. |
| Percentile method | Nearest-rank | Conservative for "arrives by…" promises. |
| On-time | Within 15 min; cancellations count as **not** on time | Plan rule: never flatter the train. |
| Min sample | Hide median / p90 under 20 runs | Small samples lie. |
| Git identity | Repo uses `60232713+nalin70@users.noreply.github.com` | GitHub blocks pushes that expose the private email. |
| Pushing | Straight to `main` (solo project) | Say if you want branches + PRs instead. |
| Stored API data | **Store every RailRadar answer in the database; never expire; refetch only when the user clicks Refresh** (2026-12-15) | Don't waste requests. Pages always read the stored copy and show how old it is. |
| Route search | Build in 3 phases (see §6): local discovery tool → station-pair pages from our data → merged view | "Any route with real history" is impossible on the free plan (see §3a). |

---

## 3. RailRadar: what we know

- **Endpoint:** `GET https://api.railradar.in/v1/trains/{no}/live?date=YYYY-MM-DD` (date = day the train leaves its origin; omit for the current run)
- **Auth:** `Authorization: Bearer <key>`. Key lives in `.env` as `RAILRADAR_API_KEY` (gitignored, never commit it).
- **History:** only the last **30 days** (IST). Older → `403 HISTORICAL_NOT_INCLUDED`. Non-running day → `422 TRAIN_NOT_RUNNING`.
- **Free plan:** 500 requests / month, 30 / minute. **Failed calls count too** (a 502 cost us one). Quota headers: `X-RateLimit-Remaining-Month`, `X-RateLimit-Remaining-Min`.
- **Confirmed from a real response (12919, 2026-12-14):** every halt has `scheduledArrival`, `actualArrival`, `delayArrival`, `scheduledDeparture`, `actualDeparture`, `delayDeparture`, `status`, `provenance`, `platform`. (The docs don't show the arrival fields, but they exist.)
- **Still unknown:**
  - Whether a destination arrival later than `lastUpdatedAt` is a forecast or a late correction (see the probe below).
  - Any `provenance` value other than `observed` (none seen yet).
  - What a cancelled / diverted / short-terminated run looks like in `exceptions` (`[]` on both normal runs).
- **Probe of two finished runs (2026-12-17, raw files in `data/probe/`):** 11701 of 2026-12-16 (9 halts) and
  12853 of 2026-12-15 (29 halts). Both `status: completed`.
  - Actual times are present at every halt, including all our key stations. The origin has only a departure, the
    destination only an arrival. Times carry `+05:30`; scheduled times come as full datetimes too.
  - Every halt says `provenance: observed`, **but that can't be trusted alone**: in both runs the destination
    arrival is later than the response's own `lastUpdatedAt`.

    | Run | `lastUpdatedAt` | Destination arrival | Reported delay |
    |---|---|---|---|
    | 11701, 2026-12-16 | 00:47:35 | JBP 00:52:00 | 127 min |
    | 12853, 2026-12-15 | 14:28:00 | BPL 15:26:52 | 297 min |

  - Also doubtful: 11701 shows DURG at exactly the scheduled times (0 min late), then 92 min late at the next halt,
    30 km on. Could be real, or the timetable filled in.
  - `isLive: true` even on finished runs, so use `status`, not `isLive`, to tell if a run is over.
- **Other endpoints (confirmed 2026-12-15 with real responses, saved in `data/probe/`):**
  - `/v1/trains/between/{from}/{to}` → `data.trains[]`: `train{number,name,type,runDays}`, `from{code,departure,day}`, `to{code,arrival,day}`, `duration` (min), `distance`, `totalHaltsBetween`. Direct trains only.
  - `/v1/trains/{no}/delay` → `summary{averageArrivalDelayMinutes, averageDepartureDelayMinutes, punctualityPercentage, maxDelayStation}` + `route[]` per halt with `arrivalDelayMinutes`, `departureDelayMinutes`. **Averages only, period not stated.**
  - `/v1/trains/{no}` (timetable) → `data.train` + `data.route[]` (all points; `isHalt` marks stops) with `station{code,name}`, `arrival`, `departure` ("HH:MM"), `arrivalDay`, `departureDay`, `platform`, `haltMinutes`.
  - **Day numbers start at 1** (1 = the day the train leaves its origin). Our config uses 0, so `day = arrivalDay - 1`.
- **Terms:** may show data on our own site; no reselling, bulk redistribution, or competing data service. Storage isn't addressed: fine for personal use, **ask them before going public**. RailRadar isn't affiliated with Indian Railways and says data can be wrong.
- **Quota used so far:** 492 of 500 left on 2026-12-15. Two requests between 2026-12-14 and 2026-12-15 aren't accounted for by our calls (maybe a manual search, or the 502 counted twice).
- **Quota on 2026-12-17 after the two probes:** 481 left.
- **Budget:** 10 trains × 1 call/day ≈ 300/month. Backfilling 30 days costs ~30 calls per daily train, so start with 2–3 trains.

---

## 3a. Feature: route search (station A → station B)

**Idea (2026-12-15):** the rider picks a boarding and an alighting station, and sees every
train between them with its performance history. Riders think in routes, not train numbers,
and delay at *their* station matters more than delay at the destination.

**Why it can't be "any route, full history, free":**
- Our own history exists only for tracked trains.
- Building history on demand = 1 request per train per day: a route with 15 trains × 30 days
  ≈ 450 requests, almost the whole month's quota for one search.
- RailRadar `/delay` is 1 request per train but gives **averages only**, over an unknown
  window. Breaks the "never only an average" rule unless clearly labelled.

**Our route: Durg (`DURG`) → Jabalpur (`JBP`).** RailRadar lists 2 direct trains (2026-12-15):

| Train | Departs DURG | Arrives JBP | Journey | RailRadar avg. late leaving / arriving | Punctual |
|---|---|---|---|---|---|
| 11701 Mook Mati Express (daily, starts at Raipur `R`) | 15:27 | 22:45 same day | 7h 18m | 1h 30m / 3h 2m | 0% |
| 12853 Amarkantak Express (daily, starts at Durg) | 18:25 | 04:15 next day | 9h 50m | 4m / 1h 19m | 6.9% |

**Plan, in phases:**

| Phase | What | Data | Cost | Where |
|---|---|---|---|---|
| **A. Discovery ✅ built 2026-12-15** | Search any route; list trains with RailRadar averages, labelled "RailRadar average, not our data"; **"Track this train"** button adds it to `trains.json` | `/v1/trains/between/{from}/{to}` + `/delay` per train | ~10–15 requests per search, cache 12h | Local server only |
| **B. Station-pair pages** | For tracked trains: pick from/to among tracked stations; per train show scheduled dep/arr, journey time, **"9 out of 10 days you reach X by HH:MM"** (scheduled + p90 at that station), on-time %, cancellations, sample size. Sort by realistic arrival ("A is faster on paper, B arrives sooner 8 of 10 days"). | Our database | 0 requests | Static, pre-built (few dozen pairs) → works on free hosting |
| **C. Merged** | One list: tracked trains with real distributions, others with labelled RailRadar averages | Both | Like A | Needs a server holding the key + likely the paid plan if public |

**Keep in mind:**
- Phase A doubles as step 1: use it to pick the trains we track.
- Stay on our corridor; covering all of India is scope creep vs. the PRD.
- Never let RailRadar averages look like our own measured data.
- A public version of A/C needs a backend (key must stay secret) and probably the ₹999/month plan.
- ~~Unverified: response of `/trains/between` and `/delay`~~ → confirmed, see §3.

**Phase A as built:** `python -m tracker serve`, then http://127.0.0.1:8000/route
- Averages loaded for up to 12 trains per search; others have a "load average (1 request)" link.
- Answers are stored in the database (`api_responses`, see §3c): a route costs requests once, then it's free.
  "Refresh list (1 request)" fetches the train list again.
- **Track** adds the train to `trains.json` with key stations: origin, your from/to stations, and destination,
  using times from RailRadar's timetable. The first tracked train removes the example trains. Tracking the
  same train for another pair merges stations. To stop tracking, edit `trains.json` by hand (no button yet).

---

## 3b. Feature: train profiles ✅ built 2026-12-15

Every train has a profile at `/train/<number>` (local server). Clicking a train number/name in route
search, live search or the overview opens it. Works for any train, tracked or not.

- **Our measured performance** (tracked trains): the full measured page (distribution, stations, trend, months).
  Untracked: says there's no history yet, with a **Track this train** button (origin → destination).
- **Train details** from RailRadar: type, run days, distance, journey time, avg speed, classes, return train (linked).
- **Every stop**: timetable, halt, platform, km, RailRadar **average** delay with a bar; key stations marked.
  Labelled "not our measurements".
- **Current run**: loaded only on click (1 request).
- **Cost:** timetable + averages → 2 requests the first time a train is opened, then 0 forever (§3c).
  **Refresh train data (2 requests)** button fetches both again. **Current run** shows the last stored run
  automatically; its button refreshes it (1 request).
- Locally, `/train/<n>.html` (the static page's address) also shows the profile. A hosted static site
  still gets only the measured page; profiles need the local server.
- Requests from other websites (`Sec-Fetch-Site: cross-site`) are refused so they can't spend quota.

**Tracked now (2026-12-15):** 11701 (key stations R → DURG → JBP) and 12853 (DURG → JBP → BPL), via the Track button.
RailRadar figures: 12853 is worst at Narmadapuram (avg 2h 3m late); 11701 worst at Jabalpur (3h 2m).

---

## 3c. Stored RailRadar data ✅ built 2026-12-15

- Table `api_responses (kind, key, fetched_at, body)` in the database. Kinds: `schedule`, `delay`,
  `between` (key `DURG>JBP`), `live` (key `12853|2026-12-14` or `12853|current`).
- **Never expires.** Every page reads the stored copy and shows "fetched <date> (IST)".
- **Refresh only on request:** profile "Refresh train data", "Refresh current run", route "Refresh list",
  live search "Refresh". A refresh within 60 s of the last fetch is refused (no double-click cost).
- **Only successes are stored**; a failed refresh keeps the old copy.
- A "current run" lookup is also stored under its journey date (`train|startDate`), so finished runs
  are already in the database for the collector to read later.
- The old `data/cache/` files were moved into the table on first start (7 answers). The folder is unused now.
- Remember: `data/` is gitignored and not backed up (see §5 Reliability).
- **Quota on 2026-12-15 after this:** 485 left. 2 requests unaccounted for again (manual clicks?).

---

## 3d. Site navigation and home page ✅ built 2026-12-15

- **Nav bar on every page** (sticky, wraps on phones): 🚆 Train Punctuality · **Find trains** (home) ·
  **Tracked trains** (jumps to the list on home) · **Live status**. The current page is underlined.
- **Home page (`/`) = route search** (From → To) on top, **tracked trains** ranking below.
  `/route` shows the same page, so old links still work. Per-page "← back" links were removed.
- The static `site/index.html` (for hosting) only has the tracked-trains list, with a note that search
  needs the local server. Links are absolute (`/train/...`), so hosting must be at a domain root.

---

## 3e. UI system ✅ built 2026-12-15

- **Decisions:** calm blue accent (`#2563eb`), hand-written CSS (no framework, no build), dark mode later.
- **One stylesheet:** `tracker/static/style.css`: design tokens (colours, radius, focus ring) + components.
  No inline styles in new code; delay colours via classes `.ok` / `.warn` / `.bad`, palette swatches `.c-*` / `.d-*`.
- **Components:** buttons (`btn-primary` main actions, `btn-secondary` refresh, `btn-ghost`, `btn-sm`,
  busy spinner via `aria-busy`, cost tag `<span class="cost">2 req</span>`), inputs/fields, cards, stat tiles,
  badges, alerts (info/ok/warn/error), tables (`table.stack` turns into cards on phones), train result cards,
  empty states. See them all at **http://127.0.0.1:8000/styleguide**.
- **Page scripts are real files** now: `tracker/static/common.js` (shared helpers, `window.TP`), `route.js`,
  `live.js`, `profile.js`. Served from `/static/` (whitelist only).
- Empty states replace blank charts/tiles when no runs are collected; Chart.js only loads when there's data.
- **Checked with screenshots** (Edge headless) at desktop and true 390 px phone width (via an iframe:
  headless windows can't go below ~500 px, so plain narrow screenshots crop instead of reflowing).
- Not done yet: dark mode; visual polish of the measured-stats charts (needs real data to judge).

---

## 3f. Station suggestions ✅ built 2026-12-16

- Typing in From/To shows matching stations (name or code), using the arrow keys, Enter, Tab or a click.
  Choosing From jumps to To; choosing To starts the search.
- **Source:** RailRadar `GET /v1/lookup/stations` (full `{code: name}` list, ~9,000 stations, active ones first,
  `meta.activeStationCount`). Fetched **once** (1 request, 2026-12-16), stored as `api_responses`
  kind=`stations` key=`all`, ~330 KB. Every keystroke after that is answered by our server: **0 requests**.
  RailRadar's own `/v1/lookup/search/stations?q=` exists but would cost 1 request per lookup, so it isn't used.
- Ranking (`RouteService.suggest_stations`): exact code → code prefix → name prefix → start of a later word →
  anywhere; then stations with trains before inactive ones, whole-word before partial, then RailRadar's order.
  Entries whose code isn't 1–6 letters (junk like "RAIPUR JN") are dropped.
- Typing a plain name and pressing Search takes the best match; a typed code still works.
- `GET /api/stations?q=` (same `X-Tracker` header rule). Widget: `tracker/static/stations.js` (`TP.stationInput`),
  reusable for any future station field.
- Known quirk: some goods sidings are listed as "active" by RailRadar (e.g. "Jabalpur Arsenal Depot Siding"),
  so they can appear below the real station.

---

## 3g. Audit fixes ✅ 2026-12-16

The repo audit's "must fix" and "should fix" items. Each one has a test.
1. **Static site links are relative** (`style.css`, `train/N.html`, `../index.html`), so `site/` works from disk
   and under `user.github.io/repo/`. Static pages show only the "Tracked trains" nav (no server pages there).
2. **Network or missing-key failures** become `RouteError` code `NETWORK` (502) in `RouteService._fetch`, so
   pages show a message instead of dropping the connection.
3. **DNS-rebinding guard:** the server answers only when `Host` is `127.0.0.1`, `localhost` or `[::1]`.
   (So opening it by LAN IP is refused, which is on purpose.)
4. **One payment per missing answer:** a lock per (kind, key) in `_fetch`. Typing during the first
   station-list download no longer buys the list several times.
5. **India time everywhere:** `config.now_ist()` is used by the collector, stats, `demo` and routes. Never
   `datetime.now()` / `date.today()`: GitHub Actions runs in UTC.
6. `build` deletes old `site/train/*.html` first, so untracked trains (e.g. placeholder 90001) aren't published.
7. Dead server code removed: old cache constants and imports, unused `make_handler` parameters.
8. The one-time `data/cache` import is removed. Its 7 files were confirmed to be in `api_responses`, then
   the folder was deleted.
Left for later (nice to have): `fetched_at()` reads the whole stored body (about 18 ms per keystroke);
the on-time colour threshold is hard-coded to 15 instead of using `on_time_minutes`; page views re-sync
`trains.json` into the database.

## 3h. Server moved to FastAPI + uvicorn ✅ 2026-12-18

Decided to host the server publicly (not just a static site), so `http.server` was replaced.
- `tracker/server.py`: `make_app()` (FastAPI) replaces `make_handler()`. Same routes, same pages; endpoints
  are sync so RouteService runs in the thread pool as before. The generated `site/` is mounted at `/`.
- Host check is now `TrustedHostMiddleware` (127.0.0.1, localhost + `TRACKER_ALLOWED_HOSTS`); wrong Host → 400.
  `[::1]` was dropped from the allowed list.
- Quota protection: `SpendGuard` runs before every paid RailRadar call (`RouteService(spend_guard=...)`):
  per-IP hourly limit and a global daily limit. Counts are in memory → run one uvicorn worker.
- `/api/track` needs `X-Admin-Token` when `TRACKER_ADMIN_TOKEN` is set; `serve` refuses a non-local `--host`
  without it. `common.js` sends `localStorage.adminToken` if present.
- `/api/refresh` (2 requests) stays public, limited by SpendGuard.
- Still to do for hosting: pick the host (VPS / Railway / Fly with a volume), HTTPS proxy, daily
  `collect` cron, DB backup. Open: real RailRadar monthly quota → tune `TRACKER_DAILY_LIMIT` (default 300).

## 3i. MySQL only ✅ 2026-12-18 (MySQL 8.0.46)

- SQLite removed from the code. `db.connect(database=None)` opens MySQL via PyMySQL with `MYSQL_*` from
  `.env`; `--db NAME` picks another database (e.g. `tracker_demo`), default `MYSQL_DATABASE`.
- `db.Connection` wraps PyMySQL: rows read by position or name, `with conn:` commits and closes.
  SQL uses `%s` placeholders and `ON DUPLICATE KEY UPDATE x = VALUES(x)` upserts.
- Schema: dates stay ISO strings (VARCHAR), `utf8mb4_bin` collation (case-sensitive),
  `api_responses.key` backtick-quoted (reserved word), body LONGTEXT (station list ~330 KB).
- The 9 stored RailRadar answers were copied from `data/tracker.db` to MySQL, then the file was deleted.
- Tests use `MYSQL_TEST_DATABASE` (`tracker_test` created on the server) and wipe it; they refuse if it
  equals `MYSQL_DATABASE` and are skipped when it's empty.
- `ResponseStore` opens one connection per call; pool it if MySQL latency shows.
- Watch: `VALUES()` in upserts is deprecated since MySQL 8.0.20 (still works, also on MariaDB).

## 3j. "No direct trains" helps you retry ✅ 2026-12-18

- Route search has no date: `/v1/trains/between` is timetable-only, and running days come per train.
- Found: Durg → KSR Bengaluru (SBC) and Durg → Kolkatta Terminal (KOAA) return 0 from RailRadar; trains
  likely use other city stations (YPR, SMVB, BNC; HWH, SHM). Not yet confirmed with a search.
- Empty results now say "no direct trains between <A> and <B>", explain why, offer other stations in the
  same city (`RouteService.same_city`, name match on the stored list, 0 requests) and a Refresh button.
- Limit: name matching misses differently named stations (Yesvantpur, Howrah). Fix with a small city table if needed.

---

## 4. Things to keep in mind (rules)

1. **Never record a predicted time as actual.** Only store a station's actual time when `provenance` says it was observed.
   `observed` alone isn't enough: a time later than the response's `lastUpdatedAt` is unconfirmed (§3).
2. **A gap is "no data", never "on time".** Every collector attempt is logged.
3. **Never show only an average.** Always the distribution.
4. **Always show the sample size** ("data from N runs since <date>").
5. **Never mix demo and real data.** Delete `data/` before real collection (already done).
6. **Never commit `.env`** or put the key in code, logs, or the browser.
7. **Keep the local server on 127.0.0.1** so nobody else can spend the quota. When hosted: set
   `TRACKER_ALLOWED_HOSTS`, `TRACKER_ADMIN_TOKEN` and the spend limits (README "Hosting the server").
8. **Publish computed stats, not raw API dumps** (RailRadar terms).
9. **Save raw responses** so we can re-parse without spending quota.
10. **Collect the day after**, not live: wait until the run has finished.

---

## 5. Known problems (from the 2026-12-15 review)

### Data correctness (fix with the collector)
- [ ] **Predicted vs actual:** check `provenance` before saving an actual time, and decide how to treat times later than `lastUpdatedAt` (§3).
- [ ] **Time zones:** the clock is fixed (`now_ist()`, §3g). Left: convert RailRadar's `+05:30` times to naive IST when parsing.
- [ ] **Timetable drift:** scheduled times are hand-typed in `trains.json`. Store the scheduled time from each API response instead; use the config only to decide when to collect.
- [ ] **Diverted runs vanish** from stats (no delay, not counted as cancelled).
- [ ] **Origin uses departure, others use arrival**, but tables don't say so.
- [ ] **Weekday vs weekend** uses the start date, so overnight arrivals land on the wrong day.
- [ ] **Lookback is 3 days**; raise to ~28 so outages get backfilled automatically.
- [ ] **Health check** is too noisy (flags failures that later succeeded) and alerts nobody.

### Reliability
- [ ] **Laptop isn't a backend**: it sleeps, shuts down, and killed the server for low memory. Move collection to GitHub Actions (cron) with the key as a repo secret.
- [ ] **No backup of the database**, the project's main asset.
- [ ] **Single source.** RailRadar returned a 502 on the very first call. Keep raw responses; think about a fallback.
- [ ] **No quota guard.** A bug could burn the month's 500 requests.

### Product
- [ ] **Station-to-station journeys:** riders boarding midway care about *their* stations, not delay at the destination. Now planned as the route-search feature, see §3a.
- [x] ~~**Mobile layout**~~ → stacked tables, result cards, checked at 390 px (2026-12-15, §3e).
- [ ] **Per-station** monthly / weekday / trend breakdowns (only destination today). Seasonal grouping (fog / monsoon / festivals). A real trend chart.
- [ ] **Stale data warning** when collection stops.
- [ ] **Feedback link** on the site (success metric depends on rider feedback).
- [ ] Chart.js comes from a CDN with no fallback.
- [x] ~~"Live train search" link 404s on a static host~~ → static pages no longer link to it (2026-12-16, §3g).
- [ ] **Week 1 research skipped:** check what RailYatri, trainspnrstatus and RailRadar's `/delay` already show for our trains. Our edge has to be distributions + buffers.

### Local server
- [x] ~~Any website could make it spend quota~~ → every `/api/` call now needs an `X-Tracker: 1` header (fixed 2026-12-15).
- [x] ~~Search results are thrown away~~ → every answer is stored in `api_responses` (2026-12-15).
- [x] ~~Errors aren't cached~~ → moot: data is stored forever and only refetched on an explicit Refresh, with a 60 s guard (2026-12-15).
- [x] ~~JS inside Python strings~~ → `tracker/static/*.js` (2026-12-15). (Chart setup in `site.py` stays inline: it's per-page data.)

### Hygiene
- [ ] Update README (`serve`, `probe`, `.env`, RailRadar).
- [ ] More tests: time zones, empty database, coverage edge cases, RailRadar parsing.
- [ ] CI to run tests on push; pin the Python version (only tested on 3.15).
- [ ] Simple schema migrations (first one: `provenance` column).
- [ ] Retention policy for raw responses.

---

## 6. Next steps, in order

1. **Pick the real trains** (2–3 to start) and the key stations on each. Put them in `trains.json`.
   ✅ Done 2026-12-15: route Durg → Jabalpur; tracking **11701** and **12853** (both, via route search).
2. **Probe them**: one finished run each, and a cancelled/diverted one if possible, to learn `provenance` and `exceptions`.
   Partly done 2026-12-17: one finished run each (§3). Left: a cancelled/diverted run, and checking the two destination
   arrivals and the 11701 DURG time against another source (e.g. NTES).
3. **Write the RailRadar source**: provenance check, IST time zones, scheduled times from the API, exceptions → cancelled/partial/diverted, raw responses saved, quota-aware.
4. **Backfill the last 30 days** and sanity-check the numbers against what we know about these trains.
5. **Move collection to GitHub Actions** with the key as a secret and a backup of the database.
6. **Week 1 research**: compare with RailYatri / RailRadar `/delay`; write down our edge.
7. **Route search phase B** (station-pair pages from our data) **+ mobile layout.**
8. **Host the server** (FastAPI app, §3h; needs a host with a disk) and **show it to 5–10 riders**.
9. **Decide** after ~6 weeks: kill, keep as a hobby, or expand (PRD §11).

---

## 7. Commands

```sh
pip install -r requirements.txt              # FastAPI + uvicorn for serve
python -m tracker serve                      # site + live search at http://127.0.0.1:8000
python -m tracker probe <train> [--date YYYY-MM-DD] [--schedule]   # 1 request; saves raw JSON to data/probe/
python -m tracker collect                    # live source (not written yet → exits with an error)
python -m tracker import-csv trips.csv       # hand-logged trips
python -m tracker check                      # "did it run?" check
python -m tracker build                      # stats + static site in site/
python -m unittest discover -s tests -t .    # tests
```

Demo data (testing only, separate MySQL database, create it first): `python -m tracker --db tracker_demo demo`,
then `python -m tracker --db tracker_demo build`.
