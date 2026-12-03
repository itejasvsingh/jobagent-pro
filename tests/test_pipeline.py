"""Offline unit tests for JobAgent Pro v5."""
import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace

from modules.ats import audit_pdf_resume, compute_ats_score
from modules.dashboard import build_dashboard
from modules.db import JobDB, canonical_url
from modules.llm import LLMClient
from modules.scorer import score_single_job
from modules.tailor import apply_structured_edits, build_resume_diff, render_resume_html


def _make_minimal_pdf(path: pathlib.Path, lines: list[str]) -> None:
    """Create a valid minimal single-page PDF with real selectable Helvetica text (zero deps)."""
    escaped = [ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for ln in lines]
    stream_lines = ["BT", "/F1 11 Tf", "50 760 Td", "15 TL"]
    for i, ln in enumerate(escaped):
        stream_lines.append(f"({ln}) Tj" if i == 0 else f"T* ({ln}) Tj")
    stream_lines.append("ET")
    stream_bytes = "\n".join(stream_lines).encode("latin-1")

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1") + stream_bytes + b"\nendstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    path.write_bytes(bytes(out))


class TestJobAgentV5(unittest.TestCase):
    def test_canonical_url_dedup(self):
        u1 = "https://boards.greenhouse.io/acme/jobs/42?utm_source=linkedin&gh_src=abc"
        u2 = "https://boards.greenhouse.io/acme/jobs/42/"
        self.assertEqual(canonical_url(u1), canonical_url(u2))

    def test_deterministic_ats_prescorer(self):
        resume = (
            "MBA Strategy Consultant experienced in market entry, supply chain procurement, "
            "stakeholder management, SQL, Python, Tableau, and Lean Six Sigma Green Belt."
        )
        good_jd = (
            "Seeking an MBA Strategy Consultant for market entry, supply chain optimization, "
            "stakeholder management, SQL, and Tableau analytics."
        )
        bad_jd = (
            "Senior Embedded Firmware Kernel Engineer in Rust, VHDL, FPGA synthesis, PCIe drivers, and RTL verification."
        )
        good = compute_ats_score(resume, good_jd, extra_keywords=["market entry", "tableau"])
        bad = compute_ats_score(resume, bad_jd)
        self.assertGreaterEqual(good["ats_score"], 75)
        self.assertLessEqual(bad["ats_score"], 15)
        self.assertIn("market entry", good["matched_keywords"])

    def test_zero_llm_ats_gate_saves_tokens(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            db = JobDB(root / "jobs.db")
            try:
                _, jid = db.upsert_found({
                    "source": "greenhouse",
                    "company": "ChipCo",
                    "title": "FPGA Kernel Engineer",
                    "url": "https://boards.greenhouse.io/chipco/jobs/1",
                    "jd": "Requires Rust, VHDL, FPGA synthesis, RTL verification, PCIe kernel drivers.",
                    "apply_mode": "auto",
                })
                cfg = {"ats": {"enabled": True, "min_pre_score": 25}, "scoring": {"min_score": 4}}
                resume = "MBA Strategy Consultant skilled in market entry, pricing strategy, SQL, and Tableau."
                # Pass llm=None; if the gate fails to filter, calling llm would crash.
                res = score_single_job(db.get_job(jid), cfg, db, llm=None, resume=resume, skip_llm=False)
                self.assertFalse(res["llm_called"])
                self.assertEqual(res["score"], 1)
                self.assertLess(db.get_job(jid)["ats_score"], 25)
            finally:
                db.close()

    def test_llm_rate_limit_cooldown_enforced(self):
        now = [100.0]
        sleeps = []

        def fake_clock():
            return now[0]

        def fake_sleep(sec):
            sleeps.append(sec)
            now[0] += sec

        class FakeCompletions:
            def create(self, **kwargs):
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="<think>ok</think>{\"score\": 5}"))],
                    usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20),
                )

        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
        cfg = {"llm": {"model": "test-model", "cooldown_seconds": 4.0, "base_url": "http://localhost:11434/v1"}}
        llm = LLMClient(cfg, clock=fake_clock, sleeper=fake_sleep, client_override=fake_client)

        r1 = llm.ask_json("sys", "payload1")
        now[0] += 1.5  # only 1.5s elapsed -> should sleep 2.5s before second call
        r2 = llm.ask_json("sys", "payload2")

        self.assertEqual(r1["score"], 5)
        self.assertEqual(r2["score"], 5)
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], 2.5, places=2)

    def test_structured_diff_and_html_render(self):
        master = {
            "basics": {"name": "Alex Rao", "location": "Bengaluru, India", "email": "alex@example.com", "phone": "+91-9876543210"},
            "summary": "MBA candidate focused on strategy and analytics.",
            "education": [{"degree": "MBA", "institution": "IIT Madras", "dates": "2025 - 2027", "details": ""}],
            "experience": [{
                "id": "exp_1",
                "role": "Strategy Intern",
                "company": "EAI",
                "location": "Chennai",
                "dates": "May 2026 - Jul 2026",
                "bullets": ["Built a market entry report for an energy client."],
            }],
            "projects": [],
            "skills": {"Strategy": ["Market Entry", "SQL"]},
        }
        edits = {
            "summary": "MBA candidate specializing in market-entry strategy, pricing, and SQL analytics.",
            "experience_edits": [{
                "id": "exp_1",
                "bullets": ["Authored a 37-page market-entry and backward-integration strategy report for an enterprise energy client."],
            }],
            "skills_reordered": {"Strategy": ["SQL", "Market Entry"]},
        }
        tailored = apply_structured_edits(master, edits)
        # Company & dates must remain immutable
        self.assertEqual(tailored["experience"][0]["company"], "EAI")
        self.assertEqual(tailored["experience"][0]["dates"], "May 2026 - Jul 2026")

        diff = build_resume_diff(master, tailored)
        self.assertEqual(diff["change_count"], 3)
        self.assertIn("Before:", diff["markdown"])

        html_out = render_resume_html(tailored, template="executive", page_size="A4")
        self.assertIn("ALEX RAO" if False else "Alex Rao", html_out)
        self.assertIn("@page { size: A4;", html_out)

    def test_pdfminer_pdf_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = pathlib.Path(tmp) / "test_resume.pdf"
            lines = [
                "ALEX RAO",
                "Bengaluru, India | +91-9876543210 | alex.rao@example.com | linkedin.com/in/alexrao",
                "SUMMARY",
                "MBA candidate with experience in strategy consulting, market entry, supply chain procurement, and product execution across enterprise organizations.",
                "EDUCATION",
                "MBA, Department of Management Studies, IIT Madras (2025 - 2027) specializing in Strategy, Information Systems, and Product Management.",
                "EXPERIENCE",
                "Summer Consulting Intern, Energy Alternatives India (May 2026 - Jul 2026)",
                "- Built a 37-page clean-energy market entry and backward integration strategy report evaluating unit economics and vendor readiness.",
                "- Designed a structured biomass supply chain procurement framework improving supplier visibility across multiple regions.",
                "Junior Software Developer, VoIP Trading LLC (Sep 2022 - Oct 2023)",
                "- Developed three customer-facing web portals and an automated invoicing workflow in JavaScript, HTML, and CSS.",
                "PROJECTS",
                "AI Customer Service RAG Prototype using SQLite, retrieval benchmarking, and executive dashboard reporting.",
                "SKILLS & CERTIFICATIONS",
                "Strategy, Market Entry, Product Management, SQL, Python, Tableau, Lean Six Sigma Green Belt, Stakeholder Management.",
            ]
            _make_minimal_pdf(pdf_path, lines)
            audit = audit_pdf_resume(
                pdf_path,
                jd_text="Hiring MBA Strategy Consultant for market entry, supply chain, SQL, Tableau, and stakeholder management.",
            )
            self.assertEqual(audit["verdict"], "PASS")
            self.assertEqual(audit["page_count"], 1)
            self.assertTrue(audit["contact"]["email"])
            self.assertTrue(audit["contact"]["linkedin"])
            self.assertGreaterEqual(audit["ats_match"]["ats_score"], 75)

    def test_db_migration_and_static_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            db = JobDB(root / "jobs.db")
            try:
                _, jid = db.upsert_found({
                    "source": "lever", "company": "Meesho", "title": "Associate Product Manager",
                    "location": "Bengaluru", "url": "https://jobs.lever.co/meesho/123", "jd": "PM JD", "apply_mode": "auto",
                })
                db.save_ats_prescore(jid, 82, ["product management", "sql"], ["jira"])
                db.save_score(jid, 5, "Associate Product Manager", "Meesho", True, "Strong product fit", ["Product"], [], "PM JD", 4)
                dash = build_dashboard(db, root)
                self.assertTrue(dash.exists())
                dash_html = dash.read_text(encoding="utf-8")
                self.assertIn('"ats_score": 82', dash_html)
                self.assertIn("Meesho", dash_html)
            finally:
                db.close()


    def test_v4_to_v5_sqlite_migration(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = pathlib.Path(tmp) / "jobs.db"
            # Create a legacy v4 jobs table without ats_score or tailored_* columns
            conn = sqlite3.connect(str(db_path))
            conn.execute("""
                CREATE TABLE jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    uid TEXT UNIQUE NOT NULL,
                    source TEXT NOT NULL DEFAULT 'direct',
                    title TEXT NOT NULL DEFAULT '',
                    company TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    jd TEXT NOT NULL DEFAULT '',
                    apply_mode TEXT NOT NULL DEFAULT 'manual',
                    score INTEGER,
                    is_open INTEGER NOT NULL DEFAULT 1,
                    reason TEXT NOT NULL DEFAULT '',
                    matched_skills TEXT NOT NULL DEFAULT '[]',
                    gaps TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'new',
                    notes TEXT NOT NULL DEFAULT '',
                    draft_path TEXT NOT NULL DEFAULT '',
                    notified INTEGER NOT NULL DEFAULT 0,
                    found_at TEXT NOT NULL,
                    scored_at TEXT,
                    updated_at TEXT NOT NULL
                )
            """)
            conn.commit()
            conn.close()

            db = JobDB(db_path)
            try:
                cols = {r["name"] for r in db.conn.execute("PRAGMA table_info(jobs)").fetchall()}
                for expected in ("ats_score", "ats_matched", "ats_missing", "tailored_json_path", "tailored_html_path", "tailored_pdf_path", "diff_path"):
                    self.assertIn(expected, cols)
            finally:
                db.close()


    def test_v6_env_saver_and_secret_masking(self):
        from modules.config import mask_secret, save_env_var
        with tempfile.TemporaryDirectory() as tmp:
            env_file = pathlib.Path(tmp) / ".env"
            save_env_var("GROQ_API_KEY", "gsk_1234567890abcdef", env_path=env_file)
            save_env_var("GEMINI_API_KEY", "AIzaSyExampleKey1234", env_path=env_file)
            save_env_var("GROQ_API_KEY", "gsk_updatedkey999999", env_path=env_file)
            content = env_file.read_text(encoding="utf-8")
            self.assertIn("GROQ_API_KEY=gsk_updatedkey999999", content)
            self.assertNotIn("gsk_1234567890abcdef", content)
            self.assertIn("GEMINI_API_KEY=AIzaSyExampleKey1234", content)
            self.assertEqual(mask_secret("gsk_updatedkey999999"), "gsk_...9999")
            self.assertEqual(mask_secret(""), "")

    def test_v6_ui_template_integrity(self):
        from modules.web import UI_HTML
        for token in ("Add jobs", "Resume", "Settings", "Find &amp; score jobs", "Save &amp; test", "/api/llm/test", "/api/master-resume", "/api/pipeline/status"):
            self.assertIn(token, UI_HTML)


    def test_v6_http_endpoints_accept_json_bodies(self):
        """Regression: request models defined inside create_app() made every POST body a 422."""
        try:
            from fastapi.testclient import TestClient
        except Exception:
            self.skipTest("fastapi test client (httpx) not installed")
        import shutil
        from modules.config import ensure_local_files
        from modules.web import create_app
        repo = pathlib.Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for name in ("config.example.yaml", "master_resume.example.yaml", "resume.example.txt"):
                shutil.copy(repo / name, root / name)
            ensure_local_files(root)
            client = TestClient(create_app(root))
            cfg = client.get("/api/settings").json()["config"]
            self.assertEqual(client.post("/api/settings", json={"config": cfg, "env_updates": {}}).status_code, 200)
            self.assertNotEqual(client.post("/api/jobs/manual", json={"title": "A", "jd": "x"}).status_code, 422)


    def test_v6_template_autobootstrap(self):
        from modules.config import ensure_local_files
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "config.example.yaml").write_text("llm:\n  model: test\n", encoding="utf-8")
            (root / "master_resume.example.yaml").write_text("template_placeholder: true\n", encoding="utf-8")
            (root / "resume.example.txt").write_text("placeholder", encoding="utf-8")

            ensure_local_files(root)
            self.assertTrue((root / "config.yaml").exists())
            self.assertTrue((root / "master_resume.yaml").exists())
            self.assertTrue((root / "resume.txt").exists())

            # Must not overwrite user edits on subsequent calls
            (root / "resume.txt").write_text("custom user resume", encoding="utf-8")
            ensure_local_files(root)
            self.assertEqual((root / "resume.txt").read_text(encoding="utf-8"), "custom user resume")


