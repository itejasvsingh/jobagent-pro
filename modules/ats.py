"""Deterministic Zero-LLM ATS pre-scorer & pdfminer PDF ATS-parse auditor."""
from __future__ import annotations

import collections
import pathlib
import re
from typing import Any

# Common English + generic job-ad noise words excluded from keyword matching
STOPWORDS = {
    "a", "about", "above", "across", "after", "all", "along", "also", "am", "an", "and", "any",
    "are", "as", "at", "be", "because", "been", "before", "being", "between", "both", "but", "by",
    "can", "candidate", "candidates", "company", "could", "day", "days", "do", "does", "during",
    "each", "either", "equal", "experience", "fast", "for", "from", "full", "get", "good", "great",
    "has", "have", "having", "help", "here", "high", "hiring", "how", "hybrid", "if", "in",
    "include", "including", "india", "into", "is", "it", "its", "job", "join", "just", "key",
    "knowledge", "level", "like", "looking", "make", "may", "more", "most", "must", "need", "new",
    "not", "now", "of", "on", "one", "only", "opportunity", "or", "other", "our", "out", "over",
    "own", "part", "people", "per", "please", "plus", "position", "preferred", "qualifications",
    "related", "remote", "required", "requirements", "responsibilities", "role", "same", "seeking",
    "should", "skills", "some", "strong", "such", "team", "teams", "than", "that", "the", "their",
    "them", "then", "there", "these", "they", "this", "through", "time", "to", "under", "up",
    "us", "use", "using", "very", "we", "well", "what", "when", "where", "which", "who", "will",
    "with", "within", "without", "work", "working", "world", "would", "year", "years", "you",
    "your", "ability", "able", "apply", "based", "build", "building", "business", "collaborate",
    "communication", "create", "deliver", "demonstrated", "develop", "drive", "effective",
    "end", "ensure", "environment", "excellent", "familiarity", "field", "global", "growth",
    "hands", "impact", "leading", "manage", "minimum", "multiple", "organization", "paced",
    "partner", "passion", "proven", "quality", "results", "self", "solutions", "support",
    "understand", "understanding", "various", "written", "verbal", "equivalent", "degree",
}

# Curated multi-word corporate, consulting, strategy, product, analytics & tech phrases
KNOWN_PHRASES = [
    "product management", "product manager", "product strategy", "product roadmap",
    "go to market", "go-to-market", "market entry", "market research", "competitive analysis",
    "business development", "business analysis", "business intelligence", "financial modeling",
    "stakeholder management", "project management", "program management", "change management",
    "supply chain", "procurement", "operations management", "lean six sigma", "six sigma",
    "green belt", "black belt", "process improvement", "data analytics", "data analysis",
    "data visualization", "power bi", "google analytics", "a/b testing", "ab testing",
    "user research", "customer experience", "user experience", "pricing strategy",
    "due diligence", "corporate strategy", "management consulting", "strategy consulting",
    "digital transformation", "unit economics", "p&l", "root cause", "kpi", "okr",
    "machine learning", "generative ai", "large language model", "rag", "prompt engineering",
    "web development", "cloud computing", "rest api", "agile", "scrum", "jira", "confluence",
    "salesforce", "hubspot", "next.js", "react", "node.js", "javascript", "typescript",
    "python", "sql", "tableau", "excel", "vba", "sap", "erp", "crm", "saas", "b2b", "b2c",
    "fintech", "e-commerce", "ecommerce", "clean energy", "renewable energy", "sustainability",
    "mba", "b.tech", "btech", "bca", "cfa",
]

STANDARD_ATS_SECTIONS = {
    "education": ["education", "academic", "academics"],
    "experience": ["experience", "work experience", "employment", "professional experience", "internships"],
    "skills": ["skills", "technical skills", "core competencies", "skills & certifications", "certifications"],
    "projects": ["projects", "key projects", "academic projects", "initiatives"],
}


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def _tokenize(text: str) -> list[str]:
    # Preserve tech tokens like c++, c#, node.js, next.js, a/b, p&l
    raw = re.findall(r"[a-zA-Z][a-zA-Z0-9+#./&-]{1,28}", (text or "").lower())
    out = []
    for tok in raw:
        tok = tok.strip(".-/&")
        if len(tok) < 2 or tok in STOPWORDS or tok.isdigit():
            continue
        out.append(tok)
    return out


