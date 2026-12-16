"""Static site generator and shared page building blocks (layout, nav, train stats section)."""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

from .stats import BUCKETS, fmt_minutes

CHART_JS = "https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"
STATIC_DIR = Path(__file__).parent / "static"


def css() -> str:
    """The one stylesheet (tracker/static/style.css). Read on each call so edits show without a restart."""
    return (STATIC_DIR / "style.css").read_text(encoding="utf-8")


CSS = css()  # kept for importers that want the text once

# Chart.js can't read CSS classes, so the chart palette mirrors the .c-* swatches in style.css.
BUCKET_COLORS = {"on_time": "#15803d", "m15_60": "#d97706", "h1_3": "#c2410c", "h3_plus": "#991b1b", "cancelled": "#6b7280"}
DAY_LABELS = {
    "ran": "Ran", "partial": "Partly cancelled / short-terminated", "cancelled": "Cancelled",
    "diverted": "Diverted", "unknown": "Status unknown",
    "no_data_failed": "No data (collector failed)", "no_data_missing": "No data (not collected)",
}

NAV = [("home", "/", "Find trains"), ("tracked", "/#tracked", "Tracked trains"), ("live", "/search", "Live status")]
TRAIN_ICON = ('<svg viewBox="0 0 16 16" fill="none" stroke="#fff" stroke-width="1.6" stroke-linecap="round" '
              'stroke-linejoin="round"><rect x="3.5" y="1.8" width="9" height="9.5" rx="2"/><path d="M3.5 7h9"/>'
              '<circle cx="6" cy="9.2" r=".5" fill="#fff"/><circle cx="10" cy="9.2" r=".5" fill="#fff"/>'
              '<path d="M5.5 11.3 4 14.2M10.5 11.3l1.5 2.9"/></svg>')


def pct(v) -> str:
    return "–" if v is None else f"{v:.0f}%"


def delay_class(m) -> str:
    """CSS class for a delay in minutes: ok (≤15), warn (≤60), bad (more)."""
    if m is None:
        return ""
    return "ok" if m <= 15 else "warn" if m <= 60 else "bad"


def nav_bar(active: str | None, root: str = "/") -> str:
    """Local server pages (root "/") get the full nav. Static pages link only to the static index, relatively,
    so the site works from disk and under a sub-path like user.github.io/repo/."""
    nav = NAV if root == "/" else [("tracked", f"{root}index.html", "Tracked trains")]
    home = "/" if root == "/" else f"{root}index.html"
    items = "".join(
        f'<a class="item{" active" if key == active else ""}" href="{href}">{label}</a>' for key, href, label in nav)
    return (f'<nav class="nav"><div class="nav-inner"><a class="brand" href="{home}">'
            f'<span class="brand-mark">{TRAIN_ICON}</span>Train Punctuality</a>{items}</div></nav>')


def page(title: str, body: str, *, charts: bool = False, root: str = "", active: str | None = None) -> str:
    script = f'<script src="{CHART_JS}"></script>' if charts else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<link rel="stylesheet" href="{root}style.css">{script}
</head><body>{nav_bar(active, root)}<main>
{body}
<footer>Delays are measured against the timetable at each key station. Days with no data are shown
as gaps and are never counted as on time. Read-only, personal project.</footer>
</main></body></html>
"""


def bucket_bar(buckets: dict, total: int, thin: bool = False) -> str:
    cls = "bar thin" if thin else "bar"
    if not total:
        return f'<div class="{cls}"></div>'
    parts = "".join(
        f'<span class="c-{k}" style="width:{100 * buckets[k] / total:.2f}%" title="{escape(label)}: {buckets[k]}"></span>'
        for k, label in BUCKETS if buckets[k])
    return f'<div class="{cls}">{parts}</div>'


def bucket_legend() -> str:
    return '<div class="legend">' + "".join(
        f'<span><i class="c-{k}"></i>{escape(label)}</span>' for k, label in BUCKETS) + "</div>"


def demo_banner(sources: list[str]) -> str:
    if "demo" not in sources:
        return ""
    return ('<div class="alert alert-warn"><b>Demo data.</b> These numbers are made up by the demo source to '
            'test the pipeline. They are not real train performance.</div>')


def sample_line(t: dict) -> str:
    cov, dest = t["coverage"], t["destination_summary"]
    if not cov["since"]:
        return "No data collected yet."
    gaps = cov["no_data_failed"] + cov["no_data_missing"]
    gap_txt = f", {gaps} day(s) with no data" if gaps else ""
    return f"Data from {dest['runs']} runs since {cov['since']}{gap_txt}."


def has_measured_data(t: dict) -> bool:
    return any(s["runs"] for s in t["stations"])


def overview_section(stats: dict, train_href: str = "/train/") -> str:
    """The tracked-trains ranking (home page and static index). Static index passes train_href="train/"."""
    rows = []
    min_runs = stats["min_runs_for_percentiles"]
    for t in stats["trains"]:
        d = t["destination_summary"]
        p90 = (f'<span class="{delay_class(d["p90"])}">{fmt_minutes(d["p90"])}</span>' if d["enough_data"]
               else f'<span class="faint">needs {min_runs} runs</span>')
        since = t["coverage"]["since"]
        if not d["runs"]:
            rows.append(f"""<tr>