if __name__ == "__main__":
    unittest.main()


class BackgroundTailorTests(unittest.TestCase):
    def test_tailor_runs_in_background_and_is_listed(self):
        import shutil
        import threading
        import time
        from unittest import mock

        try:
            from fastapi.testclient import TestClient
        except Exception:
            self.skipTest("fastapi test client not available")
        from modules import web

        tmp = pathlib.Path(tempfile.mkdtemp())
        try:
            src = pathlib.Path(__file__).resolve().parents[1]
            for name in ("config.example.yaml", "master_resume.example.yaml", "resume.example.txt"):
                shutil.copy(src / name, tmp / name)
            (tmp / "jds").mkdir()
            app = web.create_app(tmp)
            gate = threading.Event()

            def slow(job, *a, **k):
                gate.wait(5)
                return {"change_count": 2}

            with mock.patch.object(web, "tailor_single_job", slow), mock.patch.object(web, "load_resume", lambda: "resume text"):
                c = TestClient(app)
                job = {"source": "manual", "company": "Acme", "title": "Analyst", "location": "Pune", "url": "http://a/1", "jd": "x" * 200, "apply_mode": "manual"}
                jid = c.post("/api/jobs/manual", json={"title": "Analyst", "company": "Acme", "jd": "x" * 200, "location": "Pune", "url": "", "run_llm": False}).json().get("job_id")
                r = c.post(f"/api/jobs/{jid}/tailor")
                self.assertEqual(r.status_code, 200)  # returns at once, does not wait for the slow call
                items = c.get("/api/tailor").json()
                self.assertGreaterEqual(items["active"], 1)
                gate.set()
                for _ in range(40):
                    if c.get("/api/tailor").json()["active"] == 0:
                        break
                    time.sleep(0.1)
                final = [i for i in c.get("/api/tailor").json()["items"] if i["id"] == jid][0]
                self.assertEqual(final["state"], "done")
                self.assertEqual(final["changes"], 2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class PageLengthTests(unittest.TestCase):
    def test_drop_ids_and_page_modes(self):
        from modules.tailor import apply_structured_edits, render_resume_html

        master = {
            "basics": {"name": "A"},
            "projects": [{"id": "proj_1", "title": "P1", "bullets": ["a"]}, {"id": "proj_2", "title": "P2", "bullets": ["b"]}],
            "positions": [{"id": "por_1", "title": "Head", "bullets": ["c"]}],
        }
        out = apply_structured_edits(master, {"drop_ids": ["proj_2", "por_1"]})
        self.assertEqual([p["id"] for p in out["projects"]], ["proj_1"])
        self.assertEqual(out["positions"], [])
        self.assertEqual(len(master["projects"]), 2)  # master is never changed
        one = render_resume_html(master, pages="1")
        two = render_resume_html(master, pages="2")
        small = render_resume_html(master, pages="1", scale=0.8)
        self.assertIn("font-size: 9.80pt", one)
        self.assertIn("font-size: 10.30pt", two)
        self.assertIn("font-size: 7.84pt", small)
