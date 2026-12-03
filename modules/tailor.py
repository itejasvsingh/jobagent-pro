"""Ghostwriter & Structured 1-Page Corporate Resume Engine (HTML + PDF + Before/After Diffs)."""
from __future__ import annotations

import copy
import difflib
import html as html_lib
import json
import pathlib
import re
import shutil
import subprocess
from typing import Any

from .ats import compute_ats_score
from .db import JobDB
from .llm import LLMClient

STRUCTURED_TAILOR_SYSTEM = """You are a rigorous executive career strategist tailoring a candidate's 1-page corporate resume to a target job description.

STRICT ANTI-HALLUCINATION RULES (ZERO EXCEPTIONS):
1. Use ONLY real facts, employers, projects, positions of responsibility, achievements, skills, certifications, tools, and metrics present in `master_resume` and `profile`.
2. NEVER invent new companies, titles, dates, degrees, certifications, tools, or fake numbers.
3. Keep every rewritten bullet concise (1-2 lines, action verb + method/tool + grounded outcome).
3b. Respect `page_limit` in the input. "1": at most 3 bullets per entry, and put the least relevant project or position ids in drop_ids so everything fits one page. "2": at most 4 bullets per entry, drop an id only if clearly irrelevant. "full": keep every entry, up to 5 bullets each, drop nothing. Never drop work experience or education.
4. Mirror relevant JD keywords ONLY where authentically supported by the candidate's existing background.

Return valid JSON with exact keys:
{
  "summary": "2-3 line tailored professional summary",
  "experience_edits": [
    {"id": "exp_1", "bullets": ["tailored bullet 1", "tailored bullet 2"]}
  ],
  "project_edits": [
    {"id": "proj_1", "bullets": ["tailored bullet 1"]}
  ],
  "position_edits": [
    {"id": "por_1", "bullets": ["tailored bullet 1"]}
  ],
  "drop_ids": ["ids of projects (proj_*) or positions (por_*) to leave off this version, only if page_limit requires"],
  "skills_reordered": {
    "Category Name": ["Skill A", "Skill B"]
  },
  "targeted_keywords": ["keyword1", "keyword2"],
  "skill_gaps": ["real gap 1", "real gap 2"],
  "cover_letter": "150-200 word direct corporate application note (zero generic fluff)",
  "outreach_dm": "Under 85 word LinkedIn/email outreach message to recruiter or hiring manager",
  "screening_prep": ["Talking point 1", "Talking point 2", "Talking point 3"]
}
"""

FALLBACK_MARKDOWN_SYSTEM = """You are a sharp career strategist helping a candidate apply for a specific corporate role.
Use ONLY real facts, experiences, projects, and metrics from the provided resume and profile.
NEVER invent companies, numbers, certifications, or experience the candidate does not have.

Output clean Markdown with these 5 sections:
## 1. Fit & ATS Keyword Alignment
## 2. Suggested Resume Bullet Tweaks (1-Page Corporate Standard)
## 3. Tailored Application Note / Cover Letter (150-200 words)
## 4. Recruiter / Hiring Manager Outreach DM (<85 words)
## 5. Likely Screening Questions & Gap Talking Points
"""


def slugify(text: str, limit: int = 36) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return (s or "role")[:limit]


