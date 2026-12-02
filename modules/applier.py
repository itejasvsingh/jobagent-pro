"""Phase-2 Playwright application form-filler (optional, OFF until enabled in config.yaml).

When enabled later, automatically prefers each job's tailored 1-page PDF resume if generated,
falling back cleanly to `profile.resume_path`.
"""
from __future__ import annotations

import datetime
import json
import pathlib
import sys
from typing import Any

from .db import JobDB
from .llm import LLMClient

FIELDS_JS = """() => {
  const out = []; let i = 0;
  document.querySelectorAll('[data-ag]').forEach(e => e.removeAttribute('data-ag'));
  document.querySelectorAll('input,select,textarea,button,[role=button]').forEach(e => {
    const r = e.getBoundingClientRect();
    const isFile = e.type === 'file';
    if (e.type === 'hidden' || e.disabled || (!isFile && (r.width === 0 || r.height === 0))) return;
    e.setAttribute('data-ag', i);
    const label = (e.labels && e.labels[0] ? e.labels[0].innerText : '')
      || e.getAttribute('aria-label') || e.placeholder || e.name || '';
    out.push({
      id: i++, tag: e.tagName.toLowerCase(), type: e.type || '',
      label: label.trim().slice(0, 150), text: (e.innerText || '').trim().slice(0, 60),
      value: isFile ? '' : (e.value || '').slice(0, 60),
      options: e.tagName === 'SELECT' ? [...e.options].map(o => o.text).slice(0, 40) : undefined
    });
  });
  return out;
}"""

APPLY_SYSTEM = """You fill out a job application form for the candidate, one page at a time.
Use ONLY facts from the profile, answers and resume. Never invent experience, numbers, or dates.
If a required field needs information you do not have, use {"do":"ask","id":N,"question":"..."} - never guess.
Input: profile, resume, saved answers, visible page text, and a list of form fields with ids.
Return {"status": "continue"|"ready_to_submit"|"blocked"|"done", "actions":[...], "submit_id": N|null, "note": str}
Actions: {"do":"fill","id":N,"value":str} | {"do":"select","id":N,"value":optionText} | {"do":"check","id":N} |
{"do":"upload_resume","id":N} | {"do":"click","id":N} (only Next/Continue/Review-type buttons) | {"do":"ask",...}
Never include the final Submit/Apply button in actions: set status "ready_to_submit" and put its id in submit_id.
Use "blocked" for logins, captchas, or anything that needs a human. Use "done" if already submitted."""


def _page_text(page: Any, n: int = 6000) -> str:
    try:
        return page.inner_text("body")[:n]
    except Exception:
        return ""


def _load_answers(root: pathlib.Path) -> dict[str, str]:
    f = root / "answers.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def _resolve_resume_pdf(job: dict[str, Any], cfg: dict[str, Any], root: pathlib.Path) -> pathlib.Path:
    tailored_rel = (job.get("tailored_pdf_path") or "").strip()
    if tailored_rel:
        cand = root / tailored_rel
        if cand.exists():
            return cand
    fallback = pathlib.Path((cfg.get("profile") or {}).get("resume_path", "~/resume.pdf")).expanduser()
    if not fallback.exists():
        raise FileNotFoundError(f"Resume PDF not found at {fallback}")
    return fallback


def _run_actions(
    page: Any,
    job: dict[str, Any],
    actions: list[dict[str, Any]],
    answers: dict[str, str],
    cfg: dict[str, Any],
    root: pathlib.Path,
) -> None:
    for a in actions:
        sel = f'[data-ag="{a["id"]}"]'
        do = a["do"]
        if do == "ask":
            q = a["question"]
            if q not in answers:
                answers[q] = input(f"  ? {q}\n  > ").strip()
                (root / "answers.json").write_text(json.dumps(answers, indent=2), encoding="utf-8")
            page.fill(sel, answers[q])
        elif do == "fill":
            page.fill(sel, str(a["value"]))
        elif do == "select":
            page.select_option(sel, label=a["value"])
        elif do == "check":
            page.check(sel)
        elif do == "upload_resume":
            resume_file = _resolve_resume_pdf(job, cfg, root)
            page.set_input_files(sel, str(resume_file))
        elif do == "click":
            page.click(sel)
            page.wait_for_timeout(1500)


