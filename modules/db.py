"""SQLite job pipeline tracker with URL dedup, ATS pre-scores, schema auto-migration & exports."""
from __future__ import annotations

import csv
import datetime
import hashlib
import json
import pathlib
import sqlite3
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

VALID_STATUSES = {
    "new",
    "shortlisted",
    "tailored",
    "applied",
    "interview",
    "offer",
    "rejected",
    "ignored",
}

KANBAN_STATUSES = ["shortlisted", "tailored", "applied", "interview", "offer"]

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gh_src",
    "lever-source",
    "ref",
    "refId",
    "trackingId",
    "trk",
    "src",
}


def now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def canonical_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        clean_q = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if k not in TRACKING_PARAMS
        ]
        clean_path = parsed.path.rstrip("/") or "/"
        return urlunparse(
            (parsed.scheme.lower(), parsed.netloc.lower(), clean_path, "", urlencode(clean_q), "")
        )
    except Exception:
        return url


def make_uid(job: dict[str, Any]) -> str:
    url = canonical_url(job.get("url", ""))
    if url:
        return url
    raw = f"{job.get('source', '')}|{job.get('company', '')}|{job.get('title', '')}".lower().strip()
    return "local:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


class JobDB:
    def __init__(self, db_path: pathlib.Path):
        self.db_path = db_path
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uid TEXT UNIQUE NOT NULL,
                source TEXT NOT NULL DEFAULT 'direct',
                title TEXT NOT NULL DEFAULT '',
                company TEXT NOT NULL DEFAULT '',
                location TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL DEFAULT '',
                jd TEXT NOT NULL DEFAULT '',
                apply_mode TEXT NOT NULL DEFAULT 'manual',
                ats_score INTEGER,
                ats_matched TEXT NOT NULL DEFAULT '[]',
                ats_missing TEXT NOT NULL DEFAULT '[]',
                score INTEGER,
                is_open INTEGER NOT NULL DEFAULT 1,
                reason TEXT NOT NULL DEFAULT '',
                matched_skills TEXT NOT NULL DEFAULT '[]',
                gaps TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'new',
                notes TEXT NOT NULL DEFAULT '',
                draft_path TEXT NOT NULL DEFAULT '',
                tailored_json_path TEXT NOT NULL DEFAULT '',
                tailored_html_path TEXT NOT NULL DEFAULT '',
                tailored_pdf_path TEXT NOT NULL DEFAULT '',
                diff_path TEXT NOT NULL DEFAULT '',
                notified INTEGER NOT NULL DEFAULT 0,
                found_at TEXT NOT NULL,
                scored_at TEXT,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_jobs_score ON jobs(score DESC);
            CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

            CREATE TABLE IF NOT EXISTS llm_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                model TEXT NOT NULL,
                task TEXT NOT NULL,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        # Auto-migrate older v4 jobs.db files smoothly
        existing_cols = {
            r["name"] for r in self.conn.execute("PRAGMA table_info(jobs)").fetchall()
        }
        migrations = {
            "ats_score": "INTEGER",
            "ats_matched": "TEXT NOT NULL DEFAULT '[]'",
            "ats_missing": "TEXT NOT NULL DEFAULT '[]'",
            "tailored_json_path": "TEXT NOT NULL DEFAULT ''",
            "tailored_html_path": "TEXT NOT NULL DEFAULT ''",
            "tailored_pdf_path": "TEXT NOT NULL DEFAULT ''",
            "diff_path": "TEXT NOT NULL DEFAULT ''",
        }
        for col, ddl in migrations.items():
            if col not in existing_cols:
                self.conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ddl}")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_ats ON jobs(ats_score DESC)")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def log_usage(self, model: str, task: str, prompt_tokens: int, completion_tokens: int) -> None:
        self.conn.execute(
            "INSERT INTO llm_usage (ts, model, task, prompt_tokens, completion_tokens) VALUES (?, ?, ?, ?, ?)",
            (now_iso(), model, task, int(prompt_tokens or 0), int(completion_tokens or 0)),
        )
        self.conn.commit()

    def usage_summary(self) -> dict[str, int]:
        row = self.conn.execute(
            "SELECT COUNT(*) AS calls, COALESCE(SUM(prompt_tokens), 0) AS inp, "
            "COALESCE(SUM(completion_tokens), 0) AS outp FROM llm_usage"
        ).fetchone()
        return {
            "calls": int(row["calls"]),
            "prompt_tokens": int(row["inp"]),
            "completion_tokens": int(row["outp"]),
        }

    def upsert_found(self, job: dict[str, Any]) -> tuple[bool, int]:
        """Insert newly discovered job if not already tracked. Returns (is_new, job_id)."""
        uid = make_uid(job)
        cur = self.conn.execute("SELECT id, jd FROM jobs WHERE uid = ?", (uid,))
        existing = cur.fetchone()
        ts = now_iso()
        if existing:
            if not existing["jd"] and job.get("jd"):
                self.conn.execute(
                    "UPDATE jobs SET jd = ?, updated_at = ? WHERE id = ?",
                    (job["jd"], ts, existing["id"]),
                )
                self.conn.commit()
            return False, int(existing["id"])

        cur = self.conn.execute(
            """
            INSERT INTO jobs (
                uid, source, title, company, location, url, jd, apply_mode,
                status, found_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?)
            """,
            (
                uid,
                job.get("source", "direct"),
                (job.get("title") or "").strip(),
                (job.get("company") or "").strip(),
                (job.get("location") or "").strip(),
                (job.get("url") or "").strip(),
                (job.get("jd") or "").strip(),
                job.get("apply_mode", "manual"),
                ts,
                ts,
            ),
        )
        self.conn.commit()
        return True, int(cur.lastrowid)

    def get_unscored(self, rescore: bool = False) -> list[dict[str, Any]]:
        if rescore:
            rows = self.conn.execute(
                "SELECT * FROM jobs WHERE status NOT IN ('applied', 'ignored', 'rejected') ORDER BY id DESC"
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM jobs WHERE score IS NULL AND status != 'ignored' ORDER BY id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def save_ats_prescore(
        self,
        job_id: int,
        ats_score: int,
        matched: list[str],
        missing: list[str],
        jd: str | None = None,
    ) -> None:
        ts = now_iso()
        if jd is not None:
            self.conn.execute(
                """
                UPDATE jobs
                SET ats_score = ?, ats_matched = ?, ats_missing = ?, jd = ?, updated_at = ?
                WHERE id = ?
                """,
                (int(ats_score), json.dumps(matched), json.dumps(missing), jd, ts, job_id),
            )
        else:
            self.conn.execute(
                """
                UPDATE jobs
                SET ats_score = ?, ats_matched = ?, ats_missing = ?, updated_at = ?
                WHERE id = ?
                """,
                (int(ats_score), json.dumps(matched), json.dumps(missing), ts, job_id),
            )
        self.conn.commit()

    def save_score(
        self,
        job_id: int,
        score: int,
        title: str,
        company: str,
        is_open: bool,
        reason: str,
        matched_skills: list[str],
        gaps: list[str],
        jd: str,
        min_score: int,
    ) -> None:
        ts = now_iso()
        row = self.conn.execute("SELECT status, title, company FROM jobs WHERE id = ?", (job_id,)).fetchone()
        cur_status = row["status"] if row else "new"
        new_status = cur_status
        if cur_status == "new" and is_open and score >= min_score:
            new_status = "shortlisted"
        final_title = title.strip() or (row["title"] if row else "")
        final_company = company.strip() or (row["company"] if row else "")
        self.conn.execute(
            """
            UPDATE jobs
            SET score = ?, title = ?, company = ?, is_open = ?, reason = ?,
                matched_skills = ?, gaps = ?, jd = ?, status = ?,
                scored_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                int(score),
                final_title,
                final_company,
                1 if is_open else 0,
                reason.strip(),
                json.dumps(matched_skills),
                json.dumps(gaps),
                jd,
                new_status,
                ts,
                ts,
                job_id,
            ),
        )
        self.conn.commit()

    def get_job(self, job_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def list_jobs(
        self,
        min_score: int | None = None,
        status: str | None = None,
        only_open: bool = True,
        limit: int = 300,
    ) -> list[dict[str, Any]]:
        clauses, params = [], []
        if min_score is not None:
            clauses.append("score >= ?")
            params.append(min_score)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if only_open:
            clauses.append("is_open = 1")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM jobs {where} ORDER BY COALESCE(score, 0) DESC, COALESCE(ats_score, 0) DESC, id DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def get_unnotified_matches(self, min_score: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM jobs
            WHERE score >= ? AND is_open = 1 AND notified = 0
              AND status NOT IN ('ignored', 'rejected')
            ORDER BY score DESC, id DESC
            """,
            (min_score,),
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_notified(self, job_ids: list[int]) -> None:
        if not job_ids:
            return
        placeholders = ",".join("?" for _ in job_ids)
        self.conn.execute(f"UPDATE jobs SET notified = 1 WHERE id IN ({placeholders})", job_ids)
        self.conn.commit()

    def update_status(self, job_id: int, status: str, note: str | None = None, replace_notes: bool = False) -> bool:
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid status '{status}'. Valid: {sorted(VALID_STATUSES)}")
        row = self.conn.execute("SELECT notes FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return False
        new_notes = row["notes"]
        if replace_notes and note is not None:
            new_notes = note.strip()
        elif note:
            stamp = datetime.date.today().isoformat()
            new_notes = (new_notes + f" | [{stamp}] {note}").strip(" |")
        self.conn.execute(
            "UPDATE jobs SET status = ?, notes = ?, updated_at = ? WHERE id = ?",
            (status, new_notes, now_iso(), job_id),
        )
        self.conn.commit()
        return True

    def save_tailor_artifacts(
        self,
        job_id: int,
        draft_path: str = "",
        tailored_json_path: str = "",
        tailored_html_path: str = "",
        tailored_pdf_path: str = "",
        diff_path: str = "",
    ) -> None:
        row = self.conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
        status = row["status"] if row else "shortlisted"
        if status in ("new", "shortlisted"):
            status = "tailored"
        self.conn.execute(
            """
            UPDATE jobs
            SET draft_path = ?, tailored_json_path = ?, tailored_html_path = ?,
                tailored_pdf_path = ?, diff_path = ?, status = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                draft_path,
                tailored_json_path,
                tailored_html_path,
                tailored_pdf_path,
                diff_path,
                status,
                now_iso(),
                job_id,
            ),
        )
        self.conn.commit()

    def stats(self) -> dict[str, int]:
        rows = self.conn.execute("SELECT status, COUNT(*) AS c FROM jobs GROUP BY status").fetchall()
        out = {r["status"]: int(r["c"]) for r in rows}
        out["total"] = sum(out.values())
        return out

    def export_files(self, root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
        rows = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM jobs ORDER BY COALESCE(score, 0) DESC, COALESCE(ats_score, 0) DESC, id DESC"
            ).fetchall()
        ]
        csv_path = root / "applications.csv"
        json_path = root / "scored.json"
        fields = [
            "id",
            "score",
            "ats_score",
            "status",
            "apply_mode",
            "is_open",
            "source",
            "company",
            "title",
            "location",
            "reason",
            "ats_matched",
            "ats_missing",
            "matched_skills",
            "gaps",
            "url",
            "draft_path",
            "tailored_html_path",
            "tailored_pdf_path",
            "diff_path",
            "notes",
            "found_at",
            "updated_at",
        ]
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

        slim = [{k: v for k, v in r.items() if k != "jd"} for r in rows if r.get("score") is not None or r.get("ats_score") is not None]
        json_path.write_text(json.dumps(slim, indent=2), encoding="utf-8")
        return csv_path, json_path
