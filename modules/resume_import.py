"""Read an uploaded resume (PDF, DOCX or text) and turn it into a structured profile.

The model only extracts what is written in the resume. Anything it cannot find stays empty, and
`warnings` lists employers or schools that do not appear in the original text so the user can check them.
"""
from __future__ import annotations

import html
import io
import re
import zipfile
from typing import Any

LEVELS = ("fresher", "early", "mid", "senior")

EXTRACT_SYSTEM = """You extract a candidate's resume into JSON. Use ONLY facts written in the resume text.
Never invent employers, roles, dates, schools, numbers or skills. If something is missing, use "" or [].
Return exactly this JSON shape:
{
  "basics": {"name": "", "headline": "", "location": "", "phone": "", "email": "", "linkedin": "", "portfolio": ""},
  "summary": "",
  "education": [{"degree": "", "institution": "", "dates": "", "details": ""}],
  "experience": [{"role": "", "company": "", "location": "", "dates": "", "bullets": [""]}],
  "projects": [{"title": "", "org": "", "dates": "", "bullets": [""]}],
  "positions": [{"title": "", "org": "", "dates": "", "bullets": [""]}],
  "achievements": ["one award, rank, scholarship, certification or other achievement per item"],
  "skills": {"Category name": ["skill", "skill"]},
  "suggested_roles": ["up to 5 job titles this candidate could realistically apply for in India, based only on the resume"],
  "level": "one of: fresher (0-1 years), early (1-3), mid (4-8), senior (8+)"
}
A short line of text under a section heading that is not a dated entry (for example an intro sentence under PROJECTS)
becomes its own entry in that section, with the title taken from its label if it has one and the text as its one bullet.
A list of certifications or courses separated by semicolons becomes one "achievements" item per certification.
Education details such as electives or CGPA go in that school's "details".
Do not drop anything. Positions of responsibility (PoR), club, committee, council or society roles, and leadership or
volunteering roles go in "positions". Awards, ranks, scholarships, certifications, publications and other
achievements go in "achievements", one per item. Real jobs and internships go in "experience".
Each "dates" value belongs to the role, school or project it sits next to or directly under in the text. Never move
a date to a different entry, and never reorder entries. Keep dates exactly as written (e.g. "Jun 2025 - Aug 2025").
Keep bullets as written (light cleanup only). "headline" is a short line under the name if the resume has one,
otherwise a 4-8 word description built only from the resume."""


_DATE_ONLY = re.compile(
    r"^(?:[A-Za-z]{3,9}\.?\s+)?\d{4}(?:\s*[\u2013\u2014-]\s*(?:(?:[A-Za-z]{3,9}\.?\s+)?\d{4}|Present|Current|Ongoing))?$", re.I
)


