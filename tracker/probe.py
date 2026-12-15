"""Probe: fetch one RailRadar response, save it raw, and describe its shape.

Touches no database. Each call spends one request of the monthly quota.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .railradar_api import RailRadarClient, error_of

IST = timezone(timedelta(hours=5, minutes=30))

# Fields we hope to find per station, and what the tracker would use them for.
WANTED = {
    "scheduledArrival": "scheduled arrival",
    "scheduledDeparture": "scheduled departure (origin)",
    "actualArrival": "actual arrival  <- needed for the destination",
    "actualDeparture": "actual departure",
    "delayArrival": "arrival delay",
    "delayDeparture": "departure delay",
    "status": "per-station status",
}


def describe_live(data: dict) -> list[str]:
    out = []
    d = data.get("data") or {}
    out.append(f"train: {d.get('trainNumber')} {d.get('trainName')}  start date: {d.get('startDate')}")
    out.append(f"status: {d.get('status')!r}  isLive: {d.get('isLive')}  trackingMode: {d.get('trackingMode')!r}"
               f"  delayMinutes: {d.get('delayMinutes')}  lastUpdatedAt: {d.get('lastUpdatedAt')}")
    out.append(f"meta.source: {(data.get('meta') or {}).get('source')!r}")
    out.append(f"top-level data fields: {', '.join(sorted(d))}")

    route = d.get("route") or []
    halts = [s for s in route if s.get("isHalt")]
    out.append(f"\nroute: {len(route)} points, {len(halts)} halts")
    seen = Counter(k for s in route for k in s)
    seen_halts = Counter(k for s in halts for k in s)
    out.append("per-station fields (present on how many halts / all points):")
    for k in sorted(seen):
        out.append(f"  {k:<24} {seen_halts.get(k, 0):>4} / {seen[k]}")
    out.append("\nfields the tracker needs:")
    for k, why in WANTED.items():
        out.append(f"  [{'x' if seen_halts.get(k) else ' '}] {k:<20} {why}")
    statuses = Counter(str(s.get("status")) for s in route)
    out.append(f"\nper-station status values: {dict(statuses)}")

    if halts:
        out.append("\nhalts (first 3, last 2):")
        for s in halts[:3] + (halts[-2:] if len(halts) > 5 else halts[3:]):
            out.append("  " + json.dumps({k: v for k, v in s.items() if k not in ("coachPosition",)},
                                         ensure_ascii=False))
    exc = d.get("exceptions")
    out.append(f"\nexceptions: {json.dumps(exc, ensure_ascii=False)[:800]}")
    return out


def describe_schedule(data: dict) -> list[str]:
    d = data.get("data") or {}
    route = d.get("route") or []
    out = [f"schedule fields: {', '.join(sorted(d))}", f"runDays: {d.get('runDays')}",
           f"route: {len(route)} stops"]
    for s in route[:3] + route[-2:]:
        out.append("  " + json.dumps({k: v for k, v in s.items() if k != "coachPosition"}, ensure_ascii=False))
    return out


def run_probe(train_no: str, run_date: date | None, out_dir: Path, schedule: bool,
              client: RailRadarClient | None = None) -> int:
    client = client or RailRadarClient()
    run_date = run_date or (datetime.now(IST).date() - timedelta(days=1))
    out_dir.mkdir(parents=True, exist_ok=True)
    calls = [("live", lambda: client.live(train_no, run_date.isoformat()),
              out_dir / f"{train_no}_{run_date.isoformat()}_live.json", describe_live)]
    if schedule:
        calls.append(("schedule", lambda: client.schedule(train_no),
                      out_dir / f"{train_no}_schedule.json", describe_schedule))

    worst = 0
    for name, call, path, describe in calls:
        resp = call()
        path.write_text(resp.body, encoding="utf-8")
        print(f"=== {name}: HTTP {resp.status}  (raw saved to {path})")
        if resp.quota:
            print("quota: " + ", ".join(f"{k}={v}" for k, v in sorted(resp.quota.items())))
        if resp.status != 200:
            code, msg = error_of(resp)
            print(f"error: {code}: {msg}")
            worst = 1
            continue
        try:
            print("\n".join(describe(resp.json())))
        except ValueError:
            print("response was not JSON")
            worst = 1
        print()
    return worst