def compute_ats_score(
    resume_text: str,
    jd_text: str,
    extra_keywords: list[str] | None = None,
) -> dict[str, Any]:
    """Zero-LLM deterministic ATS keyword & phrase overlap scorer (0-100)."""
    res_norm = _normalize_text(resume_text)
    jd_norm = _normalize_text(jd_text)
    if not res_norm or not jd_norm:
        return {
            "ats_score": 0,
            "matched_keywords": [],
            "missing_keywords": [],
            "jd_keyword_count": 0,
        }

    # 1. Domain phrase matches (known phrases + user extra_keywords)
    phrase_pool = list(dict.fromkeys(
        [p.lower().strip() for p in KNOWN_PHRASES]
        + [p.lower().strip() for p in (extra_keywords or []) if str(p).strip()]
    ))

    jd_phrases = []
    for ph in phrase_pool:
        pattern = r"(?<![a-z0-9])" + re.escape(ph) + r"(?![a-z0-9])"
        if re.search(pattern, jd_norm):
            jd_phrases.append(ph)

    matched_phrases = []
    missing_phrases = []
    for ph in jd_phrases:
        pattern = r"(?<![a-z0-9])" + re.escape(ph) + r"(?![a-z0-9])"
        if re.search(pattern, res_norm):
            matched_phrases.append(ph)
        else:
            missing_phrases.append(ph)

    # 2. High-signal JD unigram keywords weighted by frequency
    res_tokens = set(_tokenize(resume_text))
    jd_tokens = _tokenize(jd_text)
    jd_counts = collections.Counter(jd_tokens)

    # Take top 35 most frequent meaningful JD keywords
    top_jd_terms = [term for term, _ in jd_counts.most_common(35)]
    matched_terms = [t for t in top_jd_terms if t in res_tokens]
    missing_terms = [t for t in top_jd_terms if t not in res_tokens]

    # Weighted frequency coverage on top JD terms
    total_weight = sum(jd_counts[t] for t in top_jd_terms) or 1
    matched_weight = sum(jd_counts[t] for t in matched_terms)
    term_ratio = matched_weight / total_weight

    # Phrase coverage ratio
    if jd_phrases:
        phrase_ratio = len(matched_phrases) / len(jd_phrases)
        raw_score = (0.55 * phrase_ratio) + (0.45 * term_ratio)
    else:
        raw_score = term_ratio

    # Calibrate slightly so a strong real-world overlap (~65-75% raw) lands in 80-95
    calibrated = min(100, int(round(min(1.0, raw_score * 1.18) * 100)))

    # Merge unique matched/missing lists with phrases prioritized first
    matched_combined = list(dict.fromkeys(matched_phrases + matched_terms))[:15]
    missing_combined = list(dict.fromkeys(missing_phrases + missing_terms))[:12]

    return {
        "ats_score": calibrated,
        "matched_keywords": matched_combined,
        "missing_keywords": missing_combined,
        "jd_keyword_count": len(jd_phrases) + len(top_jd_terms),
    }


