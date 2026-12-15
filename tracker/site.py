"""Static site generator: one overview page plus one page per train."""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

from .stats import BUCKETS, fmt_minutes

CHART_JS = "https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"

CSS = """
:root { --fg:#1d2330; --muted:#5f6b7a; --line:#e3e7ee; --bg:#fafbfc; --card:#fff;
        --good:#2f8a57; --warn:#c28a12; --bad:#c2410c; --worse:#8f1d1d; --none:#b8c0cc; }
* { box-sizing: border-box; }
body { margin:0; font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; color:var(--fg); background:var(--bg); }
main { max-width: 980px; margin: 0 auto; padding: 24px 20px 64px; }
a { color: #1f5fbf; text-decoration: none; } a:hover { text-decoration: underline; }
h1 { font-size: 26px; margin: 8px 0 4px; } h2 { font-size: 18px; margin: 32px 0 10px; }
.muted { color: var(--muted); } .small { font-size: 13px; }
.banner { background:#fff4d6; border:1px solid #f0d58a; padding:10px 14px; border-radius:8px; margin:12px 0; }
.headline { font-size: 20px; font-weight: 600; margin: 16px 0 4px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; }
.tiles { display:grid; grid-template-columns: repeat(auto-fit, minmax(150px,1fr)); gap:12px; margin-top:16px; }
.tile .v { font-size: 24px; font-weight: 650; } .tile .k { color: var(--muted); font-size: 13px; }
table { width:100%; border-collapse: collapse; background:var(--card); border:1px solid var(--line); border-radius:10px; overflow:hidden; }
th, td { padding: 8px 10px; text-align: left; border-bottom: 1px solid var(--line); font-variant-numeric: tabular-nums; }
th { font-size: 13px; color: var(--muted); font-weight: 600; background: #f4f6f9; }
td.num, th.num { text-align: right; }
.bar { display:flex; height: 12px; border-radius: 6px; overflow: hidden; min-width: 160px; background: var(--line); }
.bar span { display:block; height:100%; }
.legend { display:flex; flex-wrap:wrap; gap:12px; font-size:13px; color:var(--muted); margin-top:8px; }
.legend i { display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:4px; vertical-align:-1px; }
.strip { display:flex; flex-wrap:wrap; gap:2px; }
.strip span { width:9px; height:18px; border-radius:2px; }
.chart-box { position: relative; height: 260px; }
footer { margin-top: 40px; font-size: 13px; color: var(--muted); }
"""

BUCKET_COLORS = {
    "on_time": "#2f8a57", "m15_60": "#c28a12", "h1_3": "#c2410c",
    "h3_plus": "#8f1d1d", "cancelled": "#6b7280",
}
DAY_COLORS = {
    "ran": "#2f8a57", "partial": "#c2410c", "cancelled": "#6b7280", "diverted": "#7c3aed",
    "unknown": "#b8c0cc", "no_data_failed": "#e5e7eb", "no_data_missing": "#f3f4f6",
}
DAY_LABELS = {
    "ran": "Ran", "partial": "Partly cancelled / short-terminated", "cancelled": "Cancelled",
    "diverted": "Diverted", "unknown": "Status unknown",
    "no_data_failed": "No data (collector failed)", "no_data_missing": "No data (not collected)",
}


def pct(v) -> str:
    return "–" if v is None else f"{v:.0f}%"


def page(title: str, body: str, *, charts: bool = False, root: str = "") -> str:
    script = f'<script src="{CHART_JS}"></script>' if charts else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<link rel="stylesheet" href="{root}style.css">{script}
</head><body><main>
{body}
<footer>Delays are measured against the timetable at each key station. Days with no data are shown
as gaps and are never counted as on time. Read-only, personal project.</footer>
</main></body></html>
"""


def bucket_bar(buckets: dict, total: int) -> str:
    if not total:
        return '<div class="bar"></div>'
    parts = "".join(
        f'<span style="width:{100 * buckets[k] / total:.2f}%;background:{BUCKET_COLORS[k]}" '
        f'title="{escape(label)}: {buckets[k]}"></span>'
        for k, label in BUCKETS if buckets[k]
    )
    return f'<div class="bar">{parts}</div>'


def bucket_legend() -> str:
    return '<div class="legend">' + "".join(
        f'<span><i style="background:{BUCKET_COLORS[k]}"></i>{escape(label)}</span>' for k, label in BUCKETS
    ) + "</div>"


def demo_banner(sources: list[str]) -> str:
    if "demo" not in sources:
        return ""
    return ('<div class="banner"><b>Demo data.</b> These numbers are made up by the demo source to '
            'test the pipeline. They are not real train performance.</div>')


def sample_line(t: dict) -> str:
    cov, dest = t["coverage"], t["destination_summary"]
    if not cov["since"]:
        return "No data collected yet."
    gaps = cov["no_data_failed"] + cov["no_data_missing"]
    gap_txt = f", {gaps} day(s) with no data" if gaps else ""
    return f"Data from {dest['runs']} runs since {cov['since']}{gap_txt}."


def render_overview(stats: dict) -> str:
    rows = []
    for i, t in enumerate(stats["trains"], 1):
        d = t["destination_summary"]
        p90 = fmt_minutes(d["p90"]) if d["enough_data"] else f'<span class="muted">needs {stats["min_runs_for_percentiles"]} runs</span>'
        rows.append(f"""<tr>