def apply_structured_edits(master: dict[str, Any], edits: dict[str, Any]) -> dict[str, Any]:
    """Apply LLM bullet/summary/skills tweaks onto a deep copy while keeping employers/dates immutable."""
    tailored = copy.deepcopy(master)
    if (edits.get("summary") or "").strip():
        tailored["summary"] = str(edits["summary"]).strip()

    exp_map = {
        str(item.get("id")): [str(b).strip() for b in (item.get("bullets") or []) if str(b).strip()]
        for item in (edits.get("experience_edits") or [])
        if item.get("id")
    }
    for exp in tailored.get("experience") or []:
        eid = str(exp.get("id") or "")
        if eid in exp_map and exp_map[eid]:
            exp["bullets"] = exp_map[eid]

    proj_map = {
        str(item.get("id")): [str(b).strip() for b in (item.get("bullets") or []) if str(b).strip()]
        for item in (edits.get("project_edits") or [])
        if item.get("id")
    }
    for pr in tailored.get("projects") or []:
        pid = str(pr.get("id") or "")
        if pid in proj_map and proj_map[pid]:
            pr["bullets"] = proj_map[pid]

    por_map = {
        str(item.get("id")): [str(b).strip() for b in (item.get("bullets") or []) if str(b).strip()]
        for item in (edits.get("position_edits") or [])
        if item.get("id")
    }
    for po in tailored.get("positions") or []:
        qid = str(po.get("id") or "")
        if qid in por_map and por_map[qid]:
            po["bullets"] = por_map[qid]

    drop = {str(x) for x in (edits.get("drop_ids") or [])}
    if drop:
        tailored["projects"] = [x for x in (tailored.get("projects") or []) if str(x.get("id")) not in drop]
        tailored["positions"] = [x for x in (tailored.get("positions") or []) if str(x.get("id")) not in drop]

    if isinstance(edits.get("skills_reordered"), dict) and edits["skills_reordered"]:
        tailored["skills"] = {
            str(k): [str(x).strip() for x in (v or []) if str(x).strip()]
            for k, v in edits["skills_reordered"].items()
            if v
        }

    return tailored


def _inline_word_diff(old: str, new: str) -> str:
    """Create a compact markdown word diff highlighting removed/added phrases."""
    old_w = (old or "").split()
    new_w = (new or "").split()
    sm = difflib.SequenceMatcher(None, old_w, new_w)
    parts: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            parts.append(" ".join(old_w[i1:i2]))
        elif tag == "delete":
            parts.append(f"~~{' '.join(old_w[i1:i2])}~~")
        elif tag == "insert":
            parts.append(f"**+{' '.join(new_w[j1:j2])}+**")
        elif tag == "replace":
            parts.append(f"~~{' '.join(old_w[i1:i2])}~~ **+{' '.join(new_w[j1:j2])}+**")
    return " ".join(parts)


