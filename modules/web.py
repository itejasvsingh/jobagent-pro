"""JobAgent Pro v6 — Complete Zero-YAML Local Control Center (FastAPI + Single-Page UI).

Launch via double-click (`./start_mac.command`) or terminal (`python agent.py ui --open`).
Zero Docker, zero Node build step, 100% local on 127.0.0.1.
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import pathlib
import tempfile
import threading
import time
from typing import Any

try:
    from pydantic import BaseModel
except ImportError:  # UI extras not installed; the CLI still works without them
    BaseModel = object  # type: ignore[assignment,misc]

from .ats import audit_pdf_resume
from .config import (
    ROOT,
    load_config,
    load_master_resume,
    load_resume,
    mask_secret,
    master_resume_to_text,
    save_config,
    save_env_var,
    save_master_resume,
)
from .db import VALID_STATUSES, JobDB
from .llm import LLMClient
from .resume_import import extract_text as extract_resume_text, parse_resume
from .scorer import score_jobs, score_single_job
from .tailor import (
    _find_chrome_binary,
    export_html_to_pdf,
    render_resume_html,
    rerender_tailored_artifacts,
    tailor_single_job,
)

UI_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>JobAgent Pro</title>
<style>
  :root {
    --bg: #0b1120; --surface: #111827; --card: #1e293b; --card-hover: #25344b;
    --border: #2c3b52; --text: #f1f5f9; --muted: #94a3b8;
    --accent: #38bdf8; --accent-dim: rgba(56,189,248,0.14);
    --green: #22c55e; --amber: #f59e0b; --red: #ef4444;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
    background: var(--bg); color: var(--text); font-size: 13.5px; line-height: 1.45;
  }
  a { color: var(--accent); text-decoration: none; }
  a:hover { text-decoration: underline; }
  button, select, input, textarea {
    font-family: inherit; font-size: 13px; color: var(--text);
    background: var(--card); border: 1px solid var(--border); border-radius: 7px;
  }
  button { cursor: pointer; padding: 7px 12px; font-weight: 600; transition: 0.14s; }
  button:hover { border-color: var(--accent); }
  button.primary { background: #0284c7; border-color: #0284c7; color: #fff; }
  button.primary:hover { background: #0369a1; }
  button.green { background: #15803d; border-color: #15803d; color: #fff; }
  button.green:hover { background: #166534; }
  button.danger { background: rgba(239,68,68,0.14); border-color: rgba(239,68,68,0.45); color: #fca5a5; }
  button.subtle { background: transparent; border-color: var(--border); color: var(--muted); }
  button.subtle:hover { color: var(--text); border-color: var(--muted); }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  input, select, textarea { padding: 7px 10px; }

  .topbar {
    position: sticky; top: 0; z-index: 25; background: rgba(11,17,32,0.94);
    backdrop-filter: blur(8px); border-bottom: 1px solid var(--border);
    padding: 10px 20px; display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .brand h1 { margin: 0; font-size: 16px; letter-spacing: -0.02em; }
  .pill { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: var(--accent-dim); color: var(--accent); font-weight: 600; }

  .nav-tabs { display: flex; gap: 4px; background: var(--surface); border: 1px solid var(--border); padding: 3px; border-radius: 9px; }
  .nav-tabs button { border: none; background: transparent; color: var(--muted); padding: 6px 13px; border-radius: 7px; font-weight: 600; }
  .nav-tabs button.active { background: #0284c7; color: #fff; }

  .container { padding: 16px 20px 40px; max-width: 1680px; margin: 0 auto; }

  /* Readiness Banner */
  .banner {
    background: linear-gradient(90deg, rgba(2,132,199,0.14), rgba(15,23,42,0.9));
    border: 1px solid rgba(56,189,248,0.35); border-radius: 10px;
    padding: 10px 14px; margin-bottom: 14px; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px;
  }
  .banner.ready { border-color: rgba(34,197,94,0.4); background: rgba(34,197,94,0.08); }
  .steps-row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
  .step-chip {
    display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 999px;
    font-size: 12px; font-weight: 600; border: 1px solid var(--border); background: var(--surface); cursor: pointer;
  }
  .step-chip.done { border-color: rgba(34,197,94,0.45); color: #86efac; background: rgba(34,197,94,0.1); }
  .step-chip.todo { border-color: rgba(245,158,11,0.45); color: #fcd34d; background: rgba(245,158,11,0.1); }

  .tab-panel { display: none; }
  .tab-panel.active { display: block; }

  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 10px; margin-bottom: 14px; }
  .kpi { background: var(--surface); border: 1px solid var(--border); border-radius: 9px; padding: 10px 14px; }
  .kpi .num { font-size: 20px; font-weight: 700; }
  .kpi .lbl { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }

  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 14px; }
  .panel { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 14px; }
  .panel h2 { margin: 0 0 10px; font-size: 15px; display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .panel h3 { margin: 14px 0 6px; font-size: 12px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }
  .help { font-size: 12px; color: var(--muted); margin: 0 0 10px; }

  .form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; }
  .field { margin-bottom: 10px; }
  .field label { display: block; font-size: 11.5px; color: var(--muted); margin-bottom: 4px; font-weight: 600; }
  .field input, .field select, .field textarea { width: 100%; }

  .preset-row { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 12px; }
  .preset-btn { padding: 5px 10px; font-size: 12px; border-radius: 999px; background: var(--card); border: 1px solid var(--border); }
  .preset-btn.active { border-color: var(--accent); background: var(--accent-dim); color: var(--accent); }

  /* Kanban Board */
  .toolbar { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 14px; }
  .toolbar input[type="search"] { flex: 1; min-width: 220px; }
  .subtabs { display: inline-flex; background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 2px; }
  .subtabs button { border: none; background: transparent; color: var(--muted); padding: 6px 12px; border-radius: 6px; }
  .subtabs button.active { background: var(--card); color: var(--text); }

  .board { display: grid; grid-template-columns: repeat(6, minmax(180px, 1fr)); gap: 12px; overflow-x: auto; padding-bottom: 14px; align-items: start; }
  .col { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 10px; min-height: 440px; display: flex; flex-direction: column; gap: 8px; }
  .col.drag-over { border-color: var(--accent); background: rgba(56,189,248,0.06); }
  .col-head { display: flex; justify-content: space-between; align-items: center; padding: 4px 4px 8px; border-bottom: 1px solid var(--border); font-weight: 700; font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); }
  .col-count { background: var(--card); color: var(--text); border-radius: 999px; padding: 1px 8px; font-size: 11px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 10px; cursor: pointer; transition: 0.12s; }
  .card:hover { background: var(--card-hover); border-color: #475569; }
  .card-top { display: flex; justify-content: space-between; gap: 6px; margin-bottom: 6px; align-items: center; }
  .card-title { font-weight: 600; font-size: 13.5px; color: #f8fafc; margin-bottom: 2px; }
  .card-co { font-size: 12px; color: var(--muted); margin-bottom: 5px; }
  .card-reason { font-size: 11.8px; color: #cbd5e1; margin-bottom: 7px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .card-foot { display: flex; justify-content: space-between; align-items: center; font-size: 11px; color: var(--muted); }

  .badge { display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; }
  .s5, .s4 { background: rgba(34,197,94,0.18); color: #86efac; }
  .s3 { background: rgba(245,158,11,0.18); color: #fcd34d; }
  .s2, .s1 { background: rgba(239,68,68,0.18); color: #fca5a5; }
  .b-ats { background: rgba(56,189,248,0.15); color: #7dd3fc; }
  .b-muted { background: rgba(148,163,184,0.15); color: #cbd5e1; }
  .b-ok { background: rgba(34,197,94,0.16); color: #86efac; }
  .b-warn { background: rgba(245,158,11,0.16); color: #fcd34d; }

  table { width: 100%; border-collapse: collapse; background: var(--surface); border-radius: 10px; overflow: hidden; border: 1px solid var(--border); }
  th, td { text-align: left; padding: 9px 11px; border-bottom: 1px solid var(--border); vertical-align: top; font-size: 13px; }
  th { background: #151e30; color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; }
  tbody tr:hover { background: rgba(56,189,248,0.05); }

  /* Resume / Source Repeating Blocks */
  .rep-card { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 12px; margin-bottom: 10px; }
  .rep-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
  .source-row { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 8px 10px; background: var(--card); border: 1px solid var(--border); border-radius: 7px; margin-bottom: 6px; }

  /* Slide-over Inspector */
  .overlay { position: fixed; inset: 0; background: rgba(0,0,0,0.6); z-index: 40; display: none; justify-content: flex-end; }
  .overlay.open { display: flex; }
  .drawer { width: min(740px, 100vw); height: 100vh; overflow-y: auto; background: var(--surface); border-left: 1px solid var(--border); padding: 20px 24px; }
  .drawer-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 14px; }
  .drawer h2 { margin: 0; font-size: 18px; }
  .section { margin-top: 16px; padding-top: 14px; border-top: 1px solid var(--border); }
  .section h3 { margin: 0 0 8px; font-size: 12px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); }
  .chips { display: flex; flex-wrap: wrap; gap: 5px; }
  .chip { font-size: 11.5px; padding: 2px 8px; border-radius: 5px; background: var(--card); border: 1px solid var(--border); }
  .chip.miss { border-color: rgba(239,68,68,0.45); color: #fca5a5; }
  .chip.hit { border-color: rgba(34,197,94,0.45); color: #86efac; }
  .diff-item { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 10px; margin-bottom: 8px; font-size: 12.5px; }
  .diff-old { background: rgba(239,68,68,0.12); color: #fecaca; padding: 5px 8px; border-radius: 5px; margin: 4px 0; }
  .diff-new { background: rgba(34,197,94,0.12); color: #bbf7d0; padding: 5px 8px; border-radius: 5px; margin: 4px 0; }
  .edit-box { width: 100%; min-height: 62px; margin-top: 4px; margin-bottom: 8px; resize: vertical; }

  pre.console {
    background: #070c17; border: 1px solid var(--border); border-radius: 8px;
    padding: 12px; max-height: 240px; overflow: auto; font-size: 12px; white-space: pre-wrap; color: #cbd5e1; margin: 8px 0 0;
  }
  .toast {
    position: fixed; bottom: 18px; right: 18px; z-index: 60;
    background: #0f172a; border: 1px solid var(--accent); color: var(--text);
    padding: 10px 14px; border-radius: 8px; font-size: 13px; display: none; box-shadow: 0 8px 24px rgba(0,0,0,0.45);
  }
  .stack { display: flex; flex-direction: column; gap: 14px; }
  .narrow { max-width: 860px; margin: 0 auto; }
  details.more { margin-top: 12px; }
  details.more > summary { cursor: pointer; color: var(--muted); font-weight: 600; padding: 6px 0; }
  details.more[open] > summary { color: var(--text); margin-bottom: 8px; }
  .run-strip { background: var(--accent-dim); border: 1px solid var(--accent); padding: 8px 12px; border-radius: 8px; margin-bottom: 10px; }
  .empty-state { text-align: center; padding: 48px 20px; color: var(--muted); border: 1px dashed var(--border); border-radius: 12px; }
  .empty-state h2 { color: var(--text); margin: 0 0 6px; }
  .empty-state button { margin-top: 14px; }
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <h1>JobAgent Pro</h1>
    <span class="pill" id="activeModelPill">Loading...</span>
    <span id="tokenInfo" style="display:none;"></span>
  </div>

  <nav class="nav-tabs">
    <button id="nav-board" class="active" onclick="switchTab('board')">Jobs</button>
    <button id="nav-sources" onclick="switchTab('sources')">Add jobs</button>
    <button id="nav-tailored" onclick="switchTab('tailored')">Tailored <span id="tailorBadge" class="pill" style="display:none;margin-left:4px;"></span></button>
    <button id="nav-resume" onclick="switchTab('resume')">Resume</button>
    <button id="nav-setup" onclick="switchTab('setup')">Settings</button>
  </nav>

  <button class="primary" id="topRunBtn" onclick="triggerPipeline(false)">Find &amp; score jobs</button>
</header>

<main class="container">
  <!-- Setup Readiness Checklist Bar -->
  <section id="readinessBanner" class="banner" style="display:none;"></section>

  <!-- ==================== JOBS ==================== -->
  <section id="tab-board" class="tab-panel active">
    <div id="runStrip" class="run-strip" style="display:none;"></div>
    <section class="kpis" id="kpis"></section>
    <section class="toolbar">
      <div class="subtabs">
        <button id="viewKanbanBtn" class="active" onclick="setBoardView('kanban')">Board</button>
        <button id="viewTableBtn" onclick="setBoardView('table')">List</button>
      </div>
      <input id="q" type="search" placeholder="Search jobs..." oninput="renderBoard()" />
      <select id="minScore" onchange="renderBoard()">
        <option value="0">All scores</option>
        <option value="3">3+ / 5</option>
        <option value="4">4+ / 5</option>
        <option value="5">5 / 5 only</option>
      </select>
      <button onclick="switchTab('sources')">+ Add jobs</button>
    </section>
    <section id="emptyState" class="empty-state" style="display:none;"></section>
    <section id="kanbanView" class="board"></section>
    <section id="tableView" style="display:none;"></section>
  </section>

  <!-- ==================== TAILORED ==================== -->
  <section id="tab-tailored" class="tab-panel">
    <div class="panel">
      <h2>Tailored resumes</h2>
      <p class="help">Every resume you tailor for a job shows up here. Tailoring keeps running in the background, so you can leave this tab, open other jobs, or start more. They run one after another.</p>
      <div id="tailoredList"></div>
    </div>
  </section>

  <!-- ==================== ADD JOBS ==================== -->
  <section id="tab-sources" class="tab-panel">
    <div class="stack narrow">
      <div class="panel">
        <h2>What are you looking for?</h2>
        <p class="help">These shape which jobs are kept and how they are scored. Short role keywords work best, for example <code>product, strategy, consultant</code>.</p>
        <div class="form-grid">
          <div class="field"><label>Roles (comma-separated)</label><input id="prefRoles" placeholder="e.g. product, strategy, consultant" /></div>
          <div class="field"><label>Cities (comma-separated)</label><input id="prefCities" placeholder="e.g. Bengaluru, Mumbai, Gurugram" /></div>
          <div class="field"><label>Experience level</label>
            <select id="prefLevel">
              <option value="">Not set</option>
              <option value="fresher">Fresher / campus (0-1 yr)</option>
              <option value="early">Early career (1-3 yrs)</option>
              <option value="mid">Mid-level (4-8 yrs)</option>
              <option value="senior">Senior (8+ yrs)</option>
            </select>
          </div>
          <div class="field"><label>Expected CTC</label><input id="profExpCtc" placeholder="e.g. 18-24 LPA" /></div>
        </div>
        <label style="display:flex;gap:8px;align-items:center;margin:6px 0 10px;"><input type="checkbox" id="prefRemote" style="width:auto;" /> Include remote roles</label>
        <button class="primary" onclick="savePreferences()">Save</button>
      </div>

      <div class="panel">
        <h2>Search LinkedIn, Naukri &amp; Indeed</h2>
        <p class="help">Uses your roles and cities above. Results come back as review-only: you open each job and apply yourself. These sites limit automated access, so if a run finds nothing, wait a few minutes and try again.</p>
        <label style="display:flex;gap:8px;align-items:center;margin-bottom:10px;"><input type="checkbox" id="jsEnabled" style="width:auto;" /> Search these sites when I click Find &amp; score jobs</label>
        <div style="display:flex;gap:18px;flex-wrap:wrap;margin-bottom:10px;">
          <label style="display:flex;gap:6px;align-items:center;"><input type="checkbox" id="jsLinkedin" style="width:auto;" /> LinkedIn</label>
          <label style="display:flex;gap:6px;align-items:center;"><input type="checkbox" id="jsNaukri" style="width:auto;" /> Naukri</label>
          <label style="display:flex;gap:6px;align-items:center;"><input type="checkbox" id="jsIndeed" style="width:auto;" /> Indeed</label>
        </div>
        <div class="field" style="max-width:260px;"><label>Posted within</label>
          <select id="jsHours"><option value="24">Last 24 hours</option><option value="72">Last 3 days</option><option value="168">Last 7 days</option><option value="720">Last 30 days</option></select>
        </div>
        <div id="jsStatus" class="help"></div>
        <button class="primary" onclick="saveJobSpySettings()">Save</button>
      </div>
      <div class="panel">
        <h2>Adzuna job search (free, official)</h2>
        <p class="help">A safer second source that does not get blocked. Get a free App ID and App Key at developer.adzuna.com (about 1,000 searches a month). Uses your roles and cities above.</p>
        <label style="display:flex;gap:8px;align-items:center;margin-bottom:10px;"><input type="checkbox" id="azEnabled" style="width:auto;" /> Also search Adzuna when I click Find &amp; score jobs</label>
        <div class="form-grid">
          <div class="field"><label>App ID</label><input id="azId" autocomplete="off" placeholder="Paste to set or change" /></div>
          <div class="field"><label>App Key</label><input id="azKey" type="password" autocomplete="off" placeholder="Paste to set or change" /></div>
        </div>
        <div id="azStatus" class="help"></div>
        <button class="primary" onclick="saveAdzunaSettings()">Save</button>
      </div>
      <div class="panel">
        <h2>Paste a job description</h2>
        <p class="help">Found a role on LinkedIn or Naukri? Paste it here to score it. Nothing is scraped.</p>
        <div class="form-grid">
          <div class="field"><label>Job title</label><input id="mTitle" placeholder="e.g. Strategy Analyst" /></div>
          <div class="field"><label>Company</label><input id="mCompany" placeholder="e.g. Accenture Strategy" /></div>
          <div class="field"><label>Location</label><input id="mLocation" placeholder="e.g. Bengaluru / Gurugram" /></div>
          <div class="field"><label>Job link (optional)</label><input id="mUrl" placeholder="https://..." /></div>
        </div>
        <div class="field"><label>Job description</label><textarea id="mJd" rows="6" placeholder="Paste the full job description here..."></textarea></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="primary" onclick="submitManualJob(true)">Save &amp; score</button>
          <button class="subtle" onclick="submitManualJob(false)">Save only (free keyword score)</button>
        </div>
      </div>

      <div class="panel">
        <h2>Search company career pages</h2>
        <p class="help">Add a company's public job board and it is checked every time you click Find &amp; score jobs.</p>
        <div class="form-grid">
          <div class="field"><label>Board type</label>
            <select id="srcType" onchange="updateSrcHint()">
              <option value="greenhouse">Greenhouse</option>
              <option value="lever">Lever</option>
              <option value="ashby">Ashby</option>
              <option value="workday">Workday</option>
              <option value="bamboohr">BambooHR</option>
              <option value="job_url">Single job link</option>
            </select>
          </div>
          <div class="field"><label id="srcValLabel">Board token / URL</label><input id="srcVal" placeholder="e.g. razorpay or boards.greenhouse.io/razorpay" /></div>
          <div class="field"><label>Company name</label><input id="srcCompany" placeholder="e.g. Razorpay" /></div>
          <div class="field" id="srcWdSearchWrap" style="display:none;"><label>Workday search text (optional)</label><input id="srcWdSearch" placeholder="e.g. Strategy" /></div>
        </div>
        <details class="more"><summary>More options</summary>
          <div class="field"><label>Application mode</label>
            <select id="srcApply"><option value="manual">Review only (default)</option><option value="auto">Eligible for auto-apply (experimental)</option></select>
          </div>
        </details>
        <button class="primary" style="margin-top:8px;" onclick="addWatchlistEntry()">+ Add</button>

        <h3>Your sources</h3>
        <div id="watchlistDisplay"></div>

      </div>

      <div class="panel">
        <h2>Find jobs <span class="badge b-muted" id="pipeBadge">Idle</span></h2>
        <p class="help">Fetches new openings from your sources and scores them against your resume.</p>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="primary" id="runFullBtn" onclick="triggerPipeline(false)">Find &amp; score jobs</button>
          <button class="subtle" onclick="triggerPipeline(true)">Quick scan (free, no AI)</button>
        </div>
        <details class="more"><summary>Show run log</summary>
          <pre class="console" id="pipeConsole">Ready.</pre>
        </details>
      </div>
    </div>
  </section>

  <!-- ==================== TAB 3: MASTER RESUME & PDF AUDIT ==================== -->
  <section id="tab-resume" class="tab-panel">
    <div class="stack narrow">
      <div class="panel">
        <h2>Start from your resume</h2>
        <p class="help">Upload your resume (PDF, Word or text) and the AI fills in the details below. You review and save. It only uses what is written in your file.</p>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
          <input id="resumeImportFile" type="file" accept=".pdf,.docx,.txt,.md" style="flex:1;min-width:220px;" />
          <button class="primary" id="resumeImportBtn" onclick="importResume()">Read my resume</button>
        </div>
        <div id="importNotes" style="margin-top:10px;font-size:12.5px;"></div>
      </div>
      <div class="panel">
        <h2>
          <span>Your resume</span>
          <span style="display:flex;gap:6px;flex-wrap:wrap;">
            <button class="subtle" onclick="previewMasterHtml()">Preview</button>
            <button class="subtle" onclick="exportMasterPdf()">Download PDF</button>
            <button class="primary" onclick="saveMasterResumeUI()">Save resume</button>
          </span>
        </h2>
        <p class="help">Fill this in once. When tailoring for a job, the AI can reword bullets and reorder skills, but it can never change your employers, titles, dates or education.</p>

        <h3>Basics &amp; Summary</h3>
        <div class="form-grid">
          <div class="field"><label>Full Name</label><input id="mrName" /></div>
          <div class="field"><label>Headline</label><input id="mrHeadline" /></div>
          <div class="field"><label>Location</label><input id="mrLocation" /></div>
          <div class="field"><label>Phone</label><input id="mrPhone" /></div>
          <div class="field"><label>Email</label><input id="mrEmail" /></div>
          <div class="field"><label>LinkedIn</label><input id="mrLinkedin" /></div>
          <div class="field"><label>Portfolio / GitHub (optional)</label><input id="mrPortfolio" /></div>
        </div>
        <div class="field"><label>Professional Summary (2-3 crisp lines)</label><textarea id="mrSummary" rows="3"></textarea></div>

        <h3>Education <button class="subtle" style="float:right;padding:2px 8px;" onclick="addEduRow()">+ Add Education</button></h3>
        <div id="mrEduList"></div>

        <h3>Experience <button class="subtle" style="float:right;padding:2px 8px;" onclick="addExpRow()">+ Add Role</button></h3>
        <div id="mrExpList"></div>

        <h3>Projects <button class="subtle" style="float:right;padding:2px 8px;" onclick="addProjRow()">+ Add Project</button></h3>
        <div id="mrProjList"></div>

        <h3>Positions of responsibility <button class="subtle" style="float:right;padding:2px 8px;" onclick="addPorRow()">+ Add Position</button></h3>
        <p class="help" style="margin-top:0;">Club, committee, council or leadership roles. These are tailored for each job like your projects.</p>
        <div id="mrPorList"></div>

        <h3>Achievements &amp; awards</h3>
        <div class="field"><textarea id="mrAchievements" rows="3" placeholder="One per line: awards, ranks, scholarships, certifications"></textarea></div>

        <h3>Skills &amp; Certifications <button class="subtle" style="float:right;padding:2px 8px;" onclick="addSkillRow()">+ Add Category</button></h3>
        <div id="mrSkillsList"></div>

        <div style="margin-top:12px;">
          <button class="primary" onclick="saveMasterResumeUI()">Save resume</button>
        </div>
      </div>

      <details class="panel more" id="pdfDetails">
        <summary>Check an existing PDF resume (optional)</summary>
        <p class="help">Upload a PDF to see whether job-application systems can read it. It flags scanned pages, garbled text, multi-column layouts and missing sections.</p>
        <div class="field">
          <label>Upload a PDF</label>
          <input id="pdfFileUpload" type="file" accept="application/pdf" />
        </div>
        <div class="field">
          <label>Or enter a file path</label>
          <input id="pdfPathInput" placeholder="Leave blank for profile.resume_path or drafts/..." />
        </div>
        <div class="field">
          <label>Compare against a job (optional, job number)</label>
          <input id="pdfJobIdInput" type="number" placeholder="e.g. 1" />
        </div>
        <button class="primary" onclick="runPdfAudit()">Check PDF</button>
        <div id="pdfAuditOut" style="margin-top:14px;"></div>
      </details>
    </div>
  </section>

  <!-- ==================== SETTINGS ==================== -->
  <section id="tab-setup" class="tab-panel">
    <div class="stack narrow">
      <div class="panel">
        <h2>AI connection <span class="badge b-ats" id="keyBadge">Checking...</span></h2>
        <p class="help">Pick a provider, paste your API key, then click Save &amp; test. Gemini and Groq have free tiers. Ollama runs on your Mac and needs no key.</p>
        <div class="preset-row">
          <button class="preset-btn" onclick="applyPreset('gemini')">Gemini</button>
          <button class="preset-btn" onclick="applyPreset('groq')">Groq</button>
          <button class="preset-btn" onclick="applyPreset('ollama')">Ollama (local)</button>
          <button class="preset-btn" onclick="applyPreset('openrouter')">OpenRouter</button>
          <button class="preset-btn" onclick="applyPreset('openai')">OpenAI</button>
        </div>
        <div class="field"><label>API key</label><input id="cfgApiKeyInput" type="password" placeholder="Paste key (leave blank to keep the saved one)" /></div>
        <button class="green" id="testLlmBtn" onclick="testLlmConnection()">Save &amp; test</button>
        <div id="llmTestResult" style="margin-top:8px;font-size:12.5px;"></div>
        <details class="more"><summary>Model details</summary>
          <div class="form-grid">
            <div class="field"><label>Base URL</label><input id="cfgBaseUrl" /></div>
            <div class="field"><label>Key variable name</label><input id="cfgKeyEnv" /></div>
            <div class="field"><label>Scoring model (fast)</label><input id="cfgModel" /></div>
            <div class="field"><label>Tailoring model (better quality)</label><input id="cfgTailorModel" /></div>
            <div class="field"><label>Pause between AI calls (seconds)</label><input id="cfgCooldown" type="number" min="0" max="60" step="0.5" /></div>
          </div>
        </details>
      </div>

      <div class="panel">
        <h2>About you</h2>
        <p class="help">Used in cover letters and messages. Keep notice period and salary here, not on your resume.</p>
        <div class="form-grid">
          <div class="field"><label>Full name</label><input id="profName" /></div>
          <div class="field"><label>Email</label><input id="profEmail" /></div>
          <div class="field"><label>Phone</label><input id="profPhone" /></div>
          <div class="field"><label>Location</label><input id="profLocation" /></div>
          <div class="field"><label>LinkedIn URL</label><input id="profLinkedin" /></div>
          <div class="field"><label>Notice period</label><input id="profNotice" placeholder="e.g. Immediate / 30 days" /></div>
        </div>
        <details class="more"><summary>More</summary>
          <div class="form-grid">
            <div class="field"><label>Current CTC</label><input id="profCurCtc" placeholder="e.g. 8 LPA / Student" /></div>
            <div class="field"><label>Work authorization</label><input id="profAuth" /></div>
            <div class="field"><label>Resume PDF path</label><input id="profResumePath" /></div>
          </div>
        </details>
        <button class="primary" style="margin-top:8px;" onclick="saveSetupSettings()">Save</button>
      </div>

      <details class="panel more">
        <summary>Advanced: scoring, filters, resume format</summary>
        <div class="form-grid">
          <div class="field"><label>Show jobs scoring at least (1-5)</label><input id="cfgMinScore" type="number" min="1" max="5" /></div>
          <div class="field"><label>Keyword pre-check (saves AI usage)</label>
            <select id="cfgAtsEnabled"><option value="true">On</option><option value="false">Off</option></select>
          </div>
          <div class="field"><label>Minimum keyword match to use AI (0-100)</label><input id="cfgMinPreScore" type="number" min="0" max="100" /></div>
          <div class="field"><label>Resume style</label>
            <select id="cfgTemplate"><option value="executive">Executive (consulting / MBA)</option><option value="modern">Modern (tech / product)</option></select>
          </div>
          <div class="field"><label>Page size</label>
            <select id="cfgPageSize"><option value="A4">A4</option><option value="Letter">US Letter</option></select>
          </div>
          <div class="field"><label>Create PDF automatically</label>
            <select id="cfgAutoPdf"><option value="true">Yes</option><option value="false">HTML only</option></select>
          </div>
        </div>
        <div class="field"><label>Scoring guidance (sent to the AI)</label><textarea id="cfgScoringNotes" rows="3"></textarea></div>
        <div class="field"><label>Extra keywords to track (comma-separated)</label><input id="cfgExtraKw" /></div>
        <div class="field"><label>Only include titles containing (comma-separated, blank for all)</label><textarea id="cfgIncTitles" rows="2"></textarea></div>
        <div class="field"><label>Skip titles containing (comma-separated)</label><textarea id="cfgExcTitles" rows="2"></textarea></div>
        <div class="field"><label>Locations to keep (comma-separated)</label><textarea id="cfgLocations" rows="2"></textarea></div>
        <div class="field"><label>Browser auto-apply (experimental; keep off unless you know you need it)</label>
          <select id="cfgApplyEnabled"><option value="false">Off (recommended)</option><option value="true">On</option></select>
          <div style="font-size:12px;color:var(--muted);" id="phase2Info">Needs <code>requirements-apply.txt</code>. Job boards always stay review-only.</div>
        </div>
        <button class="primary" onclick="saveSetupSettings()">Save</button>
      </details>
    </div>
  </section>
</main>

<!-- Slide-over Job Inspector Drawer -->
<div class="overlay" id="drawerOverlay" onclick="if(event.target===this) closeDrawer()">
  <aside class="drawer" id="drawerContent"></aside>
</div>

<div class="toast" id="toast"></div>

<script>
const KANBAN_COLS = [
  ["new", "To review"],
  ["shortlisted", "Shortlisted"],
  ["tailored", "Tailored"],
  ["applied", "Applied"],
  ["interview", "Interview"],
  ["offer", "Offer"]
];
const ALL_STATUSES = ["new", "shortlisted", "tailored", "applied", "interview", "offer", "rejected", "ignored"];
const PRESETS = {
  groq:       { base_url: "https://api.groq.com/openai/v1", api_key_env: "GROQ_API_KEY", model: "llama-3.1-8b-instant", tailor_model: "llama-3.3-70b-versatile", cooldown_seconds: 3 },
  gemini:     { base_url: "https://generativelanguage.googleapis.com/v1beta/openai/", api_key_env: "GEMINI_API_KEY", model: "gemini-2.5-flash", tailor_model: "gemini-2.5-flash", cooldown_seconds: 3 },
  ollama:     { base_url: "http://localhost:11434/v1", api_key_env: "OLLAMA_API_KEY", model: "qwen3:8b", tailor_model: "qwen3:8b", cooldown_seconds: 0 },
  openrouter: { base_url: "https://openrouter.ai/api/v1", api_key_env: "OPENROUTER_API_KEY", model: "google/gemini-2.5-flash", tailor_model: "google/gemini-2.5-flash", cooldown_seconds: 2 },
  openai:     { base_url: "https://api.openai.com/v1", api_key_env: "OPENAI_API_KEY", model: "gpt-4o-mini", tailor_model: "gpt-4o", cooldown_seconds: 1 }
};

let STATE = {
  tab: "board", boardView: "kanban", activeJobId: null,
  jobs: [], stats: {}, usage: {}, config: null, envStatus: {}, master: null, readiness: null, pollTimer: null, tailor: {}, tailorItems: [], tailorActive: 0
};

const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg; el.style.display = "block";
  clearTimeout(window._tTimer);
  window._tTimer = setTimeout(() => { el.style.display = "none"; }, 3600);
}
async function api(url, opts = {}) {
  const r = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
  return data;
}

function switchTab(t) {
  STATE.tab = t;
  if (t === "tailored") refreshTailored();
  ["board", "setup", "resume", "sources", "tailored"].forEach(name => {
    document.getElementById("tab-" + name).classList.toggle("active", name === t);
    document.getElementById("nav-" + name).classList.toggle("active", name === t);
  });
}

function setBoardView(v) {
  STATE.boardView = v;
  document.getElementById("viewKanbanBtn").classList.toggle("active", v === "kanban");
  document.getElementById("viewTableBtn").classList.toggle("active", v === "table");
  document.getElementById("kanbanView").style.display = v === "kanban" ? "grid" : "none";
  document.getElementById("tableView").style.display = v === "table" ? "block" : "none";
  renderBoard();
}

async function bootstrap() {
  await Promise.all([loadSettings(), loadMasterResumeUI(), loadJobs()]);
  // If first-time user hasn't set API key or master resume yet, guide straight to Setup
  if (STATE.readiness && !STATE.readiness.has_api_key && STATE.jobs.length === 0) {
    switchTab("setup");
  }
}

async function loadJobs() {
  const data = await api("/api/jobs");
  STATE.jobs = data.jobs; STATE.stats = data.stats; STATE.usage = data.usage;
  renderHeaderAndKpis();
  renderBoard();
  if (STATE.activeJobId) openDrawer(STATE.activeJobId, true);
}

async function loadSettings() {
  const data = await api("/api/settings");
  STATE.config = data.config;
  STATE.envStatus = data.env_status;
  STATE.readiness = data.readiness;
  populateSetupForm();
  populatePreferences();
  populateSourcesForm();
  renderReadiness();
}

function renderHeaderAndKpis() {
  const u = STATE.usage || {};
  document.getElementById("tokenInfo").textContent =
    `LLM: ${u.calls || 0} calls · ${((u.prompt_tokens||0)+(u.completion_tokens||0)).toLocaleString()} tokens`;
  const st = STATE.stats || {};
  const kpiItems = [
    [st.new || 0, "To review"], [st.shortlisted || 0, "Shortlisted"],
    [st.applied || 0, "Applied"], [(st.interview || 0) + (st.offer || 0), "Interviews & offers"]
  ];
  document.getElementById("kpis").innerHTML = kpiItems.map(([n, l]) =>
    `<div class="kpi"><div class="num">${n}</div><div class="lbl">${l}</div></div>`
  ).join("");
}

function renderReadiness() {
  const r = STATE.readiness;
  if (!r) return;
  const llm = (STATE.config && STATE.config.llm) || {};
  document.getElementById("activeModelPill").textContent = `${llm.api_key_env === "GROQ_API_KEY" ? "Groq" : "LLM"}: ${llm.model || "?"}`;
  const banner = document.getElementById("readinessBanner");
  const allReady = r.has_api_key && r.has_resume && r.source_count > 0;
  banner.style.display = allReady ? "none" : "flex";
  banner.className = "banner";
  banner.innerHTML = `
    <div class="steps-row">
      <strong style="font-size:12.5px;">Get started:</strong>
      <span class="step-chip ${r.has_api_key ? 'done' : 'todo'}" onclick="switchTab('setup')">${r.has_api_key ? "&#10003;" : "1."} Add AI key</span>
      <span class="step-chip ${r.has_resume ? 'done' : 'todo'}" onclick="switchTab('resume')">${r.has_resume ? "&#10003;" : "2."} Add resume</span>
      <span class="step-chip ${r.source_count > 0 ? 'done' : 'todo'}" onclick="switchTab('sources')">${r.source_count > 0 ? "&#10003;" : "3."} Add jobs to search</span>
    </div>`;
}

// ==================== TAB 2: SETUP ====================
function applyPreset(name) {
  const p = PRESETS[name];
  if (!p) return;
  document.getElementById("cfgBaseUrl").value = p.base_url;
  document.getElementById("cfgKeyEnv").value = p.api_key_env;
  document.getElementById("cfgModel").value = p.model;
  document.getElementById("cfgTailorModel").value = p.tailor_model;
  document.getElementById("cfgCooldown").value = p.cooldown_seconds;
  toast(`${name[0].toUpperCase() + name.slice(1)} selected. Paste your API key and click Save & test.`);
}

function populateSetupForm() {
  const c = STATE.config || {};
  const llm = c.llm || {}, ats = c.ats || {}, sc = c.scoring || {}, fl = c.filters || {}, re = c.resume_export || {}, pr = c.profile || {}, ap = c.apply_automation || {};
  document.getElementById("cfgBaseUrl").value = llm.base_url || "";
  document.getElementById("cfgKeyEnv").value = llm.api_key_env || "GROQ_API_KEY";
  document.getElementById("cfgModel").value = llm.model || "";
  document.getElementById("cfgTailorModel").value = llm.tailor_model || "";
  document.getElementById("cfgCooldown").value = llm.cooldown_seconds ?? 3;
  document.getElementById("cfgApiKeyInput").value = "";

  const keyEnv = llm.api_key_env || "GROQ_API_KEY";
  const masked = (STATE.envStatus || {})[keyEnv] || "";
  const isLocal = (llm.base_url || "").includes("localhost") || (llm.base_url || "").includes("127.0.0.1");
  const kb = document.getElementById("keyBadge");
  if (isLocal) { kb.textContent = "Local Ollama (No key needed)"; kb.className = "badge b-ok"; }
  else if (masked) { kb.textContent = `${keyEnv}: ${masked}`; kb.className = "badge b-ok"; }
  else { kb.textContent = `${keyEnv} not set`; kb.className = "badge b-warn"; }

  document.getElementById("cfgAtsEnabled").value = String(ats.enabled !== false);
  document.getElementById("cfgMinPreScore").value = ats.min_pre_score ?? 20;
  document.getElementById("cfgMinScore").value = sc.min_score ?? 4;
  document.getElementById("cfgScoringNotes").value = (sc.notes || "").trim();
  document.getElementById("cfgExtraKw").value = (ats.extra_keywords || []).join(", ");
  document.getElementById("cfgTemplate").value = re.template || "executive";
  document.getElementById("cfgPageSize").value = re.page_size || "A4";
  document.getElementById("cfgAutoPdf").value = String(re.auto_pdf !== false);

  document.getElementById("cfgIncTitles").value = (fl.include_titles || []).join(", ");
  document.getElementById("cfgExcTitles").value = (fl.exclude_titles || []).join(", ");
  document.getElementById("cfgLocations").value = (fl.locations || []).join(", ");

  document.getElementById("profName").value = pr.full_name || "";
  document.getElementById("profEmail").value = pr.email || "";
  document.getElementById("profPhone").value = pr.phone || "";
  document.getElementById("profLocation").value = pr.location || "";
  document.getElementById("profLinkedin").value = pr.linkedin || "";
  document.getElementById("profResumePath").value = pr.resume_path || "~/resume.pdf";
  document.getElementById("profNotice").value = pr.notice_period || "";
  document.getElementById("profCurCtc").value = pr.current_ctc || "";
  document.getElementById("profExpCtc").value = pr.expected_ctc || "";
  document.getElementById("profAuth").value = pr.work_authorization || "";
  document.getElementById("cfgApplyEnabled").value = String(Boolean(ap.enabled));
}

const splitCsv = s => (s || "").split(",").map(x => x.trim()).filter(Boolean);

async function saveSetupSettings() {
  const c = JSON.parse(JSON.stringify(STATE.config || {}));
  c.llm = {
    ...(c.llm || {}),
    base_url: document.getElementById("cfgBaseUrl").value.trim(),
    api_key_env: document.getElementById("cfgKeyEnv").value.trim() || "GROQ_API_KEY",
    model: document.getElementById("cfgModel").value.trim(),
    tailor_model: document.getElementById("cfgTailorModel").value.trim(),
    cooldown_seconds: Number(document.getElementById("cfgCooldown").value || 0),
  };
  c.ats = {
    ...(c.ats || {}),
    enabled: document.getElementById("cfgAtsEnabled").value === "true",
    min_pre_score: Number(document.getElementById("cfgMinPreScore").value || 0),
    extra_keywords: splitCsv(document.getElementById("cfgExtraKw").value),
  };
  c.scoring = {
    ...(c.scoring || {}),
    min_score: Number(document.getElementById("cfgMinScore").value || 4),
    notes: document.getElementById("cfgScoringNotes").value.trim(),
  };
  c.filters = {
    include_titles: splitCsv(document.getElementById("cfgIncTitles").value),
    exclude_titles: splitCsv(document.getElementById("cfgExcTitles").value),
    locations: splitCsv(document.getElementById("cfgLocations").value),
  };
  c.resume_export = {
    template: document.getElementById("cfgTemplate").value,
    page_size: document.getElementById("cfgPageSize").value,
    auto_pdf: document.getElementById("cfgAutoPdf").value === "true",
  };
  c.profile = {
    full_name: document.getElementById("profName").value.trim(),
    email: document.getElementById("profEmail").value.trim(),
    phone: document.getElementById("profPhone").value.trim(),
    location: document.getElementById("profLocation").value.trim(),
    linkedin: document.getElementById("profLinkedin").value.trim(),
    resume_path: document.getElementById("profResumePath").value.trim() || "~/resume.pdf",
    notice_period: document.getElementById("profNotice").value.trim(),
    current_ctc: document.getElementById("profCurCtc").value.trim(),
    expected_ctc: document.getElementById("profExpCtc").value.trim(),
    work_authorization: document.getElementById("profAuth").value.trim(),
  };
  c.apply_automation = { ...(c.apply_automation || {}), enabled: document.getElementById("cfgApplyEnabled").value === "true" };

  const newKey = document.getElementById("cfgApiKeyInput").value.trim();
  const env_updates = {};
  if (newKey) env_updates[c.llm.api_key_env] = newKey;

  try {
    await api("/api/settings", { method: "POST", body: JSON.stringify({ config: c, env_updates }) });
    toast("Settings saved to config.yaml" + (newKey ? " & API key saved to .env" : ""));
    await loadSettings();
  } catch (e) { toast("Save failed: " + e.message); }
}

async function testLlmConnection() {
  const btn = document.getElementById("testLlmBtn");
  const out = document.getElementById("llmTestResult");
  btn.disabled = true; btn.textContent = "Saving & testing...";
  out.innerHTML = '<span style="color:var(--muted);">Sending test ping...</span>';
  try {
    await saveSetupSettings();
    const res = await api("/api/llm/test", { method: "POST" });
    out.innerHTML = `<div class="diff-new"><strong>Connected!</strong> Model: <code>${esc(res.model)}</code> &middot; Latency: ${res.latency_ms}ms &middot; Reply: "${esc(res.reply)}"</div>`;
  } catch (e) {
    out.innerHTML = `<div class="diff-old"><strong>Connection failed:</strong> ${esc(e.message)}</div>`;
  } finally {
    btn.disabled = false; btn.textContent = "Save & test";
  }
}

// ==================== RESUME UPLOAD & PREFERENCES ====================
const LEVEL_TEXT = {
  fresher: "Candidate is a fresher or campus hire (0-1 years).",
  early: "Candidate has 1-3 years of experience.",
  mid: "Candidate has 4-8 years of experience.",
  senior: "Candidate has 8+ years of experience."
};
const gv = id => document.getElementById(id).value.trim();

async function importResume() {
  const f = document.getElementById("resumeImportFile").files[0];
  const out = document.getElementById("importNotes");
  if (!f) { toast("Choose your resume file first."); return; }
  const btn = document.getElementById("resumeImportBtn");
  btn.disabled = true; btn.textContent = "Reading...";
  out.innerHTML = '<span style="color:var(--muted);">Reading your resume. This can take up to a minute.</span>';
  try {
    const dataUrl = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = no; r.readAsDataURL(f); });
    const res = await api("/api/resume/import", { method: "POST", body: JSON.stringify({ filename: f.name, data_base64: dataUrl }) });
    STATE.master = res.master; fillMasterForm();
    // Fill About-you fields only where empty, so nothing already saved is overwritten
    const p = res.profile || {};
    [["profName", p.full_name], ["profEmail", p.email], ["profPhone", p.phone], ["profLocation", p.location], ["profLinkedin", p.linkedin]]
      .forEach(([id, v]) => { const el = document.getElementById(id); if (v && !el.value.trim()) el.value = v; });
    if (!gv("prefRoles") && (res.suggested_roles || []).length) document.getElementById("prefRoles").value = res.suggested_roles.join(", ");
    if (!gv("prefCities") && p.location) document.getElementById("prefCities").value = p.location.split(",")[0].trim();
    if (!gv("prefLevel") && res.level) document.getElementById("prefLevel").value = res.level;
    STATE.importedProfile = true;
    const warn = (res.warnings || []).map(w => `<li>${esc(w)}</li>`).join("");
    out.innerHTML = `<div class="diff-new"><strong>Done.</strong> Check the details below, then click <strong>Save resume</strong>. Then open <strong>Add jobs</strong> to confirm what you are looking for.</div>` + (warn ? `<ul style="margin:8px 0 0 18px;color:var(--amber);">${warn}</ul>` : "");
  } catch (e) {
    out.innerHTML = `<div class="diff-old"><strong>Could not read it:</strong> ${esc(e.message)}</div>`;
  } finally { btn.disabled = false; btn.textContent = "Read my resume"; }
}

function populatePreferences() {
  const pr = ((STATE.config || {}).preferences) || {};
  document.getElementById("prefRoles").value = (pr.roles || []).join(", ");
  document.getElementById("prefCities").value = (pr.cities || []).join(", ");
  document.getElementById("prefLevel").value = pr.level || "";
  document.getElementById("prefRemote").checked = Boolean(pr.remote);
}

async function savePreferences() {
  const roles = splitCsv(gv("prefRoles")), cities = splitCsv(gv("prefCities")), level = gv("prefLevel");
  const remote = document.getElementById("prefRemote").checked;
  const c = STATE.config = STATE.config || {};
  c.preferences = { roles, cities, level, remote };
  const where = cities[0] || "India";
  if (roles.length) {
    c.jobspy = { ...(c.jobspy || {}), search_terms: roles, location: where, locations: cities };
    c.adzuna = { ...(c.adzuna || {}), queries: roles.flatMap(r => [...cities, "India"].filter((v, i, a) => a.indexOf(v) === i).map(wh => ({ what: r, where: wh }))) };
    document.getElementById("cfgIncTitles").value = roles.map(r => r.toLowerCase()).join(", ");
  }
  if (cities.length) document.getElementById("cfgLocations").value = [...cities.map(x => x.toLowerCase()), ...(remote ? ["remote"] : [])].join(", ");
  const notesEl = document.getElementById("cfgScoringNotes");
  let notes = notesEl.value.replace(/\n?Candidate level:[^\n]*/g, "").trim();
  if (level) notes += (notes ? "\n" : "") + "Candidate level: " + LEVEL_TEXT[level];
  notesEl.value = notes;
  await saveSetupSettings();
  toast("Saved. Click Find & score jobs when your sources are ready.");
}

// ==================== TAB 3: VISUAL MASTER RESUME ====================
async function loadMasterResumeUI() {
  const data = await api("/api/master-resume");
  STATE.master = data.master || { basics: {}, summary: "", education: [], experience: [], projects: [], positions: [], achievements: [], skills: {} };
  fillMasterForm();
}

function fillMasterForm() {
  const m = STATE.master, b = m.basics || {};
  document.getElementById("mrName").value = b.name || "";
  document.getElementById("mrHeadline").value = b.headline || "";
  document.getElementById("mrLocation").value = b.location || "";
  document.getElementById("mrPhone").value = b.phone || "";
  document.getElementById("mrEmail").value = b.email || "";
  document.getElementById("mrLinkedin").value = b.linkedin || "";
  document.getElementById("mrPortfolio").value = b.portfolio || "";
  document.getElementById("mrSummary").value = (m.summary || "").trim();
  renderMasterRepeating();
}

function renderMasterRepeating() {
  const m = STATE.master;
  document.getElementById("mrEduList").innerHTML = (m.education || []).map((e, i) => `
    <div class="rep-card" data-edu-idx="${i}">
      <div class="rep-head"><strong>Education #${i+1}</strong><button class="danger" style="padding:2px 8px;" onclick="removeMasterItem('education',${i})">Remove</button></div>
      <div class="form-grid">
        <div class="field"><label>Degree</label><input class="edu-degree" value="${esc(e.degree)}" /></div>
        <div class="field"><label>Institution</label><input class="edu-inst" value="${esc(e.institution)}" /></div>
        <div class="field"><label>Dates</label><input class="edu-dates" value="${esc(e.dates)}" /></div>
      </div>
      <div class="field" style="margin:0;"><label>Details / Focus / CGPA</label><input class="edu-details" value="${esc(e.details)}" /></div>
    </div>`).join("");

  document.getElementById("mrExpList").innerHTML = (m.experience || []).map((x, i) => `
    <div class="rep-card" data-exp-idx="${i}" data-exp-id="${esc(x.id || ('exp_'+(i+1)))}">
      <div class="rep-head"><strong>Experience #${i+1}</strong><button class="danger" style="padding:2px 8px;" onclick="removeMasterItem('experience',${i})">Remove</button></div>
      <div class="form-grid">
        <div class="field"><label>Role</label><input class="exp-role" value="${esc(x.role)}" /></div>
        <div class="field"><label>Company</label><input class="exp-co" value="${esc(x.company)}" /></div>
        <div class="field"><label>Location</label><input class="exp-loc" value="${esc(x.location)}" /></div>
        <div class="field"><label>Dates</label><input class="exp-dates" value="${esc(x.dates)}" /></div>
      </div>
      <div class="field" style="margin:0;"><label>Impact Bullets (one per line)</label><textarea class="exp-bullets" rows="3">${esc((x.bullets||[]).join("\n"))}</textarea></div>
    </div>`).join("");

  document.getElementById("mrProjList").innerHTML = (m.projects || []).map((p, i) => `
    <div class="rep-card" data-proj-idx="${i}" data-proj-id="${esc(p.id || ('proj_'+(i+1)))}">
      <div class="rep-head"><strong>Project #${i+1}</strong><button class="danger" style="padding:2px 8px;" onclick="removeMasterItem('projects',${i})">Remove</button></div>
      <div class="form-grid">
        <div class="field"><label>Title</label><input class="proj-title" value="${esc(p.title)}" /></div>
        <div class="field"><label>Organization / Context</label><input class="proj-org" value="${esc(p.org)}" /></div>
        <div class="field"><label>Dates</label><input class="proj-dates" value="${esc(p.dates)}" /></div>
      </div>
      <div class="field" style="margin:0;"><label>Bullets (one per line)</label><textarea class="proj-bullets" rows="2">${esc((p.bullets||[]).join("\n"))}</textarea></div>
    </div>`).join("");

  document.getElementById("mrPorList").innerHTML = (m.positions || []).map((p, i) => `
    <div class="rep-card" data-por-idx="${i}" data-por-id="${esc(p.id || ('por_'+(i+1)))}">
      <div class="rep-head"><strong>Position #${i+1}</strong><button class="danger" style="padding:2px 8px;" onclick="removeMasterItem('positions',${i})">Remove</button></div>
      <div class="form-grid">
        <div class="field"><label>Position</label><input class="por-title" value="${esc(p.title)}" /></div>
        <div class="field"><label>Organization / Club</label><input class="por-org" value="${esc(p.org)}" /></div>
        <div class="field"><label>Dates</label><input class="por-dates" value="${esc(p.dates)}" /></div>
      </div>
      <div class="field" style="margin:0;"><label>Bullets (one per line)</label><textarea class="por-bullets" rows="2">${esc((p.bullets||[]).join("\n"))}</textarea></div>
    </div>`).join("");
  document.getElementById("mrAchievements").value = (m.achievements || []).join("\n");

  const skEntries = Object.entries(m.skills || {});
  document.getElementById("mrSkillsList").innerHTML = skEntries.map(([cat, items], i) => `
    <div class="rep-card" data-skill-idx="${i}">
      <div class="form-grid" style="grid-template-columns: 1fr 2fr auto;align-items:end;">
        <div class="field" style="margin:0;"><label>Category</label><input class="sk-cat" value="${esc(cat)}" /></div>
        <div class="field" style="margin:0;"><label>Skills (comma-separated)</label><input class="sk-vals" value="${esc((items||[]).join(', '))}" /></div>
        <button class="danger" style="height:33px;" onclick="removeSkillRow(${i})">&times;</button>
      </div>
    </div>`).join("");
}

function collectMasterFromDom() {
  const education = [...document.querySelectorAll("[data-edu-idx]")].map(el => ({
    degree: el.querySelector(".edu-degree").value.trim(),
    institution: el.querySelector(".edu-inst").value.trim(),
    dates: el.querySelector(".edu-dates").value.trim(),
    details: el.querySelector(".edu-details").value.trim()
  })).filter(e => e.degree || e.institution);

  const experience = [...document.querySelectorAll("[data-exp-idx]")].map((el, i) => ({
    id: el.dataset.expId || ("exp_" + (i + 1)),
    role: el.querySelector(".exp-role").value.trim(),
    company: el.querySelector(".exp-co").value.trim(),
    location: el.querySelector(".exp-loc").value.trim(),
    dates: el.querySelector(".exp-dates").value.trim(),
    bullets: el.querySelector(".exp-bullets").value.split("\n").map(x => x.trim()).filter(Boolean)
  })).filter(x => x.role || x.company);

  const projects = [...document.querySelectorAll("[data-proj-idx]")].map((el, i) => ({
    id: el.dataset.projId || ("proj_" + (i + 1)),
    title: el.querySelector(".proj-title").value.trim(),
    org: el.querySelector(".proj-org").value.trim(),
    dates: el.querySelector(".proj-dates").value.trim(),
    bullets: el.querySelector(".proj-bullets").value.split("\n").map(x => x.trim()).filter(Boolean)
  })).filter(p => p.title);

  const positions = [...document.querySelectorAll("[data-por-idx]")].map((el, i) => ({
    id: el.dataset.porId || ("por_" + (i + 1)),
    title: el.querySelector(".por-title").value.trim(),
    org: el.querySelector(".por-org").value.trim(),
    dates: el.querySelector(".por-dates").value.trim(),
    bullets: el.querySelector(".por-bullets").value.split("\n").map(x => x.trim()).filter(Boolean)
  })).filter(p => p.title);
  const achievements = document.getElementById("mrAchievements").value.split("\n").map(x => x.trim()).filter(Boolean);

  const skills = {};
  [...document.querySelectorAll("[data-skill-idx]")].forEach(el => {
    const cat = el.querySelector(".sk-cat").value.trim();
    const vals = splitCsv(el.querySelector(".sk-vals").value);
    if (cat && vals.length) skills[cat] = vals;
  });

  return {
    template_placeholder: false,
    basics: {
      name: document.getElementById("mrName").value.trim(),
      headline: document.getElementById("mrHeadline").value.trim(),
      location: document.getElementById("mrLocation").value.trim(),
      phone: document.getElementById("mrPhone").value.trim(),
      email: document.getElementById("mrEmail").value.trim(),
      linkedin: document.getElementById("mrLinkedin").value.trim(),
      portfolio: document.getElementById("mrPortfolio").value.trim(),
    },
    summary: document.getElementById("mrSummary").value.trim(),
    education, experience, projects, positions, achievements, skills
  };
}

function addEduRow() { STATE.master = collectMasterFromDom(); STATE.master.education.push({degree:"",institution:"",dates:"",details:""}); renderMasterRepeating(); }
function addExpRow() { STATE.master = collectMasterFromDom(); STATE.master.experience.push({id:"exp_"+(STATE.master.experience.length+1),role:"",company:"",location:"",dates:"",bullets:[]}); renderMasterRepeating(); }
function addProjRow() { STATE.master = collectMasterFromDom(); STATE.master.projects.push({id:"proj_"+(STATE.master.projects.length+1),title:"",org:"",dates:"",bullets:[]}); renderMasterRepeating(); }
function addPorRow() { STATE.master = collectMasterFromDom(); STATE.master.positions.push({id:"por_"+(STATE.master.positions.length+1),title:"",org:"",dates:"",bullets:[]}); renderMasterRepeating(); }
function addSkillRow() { STATE.master = collectMasterFromDom(); STATE.master.skills["Category " + (Object.keys(STATE.master.skills).length+1)] = []; renderMasterRepeating(); }
function removeMasterItem(sec, i) { STATE.master = collectMasterFromDom(); STATE.master[sec].splice(i, 1); renderMasterRepeating(); }
function removeSkillRow(i) {
  STATE.master = collectMasterFromDom();
  const keys = Object.keys(STATE.master.skills);
  delete STATE.master.skills[keys[i]];
  renderMasterRepeating();
}

async function saveMasterResumeUI() {
  const payload = collectMasterFromDom();
  try {
    await api("/api/master-resume", { method: "POST", body: JSON.stringify({ master: payload }) });
    STATE.master = payload;
    toast("Resume saved.");
    if (STATE.importedProfile) { STATE.importedProfile = false; await saveSetupSettings(); }
    await loadSettings();
  } catch (e) { toast("Save failed: " + e.message); }
}

async function previewMasterHtml() {
  await saveMasterResumeUI();
  window.open("/api/master-resume/preview", "_blank");
}

async function exportMasterPdf() {
  await saveMasterResumeUI();
  try {
    const res = await api("/api/master-resume/pdf", { method: "POST" });
    if (res.ok) {
      toast(`Exported ${res.pdf_path} via ${res.engine}`);
      window.open("/api/master-resume/pdf-file", "_blank");
    } else {
      toast(res.detail || "PDF export unavailable — open HTML Preview and Print -> Save as PDF");
    }
  } catch (e) { toast("PDF export error: " + e.message); }
}

async function runPdfAudit(overridePath = null, overrideJobId = null) {
  const out = document.getElementById("pdfAuditOut");
  out.innerHTML = '<div style="color:var(--muted);">Running pdfminer ATS audit...</div>';
  try {
    const fileInput = document.getElementById("pdfFileUpload");
    let pdf_base64 = null, filename = null;
    if (!overridePath && fileInput.files && fileInput.files[0]) {
      const f = fileInput.files[0];
      filename = f.name;
      pdf_base64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = reject;
        reader.readAsDataURL(f);
      });
    }
    const pdf_path = overridePath || document.getElementById("pdfPathInput").value.trim() || null;
    const jidRaw = overrideJobId != null ? String(overrideJobId) : document.getElementById("pdfJobIdInput").value.trim();
    const res = await api("/api/check-pdf", {
      method: "POST",
      body: JSON.stringify({ pdf_path, pdf_base64, filename, job_id: jidRaw ? Number(jidRaw) : null })
    });
    const issues = (res.issues || []).map(i => `<div class="diff-item"><strong>[${esc(i.severity.toUpperCase())}] ${esc(i.check)}:</strong> ${esc(i.message)}</div>`).join("");
    const atsHtml = res.ats_match ? `<div class="diff-item"><strong>Extracted PDF vs JD ATS Score:</strong> <span class="badge b-ats">${res.ats_match.ats_score}%</span></div>` : "";
    out.innerHTML = `
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:8px;">
        <span class="badge ${res.verdict==='PASS'?'b-ok':(res.verdict==='WARN'?'b-warn':'s1')}">${esc(res.verdict)} (${res.health_score}/100)</span>
        <span style="color:var(--muted);font-size:12px;">${res.page_count} page(s) · ${res.word_count} words · Sections: ${(res.detected_sections||[]).join(", ")}</span>
      </div>
      ${atsHtml}
      ${issues || '<div class="diff-new">No ATS parsing issues found — clean single-page machine-readable PDF!</div>'}
      <details style="margin-top:8px;"><summary style="cursor:pointer;color:var(--accent);font-size:12px;">Inspect Raw pdfminer Extracted Text</summary>
        <pre class="console">${esc(res.extracted_text_preview)}</pre></details>
    `;
  } catch (e) {
    out.innerHTML = `<div class="diff-old">${esc(e.message)}</div>`;
  }
}

// ==================== TAB 4: SOURCES & LIVE PIPELINE ====================
function updateSrcHint() {
  const t = document.getElementById("srcType").value;
  const hints = {
    greenhouse: ["Board Token or URL", "e.g. razorpay or boards.greenhouse.io/razorpay"],
    lever:      ["Company Slug or URL", "e.g. meesho or jobs.lever.co/meesho"],
    ashby:      ["Company Slug or URL", "e.g. linear or jobs.ashbyhq.com/linear"],
    workday:    ["Workday Career Portal URL", "e.g. https://accenture.wd3.myworkdayjobs.com/en-US/AccentureCareers"],
    bamboohr:   ["BambooHR Subdomain", "e.g. companyname (from companyname.bamboohr.com)"],
    job_url:    ["Direct Job Posting URL", "https://..."]
  };
  document.getElementById("srcValLabel").textContent = hints[t][0];
  document.getElementById("srcVal").placeholder = hints[t][1];
  document.getElementById("srcWdSearchWrap").style.display = t === "workday" ? "block" : "none";
}

function populateSourcesForm() {
  const c = STATE.config || {};
  const wl = c.watchlist || {};
  const rows = [];
  (wl.greenhouse || []).forEach((x, i) => rows.push({ kind: "greenhouse", idx: i, title: x.company || x.board, val: x.board, mode: x.apply || "auto" }));
  (wl.lever || []).forEach((x, i) => rows.push({ kind: "lever", idx: i, title: x.company || x.slug, val: x.slug, mode: x.apply || "auto" }));
  (wl.ashby || []).forEach((x, i) => rows.push({ kind: "ashby", idx: i, title: x.company || x.slug, val: x.slug, mode: x.apply || "auto" }));
  (wl.workday || []).forEach((x, i) => rows.push({ kind: "workday", idx: i, title: x.company || "Workday", val: x.url + (x.search_text ? ` [search: ${x.search_text}]` : ""), mode: x.apply || "manual" }));
  (wl.bamboohr || []).forEach((x, i) => rows.push({ kind: "bamboohr", idx: i, title: x.company || x.subdomain, val: x.subdomain, mode: x.apply || "auto" }));
  (c.job_urls || []).forEach((x, i) => {
    const u = typeof x === "string" ? x : x.url;
    const co = typeof x === "string" ? "Direct URL" : (x.company || "Direct URL");
    const m = typeof x === "string" ? "manual" : (x.apply || "manual");
    rows.push({ kind: "job_url", idx: i, title: co, val: u, mode: m });
  });

  document.getElementById("watchlistDisplay").innerHTML = rows.length ? rows.map(r => `
    <div class="source-row">
      <div style="overflow:hidden;">
        <span class="badge b-ats">${esc(r.kind)}</span>
        <span class="badge b-muted">${esc(r.mode)}</span>
        <strong style="margin-left:6px;">${esc(r.title)}</strong>
        <div style="font-size:11.5px;color:var(--muted);word-break:break-all;">${esc(r.val)}</div>
      </div>
      <button class="danger" style="padding:3px 8px;" onclick="removeWatchlistEntry('${r.kind}', ${r.idx})">Remove</button>
    </div>`).join("") : '<div class="help">No sources yet. Add one above, or paste a job description at the top.</div>';

  const js = c.jobspy || {};
  const sites = js.sites || ["linkedin", "naukri", "indeed"];
  document.getElementById("jsEnabled").checked = Boolean(js.enabled);
  document.getElementById("jsLinkedin").checked = sites.includes("linkedin");
  document.getElementById("jsNaukri").checked = sites.includes("naukri");
  document.getElementById("jsIndeed").checked = sites.includes("indeed");
  document.getElementById("jsHours").value = String(js.hours_old ?? 72);
  const az = c.adzuna || {};
  document.getElementById("azEnabled").checked = Boolean(az.enabled);
  const es = STATE.envStatus || {};
  document.getElementById("azStatus").innerHTML = (es.ADZUNA_APP_ID && es.ADZUNA_APP_KEY)
    ? '<span style="color:var(--green);">&#10003; Keys saved.</span>' : 'No keys saved yet.';
  const installed = (STATE.readiness || {}).jobspy_installed;
  document.getElementById("jsStatus").innerHTML = installed
    ? '<span style="color:var(--green);">&#10003; Search tool installed.</span>'
    : 'One-time setup: run <code>pip install python-jobspy</code> in your terminal, then restart the app.';
}

async function addWatchlistEntry() {
  const kind = document.getElementById("srcType").value;
  const val = document.getElementById("srcVal").value.trim();
  const company = document.getElementById("srcCompany").value.trim();
  const apply = document.getElementById("srcApply").value;
  const wdSearch = document.getElementById("srcWdSearch").value.trim();
  if (!val) { toast("Enter a board token or URL first."); return; }

  const c = JSON.parse(JSON.stringify(STATE.config || {}));
  c.watchlist = c.watchlist || { greenhouse: [], lever: [], ashby: [], workday: [], bamboohr: [] };
  if (kind === "greenhouse") (c.watchlist.greenhouse = c.watchlist.greenhouse || []).push({ board: val, company: company || val, apply });
  else if (kind === "lever") (c.watchlist.lever = c.watchlist.lever || []).push({ slug: val, company: company || val, apply });
  else if (kind === "ashby") (c.watchlist.ashby = c.watchlist.ashby || []).push({ slug: val, company: company || val, apply });
  else if (kind === "workday") (c.watchlist.workday = c.watchlist.workday || []).push({ url: val, company: company || "Workday", search_text: wdSearch, limit: 20, apply });
  else if (kind === "bamboohr") (c.watchlist.bamboohr = c.watchlist.bamboohr || []).push({ subdomain: val, company: company || val, apply });
  else (c.job_urls = c.job_urls || []).push({ url: val, company: company || "", apply });

  await api("/api/settings", { method: "POST", body: JSON.stringify({ config: c, env_updates: {} }) });
  document.getElementById("srcVal").value = "";
  document.getElementById("srcCompany").value = "";
  toast(`Added ${kind} source!`);
  await loadSettings();
}

async function removeWatchlistEntry(kind, idx) {
  const c = JSON.parse(JSON.stringify(STATE.config || {}));
  if (kind === "job_url") c.job_urls.splice(idx, 1);
  else c.watchlist[kind].splice(idx, 1);
  await api("/api/settings", { method: "POST", body: JSON.stringify({ config: c, env_updates: {} }) });
  toast("Removed source.");
  await loadSettings();
}

async function saveJobSpySettings() {
  const c = JSON.parse(JSON.stringify(STATE.config || {}));
  c.jobspy = {
    ...(c.jobspy || {}),
    enabled: document.getElementById("jsEnabled").checked,
    sites: [["jsLinkedin", "linkedin"], ["jsNaukri", "naukri"], ["jsIndeed", "indeed"]].filter(([id]) => document.getElementById(id).checked).map(([, s]) => s),
    hours_old: Number(document.getElementById("jsHours").value || 72),
  };
  if (c.jobspy.enabled && !c.jobspy.sites.length) { toast("Tick at least one site."); return; }
  if (c.jobspy.enabled && !(c.jobspy.search_terms || []).length) { toast("Add your roles above and click Save first."); return; }
  await api("/api/settings", { method: "POST", body: JSON.stringify({ config: c, env_updates: {} }) });
  toast("Saved.");
  await loadSettings();
}

async function saveAdzunaSettings() {
  const c = JSON.parse(JSON.stringify(STATE.config || {}));
  const id = document.getElementById("azId").value.trim();
  const key = document.getElementById("azKey").value.trim();
  const env_updates = {};
  if (id) env_updates.ADZUNA_APP_ID = id;
  if (key) env_updates.ADZUNA_APP_KEY = key;
  const enabled = document.getElementById("azEnabled").checked;
  const es = STATE.envStatus || {};
  if (enabled && !((id || es.ADZUNA_APP_ID) && (key || es.ADZUNA_APP_KEY))) { toast("Paste your App ID and App Key first."); return; }
  c.adzuna = { ...(c.adzuna || {}), enabled };
  await api("/api/settings", { method: "POST", body: JSON.stringify({ config: c, env_updates }) });
  document.getElementById("azId").value = ""; document.getElementById("azKey").value = "";
  toast("Saved.");
  await loadSettings();
}

async function submitManualJob(runLlm) {
  try {
    const payload = {
      title: document.getElementById("mTitle").value,
      company: document.getElementById("mCompany").value,
      location: document.getElementById("mLocation").value,
      url: document.getElementById("mUrl").value,
      apply_mode: "manual",
      jd: document.getElementById("mJd").value,
      run_llm: runLlm
    };
    const res = await api("/api/jobs/manual", { method: "POST", body: JSON.stringify(payload) });
    document.getElementById("mTitle").value = ""; document.getElementById("mCompany").value = "";
    document.getElementById("mUrl").value = ""; document.getElementById("mJd").value = "";
    toast(`Saved job #${res.job_id} — ATS ${res.ats_score ?? "-"}% ${res.score ? "| LLM "+res.score+"/5" : ""}`);
    await loadJobs();
    switchTab("board");
    openDrawer(res.job_id);
  } catch (e) { toast("Add failed: " + e.message); }
}

async function triggerPipeline(atsOnly) {
  try {
    await api("/api/pipeline/run", { method: "POST", body: JSON.stringify({ ats_only: Boolean(atsOnly) }) });
    toast(atsOnly ? "Quick scan started..." : "Finding and scoring jobs...");
    pollPipeline();
  } catch (e) { toast("Pipeline error: " + e.message); }
}

async function pollPipeline() {
  clearTimeout(STATE.pollTimer);
  try {
    const st = await api("/api/pipeline/status");
    const badge = document.getElementById("pipeBadge");
    badge.textContent = st.running ? "Running..." : (st.last_error ? "Error" : "Idle");
    badge.className = "badge " + (st.running ? "b-warn" : (st.last_error ? "s1" : "b-ok"));
    document.getElementById("topRunBtn").disabled = st.running;
    document.getElementById("topRunBtn").textContent = st.running ? "Working..." : "Find & score jobs";
    document.getElementById("runFullBtn").disabled = st.running;
    const strip = document.getElementById("runStrip");
    const lastLog = ((st.logs || []).slice(-1)[0] || "").trim();
    if (st.running) { strip.style.display = "block"; strip.textContent = "Working... " + lastLog; }
    else if (st.last_error) { strip.style.display = "block"; strip.textContent = "Last run failed: " + st.last_error; }
    else { strip.style.display = "none"; if (STATE.wasRunning) toast("Finished. Jobs updated."); }
    STATE.wasRunning = st.running;
    document.getElementById("pipeConsole").textContent = (st.logs || []).join("\n") || "Ready.";
    if (st.running) {
      STATE.pollTimer = setTimeout(pollPipeline, 1200);
    } else {
      await loadJobs();
    }
  } catch (e) {}
}

// ==================== TAB 1: BOARD & INSPECTOR ====================
function getFilteredJobs() {
  const q = document.getElementById("q").value.trim().toLowerCase();
  const minS = Number(document.getElementById("minScore").value);
  const minA = 0;
  return STATE.jobs.filter(j => {
    if (minS > 0 && (j.score || 0) < minS) return false;
    if (minA > 0 && (j.ats_score || 0) < minA) return false;
    if (q) {
      const hay = [j.title, j.company, j.location, j.reason, j.source, (j.ats_matched||[]).join(" "), (j.matched_skills||[]).join(" ")].join(" ").toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderBoard() {
  const none = STATE.jobs.length === 0;
  const empty = document.getElementById("emptyState");
  document.getElementById("kanbanView").style.display = none || STATE.boardView !== "kanban" ? "none" : "grid";
  document.getElementById("tableView").style.display = none || STATE.boardView !== "table" ? "none" : "block";
  empty.style.display = none ? "block" : "none";
  if (none) {
    const r = STATE.readiness || {};
    let msg, tab, label;
    if (!r.has_api_key) { msg = "First, add your AI key so jobs can be scored."; tab = "setup"; label = "Open Settings"; }
    else if (!r.has_resume) { msg = "Next, add your resume so jobs can be matched to you."; tab = "resume"; label = "Add resume"; }
    else if (!r.source_count) { msg = "Now add company career pages to search, or paste a job description."; tab = "sources"; label = "Add jobs"; }
    else { msg = "You're set. Click Find & score jobs at the top to fetch openings."; tab = ""; label = ""; }
    empty.innerHTML = `<h2>No jobs yet</h2><div>${msg}</div>` + (tab ? `<button class="primary" onclick="switchTab('${tab}')">${label}</button>` : "");
    return;
  }
  const jobs = getFilteredJobs();
  if (STATE.boardView === "kanban") {
    document.getElementById("kanbanView").innerHTML = KANBAN_COLS.map(([status, label]) => {
      const colJobs = jobs.filter(j => j.status === status);
      return `<div class="col" data-status="${status}"
        ondragover="event.preventDefault();this.classList.add('drag-over')"
        ondragleave="this.classList.remove('drag-over')"
        ondrop="onDropCard(event, '${status}', this)">
        <div class="col-head"><span>${label}</span><span class="col-count">${colJobs.length}</span></div>
        ${colJobs.map(j => `
          <div class="card" draggable="true" ondragstart="event.dataTransfer.setData('text/plain', '${j.id}')" onclick="openDrawer(${j.id})">
            <div class="card-top">
              <div>
                <span class="badge ${j.score ? 's'+j.score : 'b-muted'}">${j.score != null ? j.score+'/5' : 'Unscored'}</span>
                ${j.ats_score != null ? `<span class="badge b-ats">ATS ${j.ats_score}%</span>` : ""}
              </div>
            </div>
            <div class="card-title">${esc(j.title || "(Untitled)")}</div>
            <div class="card-co">${esc(j.company || "Unknown")} ${j.location ? "· " + esc(j.location) : ""}</div>
            ${j.reason ? `<div class="card-reason">${esc(j.reason)}</div>` : ""}
            <div class="card-foot">
              <span>${esc(j.source)}</span>
              <span>${j.tailored_pdf_path ? "PDF ready" : (j.tailored_html_path ? "HTML ready" : (j.draft_path ? "Draft" : ""))}</span>
            </div>
          </div>`).join("")}
      </div>`;
    }).join("");
  } else {
    document.getElementById("tableView").innerHTML = `<table>
      <thead><tr><th>ID</th><th>Scores</th><th>Role &amp; Company</th><th>Status</th><th>Source &amp; Artifacts</th></tr></thead>
      <tbody>${jobs.map(j => `<tr style="cursor:pointer;" onclick="openDrawer(${j.id})">
        <td>#${j.id}</td>
        <td><span class="badge ${j.score?'s'+j.score:'b-muted'}">${j.score!=null?j.score+'/5':'-'}</span>
            ${j.ats_score!=null?`<div style="margin-top:4px"><span class="badge b-ats">ATS ${j.ats_score}%</span></div>`:""}</td>
        <td><strong>${esc(j.title)}</strong> @ ${esc(j.company)}<div style="color:var(--muted);font-size:12px;">${esc(j.location)}</div>
            <div style="font-size:12px;color:#cbd5e1;">${esc(j.reason)}</div></td>
        <td><span class="badge b-muted" style="text-transform:capitalize;">${esc(j.status)}</span></td>
        <td><div style="color:var(--muted);font-size:12px;">${esc(j.source)}</div>
            ${j.tailored_html_path ? `<span class="badge b-ok">HTML</span>` : ""}
            ${j.tailored_pdf_path ? `<span class="badge b-ok">PDF</span>` : ""}</td>
      </tr>`).join("") || '<tr><td colspan="5" style="text-align:center;color:var(--muted);padding:30px;">No jobs match. Try clearing the search or score filter.</td></tr>'}</tbody></table>`;
  }
}

async function onDropCard(ev, newStatus, colEl) {
  ev.preventDefault(); colEl.classList.remove("drag-over");
  const id = Number(ev.dataTransfer.getData("text/plain"));
  if (!id) return;
  try {
    await api(`/api/jobs/${id}/status`, { method: "POST", body: JSON.stringify({ status: newStatus }) });
    toast(`Moved #${id} -> ${newStatus}`);
    await loadJobs();
  } catch (e) { toast("Error: " + e.message); }
}

async function openDrawer(id, silent = false) {
  STATE.activeJobId = id;
  try {
    const data = await api(`/api/jobs/${id}`);
    const j = data.job, diff = data.diff, bundle = data.tailored_bundle;
    const statusOpts = ALL_STATUSES.map(s => `<option value="${s}" ${j.status===s?'selected':''}>${s}</option>`).join("");
    const atsHits = (j.ats_matched||[]).map(k => `<span class="chip hit">${esc(k)}</span>`).join("");
    const atsMiss = (j.ats_missing||[]).map(k => `<span class="chip miss">${esc(k)}</span>`).join("");

    let diffHtml = "";
    if (diff && diff.changes) {
      const shift = (diff.ats_before != null && diff.ats_after != null)
        ? `<span class="badge b-ok">ATS Shift: ${diff.ats_before}% &rarr; ${diff.ats_after}%</span>` : "";
      diffHtml = `<div class="section">
        <h3>Before / After Resume Diff (${diff.change_count} change(s)) ${shift}</h3>
        ${diff.changes.map(c => `<div class="diff-item">
          <strong>${esc(c.section)} &mdash; ${esc(c.label)}</strong>
          <div class="diff-old"><strong>Before:</strong> ${esc(c.before || "(none)")}</div>
          <div class="diff-new"><strong>After:</strong> ${esc(c.after || "(removed)")}</div>
        </div>`).join("") || '<div style="color:var(--muted);">No differences from master resume.</div>'}
      </div>`;
    }

    let editorHtml = "";
    if (bundle && bundle.resume) {
      const r = bundle.resume, ex = bundle.extras || {};
      const expEditors = (r.experience || []).map((e, idx) => `
        <div style="margin-bottom:10px;">
          <label style="font-size:12px;color:var(--muted);">${esc(e.role)} @ ${esc(e.company)} (one bullet per line)</label>
          <textarea class="edit-box" data-exp-id="${esc(e.id || idx)}">${esc((e.bullets||[]).join("\n"))}</textarea>
        </div>`).join("");
      const projEditors = (r.projects || []).map((p, idx) => `
        <div style="margin-bottom:10px;">
          <label style="font-size:12px;color:var(--muted);">Project: ${esc(p.title)} (one bullet per line)</label>
          <textarea class="edit-box" data-proj-id="${esc(p.id || idx)}">${esc((p.bullets||[]).join("\n"))}</textarea>
        </div>`).join("");

      const porEditors = (r.positions || []).map((p, idx) => `
        <div style="margin-bottom:10px;">
          <label style="font-size:12px;color:var(--muted);">Position: ${esc(p.title)} (one bullet per line)</label>
          <textarea class="edit-box" data-por-id="${esc(p.id || idx)}">${esc((p.bullets||[]).join("\n"))}</textarea>
        </div>`).join("");

      editorHtml = `<div class="section">
        <h3>Inline Resume Editor &amp; Instant Re-render</h3>
        <label style="font-size:12px;color:var(--muted);">Summary</label>
        <textarea class="edit-box" id="editSummary">${esc(r.summary || "")}</textarea>
        ${expEditors}${projEditors}${porEditors}
        <button class="primary" onclick="saveResumeEdits(${j.id})">Save Edits &amp; Re-render HTML/PDF</button>
      </div>
      <div class="section">
        <h3>Cover Letter &amp; Recruiter Outreach DM</h3>
        <div style="margin-bottom:8px;">
          <div style="display:flex;justify-content:space-between;align-items:center;"><strong style="font-size:12px;">Cover Letter</strong>
            <button class="subtle" onclick="copyText('clText')">Copy</button></div>
          <pre class="console" id="clText">${esc(ex.cover_letter || "")}</pre>
        </div>
        <div>
          <div style="display:flex;justify-content:space-between;align-items:center;"><strong style="font-size:12px;">Recruiter DM</strong>
            <button class="subtle" onclick="copyText('dmText')">Copy</button></div>
          <pre class="console" id="dmText">${esc(ex.outreach_dm || "")}</pre>
        </div>
      </div>`;
    }

    document.getElementById("drawerContent").innerHTML = `
      <div class="drawer-head">
        <div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px;">
            <span class="badge ${j.score?'s'+j.score:'b-muted'}">LLM ${j.score!=null?j.score+'/5':'-'}</span>
            ${j.ats_score!=null?`<span class="badge b-ats">ATS ${j.ats_score}%</span>`:""}
            <span class="badge b-muted">${esc(j.source)} · ${esc(j.apply_mode)}</span>
          </div>
          <h2>${esc(j.title || "(Untitled)")}</h2>
          <div style="color:var(--muted);">${esc(j.company || "Unknown")} ${j.location ? "· " + esc(j.location) : ""}</div>
        </div>
        <button class="subtle" onclick="closeDrawer()">&times; Close</button>
      </div>

      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
        <select id="dStatus" onchange="updateStatusFromDrawer(${j.id})">${statusOpts}</select>
        ${j.url ? `<a href="${esc(j.url)}" target="_blank" rel="noopener"><button>Open Job &nearr;</button></a>` : ""}
        ${(STATE.tailor[j.id] && ["queued", "running"].includes(STATE.tailor[j.id].state))
          ? `<button class="primary" id="tailorBtn" disabled>Tailoring in background...</button><button onclick="closeDrawer(); switchTab('tailored')">See progress</button>`
          : `<select id="tailorPages" title="Resume length" style="width:auto;">${[["1", "1 page"], ["2", "2 pages"], ["full", "As long as needed"]].map(([v, l]) => `<option value="${v}" ${(((STATE.config || {}).resume_export || {}).pages || "1") === v ? "selected" : ""}>${l}</option>`).join("")}</select>
             <button class="primary" id="tailorBtn" onclick="tailorJob(${j.id})">${j.tailored_html_path ? "Re-tailor resume" : "Tailor resume"}</button>`}
        ${j.tailored_html_path ? `<a href="/api/jobs/${j.id}/artifact/html" target="_blank"><button>Preview resume</button></a>` : ""}
        ${j.tailored_pdf_path ? `<a href="/api/jobs/${j.id}/artifact/pdf" target="_blank"><button>Download PDF</button></a>` : ""}
        ${j.tailored_pdf_path ? `<button class="subtle" onclick="auditTailoredPdf('${esc(j.tailored_pdf_path)}', ${j.id})">Audit PDF</button>` : ""}
      </div>

      <div class="section">
        <h3>Fit Summary &amp; Notes</h3>
        <p style="margin:0 0 8px;">${esc(j.reason || "Not LLM-scored yet.")}</p>
        <div style="display:flex;gap:8px;">
          <input id="dNotes" style="flex:1;" value="${esc(j.notes || "")}" placeholder="Interview date, referral, follow-up notes..." />
          <button onclick="saveNotes(${j.id})">Save Notes</button>
        </div>
      </div>

      <div class="section">
        <h3>Keyword match</h3>
        <div class="chips">${atsHits || '<span style="color:var(--muted);">None computed</span>'}</div>
        ${atsMiss ? `<div style="margin-top:8px;font-size:11.5px;color:var(--muted);">Missing JD keywords:</div><div class="chips" style="margin-top:4px;">${atsMiss}</div>` : ""}
      </div>

      ${diffHtml}
      ${editorHtml}

      <div class="section">
        <h3>Job Description Excerpt</h3>
        <pre class="console">${esc((j.jd || "").slice(0, 4000))}</pre>
      </div>
    `;
    document.getElementById("drawerOverlay").classList.add("open");
  } catch (e) { if (!silent) toast("Failed to open job: " + e.message); }
}

function closeDrawer() { STATE.activeJobId = null; document.getElementById("drawerOverlay").classList.remove("open"); }
function copyText(elId) { navigator.clipboard.writeText(document.getElementById(elId).textContent); toast("Copied!"); }
function auditTailoredPdf(relPath, jid) { closeDrawer(); switchTab("resume"); document.getElementById("pdfDetails").open = true; document.getElementById("pdfPathInput").value = relPath; document.getElementById("pdfJobIdInput").value = String(jid); runPdfAudit(relPath, jid); }

async function updateStatusFromDrawer(id) {
  const status = document.getElementById("dStatus").value;
  await api(`/api/jobs/${id}/status`, { method: "POST", body: JSON.stringify({ status }) });
  toast(`Status -> ${status}`); await loadJobs();
}
async function saveNotes(id) {
  const status = document.getElementById("dStatus").value, note = document.getElementById("dNotes").value;
  await api(`/api/jobs/${id}/status`, { method: "POST", body: JSON.stringify({ status, note, replace_notes: true }) });
  toast("Notes saved"); await loadJobs();
}
async function tailorJob(id) {
  try {
    const sel = document.getElementById("tailorPages");
    const pages = sel ? sel.value : "";
    await api(`/api/jobs/${id}/tailor`, { method: "POST", body: JSON.stringify({ pages }) });
    if (pages) { STATE.config = STATE.config || {}; (STATE.config.resume_export = STATE.config.resume_export || {}).pages = pages; }
    toast("Tailoring started. You can leave this page; follow it in the Tailored tab.");
    await refreshTailored();
    if (STATE.activeJobId === id) openDrawer(id, true);
  } catch (e) { toast("Could not start tailoring: " + e.message); }
}

async function refreshTailored() {
  let data;
  try { data = await api("/api/tailor"); } catch (e) { return; }
  const prev = STATE.tailor || {};
  const next = {};
  let finished = false;
  data.items.forEach(i => {
    next[i.id] = i;
    const was = prev[i.id] && prev[i.id].state;
    if ((was === "queued" || was === "running") && i.state === "done") { finished = true; toast(`Tailored: ${i.company || i.title}`); }
    if ((was === "queued" || was === "running") && i.state === "failed") toast(`Tailoring failed: ${i.company || i.title}`);
  });
  STATE.tailor = next; STATE.tailorItems = data.items; STATE.tailorActive = data.active;
  const badge = document.getElementById("tailorBadge");
  badge.style.display = data.active ? "inline" : "none"; badge.textContent = data.active + " running";
  renderTailored();
  if (finished) await loadJobs();
}

function renderTailored() {
  const el = document.getElementById("tailoredList");
  if (!el) return;
  if (!STATE.tailorItems.length) {
    el.innerHTML = '<div class="help">Nothing yet. Open a job on the Jobs tab and click <b>Tailor resume</b> and choose 1 page, 2 pages or as long as needed.</div>';
    return;
  }
  el.innerHTML = STATE.tailorItems.map(i => {
    const active = i.state === "queued" || i.state === "running";
    const badge = i.state === "running" ? '<span class="badge b-warn">Tailoring...</span>'
      : i.state === "queued" ? '<span class="badge">Waiting</span>'
      : i.state === "failed" ? '<span class="badge s1">Failed</span>' : '<span class="badge b-ok">Ready</span>';
    const links = [
      i.has_html ? `<a href="/api/jobs/${i.id}/artifact/html" target="_blank"><button>Preview</button></a>` : "",
      i.has_pdf ? `<a href="/api/jobs/${i.id}/artifact/pdf" target="_blank"><button>Download PDF</button></a>` : "",
      `<button class="subtle" onclick="switchTab('board'); openDrawer(${i.id})">Open job</button>`,
      !active ? `<button class="subtle" onclick="tailorJob(${i.id})">${i.state === "failed" ? "Try again" : "Re-tailor"}</button>` : "",
    ].join(" ");
    const err = i.state === "failed" && i.error ? `<div class="help" style="color:var(--red);">${esc(i.error).slice(0, 300)}</div>` : "";
    return `<div class="card" style="cursor:default;margin-bottom:8px;">
      <div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:center;">
        <div><b>${esc(i.title)}</b><div class="help">${esc(i.company)}${i.score != null ? " · score " + i.score + "/5" : ""}</div></div>
        <div>${badge}</div>
      </div>${err}
      <div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap;">${links}</div></div>`;
  }).join("");
}

async function saveResumeEdits(id) {
  const summary = document.getElementById("editSummary").value;
  const experience_edits = [...document.querySelectorAll("textarea[data-exp-id]")].map(el => ({ id: el.dataset.expId, bullets: el.value.split("\n").map(x => x.trim()).filter(Boolean) }));
  const project_edits = [...document.querySelectorAll("textarea[data-proj-id]")].map(el => ({ id: el.dataset.projId, bullets: el.value.split("\n").map(x => x.trim()).filter(Boolean) }));
  const position_edits = [...document.querySelectorAll("textarea[data-por-id]")].map(el => ({ id: el.dataset.porId, bullets: el.value.split("\n").map(x => x.trim()).filter(Boolean) }));
  try {
    const res = await api(`/api/jobs/${id}/resume-edits`, { method: "POST", body: JSON.stringify({ summary, experience_edits, project_edits, position_edits }) });
    toast(`Re-rendered HTML/PDF (${res.change_count} diff changes)`); await loadJobs();
  } catch (e) { toast("Save failed: " + e.message); }
}

bootstrap();
refreshTailored();
setInterval(() => { if (!document.hidden && (STATE.tailorActive || STATE.tab === "tailored")) refreshTailored(); }, 2500);
</script>
</body>
</html>
"""