<td class="primary" data-label="Train"><a href="{train_href}{escape(t['train_no'])}.html"><b>{escape(t['train_no'])}</b> {escape(t['name'])}</a>
<span class="sub">{escape(t['origin'])} → {escape(t['destination'])}</span></td>
<td colspan="5" class="span-all faint small" data-label="">No runs collected yet</td>
</tr>""")
            continue
        rows.append(f"""<tr>
<td class="primary" data-label="Train"><a href="{train_href}{escape(t['train_no'])}.html"><b>{escape(t['train_no'])}</b> {escape(t['name'])}</a>
<span class="sub">{escape(t['origin'])} → {escape(t['destination'])}{' · since ' + escape(since) if since else ''}</span></td>
<td class="num" data-label="On time"><b>{pct(d['on_time_pct'])}</b></td>
<td data-label="Distribution">{bucket_bar(d['buckets'], d['runs'])}</td>
<td class="num" data-label="9 in 10 days within">{p90}</td>
<td class="num" data-label="Cancelled">{d['cancelled']}</td>
<td class="num" data-label="Runs">{d['runs']}</td>
</tr>""")
    if not rows:
        table = ('<div class="card empty"><h3>No tracked trains yet</h3>'
                 '<p class="small">Search a route above and press <b>Track</b> on a train.</p></div>')
    else:
        table = f"""<div class="table-wrap"><table class="stack">
<thead><tr><th>Train</th><th class="num">On time</th><th>Distribution at destination</th>
<th class="num">9 in 10 days within</th><th class="num">Cancelled</th><th class="num">Runs</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>{bucket_legend()}"""
    all_sources = sorted({s for t in stats["trains"] for s in t["sources"]})
    corridor = f' <span class="faint">· {escape(stats["corridor"])}</span>' if stats.get("corridor") else ""
    return f"""
<h2 id="tracked" style="scroll-margin-top:80px">Tracked trains{corridor}</h2>
<p class="muted small">From our own recorded running data. "On time" means within {stats['on_time_minutes']} minutes
of schedule at the destination. Updated {escape(stats['generated_on'])}.</p>
{demo_banner(all_sources)}
{table}
"""


def render_overview(stats: dict) -> str:
    """Static index (for hosting without the local server): tracked trains only."""
    body = (f"<h1>{escape(stats['corridor'] or 'Train punctuality')}</h1>"
            '<p class="lead">Route search and live status need the local server '
            "(<code>python -m tracker serve</code>).</p>" + overview_section(stats, train_href="train/"))
    return page(stats["corridor"] or "Train punctuality", body, root="", active="tracked")


def render_train(t: dict, stats: dict) -> str:
    return page(f"{t['train_no']} {t['name']}", train_body(t, stats), charts=has_measured_data(t), root="../")


def _stat(label: str, value: str, na: bool = False) -> str:
    return f'<div class="stat"><div class="v{" na" if na else ""}">{value}</div><div class="k">{escape(label)}</div></div>'


def train_body(t: dict, stats: dict, *, title: bool = True, **_ignored) -> str:
    """Our measured stats for one train (static page and the local profile)."""
    d = t["destination_summary"]
    min_runs = stats["min_runs_for_percentiles"]
    head = (f"<h1>{escape(t['train_no'])} {escape(t['name'])}</h1>" if title else "")
    head += f'<p class="muted small">{escape(t["origin"])} → {escape(t["destination"])} · {escape(sample_line(t))}</p>'
    head += demo_banner(t["sources"])

    if not has_measured_data(t):
        return head + ('<div class="card empty"><h3>No measured runs yet</h3>'
                       '<p class="small">Once the collector runs, this fills with the real distribution of delays: '
                       f'on-time rate, "9 out of 10 days" arrival, worst case, and trends. Percentiles appear after {min_runs} runs.</p></div>')

    need = f"needs {min_runs} runs"
    tiles = "".join([
        _stat(f"On time at {t['destination']}", pct(d["on_time_pct"]), d["on_time_pct"] is None),
        _stat("Median delay", fmt_minutes(d["median"]) if d["enough_data"] else need, not d["enough_data"]),
        _stat("9 in 10 days within", fmt_minutes(d["p90"]) if d["enough_data"] else need, not d["enough_data"]),
        _stat("Worst delay seen", fmt_minutes(d["worst"]), d["worst"] is None),
        _stat("Cancelled / short-terminated", str(d["cancelled"])),
    ])
    headline = (f'<p class="headline">{escape(t["headline"])}</p>' if t["headline"]
                else f'<p class="headline muted">Not enough runs yet for a reliable summary '
                     f'({d["runs_with_times"]} of {min_runs}).</p>')

    def mins(s, key):
        return fmt_minutes(s[key]) if s["enough_data"] else "–"

    station_rows = "".join(f"""<tr>