def _apply_one(
    page: Any,
    job: dict[str, Any],
    allow_submit: bool,
    answers: dict[str, str],
    cfg: dict[str, Any],
    llm: LLMClient,
    resume: str,
    root: pathlib.Path,
) -> str:
    max_steps = int((cfg.get("apply_automation") or {}).get("max_steps", 8))
    page.goto(job["url"], timeout=30000)
    page.wait_for_timeout(3000)

    for _ in range(max_steps):
        plan = llm.ask_json(
            APPLY_SYSTEM,
            {
                "profile": cfg.get("profile") or {},
                "resume": resume,
                "answers": answers,
                "page_text": _page_text(page, 6000),
                "fields": page.evaluate(FIELDS_JS),
            },
            max_tokens=4000,
            task="apply",
        )
        _run_actions(page, job, plan.get("actions") or [], answers, cfg, root)
        status = plan.get("status")
        if status == "done":
            return "already_submitted"
        if status == "blocked":
            input(f"  Needs you: {plan.get('note', '')}\n  Handle it in the browser, then press Enter to continue ")
            continue
        if status == "ready_to_submit":
            shot = root / "screenshots" / f"job{job['id']}_{datetime.datetime.now():%Y%m%d-%H%M%S}.png"
            shot.parent.mkdir(exist_ok=True)
            page.screenshot(path=str(shot), full_page=True)
            if not allow_submit:
                return f"dry_run ({shot.name})"
            if plan.get("submit_id") is None:
                input("  No submit button ID detected. Submit manually if ready, then press Enter ")
                return f"manual_submit ({shot.name})"
            if input("  Review the form in the browser. Submit? [y/N] ").lower() == "y":
                page.click(f'[data-ag="{plan["submit_id"]}"]')
                page.wait_for_timeout(3000)
                return f"submitted ({shot.name})"
            return "declined"
    return "max_steps"


def run_apply(
    cfg: dict[str, Any],
    db: JobDB,
    llm: LLMClient,
    resume: str,
    root: pathlib.Path,
    submit: bool = False,
    job_id: int | None = None,
) -> None:
    acfg = cfg.get("apply_automation") or {}
    if not acfg.get("enabled", False):
        sys.exit(
            "Phase-2 browser apply automation is currently OFF (`apply_automation.enabled: false` in config.yaml).\n"
            "When you want to activate it later:\n"
            "  1. pip install -r requirements-apply.txt\n"
            "  2. python -m playwright install chromium\n"
            "  3. Set `apply_automation.enabled: true` in config.yaml"
        )

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        sys.exit(
            "Playwright is not installed yet. Run:\n"
            "  pip install -r requirements-apply.txt\n"
            "  python -m playwright install chromium"
        )

    min_score = int((cfg.get("scoring") or {}).get("min_score", 4))
    if job_id is not None:
        j = db.get_job(job_id)
        jobs = [j] if (j and j.get("url")) else []
    else:
        jobs = [
            j
            for j in db.list_jobs(min_score=min_score, only_open=True, limit=50)
            if j.get("url") and j.get("status") not in ("applied", "rejected", "ignored")
        ]

    if not jobs:
        print(f"No eligible jobs with URL and score >= {min_score}.")
        return

    answers = _load_answers(root)
    headless = bool(acfg.get("headless", False))
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(root / ".browser"),
            headless=headless,
            viewport={"width": 1280, "height": 900},
        )
        page = ctx.new_page()
        for j in jobs:
            mode = j.get("apply_mode", "manual")
            allow_submit = submit and (mode == "auto")
            tag = "AUTO-SUBMIT" if allow_submit else "DRY-RUN"
            print(f"\n#{j['id']} {j['score']}/5 [{tag}] {j['title']} @ {j['company']}\n  {j['url']}")
            if input("  Open & fill form? [y/N] ").lower() != "y":
                continue
            try:
                result = _apply_one(page, j, allow_submit, answers, cfg, llm, resume, root)
            except Exception as e:
                result = f"error: {e}"
            print("  ->", result)
            if result.startswith(("submitted", "already_submitted")):
                db.update_status(j["id"], "applied", note=result)
            else:
                db.update_status(j["id"], j.get("status", "shortlisted"), note=result)
        ctx.close()
    db.export_files(root)
