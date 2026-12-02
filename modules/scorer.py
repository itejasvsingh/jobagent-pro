"""Two-stage scorer: Stage-1 Zero-LLM deterministic ATS pre-score -> Stage-2 LLM fit score."""
from __future__ import annotations

from typing import Any

from .ats import compute_ats_score
from .db import JobDB
from .llm import LLMClient


def build_score_prompt(cfg: dict[str, Any]) -> str:
    scoring_cfg = cfg.get("scoring") or {}
    notes = (scoring_cfg.get("notes") or "").strip()
    return (
        "Score how well this candidate fits the job from 1 (poor) to 5 (excellent), "
        "judging only from the resume and job text. "
        + (f"{notes} " if notes else "")
        + "Return JSON with exact keys: "
        '{"score": int (1-5), "title": str, "company": str, "open": bool, '
        '"reason": str (max 25 words), "matched_skills": [str (max 5)], "gaps": [str (max 4)]}. '
        "Set open=false if the page says the job is closed, filled, or expired."
    )


def score_single_job(
    j: dict[str, Any],
    cfg: dict[str, Any],
    db: JobDB,
    llm: LLMClient | None,
    resume: str,
    skip_llm: bool = False,
) -> dict[str, Any]:
    """Score one job through Stage-1 ATS pre-scorer and (if qualified) Stage-2 LLM."""
    ats_cfg = cfg.get("ats") or {}
    ats_enabled = bool(ats_cfg.get("enabled", True))
    min_pre_score = int(ats_cfg.get("min_pre_score", 20))
    extra_kw = ats_cfg.get("extra_keywords") or []

    scoring_cfg = cfg.get("scoring") or {}
    min_score = int(scoring_cfg.get("min_score", 4))
    max_jd = int(scoring_cfg.get("max_jd_chars", 10000))

    jd = (j.get("jd") or "").strip()
    if not jd and j.get("url"):
        from .extractors import fetch_url_text

        jd = fetch_url_text(j["url"])
    if not jd:
        return {"skipped": True, "reason": "empty JD"}

    # Stage 1: Deterministic Zero-LLM ATS pre-score
    ats_res = {"ats_score": None, "matched_keywords": [], "missing_keywords": []}
    if ats_enabled:
        ats_res = compute_ats_score(resume, jd[:max_jd], extra_keywords=extra_kw)
        db.save_ats_prescore(
            job_id=j["id"],
            ats_score=ats_res["ats_score"],
            matched=ats_res["matched_keywords"],
            missing=ats_res["missing_keywords"],
            jd=jd[:max_jd],
        )

    # Zero-token gate: skip LLM if ATS pre-score falls below threshold
    if ats_enabled and ats_res["ats_score"] is not None and ats_res["ats_score"] < min_pre_score:
        reason = f"Filtered by zero-LLM ATS pre-scorer ({ats_res['ats_score']}/100 < {min_pre_score}); saved LLM tokens."
        db.save_score(
            job_id=j["id"],
            score=1,
            title=j.get("title") or "",
            company=j.get("company") or "",
            is_open=True,
            reason=reason,
            matched_skills=ats_res["matched_keywords"][:5],
            gaps=ats_res["missing_keywords"][:4],
            jd=jd[:max_jd],
            min_score=min_score,
        )
        return {
            "skipped": False,
            "llm_called": False,
            "ats_score": ats_res["ats_score"],
            "score": 1,
            "reason": reason,
        }

    if skip_llm or llm is None:
        return {
            "skipped": False,
            "llm_called": False,
            "ats_score": ats_res["ats_score"],
            "score": j.get("score"),
            "reason": "ATS pre-scored only (--ats-only).",
        }

    # Stage 2: LLM semantic & Indian corporate hiring-norm scoring
    system_prompt = build_score_prompt(cfg)
    res = llm.ask_json(
        system_prompt,
        {
            "resume": resume,
            "known_title": j.get("title", ""),
            "known_company": j.get("company", ""),
            "ats_pre_score": ats_res["ats_score"],
            "job_text": jd[:max_jd],
        },
        max_tokens=700,
        task="score",
    )
    score_val = max(1, min(5, int(res.get("score", 1))))
    db.save_score(
        job_id=j["id"],
        score=score_val,
        title=str(res.get("title") or j.get("title") or ""),
        company=str(res.get("company") or j.get("company") or ""),
        is_open=bool(res.get("open", True)),
        reason=str(res.get("reason") or ""),
        matched_skills=[str(x) for x in (res.get("matched_skills") or [])],
        gaps=[str(x) for x in (res.get("gaps") or [])],
        jd=jd[:max_jd],
        min_score=min_score,
    )
    return {
        "skipped": False,
        "llm_called": True,
        "ats_score": ats_res["ats_score"],
        "score": score_val,
        "open": bool(res.get("open", True)),
        "title": str(res.get("title") or j.get("title") or ""),
        "company": str(res.get("company") or j.get("company") or ""),
        "reason": str(res.get("reason") or ""),
    }


def score_jobs(
    cfg: dict[str, Any],
    db: JobDB,
    llm: LLMClient | None,
    resume: str,
    rescore: bool = False,
    ats_only: bool = False,
) -> dict[str, int]:
    pending = db.get_unscored(rescore=rescore)
    if not pending:
        print("No unscored jobs in jobs.db. Run `python agent.py find` first (or pass --rescore).")
        return {"scored": 0, "llm_calls": 0, "ats_filtered": 0}

    mode_lbl = "Zero-LLM ATS pre-scorer only" if ats_only else f"ATS pre-score -> LLM ({llm.model if llm else 'none'})"
    print(f"Scoring {len(pending)} job(s) via {mode_lbl}...")

    scored_count = 0
    llm_calls = 0
    ats_filtered = 0

    for j in pending:
        try:
            out = score_single_job(j, cfg, db, llm, resume, skip_llm=ats_only)
            if out.get("skipped"):
                print(f"  [skip #{j['id']}] {out.get('reason')}")
                continue
            scored_count += 1
            if out.get("llm_called"):
                llm_calls += 1
                badge = "OPEN" if out.get("open", True) else "CLOSED"
                ats_lbl = f"ATS:{out['ats_score']:>3}%" if out.get("ats_score") is not None else "ATS:  -"
                print(
                    f"  #{j['id']:<3} {out['score']}/5 | {ats_lbl} [{badge}] "
                    f"{out.get('title') or j['title']} @ {out.get('company') or j['company']} — {out.get('reason', '')}"
                )
            elif not ats_only:
                ats_filtered += 1
                print(
                    f"  #{j['id']:<3} 1/5 | ATS:{out['ats_score']:>3}% [SKIP-LLM] "
                    f"{j['title']} @ {j['company']} — {out.get('reason', '')}"
                )
            else:
                print(f"  #{j['id']:<3} ATS:{out['ats_score']:>3}% | {j['title']} @ {j['company']}")
        except Exception as e:
            print(f"  [error #{j['id']}] scoring failed: {e}")

    return {"scored": scored_count, "llm_calls": llm_calls, "ats_filtered": ats_filtered}
