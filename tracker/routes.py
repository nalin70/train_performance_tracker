"""Route search (plan.md §3a, phase A), "track this train", and the stored RailRadar answers.

Every successful RailRadar answer is stored in the database (table api_responses) and reused
for every page view. Nothing expires: data is fetched again only when the user asks for a
refresh. RailRadar's AVERAGE delays are not our measured data and are always labelled as such.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

from . import db
from .config import now_ist
from .railradar_api import RailRadarError, error_of

STATION_RE = re.compile(r"^[A-Za-z]{1,6}$")
TRAIN_RE = re.compile(r"^[0-9A-Za-z]{1,10}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_DELAY_LOOKUPS = 12          # per search, to protect the monthly quota
MIN_REFRESH_SECONDS = 60        # a double-click on Refresh must not cost twice
PLACEHOLDER_PREFIX = "Example "
# Words in station names that don't name a city ("Raipur Jn", "Kolkatta Terminal").
NOT_A_CITY = {"junction", "terminal", "terminus", "cantt", "cantonment", "city", "road", "east", "west",
              "north", "south", "halt", "main", "central", "town", "nagar", "colony", "siding"}
TIME_FMT = "%Y-%m-%d %H:%M:%S"


class RouteError(Exception):
    def __init__(self, message: str, code: str | None = None, status: int = 400):
        super().__init__(message)
        self.code, self.status = code, status


class ResponseStore:
    """RailRadar answers in the api_responses table. One short connection per call (thread-safe).

    shortcut: a new MySQL connection per call; add a pool if connection time shows up in page latency."""

    def __init__(self, database: str | None = None, clock=now_ist):
        self.database = database  # None = MYSQL_DATABASE
        self.clock = clock
        with self._conn() as conn:
            db.init_db(conn)

    def _conn(self) -> db.Connection:
        return db.connect(self.database)

    def get(self, kind: str, key: str) -> dict | None:
        conn = self._conn()
        try:
            row = conn.execute("SELECT body, fetched_at FROM api_responses WHERE kind = %s AND `key` = %s",
                               (kind, key)).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        return {"body": json.loads(row["body"]), "fetched_at": row["fetched_at"]}

    def put(self, kind: str, key: str, body, fetched_at: str | None = None) -> str:
        fetched_at = fetched_at or self.clock().strftime(TIME_FMT)
        conn = self._conn()
        try:
            conn.execute(
                """INSERT INTO api_responses (kind, `key`, fetched_at, body) VALUES (%s, %s, %s, %s)
                   ON DUPLICATE KEY UPDATE fetched_at = VALUES(fetched_at), body = VALUES(body)""",
                (kind, key, fetched_at, json.dumps(body)))
            conn.commit()
        finally:
            conn.close()
        return fetched_at


class RouteService:
    def __init__(self, client_factory, store: ResponseStore, config_path: str | Path = "trains.json",
                 spend_guard=None):
        self.client_factory = client_factory
        self.spend_guard = spend_guard  # called before each paid call; raises RouteError to refuse it
        self.store = store
        self.config_path = Path(config_path)
        self.requests_spent = 0
        self.last_quota: dict = {}
        self._locks: dict[tuple[str, str], threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # ---- API calls, stored forever, refreshed only on request -----------------------------
    def _fetch(self, kind: str, key: str, call, refresh: bool = False) -> tuple[dict, bool]:
        """(body, came_from_store). refresh=True asks RailRadar again; failures keep the old copy.

        One lock per (kind, key): the server runs requests on threads, so without it two requests
        for the same missing answer (e.g. keystrokes while the station list downloads) both pay."""
        with self._locks_guard:
            lock = self._locks.setdefault((kind, key), threading.Lock())
        with lock:
            return self._fetch_locked(kind, key, call, refresh)

    def _fetch_locked(self, kind: str, key: str, call, refresh: bool) -> tuple[dict, bool]:
        hit = self.store.get(kind, key)
        if hit and not refresh:
            return hit["body"], True
        if hit and refresh:
            age = (self.store.clock() - datetime.strptime(hit["fetched_at"], TIME_FMT)).total_seconds()
            if age < MIN_REFRESH_SECONDS:
                raise RouteError("Refreshed less than a minute ago; showing that copy.", "TOO_SOON", 429)
        if self.spend_guard:
            self.spend_guard()
        try:
            resp = call(self.client_factory())
        except RailRadarError as exc:   # no network, or no API key: report it like any other API failure
            raise RouteError(f"Could not reach RailRadar: {exc}", "NETWORK", 502) from exc
        self.requests_spent += 1
        if resp.quota:
            self.last_quota = resp.quota
        if resp.status != 200:
            code, msg = error_of(resp)
            raise RouteError(msg, code, resp.status)
        try:
            body = resp.json()
        except ValueError:
            raise RouteError("RailRadar sent a response that is not JSON.", status=502)
        self.store.put(kind, key, body)
        return body, False

    def fetched_at(self, kind: str, key: str) -> str | None:
        hit = self.store.get(kind, key)
        return hit["fetched_at"] if hit else None

    def between(self, frm: str, to: str, refresh: bool = False):
        return self._fetch("between", f"{frm}>{to}", lambda c: c.between(frm, to), refresh)

    def delay(self, train_no: str, refresh: bool = False):
        return self._fetch("delay", train_no, lambda c: c.delay(train_no), refresh)

    def schedule(self, train_no: str, refresh: bool = False):
        return self._fetch("schedule", train_no, lambda c: c.schedule(train_no), refresh)

    # ---- station suggestions (from the stored full list; typing costs nothing) -------------
    def station_list(self, refresh: bool = False) -> tuple[list[tuple[str, str]], int]:
        """([(code, name)] for every station, active first; how many are active). Fetched once, then stored."""
        fetched_at = self.fetched_at("stations", "all")
        cached = getattr(self, "_stations", None)
        if cached and not refresh and cached[0] == fetched_at:
            return cached[1], cached[2]
        body, _ = self._fetch("stations", "all", lambda c: c.stations(), refresh)
        data = body.get("data") or {}
        items = [(str(code).upper(), str(name)) for code, name in data.items()
                 if STATION_RE.match(str(code))] if isinstance(data, dict) else []
        active = (body.get("meta") or {}).get("activeStationCount") or len(items)
        self._stations = (self.fetched_at("stations", "all"), items, active)
        return items, active

    def same_city(self, code: str, limit: int = 6) -> dict:
        """Other stations whose name shares a city word with `code`'s ("KSR Bengaluru" -> SMVT Bengaluru,
        Bengaluru Cantt). Only from the stored station list, so it never costs a request.

        shortcut: name matching only, so differently named stations of a city (Yesvantpur for Bengaluru,
        Howrah for Kolkata) are missed; add a small city -> codes table if that matters."""
        if not self.fetched_at("stations", "all"):
            return {"city": None, "stations": []}
        items, active = self.station_list()
        name = next((n for c, n in items if c == code), "")
        cities = [w for w in re.split(r"[\s.\-()]+", name.lower()) if len(w) >= 4 and w not in NOT_A_CITY]
        if not cities:
            return {"city": None, "stations": []}
        out = []
        for c, n in items[:active]:   # active stations only, not goods sidings
            if c != code and any(city in re.split(r"[\s.\-()]+", n.lower()) for city in cities):
                out.append({"code": c, "name": n})
                if len(out) >= limit:
                    break
        return {"city": cities[0].title(), "stations": out}

    def suggest_stations(self, q: str, limit: int = 8) -> dict:
        """Best matches for a partial code or name. Order: exact code, code prefix, name prefix,
        start of a later word, anywhere in the name; then stations with trains before sidings,
        whole-word matches before partial ones, then RailRadar's order."""
        q = (q or "").strip()
        if not q or len(q) > 60:
            return {"ok": True, "stations": []}
        q_up, q_low = q.upper(), q.lower()
        items, active = self.station_list()
        scored = []
        for i, (code, name) in enumerate(items):
            low = name.lower()
            words = low.replace("-", " ").replace(".", " ").split()
            if code == q_up:
                rank = 0
            elif code.startswith(q_up):
                rank = 1
            elif low.startswith(q_low):
                rank = 2
            elif any(w.startswith(q_low) for w in words):
                rank = 3
            elif q_low in low:
                rank = 4
            else:
                continue
            whole = q_low in words or low.startswith(q_low + " ")
            scored.append((rank, i >= active, not whole, i, code, name))
        scored.sort()
        return {"ok": True, "stations": [{"code": c, "name": n} for *_, c, n in scored[:max(1, min(limit, 20))]],
                "fetchedAt": self.fetched_at("stations", "all")}

    def refresh_train(self, train_no: str) -> dict:
        """Fetch a train's timetable and averages again (2 requests). Old copies stay if a call fails."""
        if not TRAIN_RE.match(train_no or ""):
            raise RouteError("Bad train number.")
        spent_before, errors = self.requests_spent, {}
        for kind, call in (("schedule", self.schedule), ("delay", self.delay)):
            try:
                call(train_no, refresh=True)
            except RouteError as exc:
                errors[kind] = f"{exc.code or ''} {exc}".strip()
        if len(errors) == 2:
            raise RouteError("; ".join(f"{k}: {v}" for k, v in errors.items()), status=502)
        return {"ok": True, "errors": errors, "requestsSpent": self.requests_spent - spent_before,
                "fetchedAt": {k: self.fetched_at(k, train_no) for k in ("schedule", "delay")},
                "quota": self.last_quota}

    def live(self, train_no: str, run_date: str | None = None, refresh: bool = False) -> dict:
        """Running status for one run, from the store unless refresh=True (1 request)."""
        if not TRAIN_RE.match(train_no or ""):
            raise RouteError("Enter a train number (letters and digits only).")
        if run_date and not DATE_RE.match(run_date):
            raise RouteError("Date must be YYYY-MM-DD.")
        train_no = train_no.upper()
        key = f"{train_no}|{run_date or 'current'}"
        body, from_store = self._fetch("live", key, lambda c: c.live(train_no, run_date), refresh)
        start = ((body.get("data") or {}).get("startDate") or "")[:10]
        if not from_store and not run_date and DATE_RE.match(start):
            self.store.put("live", f"{train_no}|{start}", body)   # keep each run by its journey date too
        return {"ok": True, "status": 200, "body": body, "cached": from_store,
                "fetchedAt": self.fetched_at("live", key), "quota": self.last_quota}

    # ---- route search ----------------------------------------------------------------
    def search(self, frm: str, to: str, refresh: bool = False) -> dict:
        frm, to = _station(frm), _station(to)
        if frm == to:
            raise RouteError("From and to must be different stations.")
        spent_before = self.requests_spent
        body, cached = self.between(frm, to, refresh)
        data = body.get("data") or {}
        tracked = self.tracked_train_nos()
        trains = []
        for i, t in enumerate(sorted(data.get("trains") or [],
                                     key=lambda t: ((t.get("from") or {}).get("departure") or ""))):
            info = t.get("train") or {}
            row = {
                "number": info.get("number"),
                "name": info.get("name"),
                "type": info.get("type"),
                "runDays": info.get("runDays") or [],
                "from": t.get("from") or {},
                "to": t.get("to") or {},
                "duration": t.get("duration"),
                "distance": t.get("distance"),
                "haltsBetween": t.get("totalHaltsBetween"),
                "tracked": info.get("number") in tracked,
                "average": None,
            }
            if i < MAX_DELAY_LOOKUPS:
                row["average"] = self.average_at(row["number"], frm, to)
            trains.append(row)
        return {
            "ok": True,
            "from": data.get("from") or {"code": frm},
            "to": data.get("to") or {"code": to},
            "trains": trains,
            "timetableCached": cached,
            "fetchedAt": self.fetched_at("between", f"{frm}>{to}"),
            "requestsSpent": self.requests_spent - spent_before,
            "quota": self.last_quota,
            "maxLookups": MAX_DELAY_LOOKUPS,
            # no direct trains: offer other stations of the same cities (free, from the stored list)
            "alternatives": {"from": self.same_city(frm), "to": self.same_city(to)} if not trains else None,
        }

    def average_at(self, train_no: str, frm: str, to: str) -> dict:
        """RailRadar's average delays at the two stations of a route, for one train."""
        if not train_no or not TRAIN_RE.match(train_no):
            return {"error": "bad train number"}
        try:
            body, cached = self.delay(train_no)
        except RouteError as exc:
            return {"error": str(exc), "code": exc.code}
        data = body.get("data") or {}
        stops = {s.get("stationCode"): s for s in data.get("route") or []}
        summary = data.get("summary") or {}
        f, t = stops.get(frm) or {}, stops.get(to) or {}
        return {
            "departureDelayAtFrom": f.get("departureDelayMinutes", f.get("delayDeparture")),
            "arrivalDelayAtTo": t.get("arrivalDelayMinutes", t.get("delayArrival")),
            "punctualityPercentage": summary.get("punctualityPercentage"),
            "averageArrivalDelay": summary.get("averageArrivalDelayMinutes"),
            "cached": cached,
            "fetchedAt": self.fetched_at("delay", train_no),
        }

    # ---- tracking ----------------------------------------------------------------------
    def _read_config(self) -> dict:
        return json.loads(self.config_path.read_text(encoding="utf-8"))

    def tracked_train_nos(self) -> set[str]:
        try:
            return {str(t["train_no"]) for t in self._read_config().get("trains", [])}
        except (OSError, ValueError, KeyError):
            return set()

    def track(self, train_no: str, frm: str, to: str) -> dict:
        """Add a train to trains.json with key stations origin, from, to, destination."""
        if not TRAIN_RE.match(train_no or ""):
            raise RouteError("Bad train number.")
        frm, to = _station(frm), _station(to)
        body, _ = self.schedule(train_no)
        data = body.get("data") or {}
        info = data.get("train") or {}
        halts = [s for s in data.get("route") or [] if s.get("isHalt", True)]
        if len(halts) < 2:
            raise RouteError("RailRadar's timetable for this train has no stops.", status=502)
        codes = [(s.get("station") or {}).get("code") for s in halts]
        for code in (frm, to):
            if code not in codes:
                raise RouteError(f"{train_no} does not stop at {code}.")
        wanted = {codes[0], frm, to, codes[-1]}

        new_stations = []
        for i, s in enumerate(halts):
            st = s.get("station") or {}
            if st.get("code") not in wanted:
                continue
            is_origin = i == 0
            sched = s.get("departure") if is_origin else s.get("arrival")
            day = (s.get("departureDay") if is_origin else s.get("arrivalDay")) or 1
            if not sched:
                raise RouteError(f"No scheduled time for {st.get('code')} in RailRadar's timetable.", status=502)
            new_stations.append({"code": st["code"], "name": st.get("name") or st["code"],
                                 "sched": sched, "day": int(day) - 1})   # RailRadar days start at 1

        config = self._read_config()
        trains = config.get("trains", [])
        removed = [t["train_no"] for t in trains if str(t.get("name", "")).startswith(PLACEHOLDER_PREFIX)]
        trains = [t for t in trains if not str(t.get("name", "")).startswith(PLACEHOLDER_PREFIX)]
        existing = next((t for t in trains if str(t["train_no"]) == str(info.get("number") or train_no)), None)
        if existing:   # tracking it for another route: keep the union of key stations, in route order
            keep = {s["code"] for s in existing["stations"]} | wanted
            order = {c: i for i, c in enumerate(codes)}
            merged = {s["code"]: s for s in existing["stations"] + new_stations if s["code"] in keep}
            existing["stations"] = sorted(merged.values(), key=lambda s: order.get(s["code"], 0))
            entry = existing
        else:
            entry = {"train_no": str(info.get("number") or train_no), "name": info.get("name") or train_no,
                     "stations": new_stations}
            run_days = info.get("runDays") or []
            if run_days and len(run_days) < 7:
                entry["runs_on"] = run_days
            trains.append(entry)
        config["trains"] = trains
        if not config.get("corridor") or "Example" in config.get("corridor", ""):
            names = {s["code"]: s["name"] for s in new_stations}
            config["corridor"] = f"{names.get(frm, frm)} – {names.get(to, to)}"

        tmp = self.config_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.config_path)
        return {"ok": True, "train": entry, "removedPlaceholders": removed, "quota": self.last_quota}


def _station(code: str) -> str:
    code = (code or "").strip().upper()
    if not STATION_RE.match(code):
        raise RouteError("Station codes are letters only, e.g. DURG or JBP.")
    return code