<td class="primary" data-label="Station"><b>{escape(s['name'])}</b><span class="code-tag">{escape(s['code'])}</span></td>
<td class="num" data-label="Scheduled">{escape(s['sched'])}{'<span class="plus">+' + str(s['day']) + 'd</span>' if s['day'] else ''}</td>
<td class="num" data-label="On time">{pct(s['on_time_pct'])}</td>
<td class="num" data-label="Median">{mins(s, 'median')}</td>
<td class="num" data-label="9 in 10 within">{mins(s, 'p90')}</td>
<td class="num" data-label="Worst">{fmt_minutes(s['worst'])}</td>
<td class="num" data-label="Cancelled">{s['cancelled']}</td>
<td data-label="Distribution">{bucket_bar(s['buckets'], s['runs'], thin=True)}</td>
<td class="num" data-label="Runs">{s['runs']}</td>
</tr>""" for s in t["stations"])

    def cmp_row(label, s):
        return (f'<tr><td class="primary" data-label="">{escape(label)}</td>'
                f'<td class="num" data-label="On time">{pct(s["on_time_pct"])}</td>'
                f'<td class="num" data-label="Median">{mins(s, "median")}</td>'
                f'<td class="num" data-label="9 in 10 within">{mins(s, "p90")}</td>'
                f'<td data-label="Distribution">{bucket_bar(s["buckets"], s["runs"], thin=True)}</td>'
                f'<td class="num" data-label="Runs">{s["runs"]}</td></tr>')

    tr = t["trend"]
    compare_rows = "".join([
        cmp_row("Weekdays", t["weekday"]), cmp_row("Weekends", t["weekend"]),
        cmp_row("Last 30 days", tr["last_30"]), cmp_row("Previous 30 days", tr["prev_30"]),
        cmp_row("Last 90 days", tr["last_90"]), cmp_row("Previous 90 days", tr["prev_90"]),
    ])
    month_rows = "".join(
        f'<tr><td class="primary" data-label="Month">{escape(m["month"])}</td>'
        f'<td class="num" data-label="On time">{pct(m["on_time_pct"])}</td>'
        f'<td class="num" data-label="Median">{mins(m, "median")}</td>'
        f'<td class="num" data-label="9 in 10 within">{mins(m, "p90")}</td>'
        f'<td class="num" data-label="Worst">{fmt_minutes(m["worst"])}</td>'
        f'<td data-label="Distribution">{bucket_bar(m["buckets"], m["runs"], thin=True)}</td>'
        f'<td class="num" data-label="Runs">{m["runs"]}</td></tr>' for m in t["monthly"])

    strip = "".join(
        f'<span class="d-{p["status"]}" title="{escape(p["date"])}: {escape(DAY_LABELS[p["status"]])}'
        f'{"" if p["delay"] is None else ", " + fmt_minutes(p["delay"])}"></span>' for p in t["series"])
    strip_legend = '<div class="legend">' + "".join(
        f'<span><i class="d-{k}"></i>{escape(v)}</span>' for k, v in DAY_LABELS.items()) + "</div>"

    chart_data = json.dumps({
        "labels": [p["date"] for p in t["series"]],
        "delays": [p["delay"] for p in t["series"]],
        "buckets": [d["buckets"][k] for k, _ in BUCKETS],
        "bucketLabels": [label for _, label in BUCKETS],
        "bucketColors": [BUCKET_COLORS[k] for k, _ in BUCKETS],
        "onTime": stats["on_time_minutes"],
    })

    return f"""{head}
{headline}
<div class="stats">{tiles}</div>