def attach_dates(text: str) -> str:
    """PDF readers often put a right-aligned date on its own line just above its entry.
    Join each date-only line onto the next line so every date sits with its role, school or project."""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if ln and _DATE_ONLY.match(ln):
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and not _DATE_ONLY.match(lines[j].strip()) and not lines[j].lstrip().startswith(("\u2022", "-", "*")):
                out.append(f"{lines[j].strip()} {ln}")
                i = j + 1
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def extract_text(filename: str, data: bytes) -> str:
    """Plain text from a PDF, DOCX or text file. Raises ValueError with a user-facing message."""
    name = (filename or "").lower()
    if name.endswith(".pdf"):
        try:
            from pdfminer.high_level import extract_text as pdf_text
        except ImportError as e:
            raise ValueError(
                "PDF reading is not installed. In your terminal run: pip install -r requirements.txt "
                "then restart the app. (Or upload your resume as .docx or .txt.)"
            ) from e
        try:
            from pdfminer.layout import LAParams

            # boxes_flow=None reads strictly line by line, so a right-aligned date stays next to its role
            # (the default groups text into boxes and pushes every date to the end of the page).
            text = pdf_text(io.BytesIO(data), laparams=LAParams(boxes_flow=None))
        except Exception as e:  # corrupt or encrypted PDF
            raise ValueError(f"Could not open that PDF ({e}).") from e
    elif name.endswith(".docx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                xml = z.read("word/document.xml").decode("utf-8", "ignore")
        except Exception as e:
            raise ValueError("Could not open that Word file.") from e
        xml = re.sub(r"</w:p>", "\n", xml)
        xml = re.sub(r"<w:(tab|br)\s*/>", " ", xml)
        text = html.unescape(re.sub(r"<[^>]+>", "", xml))
    elif name.endswith((".txt", ".md")):
        text = data.decode("utf-8", "ignore")
    else:
        raise ValueError("Please upload a PDF, DOCX or TXT file.")
    text = re.sub(r"[ \t]+", " ", text)
    text = attach_dates(text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) < 150:
        raise ValueError(
            "I could not read enough text from that file. If it is a scanned image, "
            "export a text-based PDF or paste your details into the Resume tab instead."
        )
    return text


def _s(v: Any) -> str:
    return str(v).strip() if v is not None else ""


def _strings(v: Any) -> list[str]:
    return [_s(x) for x in v if _s(x)] if isinstance(v, list) else []


def _dicts(v: Any) -> list[dict]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def normalize(raw: dict[str, Any], source_text: str = "") -> dict[str, Any]:
    """Coerce model output into the master-resume shape the app stores, and flag unverifiable names."""
    raw = raw if isinstance(raw, dict) else {}
    b = raw.get("basics") if isinstance(raw.get("basics"), dict) else {}
    skills_raw = raw.get("skills") if isinstance(raw.get("skills"), dict) else {}
    master = {
        "template_placeholder": False,
        "basics": {k: _s(b.get(k)) for k in ("name", "headline", "location", "phone", "email", "linkedin", "portfolio")},
        "summary": _s(raw.get("summary")),
        "education": [
            {k: _s(e.get(k)) for k in ("degree", "institution", "dates", "details")} for e in _dicts(raw.get("education"))
        ],
        "experience": [
            {"id": f"exp_{i}", **{k: _s(e.get(k)) for k in ("role", "company", "location", "dates")}, "bullets": _strings(e.get("bullets"))}
            for i, e in enumerate(_dicts(raw.get("experience")), 1)
        ],
        "projects": [
            {"id": f"proj_{i}", **{k: _s(e.get(k)) for k in ("title", "org", "dates")}, "bullets": _strings(e.get("bullets"))}
            for i, e in enumerate(_dicts(raw.get("projects")), 1)
        ],
        "positions": [
            {"id": f"por_{i}", **{k: _s(e.get(k)) for k in ("title", "org", "dates")}, "bullets": _strings(e.get("bullets"))}
            for i, e in enumerate(_dicts(raw.get("positions")), 1)
        ],
        "achievements": _strings(raw.get("achievements")),
        "skills": {_s(k): _strings(v) for k, v in skills_raw.items() if _s(k) and _strings(v)},
    }
    level = _s(raw.get("level")).lower()
    haystack = re.sub(r"\s+", " ", source_text.lower())
    warnings = []
    for label, names in (
        ("employer", [e["company"] for e in master["experience"]]),
        ("school", [e["institution"] for e in master["education"]]),
    ):
        for n in names:
            if n and re.sub(r"\s+", " ", n.lower()) not in haystack:
                warnings.append(f"Check the {label} name \"{n}\". It does not appear word for word in your file.")
    p = master["basics"]
    return {
        "master": master,
        "profile": {"full_name": p["name"], "email": p["email"], "phone": p["phone"], "location": p["location"], "linkedin": p["linkedin"]},
        "suggested_roles": _strings(raw.get("suggested_roles"))[:5],
        "level": level if level in LEVELS else "",
        "warnings": warnings,
    }


def parse_resume(text: str, llm: Any) -> dict[str, Any]:
    raw = llm.ask_json(
        EXTRACT_SYSTEM,
        {"resume_text": text[:20000]},
        max_tokens=3500,
        model=getattr(llm, "tailor_model", None),
        task="resume_import",
    )
    return normalize(raw, text)