def audit_pdf_resume(
    pdf_path: str | pathlib.Path,
    jd_text: str | None = None,
    extra_keywords: list[str] | None = None,
) -> dict[str, Any]:
    """Parse a PDF resume with pdfminer.six to verify how real ATS engines read it."""
    path = pathlib.Path(pdf_path).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"PDF file not found: {path}")

    try:
        from pdfminer.high_level import extract_pages, extract_text
        from pdfminer.layout import LTTextBoxHorizontal, LTTextContainer
    except ImportError as e:
        raise ImportError("pdfminer.six is not installed. Run: pip install pdfminer.six") from e

    raw_text = extract_text(str(path)) or ""
    page_count = 0
    multicolumn_suspect_pages = 0

    for page_layout in extract_pages(str(path)):
        page_count += 1
        x_starts: list[float] = []
        width = getattr(page_layout, "width", 595.0) or 595.0
        for elem in page_layout:
            if isinstance(elem, (LTTextBoxHorizontal, LTTextContainer)):
                txt = (elem.get_text() or "").strip()
                if len(txt) >= 15:
                    x_starts.append(elem.bbox[0])
        # Heuristic: if substantial text blocks start both on the left (<35% width) and right (>45% width)
        left_blocks = sum(1 for x in x_starts if x < width * 0.35)
        right_blocks = sum(1 for x in x_starts if x > width * 0.45)
        if left_blocks >= 3 and right_blocks >= 3:
            multicolumn_suspect_pages += 1

    clean_text = raw_text.strip()
    words = re.findall(r"\S+", clean_text)
    word_count = len(words)
    cid_matches = re.findall(r"\(cid:\d+\)", clean_text)
    replacement_chars = clean_text.count("\ufffd")

    issues: list[dict[str, str]] = []
    score = 100

    # 1. Scanned / non-selectable text check
    if word_count < 80:
        issues.append({
            "severity": "error",
            "check": "Text Extraction",
            "message": f"Only {word_count} words extracted. PDF may be image-only or use outlined fonts that ATS parsers cannot read.",
        })
        score -= 55
    elif word_count > 950:
        issues.append({
            "severity": "warn",
            "check": "Length / Density",
            "message": f"{word_count} words extracted — unusually dense for a 1-page corporate resume.",
        })
        score -= 8

    # 2. Page count (1-page corporate standard)
    if page_count > 1:
        issues.append({
            "severity": "warn",
            "check": "Page Count",
            "message": f"PDF has {page_count} pages. For MBA / early-career corporate, consulting & product roles in India, aim for 1 page.",
        })
        score -= 12

    # 3. Garbled glyphs / CID encoding issues
    if cid_matches or replacement_chars:
        issues.append({
            "severity": "error",
            "check": "Font Encoding",
            "message": f"Detected {len(cid_matches)} (cid:...) tokens and {replacement_chars} replacement glyphs — font encoding will garble ATS parsing.",
        })
        score -= 25

    # 4. Multi-column layout warning
    if multicolumn_suspect_pages > 0:
        issues.append({
            "severity": "warn",
            "check": "Layout / Columns",
            "message": "Detected multi-column text boxes. Some legacy ATS parsers scramble reading order across columns; single-column HTML/PDF is safest.",
        })
        score -= 10

    # 5. Contact info detectability
    has_email = bool(re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", clean_text))
    has_phone = bool(re.search(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3,5}\)?[\s.-]?)?\d{3,5}[\s.-]?\d{4,5}", clean_text))
    has_linkedin = "linkedin.com" in clean_text.lower()
    if not has_email:
        issues.append({"severity": "error", "check": "Contact Info", "message": "No parseable email address found in extracted text."})
        score -= 12
    if not has_phone:
        issues.append({"severity": "warn", "check": "Contact Info", "message": "No parseable phone number detected in extracted text."})
        score -= 5

    # 6. Standard ATS section headings
    lower_lines = [ln.strip().lower() for ln in clean_text.splitlines() if ln.strip()]
    detected_sections: list[str] = []
    missing_sections: list[str] = []
    for sec, aliases in STANDARD_ATS_SECTIONS.items():
        found = any(any(ln == a or ln.startswith(a + " ") or a in ln[:35] for a in aliases) for ln in lower_lines)
        if found:
            detected_sections.append(sec)
        else:
            missing_sections.append(sec)
    if missing_sections:
        issues.append({
            "severity": "warn",
            "check": "Section Headings",
            "message": f"Could not detect standard heading(s): {', '.join(missing_sections)}.",
        })
        score -= min(15, 5 * len(missing_sections))

    score = max(0, min(100, score))
    has_error = any(i["severity"] == "error" for i in issues)
    verdict = "FAIL" if (has_error or score < 60) else ("WARN" if issues else "PASS")

    result: dict[str, Any] = {
        "pdf_path": str(path),
        "verdict": verdict,
        "health_score": score,
        "page_count": page_count,
        "word_count": word_count,
        "char_count": len(clean_text),
        "contact": {"email": has_email, "phone": has_phone, "linkedin": has_linkedin},
        "detected_sections": detected_sections,
        "missing_sections": missing_sections,
        "issues": issues,
        "extracted_text_preview": clean_text[:3000],
    }

    if jd_text:
        result["ats_match"] = compute_ats_score(clean_text, jd_text, extra_keywords=extra_keywords)

    return result