def build_resume_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Build structured before/after diff comparing master resume vs tailored resume."""
    changes: list[dict[str, Any]] = []

    b_sum = (before.get("summary") or "").strip()
    a_sum = (after.get("summary") or "").strip()
    if b_sum != a_sum:
        changes.append({
            "section": "Summary",
            "item_id": "summary",
            "label": "Professional Summary",
            "before": b_sum,
            "after": a_sum,
            "inline_diff": _inline_word_diff(b_sum, a_sum),
        })

    def _diff_list_section(sec_name: str, b_items: list[dict[str, Any]], a_items: list[dict[str, Any]], title_key: str, org_key: str) -> None:
        a_by_id = {str(x.get("id") or idx): x for idx, x in enumerate(a_items)}
        for idx, bx in enumerate(b_items):
            key = str(bx.get("id") or idx)
            ax = a_by_id.get(key, bx)
            b_bullets = [str(b).strip() for b in (bx.get("bullets") or [])]
            a_bullets = [str(b).strip() for b in (ax.get("bullets") or [])]
            label = f"{bx.get(title_key, '')} @ {bx.get(org_key, '')}".strip(" @")
            max_len = max(len(b_bullets), len(a_bullets))
            for i in range(max_len):
                ob = b_bullets[i] if i < len(b_bullets) else ""
                nb = a_bullets[i] if i < len(a_bullets) else ""
                if ob != nb:
                    changes.append({
                        "section": sec_name,
                        "item_id": f"{key}:bullet_{i}",
                        "label": f"{label} (Bullet {i + 1})",
                        "before": ob,
                        "after": nb,
                        "inline_diff": _inline_word_diff(ob, nb),
                    })

    _diff_list_section("Experience", before.get("experience") or [], after.get("experience") or [], "role", "company")
    _diff_list_section("Projects", before.get("projects") or [], after.get("projects") or [], "title", "org")
    _diff_list_section("Positions of responsibility", before.get("positions") or [], after.get("positions") or [], "title", "org")

    b_skills = before.get("skills") or {}
    a_skills = after.get("skills") or {}
    if b_skills != a_skills:
        changes.append({
            "section": "Skills",
            "item_id": "skills",
            "label": "Skills Ordering / Emphasis",
            "before": json.dumps(b_skills, ensure_ascii=False),
            "after": json.dumps(a_skills, ensure_ascii=False),
            "inline_diff": "Skills reordered to prioritize JD-aligned competencies.",
        })

    md_lines = [f"# Resume Before / After Diff ({len(changes)} change(s))", ""]
    if not changes:
        md_lines.append("No text changes from master resume.")
    for c in changes:
        md_lines.extend([
            f"## {c['section']} — {c['label']}",
            f"- **Before:** {c['before'] or '(none)'}",
            f"- **After:** {c['after'] or '(removed)'}",
            f"- **Diff:** {c['inline_diff']}",
            "",
        ])

    return {"change_count": len(changes), "changes": changes, "markdown": "\n".join(md_lines)}


def render_resume_html(
    resume_data: dict[str, Any],
    template: str = "executive",
    page_size: str = "A4",
    pages: str = "1",
    scale: float = 1.0,
) -> str:
    """Render a crisp, ATS-safe single-column corporate HTML resume (print-ready).

    pages: "1", "2" or "full". `scale` shrinks the type so longer content can fit the page limit.
    """
    base = {"1": 9.8, "2": 10.3}.get(str(pages), 10.5) * scale
    pt = lambda x: f"{x * base / 9.8:.2f}pt"
    esc = lambda s: html_lib.escape(str(s or "").strip())
    basics = resume_data.get("basics") or {}
    contact = " &nbsp;&bull;&nbsp; ".join(
        esc(basics.get(k))
        for k in ("location", "phone", "email", "linkedin", "portfolio")
        if (basics.get(k) or "").strip()
    )

    is_modern = (template or "executive").lower() == "modern"
    font_family = (
        '"Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif'
        if is_modern
        else '"Georgia", "Times New Roman", "Liberation Serif", serif'
    )
    heading_font = (
        '"Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif'
        if is_modern
        else '"Helvetica Neue", Arial, sans-serif'
    )
    accent = "#0f4c81" if is_modern else "#111827"
    page_css = "A4" if (page_size or "A4").upper() == "A4" else "letter"

    sections_html: list[str] = []

    if (resume_data.get("summary") or "").strip():
        sections_html.append(
            f'<section><h2>SUMMARY</h2><p class="summary">{esc(resume_data["summary"])}</p></section>'
        )

    edu_items = []
    for e in resume_data.get("education") or []:
        det = f'<div class="sub">{esc(e.get("details"))}</div>' if (e.get("details") or "").strip() else ""
        edu_items.append(
            f'<div class="entry">'
            f'<div class="row"><strong>{esc(e.get("degree"))}</strong><span class="dates">{esc(e.get("dates"))}</span></div>'
            f'<div class="org">{esc(e.get("institution"))}</div>{det}</div>'
        )
    if edu_items:
        sections_html.append(f'<section><h2>EDUCATION</h2>{"".join(edu_items)}</section>')

    exp_items = []
    for x in resume_data.get("experience") or []:
        bullets = "".join(f"<li>{esc(b)}</li>" for b in (x.get("bullets") or []) if str(b).strip())
        loc = f" &middot; {esc(x.get('location'))}" if (x.get("location") or "").strip() else ""
        exp_items.append(
            f'<div class="entry">'
            f'<div class="row"><strong>{esc(x.get("role"))}</strong> &mdash; <span class="org-inline">{esc(x.get("company"))}{loc}</span>'
            f'<span class="dates">{esc(x.get("dates"))}</span></div>'
            f'<ul>{bullets}</ul></div>'
        )
    if exp_items:
        sections_html.append(f'<section><h2>EXPERIENCE</h2>{"".join(exp_items)}</section>')

    proj_items = []
    for pr in resume_data.get("projects") or []:
        bullets = "".join(f"<li>{esc(b)}</li>" for b in (pr.get("bullets") or []) if str(b).strip())
        org = f" &mdash; <span class='org-inline'>{esc(pr.get('org'))}</span>" if (pr.get("org") or "").strip() else ""
        proj_items.append(
            f'<div class="entry">'
            f'<div class="row"><strong>{esc(pr.get("title"))}</strong>{org}<span class="dates">{esc(pr.get("dates"))}</span></div>'
            f'<ul>{bullets}</ul></div>'
        )
    if proj_items:
        sections_html.append(f'<section><h2>PROJECTS</h2>{"".join(proj_items)}</section>')

    por_items = []
    for po in resume_data.get("positions") or []:
        bullets = "".join(f"<li>{esc(b)}</li>" for b in (po.get("bullets") or []) if str(b).strip())
        org = f" &mdash; <span class='org-inline'>{esc(po.get('org'))}</span>" if (po.get("org") or "").strip() else ""
        por_items.append(
            f'<div class="entry">'
            f'<div class="row"><strong>{esc(po.get("title"))}</strong>{org}<span class="dates">{esc(po.get("dates"))}</span></div>'
            f'<ul>{bullets}</ul></div>'
        )
    if por_items:
        sections_html.append(f'<section><h2>POSITIONS OF RESPONSIBILITY</h2>{"".join(por_items)}</section>')

    ach = [str(a).strip() for a in (resume_data.get("achievements") or []) if str(a).strip()]
    if ach:
        sections_html.append(f'<section><h2>ACHIEVEMENTS</h2><ul>{"".join(f"<li>{esc(a)}</li>" for a in ach)}</ul></section>')

    skills = resume_data.get("skills") or {}
    skill_rows = []
    if isinstance(skills, dict):
        for cat, vals in skills.items():
            joined = ", ".join(esc(v) for v in (vals or []) if str(v).strip())
            if joined:
                skill_rows.append(f'<div class="skill-row"><strong>{esc(cat)}:</strong> {joined}</div>')
    elif isinstance(skills, list) and skills:
        skill_rows.append(f'<div class="skill-row">{", ".join(esc(v) for v in skills)}</div>')
    if skill_rows:
        sections_html.append(f'<section><h2>SKILLS &amp; CERTIFICATIONS</h2>{"".join(skill_rows)}</section>')

    headline_html = f'<div class="headline">{esc(basics.get("headline"))}</div>' if (basics.get("headline") or "").strip() else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>{esc(basics.get("name") or "Resume")} — Resume</title>
<style>
  @page {{ size: {page_css}; margin: 0.45in 0.5in; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0 auto; max-width: 820px; padding: 24px 32px;
    font-family: {font_family}; font-size: {pt(9.8)}; line-height: 1.35; color: #111827; background: #fff;
  }}
  @media print {{
    body {{ padding: 0; max-width: none; }}
  }}
  header {{ text-align: center; border-bottom: 1.5px solid {accent}; padding-bottom: 7px; margin-bottom: 10px; }}
  h1 {{ margin: 0; font-family: {heading_font}; font-size: {pt(17)}; letter-spacing: 0.03em; color: {accent}; }}
  .headline {{ font-size: {pt(9.5)}; color: #374151; margin-top: 2px; font-weight: 600; }}
  .contact {{ font-size: {pt(8.8)}; color: #4b5563; margin-top: 4px; }}
  section {{ margin-bottom: 9px; }}
  h2 {{
    margin: 0 0 5px 0; font-family: {heading_font}; font-size: {pt(9.8)}; letter-spacing: 0.08em;
    color: {accent}; border-bottom: 0.75px solid #cbd5e1; padding-bottom: 2px;
  }}
  p.summary {{ margin: 0; }}
  .entry {{ margin-bottom: 6px; }}
  .row {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap; }}
  .org {{ color: #374151; font-size: {pt(9.3)}; }}
  .org-inline {{ color: #374151; font-weight: 500; }}
  .dates {{ margin-left: auto; font-size: {pt(8.8)}; color: #4b5563; white-space: nowrap; }}
  .sub {{ font-size: {pt(8.9)}; color: #4b5563; }}
  ul {{ margin: 3px 0 0 0; padding-left: 16px; }}
  li {{ margin-bottom: 2.5px; }}
  .skill-row {{ margin-bottom: 2.5px; }}
</style>
</head>
<body>
  <header>
    <h1>{esc(basics.get("name"))}</h1>
    {headline_html}
    <div class="contact">{contact}</div>
  </header>
  {"".join(sections_html)}
</body>
</html>
"""


