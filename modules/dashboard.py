"""Generates a self-contained static HTML pipeline snapshot (`dashboard.html`)."""
from __future__ import annotations

import datetime
import json
import pathlib
from typing import Any

from .db import JobDB

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>JobAgent Pro v5 — Pipeline Snapshot</title>
<style>
  :root { --bg: #0f172a; --card: #1e293b; --border: #334155; --text: #f1f5f9; --muted: #94a3b8; --accent: #38bdf8; }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
         background: var(--bg); color: var(--text); line-height: 1.5; padding: 24px; }
  .wrap { max-width: 1260px; margin: 0 auto; }
  header { display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 12px; margin-bottom: 18px; }
  h1 { margin: 0; font-size: 1.45rem; }
  .meta { color: var(--muted); font-size: 0.85rem; }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px; margin-bottom: 18px; }
  .kpi { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
  .kpi .num { font-size: 1.55rem; font-weight: 700; }
  .kpi .lbl { font-size: 0.76rem; text-transform: uppercase; color: var(--muted); letter-spacing: 0.05em; }
  .controls { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 16px; }
  input, select { background: var(--card); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 8px 12px; font-size: 0.9rem; }
  input { flex: 1; min-width: 220px; }
  table { width: 100%; border-collapse: collapse; background: var(--card); border-radius: 10px; overflow: hidden; border: 1px solid var(--border); }
  th, td { text-align: left; padding: 11px 12px; border-bottom: 1px solid var(--border); vertical-align: top; font-size: 0.88rem; }
  th { background: #162033; color: var(--muted); font-weight: 600; font-size: 0.76rem; text-transform: uppercase; }
  tr:hover { background: rgba(56, 189, 248, 0.05); }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; }
  .s5, .s4 { background: rgba(34,197,94,0.18); color: #86efac; }
  .s3 { background: rgba(245,158,11,0.18); color: #fcd34d; }
  .s2, .s1 { background: rgba(239,68,68,0.18); color: #fca5a5; }
  .ats { background: rgba(56,189,248,0.16); color: #7dd3fc; }
  .st { background: rgba(148,163,184,0.16); color: #e2e8f0; text-transform: capitalize; }
  a { color: var(--accent); text-decoration: none; }
  .muted { color: var(--muted); font-size: 0.82rem; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>JobAgent Pro v5 — Pipeline Snapshot</h1>
      <div class="meta">Generated __GENERATED_AT__ &middot; Token Usage: __USAGE_SUMMARY__</div>
    </div>
    <div class="meta">For live Kanban drag-and-drop &amp; resume editing run: <code>python agent.py ui --open</code></div>
  </header>
  <section class="kpis" id="kpis"></section>
  <section class="controls">
    <input id="q" type="search" placeholder="Filter company, title, location, keywords..." />
    <select id="minScore"><option value="0">All scores</option><option value="4" selected>4+ / 5</option><option value="5">5 / 5</option></select>
    <select id="statusFilter">
      <option value="">All statuses</option><option value="shortlisted">Shortlisted</option><option value="tailored">Tailored</option>
      <option value="applied">Applied</option><option value="interview">Interview</option><option value="offer">Offer</option>
    </select>
  </section>
  <table>
    <thead><tr><th>ID</th><th>Scores</th><th>Role &amp; Fit</th><th>Status</th><th>Links &amp; Artifacts</th></tr></thead>
    <tbody id="rows"></tbody>
  </table>
</div>
<script>
const JOBS = __JOBS_JSON__;
const STATS = __STATS_JSON__;
document.getElementById("kpis").innerHTML = [["total","Total"],["shortlisted","Shortlisted"],["tailored","Tailored"],["applied","Applied"],["interview","Interviews"],["offer","Offers"]]
  .map(([k,l]) => `<div class="kpi"><div class="num">${STATS[k]||0}</div><div class="lbl">${l}</div></div>`).join("");
const esc = s => String(s||"").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function render() {
  const q = document.getElementById("q").value.trim().toLowerCase();
  const minS = Number(document.getElementById("minScore").value);
  const st = document.getElementById("statusFilter").value;
  const rows = JOBS.filter(j => (!minS || (j.score||0) >= minS) && (!st || j.status === st) &&
    (!q || [j.title,j.company,j.location,j.reason,j.source].join(" ").toLowerCase().includes(q)));
  document.getElementById("rows").innerHTML = rows.length ? rows.map(j => `<tr>
    <td>#${j.id}</td>
    <td><span class="badge ${j.score?'s'+j.score:'st'}">${j.score!=null?j.score+'/5':'-'}</span>
        ${j.ats_score!=null?`<div style="margin-top:4px"><span class="badge ats">ATS ${j.ats_score}%</span></div>`:""}</td>
    <td><strong>${esc(j.title)}</strong> @ ${esc(j.company)}<div class="muted">${esc(j.location)}</div><div>${esc(j.reason)}</div></td>
    <td><span class="badge st">${esc(j.status)}</span></td>
    <td><div class="muted">${esc(j.source)}</div>${j.url?`<a href="${esc(j.url)}" target="_blank">Job &nearr;</a>`:""}
        ${j.tailored_html_path?`<div class="muted">HTML: <code>${esc(j.tailored_html_path)}</code></div>`:""}
        ${j.tailored_pdf_path?`<div class="muted">PDF: <code>${esc(j.tailored_pdf_path)}</code></div>`:""}</td>
  </tr>`).join("") : '<tr><td colspan="5" class="muted" style="text-align:center;padding:28px;">No matching jobs.</td></tr>';
}
["q","minScore","statusFilter"].forEach(id => document.getElementById(id).addEventListener("input", render));
render();
</script>
</body>
</html>
"""


def build_dashboard(db: JobDB, root: pathlib.Path) -> pathlib.Path:
    raw_jobs = db.list_jobs(min_score=None, status=None, only_open=False, limit=500)
    jobs: list[dict[str, Any]] = [{k: v for k, v in j.items() if k != "jd"} for j in raw_jobs]
    usage = db.usage_summary()
    usage_str = f"{usage['calls']} calls ({usage['prompt_tokens']:,} in / {usage['completion_tokens']:,} out tokens)"
    html_out = (
        HTML_TEMPLATE
        .replace("__GENERATED_AT__", datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
        .replace("__USAGE_SUMMARY__", usage_str)
        .replace("__JOBS_JSON__", json.dumps(jobs, ensure_ascii=False))
        .replace("__STATS_JSON__", json.dumps(db.stats(), ensure_ascii=False))
    )
    out_path = root / "dashboard.html"
    out_path.write_text(html_out, encoding="utf-8")
    return out_path