<td class="num">{i}</td>
<td><a href="train/{escape(t['train_no'])}.html"><b>{escape(t['train_no'])}</b> {escape(t['name'])}</a><br>
<span class="muted small">{escape(t['origin'])} → {escape(t['destination'])}</span></td>
<td class="num"><b>{pct(d['on_time_pct'])}</b></td>
<td>{bucket_bar(d['buckets'], d['runs'])}</td>
<td class="num">{p90}</td>
<td class="num">{d['cancelled']}</td>
<td class="num">{d['runs']}</td>
<td class="small muted">{escape(t['coverage']['since'] or '–')}</td>
</tr>""")
    all_sources = sorted({s for t in stats["trains"] for s in t["sources"]})
    body = f"""
<h1>{escape(stats['corridor'] or 'Train punctuality')}</h1>
<p class="muted">How reliably these trains reach their destination, from recorded running data.
"On time" means within {stats['on_time_minutes']} minutes of schedule. Updated {escape(stats['generated_on'])}.</p>
<p class="small"><a href="/search">Live train search</a> <span class="muted">(only when running <code>python -m tracker serve</code>)</span></p>
{demo_banner(all_sources)}
<table>
<thead><tr><th class="num">#</th><th>Train</th><th class="num">On time</th><th>Distribution at destination</th>
<th class="num">9 in 10 days within</th><th class="num">Cancelled</th><th class="num">Runs</th><th>Since</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
{bucket_legend()}
"""
    return page(stats["corridor"] or "Train punctuality", body)


def render_train(t: dict, stats: dict) -> str:
    d = t["destination_summary"]
    min_runs = stats["min_runs_for_percentiles"]
    need = f"needs {min_runs} runs"

    def tile(k, v):
        return f'<div class="card tile"><div class="v">{v}</div><div class="k">{escape(k)}</div></div>'

    tiles = "".join([
        tile(f"On time at {t['destination']}", pct(d["on_time_pct"])),
        tile("Median delay", fmt_minutes(d["median"]) if d["enough_data"] else need),
        tile("9 in 10 days within", fmt_minutes(d["p90"]) if d["enough_data"] else need),
        tile("Worst delay seen", fmt_minutes(d["worst"])),
        tile("Cancelled / short-terminated", str(d["cancelled"])),
    ])
    headline = (f'<p class="headline">{escape(t["headline"])}</p>' if t["headline"]
                else f'<p class="headline muted">Not enough runs yet for a reliable summary '
                     f'({d["runs_with_times"]} of {min_runs}).</p>')

    station_rows = "".join(f"""<tr>
<td><b>{escape(s['name'])}</b> <span class="muted small">{escape(s['code'])}</span></td>
<td class="num">{escape(s['sched'])}{' <span class="muted small">+' + str(s['day']) + 'd</span>' if s['day'] else ''}</td>
<td class="num">{pct(s['on_time_pct'])}</td>
<td class="num">{fmt_minutes(s['median']) if s['enough_data'] else '–'}</td>
<td class="num">{fmt_minutes(s['p90']) if s['enough_data'] else '–'}</td>
<td class="num">{fmt_minutes(s['worst'])}</td>
<td class="num">{s['cancelled']}</td>
<td>{bucket_bar(s['buckets'], s['runs'])}</td>
<td class="num">{s['runs']}</td>
</tr>""" for s in t["stations"])

    month_rows = "".join(f"""<tr><td>{escape(m['month'])}</td><td class="num">{pct(m['on_time_pct'])}</td>