<h2>How late it arrives at {escape(t['destination'])}</h2>
<div class="card"><div class="chart-box"><canvas id="buckets"></canvas></div></div>

<h2>Delay by station</h2>
<div class="table-wrap"><table class="stack"><thead><tr><th>Station</th><th class="num">Scheduled</th><th class="num">On time</th>
<th class="num">Median</th><th class="num">9 in 10 within</th><th class="num">Worst</th>
<th class="num">Cancelled</th><th>Distribution</th><th class="num">Runs</th></tr></thead>
<tbody>{station_rows}</tbody></table></div>
{bucket_legend()}

<h2>Last 90 days at {escape(t['destination'])}</h2>
<div class="card"><div class="chart-box"><canvas id="trend"></canvas></div>
<p class="section-note">Gaps in the line are days with no arrival time (no data, or cancelled).</p>
<div class="strip">{strip}</div>{strip_legend}</div>

<h2>Weekday vs weekend, and trend</h2>
<div class="table-wrap"><table class="stack"><thead><tr><th></th><th class="num">On time</th><th class="num">Median</th>
<th class="num">9 in 10 within</th><th>Distribution</th><th class="num">Runs</th></tr></thead>
<tbody>{compare_rows}</tbody></table></div>

<h2>By month</h2>
<div class="table-wrap"><table class="stack"><thead><tr><th>Month</th><th class="num">On time</th><th class="num">Median</th>
<th class="num">9 in 10 within</th><th class="num">Worst</th><th>Distribution</th><th class="num">Runs</th></tr></thead>
<tbody>{month_rows}</tbody></table></div>

<p class="section-note">Median and 90th percentile are hidden until there are at least {min_runs} runs.
"On time" counts cancellations at that station as not on time.</p>

<script>
(() => {{
const D = {chart_data};
Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
Chart.defaults.color = '#8a93a3';
Chart.defaults.borderColor = '#eef0f3';
new Chart(document.getElementById('buckets'), {{
  type: 'bar',
  data: {{ labels: D.bucketLabels, datasets: [{{ data: D.buckets, backgroundColor: D.bucketColors, borderRadius: 4, maxBarThickness: 56 }}] }},
  options: {{ maintainAspectRatio: false, plugins: {{ legend: {{ display: false }} }},
             scales: {{ x: {{ grid: {{ display: false }} }}, y: {{ beginAtZero: true, ticks: {{ precision: 0 }} }} }} }}
}});
new Chart(document.getElementById('trend'), {{
  type: 'line',
  data: {{ labels: D.labels, datasets: [
    {{ label: 'Delay (min)', data: D.delays, borderColor: '#2563eb', backgroundColor: '#2563eb',
       pointRadius: 2, borderWidth: 1.5, spanGaps: false }},
    {{ label: 'On-time limit', data: D.labels.map(() => D.onTime), borderColor: '#15803d',
       borderDash: [4, 4], pointRadius: 0, borderWidth: 1 }}
  ] }},
  options: {{ maintainAspectRatio: false, interaction: {{ mode: 'index', intersect: false }},
             plugins: {{ legend: {{ labels: {{ boxWidth: 10, boxHeight: 10 }} }} }},
             scales: {{ x: {{ grid: {{ display: false }}, ticks: {{ maxTicksLimit: 8 }} }}, y: {{ title: {{ display: true, text: 'Minutes late' }} }} }} }}
}});
}})();
</script>
"""


def build_site(stats: dict, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    (out / "train").mkdir(parents=True, exist_ok=True)
    for old in (out / "train").glob("*.html"):   # trains no longer tracked must not stay published
        old.unlink()
    (out / "style.css").write_text(css(), encoding="utf-8")
    (out / "index.html").write_text(render_overview(stats), encoding="utf-8")
    for t in stats["trains"]:
        (out / "train" / f"{t['train_no']}.html").write_text(render_train(t, stats), encoding="utf-8")
    (out / "stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    return out