# Request models live at module level: FastAPI cannot resolve string annotations of classes
# defined inside create_app() and would treat every request body as a query parameter.
class SettingsIn(BaseModel):
    config: dict[str, Any]
    env_updates: dict[str, str] = {}

class MasterResumeIn(BaseModel):
    master: dict[str, Any]

class StatusUpdate(BaseModel):
    status: str
    note: str | None = None
    replace_notes: bool = False

class ManualJobIn(BaseModel):
    title: str = ""
    company: str = ""
    location: str = ""
    url: str = ""
    jd: str = ""
    apply_mode: str = "manual"
    run_llm: bool = False

class TailorIn(BaseModel):
    pages: str = ""

class ResumeEditIn(BaseModel):
    summary: str = ""
    experience_edits: list[dict[str, Any]] = []
    project_edits: list[dict[str, Any]] = []
    position_edits: list[dict[str, Any]] = []

class PdfAuditIn(BaseModel):
    pdf_path: str | None = None
    pdf_base64: str | None = None
    filename: str | None = None
    job_id: int | None = None

class ResumeImportIn(BaseModel):
    filename: str = "resume.pdf"
    data_base64: str


class PipelineRunIn(BaseModel):
    ats_only: bool = False


def _hydrate_job(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    for k in ("ats_matched", "ats_missing", "matched_skills", "gaps"):
        try:
            item[k] = json.loads(item.get(k) or "[]")
        except Exception:
            item[k] = []
    return item


def _compute_readiness(cfg: dict[str, Any], root: pathlib.Path) -> dict[str, Any]:
    llm = cfg.get("llm") or {}
    base_url = llm.get("base_url") or ""
    key_env = llm.get("api_key_env", "GROQ_API_KEY")
    is_local = "localhost" in base_url or "127.0.0.1" in base_url
    has_api_key = is_local or bool(os.environ.get(key_env))

    master = load_master_resume(root / "master_resume.yaml")
    res_txt = root / "resume.txt"
    txt_ok = res_txt.exists() and bool(res_txt.read_text(encoding="utf-8").strip()) and not res_txt.read_text(encoding="utf-8").lstrip().startswith(("[OPTIONAL", "[REPLACE"))
    has_resume = bool(master or txt_ok)

    wl = cfg.get("watchlist") or {}
    source_count = (
        sum(len(wl.get(k) or []) for k in ("greenhouse", "lever", "ashby", "workday", "bamboohr"))
        + len(cfg.get("job_urls") or [])
        + (1 if (cfg.get("jobspy") or {}).get("enabled") else 0)
        + (1 if (cfg.get("adzuna") or {}).get("enabled") else 0)
        + (len(list((root / "jds").glob("*.txt"))) if (root / "jds").exists() else 0)
    )
    chrome = _find_chrome_binary()
    pdf_engine = pathlib.Path(chrome).name if chrome else "HTML Print"
    import importlib.util

    return {
        "jobspy_installed": importlib.util.find_spec("jobspy") is not None,
        "api_key_env": key_env,
        "has_api_key": has_api_key,
        "has_resume": has_resume,
        "source_count": source_count,
        "pdf_engine": pdf_engine,
        "apply_enabled": bool((cfg.get("apply_automation") or {}).get("enabled", False)),
    }


def create_app(root: pathlib.Path = ROOT) -> Any:
    """Build and return the local FastAPI Control Center application."""
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import FileResponse, HTMLResponse

    app = FastAPI(title="JobAgent Pro v6 — Control Center")
    db = JobDB(root / "jobs.db")
    pipeline_lock = threading.Lock()
    pipe_state: dict[str, Any] = {"running": False, "logs": [], "last_error": None}

    def _log(msg: str) -> None:
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        pipe_state["logs"].append(f"[{stamp}] {msg}")
        pipe_state["logs"] = pipe_state["logs"][-80:]

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return UI_HTML

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        cfg = load_config(root / "config.yaml")
        env_keys = ["GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "NOTIFY_WEBHOOK_URL"]
        key_env = (cfg.get("llm") or {}).get("api_key_env")
        if key_env and key_env not in env_keys:
            env_keys.append(key_env)
        env_status = {k: mask_secret(os.environ.get(k)) for k in env_keys}
        return {
            "config": cfg,
            "env_status": env_status,
            "readiness": _compute_readiness(cfg, root),
        }

    @app.post("/api/settings")
    def post_settings(body: SettingsIn) -> dict[str, Any]:
        save_config(body.config, root / "config.yaml")
        for k, v in (body.env_updates or {}).items():
            if v.strip():
                save_env_var(k, v.strip(), root / ".env")
        cfg = load_config(root / "config.yaml")
        return {"ok": True, "readiness": _compute_readiness(cfg, root)}

    @app.post("/api/llm/test")
    def test_llm() -> dict[str, Any]:
        cfg = load_config(root / "config.yaml")
        llm = LLMClient(cfg, db=db)
        llm.cooldown_seconds = 0
        t0 = time.perf_counter()
        try:
            reply = llm.ask_text("Reply with exactly: OK", "Ping", max_tokens=20, temperature=0.0, task="ping")
            ms = int((time.perf_counter() - t0) * 1000)
            return {"ok": True, "model": llm.model, "reply": reply[:80], "latency_ms": ms}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/resume/import")
    def import_resume(body: ResumeImportIn) -> dict[str, Any]:
        """Read an uploaded resume and return a structured profile for the user to review (nothing is saved)."""
        cfg = load_config(root / "config.yaml")
        if not _compute_readiness(cfg, root)["has_api_key"]:
            raise HTTPException(status_code=400, detail="Add your AI key in Settings first, then upload your resume.")
        try:
            data = base64.b64decode(body.data_base64.split(",")[-1], validate=False)
        except Exception:
            raise HTTPException(status_code=400, detail="That file could not be read.")
        if len(data) > 8_000_000:
            raise HTTPException(status_code=400, detail="That file is too large. Please use a file under 8 MB.")
        try:
            text = extract_resume_text(body.filename, data)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        try:
            return parse_resume(text, LLMClient(cfg, db=db))
        except SystemExit as e:  # LLMClient exits when the key is missing
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Could not read your resume: {e}")

    @app.get("/api/master-resume")
    def get_master() -> dict[str, Any]:
        m = load_master_resume(root / "master_resume.yaml", allow_placeholder=True)
        return {"master": m}

    @app.post("/api/master-resume")
    def post_master(body: MasterResumeIn) -> dict[str, Any]:
        save_master_resume(body.master, root / "master_resume.yaml")
        return {"ok": True}

    @app.get("/api/master-resume/preview", response_class=HTMLResponse)
    def preview_master() -> str:
        cfg = load_config(root / "config.yaml")
        m = load_master_resume(root / "master_resume.yaml", allow_placeholder=True) or {}
        exp = cfg.get("resume_export") or {}
        return render_resume_html(m, template=exp.get("template", "executive"), page_size=exp.get("page_size", "A4"))

    @app.post("/api/master-resume/pdf")
    def build_master_pdf() -> dict[str, Any]:
        cfg = load_config(root / "config.yaml")
        m = load_master_resume(root / "master_resume.yaml", allow_placeholder=True) or {}
        exp = cfg.get("resume_export") or {}
        out_dir = root / "drafts"
        out_dir.mkdir(exist_ok=True)
        html_path = out_dir / "master_resume.html"
        pdf_path = out_dir / "master_resume.pdf"
        html_path.write_text(
            render_resume_html(m, template=exp.get("template", "executive"), page_size=exp.get("page_size", "A4")),
            encoding="utf-8",
        )
        ok, engine = export_html_to_pdf(html_path, pdf_path)
        if not ok:
            return {"ok": False, "detail": engine}
        return {"ok": True, "pdf_path": str(pdf_path.relative_to(root)), "engine": engine}

    @app.get("/api/master-resume/pdf-file")
    def download_master_pdf() -> Any:
        pdf_path = root / "drafts" / "master_resume.pdf"
        if not pdf_path.exists():
            raise HTTPException(status_code=404, detail="Master PDF not generated yet.")
        return FileResponse(path=str(pdf_path), media_type="application/pdf")

    @app.get("/api/jobs")
    def list_jobs() -> dict[str, Any]:
        rows = db.list_jobs(min_score=None, status=None, only_open=False, limit=500)
        slim = [_hydrate_job({k: v for k, v in r.items() if k != "jd"}) for r in rows]
        return {"jobs": slim, "stats": db.stats(), "usage": db.usage_summary()}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: int) -> dict[str, Any]:
        row = db.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        diff_data = None
        if row.get("diff_path") and (root / row["diff_path"]).exists():
            try:
                diff_data = json.loads((root / row["diff_path"]).read_text(encoding="utf-8"))
            except Exception:
                pass
        bundle = None
        if row.get("tailored_json_path") and (root / row["tailored_json_path"]).exists():
            try:
                bundle = json.loads((root / row["tailored_json_path"]).read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"job": _hydrate_job(row), "diff": diff_data, "tailored_bundle": bundle}

    @app.post("/api/jobs/{job_id}/status")
    def update_status(job_id: int, body: StatusUpdate) -> dict[str, Any]:
        if body.status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail=f"Invalid status: {body.status}")
        if not db.update_status(job_id, body.status, note=body.note, replace_notes=body.replace_notes):
            raise HTTPException(status_code=404, detail="Job not found")
        db.export_files(root)
        return {"ok": True, "job_id": job_id, "status": body.status}

    @app.post("/api/jobs/manual")
    def add_manual_job(body: ManualJobIn) -> dict[str, Any]:
        cfg = load_config(root / "config.yaml")
        jd = (body.jd or "").strip()
        if not jd and body.url.strip():
            try:
                from .extractors import fetch_url_text
                jd = fetch_url_text(body.url.strip())
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Could not fetch URL (paste JD text instead): {e}")
        if not jd:
            raise HTTPException(status_code=400, detail="Provide either a job URL or JD text.")

        _, jid = db.upsert_found({
            "source": "manual_ui",
            "title": body.title,
            "company": body.company,
            "location": body.location,
            "url": body.url,
            "jd": jd,
            "apply_mode": body.apply_mode if body.apply_mode in ("manual", "auto") else "manual",
        })
        job = db.get_job(jid)
        try:
            resume = load_resume()
        except SystemExit as e:
            raise HTTPException(status_code=400, detail=str(e))
        llm = LLMClient(cfg, db=db) if body.run_llm else None
        out = score_single_job(job, cfg, db, llm, resume, skip_llm=not body.run_llm)
        db.export_files(root)
        return {"ok": True, "job_id": jid, **out}

    tailor_state: dict[int, dict[str, Any]] = {}
    tailor_gate = threading.Lock()  # one tailoring call at a time keeps free-tier rate limits happy

    def _tailor_worker(job_id: int, pages: str = "") -> None:
        st = tailor_state[job_id]
        with tailor_gate:
            st["status"] = "running"
            try:
                row = db.get_job(job_id)
                cfg = load_config(root / "config.yaml")
                resume = load_resume()
                master = load_master_resume(root / "master_resume.yaml")
                llm = LLMClient(cfg, db=db)
                res = tailor_single_job(row, cfg, db, llm, resume, master, root, pages=pages or None)
                db.export_files(root)
                st.update(status="done", changes=res.get("change_count", 0), error="")
            except BaseException as e:  # SystemExit from load_resume included
                st.update(status="failed", error=str(e) or e.__class__.__name__)
            st["finished"] = time.time()

    @app.post("/api/jobs/{job_id}/tailor")
    def tailor_one(job_id: int, body: TailorIn | None = None) -> dict[str, Any]:
        """Start tailoring in the background. Progress and results live in the Tailored tab."""
        row = db.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        cur = tailor_state.get(job_id)
        if cur and cur["status"] in ("queued", "running"):
            return {"ok": True, "status": cur["status"]}
        tailor_state[job_id] = {"status": "queued", "error": "", "changes": 0, "started": time.time()}
        pages = (body.pages if body else "") or ""
        if pages not in ("", "1", "2", "full"):
            raise HTTPException(status_code=400, detail="pages must be 1, 2 or full")
        if pages:  # remember the choice as the default for next time
            cfg0 = load_config(root / "config.yaml")
            cfg0.setdefault("resume_export", {})["pages"] = pages
            save_config(cfg0, root / "config.yaml")
        threading.Thread(target=_tailor_worker, args=(job_id, pages), daemon=True).start()
        return {"ok": True, "status": "queued"}

    @app.get("/api/tailor")
    def tailor_list() -> dict[str, Any]:
        rows = db.conn.execute(
            "SELECT * FROM jobs WHERE tailored_html_path != '' OR tailored_pdf_path != '' OR draft_path != '' ORDER BY updated_at DESC"
        ).fetchall()
        by_id = {r["id"]: dict(r) for r in rows}
        for jid in tailor_state:
            if jid not in by_id:
                r = db.get_job(jid)
                if r:
                    by_id[jid] = r
        items = []
        for jid, r in by_id.items():
            st = tailor_state.get(jid) or {}
            items.append({
                "id": jid, "company": r["company"], "title": r["title"], "score": r["score"], "job_status": r["status"],
                "state": st.get("status", "done"), "error": st.get("error", ""), "changes": st.get("changes"),
                "has_html": bool(r["tailored_html_path"]), "has_pdf": bool(r["tailored_pdf_path"]),
                "updated_at": r["updated_at"], "started": st.get("started", 0),
            })
        order = {"running": 0, "queued": 1, "failed": 2, "done": 3}
        items.sort(key=lambda i: (order.get(i["state"], 3), -(i["started"] or 0)))
        return {"items": items, "active": sum(1 for i in items if i["state"] in ("queued", "running"))}

    @app.post("/api/jobs/{job_id}/resume-edits")
    def save_resume_edits(job_id: int, body: ResumeEditIn) -> dict[str, Any]:
        row = db.get_job(job_id)
        if not row or not row.get("tailored_json_path"):
            raise HTTPException(status_code=404, detail="No structured tailored resume found for this job yet.")
        bundle_path = root / row["tailored_json_path"]
        if not bundle_path.exists():
            raise HTTPException(status_code=404, detail="Tailored JSON file missing on disk.")
        cfg = load_config(root / "config.yaml")
        master = load_master_resume(root / "master_resume.yaml", allow_placeholder=True)
        if not master:
            raise HTTPException(status_code=400, detail="master_resume.yaml is required for structured edits.")
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        tailored = bundle["resume"]
        if body.summary.strip():
            tailored["summary"] = body.summary.strip()
        exp_map = {str(e.get("id")): e.get("bullets") or [] for e in body.experience_edits}
        for idx, e in enumerate(tailored.get("experience") or []):
            k = str(e.get("id") or idx)
            if k in exp_map:
                e["bullets"] = [str(b).strip() for b in exp_map[k] if str(b).strip()]
        proj_map = {str(p.get("id")): p.get("bullets") or [] for p in body.project_edits}
        for idx, p in enumerate(tailored.get("projects") or []):
            k = str(p.get("id") or idx)
            if k in proj_map:
                p["bullets"] = [str(b).strip() for b in proj_map[k] if str(b).strip()]

        por_map = {str(p.get("id")): p.get("bullets") or [] for p in body.position_edits}
        for idx, p in enumerate(tailored.get("positions") or []):
            k = str(p.get("id") or idx)
            if k in por_map:
                p["bullets"] = [str(b).strip() for b in por_map[k] if str(b).strip()]

        res = rerender_tailored_artifacts(row, master, tailored, bundle.get("extras") or {}, cfg, db, root)
        db.export_files(root)
        return {"ok": True, **res}

    @app.get("/api/jobs/{job_id}/artifact/{kind}")
    def get_artifact(job_id: int, kind: str) -> Any:
        row = db.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        col_map = {
            "html": ("tailored_html_path", "text/html"),
            "pdf": ("tailored_pdf_path", "application/pdf"),
            "packet": ("draft_path", "text/markdown"),
            "diff": ("diff_path", "application/json"),
        }
        if kind not in col_map:
            raise HTTPException(status_code=400, detail="Invalid artifact kind")
        col, media = col_map[kind]
        rel = (row.get(col) or "").strip()
        if not rel or not (root / rel).exists():
            raise HTTPException(status_code=404, detail=f"Artifact '{kind}' not generated yet.")
        return FileResponse(path=str(root / rel), media_type=media)

    @app.post("/api/check-pdf")
    def check_pdf_endpoint(body: PdfAuditIn) -> dict[str, Any]:
        cfg = load_config(root / "config.yaml")
        jd_text = None
        if body.job_id is not None:
            j = db.get_job(body.job_id)
            if j:
                jd_text = j.get("jd")
        extra_kw = (cfg.get("ats") or {}).get("extra_keywords") or []

        if body.pdf_base64:
            try:
                raw = base64.b64decode(body.pdf_base64)
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Invalid PDF upload: {e}")
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                tf.write(raw)
                tmp_path = pathlib.Path(tf.name)
            try:
                report = audit_pdf_resume(tmp_path, jd_text=jd_text, extra_keywords=extra_kw)
                report["pdf_path"] = body.filename or "uploaded.pdf"
                return report
            finally:
                tmp_path.unlink(missing_ok=True)

        target = body.pdf_path or (cfg.get("profile") or {}).get("resume_path") or "~/resume.pdf"
        cand = pathlib.Path(target).expanduser()
        if not cand.is_absolute() and (root / target).exists():
            cand = root / target
        try:
            return audit_pdf_resume(cand, jd_text=jd_text, extra_keywords=extra_kw)
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/pipeline/status")
    def pipeline_status() -> dict[str, Any]:
        return pipe_state

    @app.post("/api/pipeline/run")
    def run_pipeline_bg(body: PipelineRunIn) -> dict[str, Any]:
        if not pipeline_lock.acquire(blocking=False):
            return {"ok": False, "message": "Pipeline is already running."}

        pipe_state["running"] = True
        pipe_state["last_error"] = None
        pipe_state["logs"] = []

        def _worker() -> None:
            try:
                cfg = load_config(root / "config.yaml")
                _log("Starting discovery across configured ATS watchlists, JobSpy, Adzuna, direct URLs & jds/...")
                from . import extractors as _ex
                _ex.RUN_NOTES.clear()
                _ex.ON_NOTE = _log
                try:
                    discovered = _ex.discover_all(cfg, root)
                finally:
                    _ex.ON_NOTE = None
                new_count = 0
                for job in discovered:
                    is_new, _ = db.upsert_found(job)
                    if is_new:
                        new_count += 1
                _log(f"Discovery complete: {len(discovered)} fetched, {new_count} new job(s) added to jobs.db.")

                resume = load_resume()
                llm = None if body.ats_only else LLMClient(cfg, db=db)
                mode_str = "Zero-LLM ATS pre-scorer only (0 tokens)" if body.ats_only else f"ATS pre-scorer -> {llm.model} (cooldown {llm.cooldown_seconds}s)"
                _log(f"Scoring unscored jobs via {mode_str}...")
                summary = score_jobs(cfg, db, llm, resume, rescore=False, ats_only=body.ats_only)
                _log(
                    f"Scoring done: {summary['scored']} processed | "
                    f"{summary['llm_calls']} LLM call(s) | {summary['ats_filtered']} filtered at 0 token cost."
                )
                db.export_files(root)
                _log("Exported applications.csv & scored.json. All done!")
            except BaseException as e:
                pipe_state["last_error"] = str(e)
                _log(f"ERROR: {e}")
            finally:
                pipe_state["running"] = False
                pipeline_lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True, "message": "Pipeline started."}

    return app


def serve_ui(cfg: dict[str, Any], host: str | None = None, port: int | None = None, open_browser: bool = False) -> None:
    import sys
    import webbrowser

    try:
        import uvicorn  # type: ignore
    except ImportError:
        sys.exit("FastAPI / Uvicorn not installed. Run: pip install -r requirements.txt")

    ui_cfg = cfg.get("ui") or {}
    h = host or ui_cfg.get("host", "127.0.0.1")
    p = int(port or ui_cfg.get("port", 8765))
    url = f"http://{h}:{p}"
    print(f"Starting JobAgent Pro v6 Control Center at {url}  (Press Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app = create_app(ROOT)
    uvicorn.run(app, host=h, port=p, log_level="warning")
