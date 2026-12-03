import io
import json
import os
import pathlib
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from modules import resume_import as ri

RESUME = (
    "Asha Rao\nBengaluru, India | asha@example.com | +91 98765 43210 | linkedin.com/in/asharao\n\n"
    "EDUCATION\nMBA, Example Institute of Management, 2025-2027\n\n"
    "EXPERIENCE\nSummer Intern, Acme Consulting, May 2026 - Jul 2026\n- Built a market entry report for a retail client.\n"
    "- Analysed 40 vendors across three regions to shortlist suppliers.\n\nSKILLS\nSQL, Python, Excel\n"
) * 1


class FakeLLM:
    tailor_model = "m"

    def __init__(self, payload):
        self.payload = payload

    def ask_json(self, system, payload, **kw):
        assert "resume_text" in payload
        return self.payload


def make_docx(text: str) -> bytes:
    paras = "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in text.split("\n"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f"<w:document><w:body>{paras}</w:body></w:document>")
    return buf.getvalue()


class ExtractTests(unittest.TestCase):
    def test_txt_and_docx(self):
        self.assertIn("Acme Consulting", ri.extract_text("r.txt", RESUME.encode()))
        self.assertIn("Acme Consulting", ri.extract_text("r.docx", make_docx(RESUME)))

    def test_rejects_unknown_type_and_tiny_files(self):
        with self.assertRaises(ValueError):
            ri.extract_text("r.png", b"x" * 500)
        with self.assertRaises(ValueError):
            ri.extract_text("r.txt", b"too short")

    def test_corrupt_pdf_gives_friendly_error(self):
        with self.assertRaises(ValueError):
            ri.extract_text("r.pdf", b"not a pdf at all" * 20)