def _find_chrome_binary() -> str | None:
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ]
    for c in candidates:
        if c and pathlib.Path(c).exists():
            return str(c)
    return None


def export_html_to_pdf(html_path: pathlib.Path, pdf_path: pathlib.Path) -> tuple[bool, str]:
    """Render 1-page HTML resume to PDF via installed Chrome/Chromium, WeasyPrint, or Playwright."""
    # 1. Native Chrome / Chromium / Edge headless CLI (fast, zero extra Python deps on macOS)
    chrome = _find_chrome_binary()
    if chrome:
        for flag in ("--headless=new", "--headless"):
            try:
                res = subprocess.run(
                    [
                        chrome,
                        flag,
                        "--disable-gpu",
                        "--no-pdf-header-footer",
                        f"--print-to-pdf={pdf_path.resolve()}",
                        html_path.resolve().as_uri(),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if res.returncode == 0 and pdf_path.exists() and pdf_path.stat().st_size > 500:
                    return True, f"chrome ({pathlib.Path(chrome).name})"
            except Exception:
                continue

    # 2. Optional WeasyPrint
    try:
        import weasyprint  # type: ignore

        weasyprint.HTML(filename=str(html_path)).write_pdf(str(pdf_path))
        if pdf_path.exists() and pdf_path.stat().st_size > 500:
            return True, "weasyprint"
    except Exception:
        pass

    # 3. Optional Playwright Chromium (if installed for Phase 2)
    try:
        from playwright.sync_api import sync_playwright  # type: ignore

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(html_path.resolve().as_uri(), wait_until="load")
            page.pdf(path=str(pdf_path), print_background=True)
            browser.close()
        if pdf_path.exists() and pdf_path.stat().st_size > 500:
            return True, "playwright"
    except Exception:
        pass

    return False, "No headless PDF engine found (open resume.html in browser and Print -> Save as PDF)"


def pdf_page_count(pdf_path: pathlib.Path) -> int | None:
    try:
        from pdfminer.pdfpage import PDFPage

        with open(pdf_path, "rb") as f:
            return sum(1 for _ in PDFPage.get_pages(f))
    except Exception:
        return None


def rerender_tailored_artifacts(
    job: dict[str, Any],
    master: dict[str, Any],
    tailored_resume: dict[str, Any],
    extras: dict[str, Any],
    cfg: dict[str, Any],
    db: JobDB,
    root: pathlib.Path,
) -> dict[str, Any]:
    """Write diff.json, diff.md, tailored_resume.json, resume.html, optional resume.pdf, and packet.md."""
    exp_cfg = cfg.get("resume_export") or {}
    template = exp_cfg.get("template", "executive")
    page_size = exp_cfg.get("page_size", "A4")
    auto_pdf = bool(exp_cfg.get("auto_pdf", True))

    folder = root / "drafts" / f"job_{job['id']}_{slugify(job.get('company', ''))}_{slugify(job.get('title', ''))}"
    folder.mkdir(parents=True, exist_ok=True)

    diff_obj = build_resume_diff(master, tailored_resume)
    diff_json_path = folder / "diff.json"
    diff_md_path = folder / "diff.md"
    tailored_json_path = folder / "tailored_resume.json"
    html_path = folder / "resume.html"
    pdf_path = folder / "resume.pdf"
    packet_path = folder / "packet.md"

    # Compute before vs after deterministic ATS score if JD exists
    ats_before = None
    ats_after = None
    if (job.get("jd") or "").strip():
        from .config import master_resume_to_text

        extra_kw = (cfg.get("ats") or {}).get("extra_keywords") or []
        ats_before = compute_ats_score(master_resume_to_text(master), job["jd"], extra_kw)["ats_score"]
        ats_after = compute_ats_score(master_resume_to_text(tailored_resume), job["jd"], extra_kw)["ats_score"]

    diff_payload = {
        "job_id": job["id"],
        "ats_before": ats_before,
        "ats_after": ats_after,
        "change_count": diff_obj["change_count"],
        "changes": diff_obj["changes"],
    }
    diff_json_path.write_text(json.dumps(diff_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    diff_md_path.write_text(diff_obj["markdown"], encoding="utf-8")

    bundle = {"resume": tailored_resume, "extras": extras}
    tailored_json_path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8")

    pages = str(extras.get("pages") or exp_cfg.get("pages") or "1")
    limit = {"1": 1, "2": 2}.get(pages)  # "full" has no limit

    html_str = render_resume_html(tailored_resume, template=template, page_size=page_size, pages=pages)
    html_path.write_text(html_str, encoding="utf-8")

    pdf_rel = ""
    pdf_note = "disabled in config.yaml"
    if auto_pdf:
        ok, engine = export_html_to_pdf(html_path, pdf_path)
        pdf_note = engine
        if ok:
            pdf_rel = str(pdf_path.relative_to(root))
            # Shrink the type step by step until the PDF fits the page limit the user chose.
            n = pdf_page_count(pdf_path)
            for scale in (0.94, 0.88, 0.82, 0.77):
                if not limit or n is None or n <= limit:
                    break
                html_path.write_text(
                    render_resume_html(tailored_resume, template=template, page_size=page_size, pages=pages, scale=scale),
                    encoding="utf-8",
                )
                ok2, _ = export_html_to_pdf(html_path, pdf_path)
                n = pdf_page_count(pdf_path) if ok2 else n
            if limit and n is not None and n > limit:
                pdf_note = f"{engine}; still {n} pages. Remove a project or position on the Resume tab, or choose more pages"

    prep_lines = "\n".join(f"- {p}" for p in (extras.get("screening_prep") or []))
    kw_line = ", ".join(extras.get("targeted_keywords") or [])
    gap_line = ", ".join(extras.get("skill_gaps") or [])
    ats_delta = f"{ats_before}% -> {ats_after}%" if (ats_before is not None and ats_after is not None) else "n/a"

    packet_md = (
        f"# #{job['id']} — {job.get('title', '')} @ {job.get('company', '')}\n"
        f"- **LLM Score:** {job.get('score')}/5 | **ATS Shift:** {ats_delta} | **Mode:** {job.get('apply_mode')}\n"
        f"- **URL:** {job.get('url') or 'Local JD'}\n"
        f"- **Tailored HTML:** `{html_path.relative_to(root)}`\n"
        f"- **Tailored PDF:** `{pdf_rel or pdf_note}`\n"
        f"- **Before/After Diff:** `{diff_md_path.relative_to(root)}` ({diff_obj['change_count']} change(s))\n\n---\n\n"
        f"## 1. ATS Keywords Targeted & Real Gaps\n"
        f"- **Targeted Keywords:** {kw_line or 'n/a'}\n"
        f"- **Skill Gaps to Prepare For:** {gap_line or 'None flagged'}\n\n"
        f"## 2. Tailored Cover Letter / Application Note\n{extras.get('cover_letter', '').strip()}\n\n"
        f"## 3. Recruiter / Hiring Manager Outreach DM\n{extras.get('outreach_dm', '').strip()}\n\n"
        f"## 4. Likely Screening Questions & Talking Points\n{prep_lines}\n\n---\n\n"
        f"{diff_obj['markdown']}\n"
    )
    packet_path.write_text(packet_md, encoding="utf-8")

    db.save_tailor_artifacts(
        job_id=job["id"],
        draft_path=str(packet_path.relative_to(root)),
        tailored_json_path=str(tailored_json_path.relative_to(root)),
        tailored_html_path=str(html_path.relative_to(root)),
        tailored_pdf_path=pdf_rel,
        diff_path=str(diff_json_path.relative_to(root)),
    )

    return {
        "packet_path": str(packet_path.relative_to(root)),
        "html_path": str(html_path.relative_to(root)),
        "pdf_path": pdf_rel,
        "pdf_note": pdf_note,
        "diff_path": str(diff_json_path.relative_to(root)),
        "change_count": diff_obj["change_count"],
        "ats_before": ats_before,
        "ats_after": ats_after,
    }


def tailor_single_job(
    job: dict[str, Any],
    cfg: dict[str, Any],
    db: JobDB,
    llm: LLMClient,
    resume_text: str,
    master_resume: dict[str, Any] | None,
    root: pathlib.Path,
    pages: str | None = None,
) -> dict[str, Any]:
    """Tailor one job: structured HTML/PDF + diff if master_resume.yaml is ready, else Markdown packet."""
    pages = str(pages or (cfg.get("resume_export") or {}).get("pages") or "1")
    if pages not in ("1", "2", "full"):
        pages = "1"
    if master_resume:
        edits = llm.ask_json(
            system=STRUCTURED_TAILOR_SYSTEM,
            payload={
                "profile": cfg.get("profile") or {},
                "master_resume": master_resume,
                "ats_missing_keywords": json.loads(job.get("ats_missing") or "[]"),
                "page_limit": pages,
                "job": {
                    "title": job.get("title"),
                    "company": job.get("company"),
                    "location": job.get("location"),
                    "jd": (job.get("jd") or "")[:10000],
                },
            },
            max_tokens=3000,
            model=llm.tailor_model,
            task="tailor_structured",
        )
        tailored_resume = apply_structured_edits(master_resume, edits)
        extras = {
            "targeted_keywords": edits.get("targeted_keywords") or [],
            "skill_gaps": edits.get("skill_gaps") or [],
            "cover_letter": edits.get("cover_letter") or "",
            "outreach_dm": edits.get("outreach_dm") or "",
            "screening_prep": edits.get("screening_prep") or [],
            "pages": pages,
        }
        return rerender_tailored_artifacts(job, master_resume, tailored_resume, extras, cfg, db, root)

    # Plain-text fallback when master_resume.yaml is still a placeholder
    drafts_dir = root / "drafts"
    drafts_dir.mkdir(exist_ok=True)
    content = llm.ask_text(
        system=FALLBACK_MARKDOWN_SYSTEM,
        payload={
            "profile": cfg.get("profile") or {},
            "resume": resume_text,
            "job": {
                "title": job.get("title"),
                "company": job.get("company"),
                "location": job.get("location"),
                "url": job.get("url"),
                "jd": (job.get("jd") or "")[:10000],
            },
        },
        max_tokens=2200,
        model=llm.tailor_model,
        temperature=0.3,
        task="tailor_markdown",
    )
    filename = f"job_{job['id']}_{slugify(job.get('company', ''))}_{slugify(job.get('title', ''))}.md"
    path = drafts_dir / filename
    header = (
        f"# #{job['id']} — {job.get('title', '')} @ {job.get('company', '')}\n"
        f"- **Score:** {job.get('score')}/5 | **ATS:** {job.get('ats_score')}% | **Mode:** {job.get('apply_mode')}\n"
        f"- **URL:** {job.get('url') or 'Local JD'}\n"
        f"- *(Tip: Fill out `master_resume.yaml` to unlock 1-page HTML/PDF export + before/after diffs.)*\n\n---\n\n"
    )
    path.write_text(header + content + "\n", encoding="utf-8")
    rel = str(path.relative_to(root))
    db.save_tailor_artifacts(job_id=job["id"], draft_path=rel)
    return {"packet_path": rel, "html_path": "", "pdf_path": "", "diff_path": "", "change_count": 0}


def tailor_jobs(
    cfg: dict[str, Any],
    db: JobDB,
    llm: LLMClient,
    resume_text: str,
    master_resume: dict[str, Any] | None,
    root: pathlib.Path,
    job_id: int | None = None,
    limit: int = 5,
) -> int:
    min_score = int((cfg.get("scoring") or {}).get("min_score", 4))
    if job_id is not None:
        job = db.get_job(job_id)
        targets = [job] if job else []
        if not targets:
            print(f"Job #{job_id} not found.")
            return 0
    else:
        targets = [
            j
            for j in db.list_jobs(min_score=min_score, only_open=True, limit=50)
            if not j.get("draft_path") and j.get("status") not in ("applied", "rejected", "ignored")
        ][:limit]

    if not targets:
        print(f"No untailored jobs with score >= {min_score}. Pass --id <N> to tailor a specific job.")
        return 0

    done = 0
    for j in targets:
        print(f"Tailoring #{j['id']} {j['title']} @ {j['company']} ({llm.tailor_model})...")
        res = tailor_single_job(j, cfg, db, llm, resume_text, master_resume, root)
        print(f"  -> packet: {res['packet_path']}")
        if res.get("html_path"):
            print(f"  -> 1-page HTML: {res['html_path']} ({res['change_count']} diff changes)")
        if res.get("pdf_path"):
            print(f"  -> 1-page PDF:  {res['pdf_path']} [{res.get('pdf_note')}]")
        elif res.get("pdf_note") and res.get("html_path"):
            print(f"  -> PDF skipped: {res['pdf_note']}")
        done += 1
    return done
