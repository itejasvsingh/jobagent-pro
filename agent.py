"""JobAgent Pro v5 — Unified AI Job Operations CLI.

Phase-1 Core Commands (100% browser-free):
  python agent.py doctor                       # verify packages, config, resume & LLM credentials
  python agent.py run                          # find -> ATS pre-score -> LLM score -> notify -> dashboard -> report
  python agent.py find                         # pull openings from ATS APIs, JobSpy, Adzuna, URLs & jds/*.txt
  python agent.py score [--ats-only] [--rescore]
  python agent.py tailor [--id N] [--limit N]  # structured 1-page HTML/PDF resume + before/after diff + cover letter/DM
  python agent.py check-pdf [PATH] [--job-id N]# pdfminer ATS-parse audit on any PDF resume
  python agent.py ui [--open]                  # launch lightweight local FastAPI Kanban web UI
  python agent.py report [--all]               # print ranked shortlist in terminal
  python agent.py dashboard [--open]           # build static dashboard.html snapshot
  python agent.py status <ID> <STATE> [--note] # update funnel status
  python agent.py export                       # export applications.csv & scored.json

Phase-2 Browser Automation (DISABLED by default until enabled in config.yaml):
  python agent.py apply [--submit] [--id N]
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import pathlib
import webbrowser

from modules.applier import run_apply
from modules.ats import audit_pdf_resume
from modules.config import ROOT, load_config, load_master_resume, load_resume
from modules.dashboard import build_dashboard
from modules.db import VALID_STATUSES, JobDB
from modules.extractors import discover_all
from modules.llm import LLMClient
from modules.notify import send_notifications
from modules.scorer import score_jobs
from modules.tailor import _find_chrome_binary, tailor_jobs
from modules.web import serve_ui


def cmd_doctor(cfg: dict, db: JobDB) -> None:
    print("JobAgent Pro v5 — Environment & Setup Check\n" + "-" * 58)
    for mod in ("openai", "yaml", "requests", "bs4", "pdfminer", "fastapi", "uvicorn"):
        ok = importlib.util.find_spec(mod) is not None
        print(f"  [{'OK' if ok else 'MISSING'}] Python package: {mod}")

    llm_cfg = cfg.get("llm") or {}
    base_url = llm_cfg.get("base_url") or ""
    is_local = "localhost" in base_url or "127.0.0.1" in base_url
    key_env = llm_cfg.get("api_key_env", "GEMINI_API_KEY")
    has_key = bool(os.environ.get(key_env))
    cd = llm_cfg.get("cooldown_seconds", 3)
    if is_local:
        print(f"  [OK] LLM mode: Local ({base_url}, model={llm_cfg.get('model')}, cooldown={cd}s)")
    else:
        print(f"  [{'OK' if has_key else 'MISSING'}] LLM API key ({key_env}) for model={llm_cfg.get('model')} (cooldown={cd}s)")

    master = load_master_resume(ROOT / "master_resume.yaml")
    res_txt = ROOT / "resume.txt"
    txt_ok = res_txt.exists() and bool(res_txt.read_text(encoding="utf-8").strip()) and not res_txt.read_text(encoding="utf-8").lstrip().startswith(("[OPTIONAL", "[REPLACE"))
    print(f"  [{'OK' if master else 'TEMPLATE'}] master_resume.yaml (enables structured 1-page HTML/PDF + diffs)")
    print(f"  [{'OK' if (master or txt_ok) else 'ACTION NEEDED'}] Usable resume source available")

    chrome = _find_chrome_binary()
    wp = importlib.util.find_spec("weasyprint") is not None
    pw = importlib.util.find_spec("playwright") is not None
    pdf_engine = f"Chrome ({pathlib.Path(chrome).name})" if chrome else ("WeasyPrint" if wp else ("Playwright" if pw else "None (HTML Print->Save PDF)"))
    print(f"  [INFO] Auto-PDF export engine: {pdf_engine}")

    wl = cfg.get("watchlist") or {}
    wl_count = sum(len(wl.get(k) or []) for k in ("greenhouse", "lever", "ashby", "workday", "bamboohr"))
    url_count = len(cfg.get("job_urls") or [])
    jd_count = len(list((ROOT / "jds").glob("*.txt"))) if (ROOT / "jds").exists() else 0
    print(f"  [INFO] Sources configured: {wl_count} watchlist board(s), {url_count} direct URL(s), {jd_count} local JD(s)")

    apply_on = bool((cfg.get("apply_automation") or {}).get("enabled", False))
    print(f"  [INFO] Phase-2 apply automation: {'ENABLED' if apply_on else 'DISABLED (as configured)'} | Playwright installed: {pw}")
    print(f"  [INFO] SQLite stats: {db.stats()} | LLM usage: {db.usage_summary()}")
    print("-" * 58)


def cmd_find(cfg: dict, db: JobDB) -> None:
    print("Discovering jobs...")
    discovered = discover_all(cfg, ROOT)
    new_count = 0
    for job in discovered:
        is_new, _ = db.upsert_found(job)
        if is_new:
            new_count += 1
    print(f"Done: {len(discovered)} fetched, {new_count} new added to jobs.db.")


def cmd_score(cfg: dict, db: JobDB, rescore: bool = False, ats_only: bool = False) -> None:
    resume = load_resume()
    llm = None if ats_only else LLMClient(cfg, db=db)
    summary = score_jobs(cfg, db, llm, resume, rescore=rescore, ats_only=ats_only)
    csv_path, _ = db.export_files(ROOT)
    print(
        f"Done: {summary['scored']} processed ({summary['llm_calls']} LLM calls, "
        f"{summary['ats_filtered']} filtered at zero LLM cost). Updated {csv_path.name}."
    )


def cmd_tailor(cfg: dict, db: JobDB, job_id: int | None = None, limit: int = 5) -> None:
    resume = load_resume()
    master = load_master_resume(ROOT / "master_resume.yaml")
    if not master:
        print("Note: master_resume.yaml is still a placeholder; falling back to Markdown packet mode.")
    llm = LLMClient(cfg, db=db)
    count = tailor_jobs(cfg, db, llm, resume, master, ROOT, job_id=job_id, limit=limit)
    db.export_files(ROOT)
    build_dashboard(db, ROOT)
    print(f"Generated {count} tailored packet(s) in drafts/.")


def cmd_check_pdf(cfg: dict, db: JobDB, pdf_path: str | None, job_id: int | None, jd_file: str | None) -> None:
    target = pdf_path or (cfg.get("profile") or {}).get("resume_path") or "~/resume.pdf"
    jd_text = None
    if jd_file:
        jd_text = pathlib.Path(jd_file).expanduser().read_text(encoding="utf-8")
    elif job_id is not None:
        j = db.get_job(job_id)
        if not j:
            print(f"Job #{job_id} not found.")
            return
        jd_text = j.get("jd")

    report = audit_pdf_resume(
        target,
        jd_text=jd_text,
        extra_keywords=(cfg.get("ats") or {}).get("extra_keywords") or [],
    )
    print(f"\npdfminer ATS-Parse Audit — {report['pdf_path']}")
    print("=" * 68)
    print(f"  Verdict:  {report['verdict']} ({report['health_score']}/100)")
    print(f"  Pages:    {report['page_count']} | Words: {report['word_count']} | Chars: {report['char_count']}")
    c = report["contact"]
    print(f"  Contact:  email={'OK' if c['email'] else 'MISSING'}, phone={'OK' if c['phone'] else 'MISSING'}, linkedin={'OK' if c['linkedin'] else 'MISSING'}")
    print(f"  Sections: detected={report['detected_sections']} | missing={report['missing_sections']}")
    if report.get("ats_match"):
        m = report["ats_match"]
        print(f"  JD Match: {m['ats_score']}/100 (matched={m['matched_keywords'][:8]})")
        if m["missing_keywords"]:
            print(f"  Missing:  {m['missing_keywords'][:8]}")
    if report["issues"]:
        print("\n  Issues Flagged:")
        for i in report["issues"]:
            print(f"    - [{i['severity'].upper()}] {i['check']}: {i['message']}")
    else:
        print("\n  No ATS parsing issues found!")
    print("=" * 68)


def cmd_report(cfg: dict, db: JobDB, min_score: int | None, status: str | None, show_all: bool) -> None:
    default_min = None if show_all else (min_score if min_score is not None else int((cfg.get("scoring") or {}).get("min_score", 4)))
    jobs = db.list_jobs(min_score=default_min, status=status, only_open=not show_all, limit=50)
    print(f"\nPipeline Summary: {db.stats()} | LLM Usage: {db.usage_summary()}")
    if not jobs:
        print("No matching jobs found. Try `python agent.py report --all`.")
        return

    print("-" * 112)
    print(f"{'ID':<4} {'LLM':<4} {'ATS':<5} {'STATUS':<12} {'MODE':<7} {'COMPANY':<19} {'TITLE':<30} {'SOURCE'}")
    print("-" * 112)
    for j in jobs:
        sc = f"{j['score']}/5" if j["score"] is not None else "-  "
        ats = f"{j['ats_score']}%" if j["ats_score"] is not None else "-"
        print(
            f"{j['id']:<4} {sc:<4} {ats:<5} {j['status']:<12} {j['apply_mode']:<7} "
            f"{(j['company'] or '')[:18]:<19} {(j['title'] or '')[:29]:<30} {j['source']}"
        )
        if j.get("reason"):
            print(f"     Why: {j['reason']}")
        if j.get("url"):
            print(f"     URL: {j['url']}")
        if j.get("tailored_pdf_path") or j.get("tailored_html_path") or j.get("draft_path"):
            print(f"     Artifacts: pdf={j.get('tailored_pdf_path') or '-'} | html={j.get('tailored_html_path') or '-'} | diff={j.get('diff_path') or '-'}")
    print("-" * 112)


def cmd_dashboard(db: JobDB, open_browser: bool = False) -> None:
    out = build_dashboard(db, ROOT)
    print(f"Static snapshot updated -> {out}")
    if open_browser:
        webbrowser.open(out.as_uri())


def cmd_status(db: JobDB, job_id: int, status: str, note: str | None) -> None:
    ok = db.update_status(job_id, status, note=note)
    if not ok:
        print(f"Job #{job_id} not found.")
        return
    db.export_files(ROOT)
    build_dashboard(db, ROOT)
    print(f"Updated job #{job_id} -> {status}")


def cmd_run(cfg: dict, db: JobDB) -> None:
    cmd_find(cfg, db)
    cmd_score(cfg, db, rescore=False, ats_only=False)
    send_notifications(cfg, db)
    build_dashboard(db, ROOT)
    cmd_report(cfg, db, min_score=None, status=None, show_all=False)


def main() -> None:
    ap = argparse.ArgumentParser(description="JobAgent Pro v5 — Unified AI Job Operations CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="Verify packages, config, master_resume.yaml, PDF engine & LLM keys")
    sub.add_parser("run", help="Full daily pipeline: find -> ATS pre-score -> LLM score -> notify -> dashboard -> report")
    sub.add_parser("find", help="Discover openings from ATS APIs, JobSpy, Adzuna, direct URLs & jds/*.txt")

    p_score = sub.add_parser("score", help="Two-stage scorer (deterministic ATS pre-score -> LLM fit score)")
    p_score.add_argument("--rescore", action="store_true", help="Re-score previously scored open jobs")
    p_score.add_argument("--ats-only", action="store_true", help="Run zero-LLM deterministic ATS pre-scorer only")

    p_tailor = sub.add_parser("tailor", help="Generate tailored 1-page HTML/PDF resume, before/after diff & packet")
    p_tailor.add_argument("--id", type=int, default=None, help="Specific job ID to tailor")
    p_tailor.add_argument("--limit", type=int, default=5, help="Max untailored jobs to tailor (default: 5)")

    p_pdf = sub.add_parser("check-pdf", help="Audit a PDF resume using pdfminer to see how real ATS engines parse it")
    p_pdf.add_argument("pdf_path", nargs="?", default=None, help="Path to PDF (defaults to profile.resume_path)")
    p_pdf.add_argument("--job-id", type=int, default=None, help="Compare extracted PDF text against a tracked job ID")
    p_pdf.add_argument("--jd-file", default=None, help="Compare extracted PDF text against a local JD .txt file")

    p_ui = sub.add_parser("ui", help="Launch lightweight local FastAPI Kanban Web UI (zero Docker)")
    p_ui.add_argument("--host", default=None, help="Bind host (default from config.yaml: 127.0.0.1)")
    p_ui.add_argument("--port", type=int, default=None, help="Bind port (default from config.yaml: 8765)")
    p_ui.add_argument("--open", action="store_true", dest="open_browser", help="Open Kanban UI in browser")

    p_rep = sub.add_parser("report", help="Print ranked jobs from jobs.db")
    p_rep.add_argument("--min-score", type=int, default=None, help="Minimum LLM score filter")
    p_rep.add_argument("--status", choices=sorted(VALID_STATUSES), default=None, help="Filter by status")
    p_rep.add_argument("--all", action="store_true", dest="show_all", help="Show all jobs including unscored/closed")

    p_dash = sub.add_parser("dashboard", help="Export static dashboard.html snapshot")
    p_dash.add_argument("--open", action="store_true", dest="open_browser", help="Open dashboard.html in browser")

    p_st = sub.add_parser("status", help="Update a job's pipeline status")
    p_st.add_argument("id", type=int, help="Job ID")
    p_st.add_argument("state", choices=sorted(VALID_STATUSES), help="New status")
    p_st.add_argument("--note", default=None, help="Optional note")

    sub.add_parser("export", help="Export jobs.db to applications.csv and scored.json")

    p_app = sub.add_parser("apply", help="Phase-2 Playwright form filler (disabled until enabled in config.yaml)")
    p_app.add_argument("--submit", action="store_true", help="Enable submit prompt for `apply: auto` jobs")
    p_app.add_argument("--id", type=int, default=None, help="Apply to a single specific job ID")

    args = ap.parse_args()
    cfg = load_config()
    if args.cmd == "ui":
        serve_ui(cfg, host=args.host, port=args.port, open_browser=args.open_browser)
        return

    db = JobDB(ROOT / "jobs.db")
    try:
        if args.cmd == "doctor":
            cmd_doctor(cfg, db)
        elif args.cmd == "run":
            cmd_run(cfg, db)
        elif args.cmd == "find":
            cmd_find(cfg, db)
        elif args.cmd == "score":
            cmd_score(cfg, db, rescore=args.rescore, ats_only=args.ats_only)
        elif args.cmd == "tailor":
            cmd_tailor(cfg, db, job_id=args.id, limit=args.limit)
        elif args.cmd == "check-pdf":
            cmd_check_pdf(cfg, db, pdf_path=args.pdf_path, job_id=args.job_id, jd_file=args.jd_file)
        elif args.cmd == "report":
            cmd_report(cfg, db, min_score=args.min_score, status=args.status, show_all=args.show_all)
        elif args.cmd == "dashboard":
            cmd_dashboard(db, open_browser=args.open_browser)
        elif args.cmd == "status":
            cmd_status(db, args.id, args.state, args.note)
        elif args.cmd == "export":
            csv_path, json_path = db.export_files(ROOT)
            print(f"Exported {csv_path.name} and {json_path.name}")
        elif args.cmd == "apply":
            resume = load_resume()
            llm = LLMClient(cfg, db=db)
            run_apply(cfg, db, llm, resume, ROOT, submit=args.submit, job_id=args.id)
    finally:
        db.close()


if __name__ == "__main__":
    main()