class NormalizeTests(unittest.TestCase):
    RAW = {
        "basics": {"name": "Asha Rao", "email": "asha@example.com", "location": "Bengaluru, India"},
        "summary": "MBA candidate.",
        "education": [{"degree": "MBA", "institution": "Example Institute of Management", "dates": "2025-2027"}],
        "experience": [
            {"role": "Summer Intern", "company": "Acme Consulting", "bullets": ["Built a report", "", None]},
            {"role": "Analyst", "company": "Invented Corp", "bullets": []},
        ],
        "projects": "not a list",
        "skills": {"Tools": ["SQL", "Python", ""], "Empty": []},
        "suggested_roles": ["Associate Consultant", "Business Analyst"],
        "level": "EARLY",
    }

    def test_shape_ids_and_levels(self):
        out = ri.normalize(self.RAW, RESUME)
        m = out["master"]
        self.assertEqual([e["id"] for e in m["experience"]], ["exp_1", "exp_2"])
        self.assertEqual(m["experience"][0]["bullets"], ["Built a report"])
        self.assertEqual(m["projects"], [])
        self.assertEqual(m["skills"], {"Tools": ["SQL", "Python"]})
        self.assertFalse(m["template_placeholder"])
        self.assertEqual(out["level"], "early")
        self.assertEqual(out["profile"]["email"], "asha@example.com")

    def test_flags_names_not_in_the_resume(self):
        warnings = ri.normalize(self.RAW, RESUME)["warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("Invented Corp", warnings[0])

    def test_garbage_model_output_does_not_crash(self):
        out = ri.normalize("nonsense", "")
        self.assertEqual(out["master"]["experience"], [])
        self.assertEqual(out["level"], "")

    def test_parse_resume_uses_llm(self):
        out = ri.parse_resume(RESUME, FakeLLM(self.RAW))
        self.assertEqual(out["master"]["basics"]["name"], "Asha Rao")


class EndpointTests(unittest.TestCase):
    def setUp(self):
        try:
            from fastapi.testclient import TestClient
        except Exception:
            self.skipTest("fastapi test client (httpx) not installed")
        from modules.config import ensure_local_files
        from modules.web import create_app

        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        repo = pathlib.Path(__file__).resolve().parents[1]
        for name in ("config.example.yaml", "master_resume.example.yaml", "resume.example.txt"):
            shutil.copy(repo / name, root / name)
        ensure_local_files(root)
        self.client = TestClient(create_app(root))
        self.body = {"filename": "r.txt", "data_base64": __import__("base64").b64encode(RESUME.encode()).decode()}

    def tearDown(self):
        self.tmp.cleanup()

    def test_asks_for_a_key_first(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GROQ_API_KEY", None)
            r = self.client.post("/api/resume/import", json=self.body)
        self.assertEqual(r.status_code, 400)
        self.assertIn("AI key", r.json()["detail"])

    def test_returns_structured_profile_and_saves_nothing(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "x"}), mock.patch(
            "modules.web.LLMClient", lambda cfg, db=None: FakeLLM(NormalizeTests.RAW)
        ):
            r = self.client.post("/api/resume/import", json=self.body)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["master"]["basics"]["name"], "Asha Rao")
        self.assertEqual(data["suggested_roles"], ["Associate Consultant", "Business Analyst"])
        saved = self.client.get("/api/master-resume").json()["master"]
        self.assertNotEqual(saved["basics"]["name"], "Asha Rao")

    def test_bad_file_type_is_a_clear_400(self):
        body = {**self.body, "filename": "r.png"}
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "x"}):
            r = self.client.post("/api/resume/import", json=body)
        self.assertEqual(r.status_code, 400)
        self.assertIn("PDF, DOCX or TXT", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()


class PdfDateLayoutTests(unittest.TestCase):
    def test_right_aligned_dates_stay_with_their_role(self):
        try:
            from reportlab.pdfgen import canvas
        except ImportError:
            self.skipTest("reportlab not installed")
        import io

        from modules.resume_import import extract_text

        b = io.BytesIO()
        c = canvas.Canvas(b)
        y = 780
        for role, dates in [("Business Analyst Intern, Acme Consulting", "Jun 2025 - Aug 2025"), ("Associate, Beta Corp", "Jan 2023 - May 2024")]:
            c.drawString(50, y, role)
            c.drawRightString(550, y, dates)
            c.drawString(60, y - 14, "- Built a model for market sizing and reporting for the leadership team")
            y -= 50
        c.save()
        text = extract_text("r.pdf", b.getvalue() + b"")
        self.assertLess(text.index("Acme"), text.index("Jun 2025"))
        self.assertLess(text.index("Jun 2025"), text.index("Beta"))


class PositionsTests(unittest.TestCase):
    def test_positions_and_achievements_flow_through_import_tailor_and_render(self):
        from modules.tailor import apply_structured_edits, render_resume_html

        raw = {
            "basics": {"name": "Asha Rao"},
            "positions": [{"title": "Convenor", "org": "Consulting Club", "dates": "2025", "bullets": ["Ran 6 case events"]}],
            "achievements": ["Won the national case competition", ""],
        }
        master = ri.normalize(raw, "Asha Rao " * 40)["master"]
        self.assertEqual(master["positions"][0]["id"], "por_1")
        self.assertEqual(master["achievements"], ["Won the national case competition"])
        out = apply_structured_edits(master, {"position_edits": [{"id": "por_1", "bullets": ["Led 6 case events"]}]})
        self.assertEqual(out["positions"][0]["bullets"], ["Led 6 case events"])
        html = render_resume_html(out)
        self.assertIn("POSITIONS OF RESPONSIBILITY", html)
        self.assertIn("ACHIEVEMENTS", html)
        self.assertIn("Led 6 case events", html)


class AttachDatesTests(unittest.TestCase):
    def test_date_only_lines_join_the_entry_below(self):
        text = "EDUCATION\n\n2025 – 2027\n\nMBA\nIIT Madras\n\nSep 2022 – Oct 2023\n\nDeveloper, Acme\n• Built a portal"
        out = ri.attach_dates(text)
        self.assertIn("MBA 2025 – 2027", out)
        self.assertIn("Developer, Acme Sep 2022 – Oct 2023", out)
        self.assertIn("• Built a portal", out)

    def test_bullets_and_plain_years_inside_text_are_left_alone(self):
        text = "Notes\n2026\n• a bullet"
        self.assertEqual(ri.attach_dates(text), text)
