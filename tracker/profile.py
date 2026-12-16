"""Train profile page (local server): everything we know about one train.

1. Our measured stats, if we track the train (same content as the static train page).
2. RailRadar: train details, every stop with timetable and RailRadar's AVERAGE delay
   (labelled: not our data, period not stated).
3. Current run, loaded on demand (1 request).
"""

from __future__ import annotations

import json
from html import escape

from .routes import TRAIN_RE, RouteError, RouteService
from .site import delay_class, has_measured_data, page, train_body
from .stats import fmt_minutes

DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _days(run_days: list) -> str:
    if not run_days or len(run_days) == 7:
        return "Daily"
    return " ".join(d[:3].title() for d in DAY_NAMES if d in run_days)


def _clock(hhmm: str | None, day: int | None) -> str:
    if not hhmm:
        return ""
    extra = (day or 1) - 1
    return escape(hhmm) + (f'<span class="plus">+{extra}d</span>' if extra else "")


def _delay_cell(m, label: str) -> str:
    if m is None:
        return f'<td class="num faint" data-label="{label}">–</td>'
    return f'<td class="num {delay_class(m)}" data-label="{label}">{"on time" if m <= 0 else fmt_minutes(m)}</td>'


def _when(ts: str | None) -> str:
    return ts[:16] if ts else "never"


def _try(call):
    try:
        body, _ = call()
        return body.get("data") or {}, None
    except RouteError as exc:
        return None, exc


def _stat(label: str, value: str) -> str:
    return f'<div class="stat"><div class="v">{value}</div><div class="k">{label}</div></div>'