<td class="num">{fmt_minutes(m['median']) if m['enough_data'] else '–'}</td>
<td class="num">{fmt_minutes(m['p90']) if m['enough_data'] else '–'}</td>
<td class="num">{fmt_minutes(m['worst'])}</td><td>{bucket_bar(m['buckets'], m['runs'])}</td>
<td class="num">{m['runs']}</td></tr>""" for m in t["monthly"]) or '<tr><td colspan="7" class="muted">No data yet.</td></tr>'

    def cmp_row(label, s):
        return (f"<tr><td>{escape(label)}</td><td class=\"num\">{pct(s['on_time_pct'])}</td>"
                f"<td class=\"num\">{fmt_minutes(s['median']) if s['enough_data'] else '–'}</td>"
                f"<td class=\"num\">{fmt_minutes(s['p90']) if s['enough_data'] else '–'}</td>"
                f"<td>{bucket_bar(s['buckets'], s['runs'])}</td><td class=\"num\">{s['runs']}</td></tr>")

    tr = t["trend"]
    compare_rows = "".join([
        cmp_row("Weekdays", t["weekday"]), cmp_row("Weekends", t["weekend"]),
        cmp_row("Last 30 days", tr["last_30"]), cmp_row("Previous 30 days", tr["prev_30"]),
        cmp_row("Last 90 days", tr["last_90"]), cmp_row("Previous 90 days", tr["prev_90"]),
    ])

    strip = "".join(
        f'<span style="background:{DAY_COLORS[p["status"]]}" title="{escape(p["date"])}: '
        f'{escape(DAY_LABELS[p["status"]])}{"" if p["delay"] is None else ", " + fmt_minutes(p["delay"])}"></span>'
        for p in t["series"]
    )
    strip_legend = '<div class="legend">' + "".join(
        f'<span><i style="background:{DAY_COLORS[k]};border:1px solid #d1d5db"></i>{escape(v)}</span>'
        for k, v in DAY_LABELS.items()
    ) + "</div>"

    chart_data = json.dumps({
        "labels": [p["date"] for p in t["series"]],
        "delays": [p["delay"] for p in t["series"]],
        "buckets": [d["buckets"][k] for k, _ in BUCKETS],
        "bucketLabels": [label for _, label in BUCKETS],
        "bucketColors": [BUCKET_COLORS[k] for k, _ in BUCKETS],
        "onTime": stats["on_time_minutes"],
    })

    body = f"""
<p class="small"><a href="../index.html">← All trains</a></p>
<h1>{escape(t['train_no'])} {escape(t['name'])}</h1>
<p class="muted">{escape(t['origin'])} → {escape(t['destination'])} · {escape(sample_line(t))}</p>
{demo_banner(t['sources'])}
{headline}
<div class="tiles">{tiles}</div>

<h2>How late it arrives at {escape(t['destination'])}</h2>
<div class="card"><div class="chart-box"><canvas id="buckets"></canvas></div></div>

<h2>Delay by station</h2>
<table><thead><tr><th>Station</th><th class="num">Scheduled</th><th class="num">On time</th>
<th class="num">Median</th><th class="num">9 in 10 within</th><th class="num">Worst</th>
<th class="num">Cancelled</th><th>Distribution</th><th class="num">Runs</th></tr></thead>
<tbody>{station_rows}</tbody></table>
{bucket_legend()}

<h2>Last 90 days at {escape(t['destination'])}</h2>
<div class="card"><div class="chart-box"><canvas id="trend"></canvas></div>
<p class="small muted">Gaps in the line are days with no arrival time (no data, or cancelled).</p>
<div class="strip">{strip}</div>{strip_legend}</div>

<h2>Weekday vs weekend, and trend</h2>
<table><thead><tr><th></th><th class="num">On time</th><th class="num">Median</th>
<th class="num">9 in 10 within</th><th>Distribution</th><th class="num">Runs</th></tr></thead>
<tbody>{compare_rows}</tbody></table>

<h2>By month</h2>
<table><thead><tr><th>Month</th><th class="num">On time</th><th class="num">Median</th>
<th class="num">9 in 10 within</th><th class="num">Worst</th><th>Distribution</th><th class="num">Runs</th></tr></thead>
<tbody>{month_rows}</tbody></table>

<p class="small muted">Median and 90th percentile are hidden until there are at least {min_runs} runs.
"On time" counts cancellations at that station as not on time.</p>

<script>
const D = {chart_data};
new Chart(document.getElementById('buckets'), {{
  type: 'bar',
  data: {{ labels: D.bucketLabels, datasets: [{{ data: D.buckets, backgroundColor: D.bucketColors }}] }},
  options: {{ maintainAspectRatio: false, plugins: {{ legend: {{ display: false }} }},
             scales: {{ y: {{ beginAtZero: true, title: {{ display: true, text: 'Runs' }}, ticks: {{ precision: 0 }} }} }} }}
}});
new Chart(document.getElementById('trend'), {{
  type: 'line',
  data: {{ labels: D.labels, datasets: [
    {{ label: 'Delay (min)', data: D.delays, borderColor: '#1f5fbf', backgroundColor: '#1f5fbf',
       pointRadius: 2, borderWidth: 1.5, spanGaps: false }},
    {{ label: 'On-time limit', data: D.labels.map(() => D.onTime), borderColor: '#2f8a57',
       borderDash: [4, 4], pointRadius: 0, borderWidth: 1 }}
  ] }},
  options: {{ maintainAspectRatio: false, interaction: {{ mode: 'index', intersect: false }},
             scales: {{ y: {{ title: {{ display: true, text: 'Minutes late' }} }},
                       x: {{ ticks: {{ maxTicksLimit: 10 }} }} }} }}
}});
</script>
"""
    return page(f"{t['train_no']} {t['name']}", body, charts=True, root="../")


def build_site(stats: dict, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    (out / "train").mkdir(parents=True, exist_ok=True)
    (out / "style.css").write_text(CSS, encoding="utf-8")
    (out / "index.html").write_text(render_overview(stats), encoding="utf-8")
    for t in stats["trains"]:
        (out / "train" / f"{t['train_no']}.html").write_text(render_train(t, stats), encoding="utf-8")
    (out / "stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    return out