def render_profile(train_no: str, routes: RouteService, measured: tuple | None,
                   key_stations: set[str] | None = None) -> tuple[int, str]:
    """Return (HTTP status, HTML). `measured` is (train stats, all stats) for a tracked train."""
    if not TRAIN_RE.match(train_no or ""):
        return 400, page("Bad train number", '<h1>Bad train number</h1>', root="/")
    spent_before = routes.requests_spent
    sched, sched_err = _try(lambda: routes.schedule(train_no))
    delay, delay_err = _try(lambda: routes.delay(train_no))
    spent = routes.requests_spent - spent_before

    if sched is None and measured is None:
        status = sched_err.status if sched_err and sched_err.status in (404, 429) else 502
        msg = f"<b>{escape(sched_err.code or 'Error')}</b> {escape(str(sched_err))}" if sched_err else ""
        return status, page(f"Train {train_no}", (
            f'<h1>Train {escape(train_no)}</h1>'
            f'<div class="alert alert-error">Could not load this train from RailRadar. {msg}</div>'), root="/")

    info = (sched or {}).get("train") or {}
    name = info.get("name") or (measured[0]["name"] if measured else "")
    number = info.get("number") or train_no
    tracked = measured is not None
    key_stations = key_stations or set()

    # ---- header ---------------------------------------------------------------------
    src, dst = info.get("source") or {}, info.get("destination") or {}
    chips = [escape(x) for x in (info.get("type"), _days(info.get("runDays") or [])) if x]
    if info.get("distance"):
        chips.append(f"{info['distance']:.0f} km")
    if info.get("duration"):
        chips.append(f"{fmt_minutes(info['duration'])} end to end")
    if info.get("avgSpeed"):
        chips.append(f"avg {info['avgSpeed']} km/h")
    if info.get("classes"):
        chips.append(escape(" · ".join(info["classes"])))
    ret = info.get("returnTrain")
    if ret and TRAIN_RE.match(str(ret)):
        chips.append(f'return <a href="/train/{escape(str(ret))}">{escape(str(ret))}</a>')

    if tracked:
        action = '<span class="badge badge-ok">✓ Tracked</span>'
    else:
        action = (f'<button class="btn btn-primary btn-sm" id="track" data-from="{escape(src.get("code") or "")}" '
                  f'data-to="{escape(dst.get("code") or "")}">Track this train</button>')
    parts = [
        f'<div id="profile" data-train="{escape(number)}"></div>',
        '<div class="profile-head"><div>'
        f"<h1>{escape(number)} {escape(name)}</h1>"
        f'<p class="muted" style="margin:0">{escape(src.get("name") or "")} → {escape(dst.get("name") or "")}</p>'
        f'</div><div class="form-row" style="align-items:center">{action}'
        f'<a class="btn btn-secondary btn-sm" href="/search?train={escape(number)}">Live status</a></div></div>',
        '<div class="chips">' + "".join(f'<span class="chip">{c}</span>' for c in chips) + "</div>",
    ]

    # ---- 1. our measured data ---------------------------------------------------------
    parts.append("<h2>Our measured performance</h2>")
    if tracked:
        parts.append(train_body(measured[0], measured[1], title=False))
    else:
        parts.append('<div class="card empty"><h3>Not tracked yet</h3><p class="small">We only record real running '
                     'history for tracked trains. Press <b>Track this train</b> to start.</p></div>')

    # ---- 2. RailRadar stops + averages ----------------------------------------------------
    sched_at, delay_at = routes.fetched_at("schedule", train_no), routes.fetched_at("delay", train_no)
    parts.append(
        '<h2>Stops and average delay <span class="badge">RailRadar</span></h2>'
        '<div class="toolbar"><span>RailRadar\'s timetable and averages, <b>not our measurements</b>. '
        'The period isn\'t stated, and averages hide the bad days. '
        f'Timetable fetched {escape(_when(sched_at))}, averages {escape(_when(delay_at))} IST.</span>'
        '<button class="btn btn-secondary btn-sm" id="refresh-train">Refresh train data '
        '<span class="cost">2 req</span></button></div>')
    if delay:
        summ = delay.get("summary") or {}
        worst = summ.get("maxDelayStation") or {}
        tiles = []
        if summ.get("punctualityPercentage") is not None:
            tiles.append(_stat("Punctuality (RailRadar)", f"{escape(str(summ['punctualityPercentage']))}%"))
        if summ.get("averageArrivalDelayMinutes") is not None:
            m = summ["averageArrivalDelayMinutes"]
            tiles.append(_stat("Average arrival delay", f'<span class="{delay_class(m)}">{fmt_minutes(m)}</span>'))
        if worst.get("stationName"):
            m = worst.get("delayMinutes")
            tiles.append(_stat(f"Worst: {escape(worst['stationName'])}",
                               f'<span class="{delay_class(m)}">{fmt_minutes(m)}</span>'))
        if tiles:
            parts.append('<div class="stats" style="margin:0 0 14px">' + "".join(tiles) + "</div>")
    elif delay_err:
        parts.append(f'<div class="alert alert-warn">RailRadar averages unavailable: {escape(str(delay_err))}</div>')

    avg = {s.get("stationCode"): s for s in (delay or {}).get("route") or []}
    halts = [s for s in (sched or {}).get("route") or [] if s.get("isHalt", True)]
    if halts:
        max_delay = max([1] + [max(a.get("arrivalDelayMinutes") or 0, a.get("departureDelayMinutes") or 0)
                               for a in avg.values()])
        rows = []
        for s in halts:
            st = s.get("station") or {}
            code = st.get("code") or ""
            a = avg.get(code) or {}
            arr_d = a.get("arrivalDelayMinutes") if s.get("arrival") else None
            dep_d = a.get("departureDelayMinutes") if s.get("departure") else None
            worst_d = max(x for x in (arr_d, dep_d, 0) if x is not None)
            swatch = {"ok": "c-on_time", "warn": "c-m15_60", "bad": "c-h1_3"}[delay_class(worst_d)]
            bar = (f'<div class="bar thin"><span class="{swatch}" style="width:{100 * worst_d / max_delay:.0f}%">'
                   "</span></div>") if a else ""
            key = ' <span class="badge badge-accent">key station</span>' if code in key_stations else ""
            sub = " · ".join(x for x in (
                f"PF {escape(str(s['platform']))}" if s.get("platform") else "",
                f"{s['haltMinutes']} min halt" if s.get("haltMinutes") else "",
                f"{s.get('distance', 0):.0f} km") if x)
            rows.append(
                f'<tr><td class="primary" data-label="Station"><b>{escape(st.get("name") or code)}</b>'
                f'<span class="code-tag">{escape(code)}</span>{key}<span class="sub">{sub}</span></td>'
                f'<td class="num" data-label="Arrives">{_clock(s.get("arrival"), s.get("arrivalDay"))}</td>'
                f'<td class="num" data-label="Departs">{_clock(s.get("departure"), s.get("departureDay"))}</td>'
                f'{_delay_cell(arr_d, "Avg. late arr.")}{_delay_cell(dep_d, "Avg. late dep.")}'
                f'<td data-label="">{bar}</td></tr>')
        parts.append('<div class="table-wrap"><table class="stack"><thead><tr><th>Station</th><th class="num">Arrives</th>'
                     '<th class="num">Departs</th><th class="num">Avg. late arr.</th><th class="num">Avg. late dep.</th>'
                     '<th></th></tr></thead><tbody>' + "".join(rows) + "</tbody></table></div>")
    elif sched_err:
        parts.append(f'<div class="alert alert-warn">Timetable unavailable: {escape(str(sched_err))}</div>')

    # ---- 3. current run ----------------------------------------------------------------------
    stored_live = routes.store.get("live", f"{number.upper()}|current")
    label = "Refresh current run" if stored_live else "Load current run"
    parts.append('<h2>Current run</h2><div class="toolbar"><span id="liveage">'
                 + ("" if stored_live else "Not loaded yet.") + "</span>"
                 f'<button class="btn btn-secondary btn-sm" id="live">{label} <span class="cost">1 req</span></button></div>'
                 '<div id="liveout"></div>')
    if stored_live:
        payload = json.dumps({"ok": True, "body": stored_live["body"], "fetchedAt": stored_live["fetched_at"]})
        parts.append('<script type="application/json" id="stored-live">'
                     + payload.replace("</", "<\\/") + "</script>")
    cost = (f"Opening this profile used {spent} API request(s); it's stored now, so next time it's free."
            if spent else "Everything on this page came from stored data (0 requests).")
    parts.append(f'<p class="section-note" style="margin-top:28px">{cost}</p>')
    parts.append('<script src="/static/common.js"></script><script src="/static/profile.js"></script>')
    charts = tracked and has_measured_data(measured[0])
    return 200, page(f"{number} {name}", "\n".join(parts), charts=charts, root="/")
