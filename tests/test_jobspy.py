"""extract_jobspy with a stubbed python-jobspy (no network)."""
import sys
import types
import unittest

from modules import extractors


class _DF:
    def __init__(self, rows):
        self.rows = rows

    def to_dict(self, orient="records"):
        return self.rows


def _install_stub(rows, calls, raise_429=False):
    mod = types.ModuleType("jobspy")

    def scrape_jobs(**kw):
        calls.append(kw)
        if raise_429:
            raise RuntimeError("429 Too Many Requests")
        return _DF(rows)

    mod.scrape_jobs = scrape_jobs
    sys.modules["jobspy"] = mod


class JobSpyTests(unittest.TestCase):
    def tearDown(self):
        sys.modules.pop("jobspy", None)

    def cfg(self):
        return {"jobspy": {"enabled": True, "sites": ["linkedin", "naukri"], "search_terms": ["product manager"],
                           "locations": ["Bengaluru", "Chennai"], "pause_seconds": 0}}

    def test_disabled_returns_nothing(self):
        self.assertEqual(extractors.extract_jobspy({"jobspy": {"enabled": False}}, {}), [])

    def test_collects_dedupes_and_marks_manual(self):
        rows = [
            {"title": "Product Manager", "company": "Acme", "location": "Bengaluru", "job_url": "http://x/1",
             "site": "linkedin", "description": "Own roadmap"},
            {"title": "Product Manager", "company": "Acme", "location": "Bengaluru", "job_url": "http://x/1",
             "site": "naukri", "description": float("nan")},
        ]
        calls = []
        _install_stub(rows, calls)
        out = extractors.extract_jobspy(self.cfg(), {})
        self.assertEqual(len(calls), 3)  # two cities + nationwide India
        self.assertTrue(calls[0]["linkedin_fetch_description"])
        self.assertEqual(len(out), 1)  # same URL deduped across cities/sites
        self.assertEqual(out[0]["apply_mode"], "manual")
        self.assertEqual(out[0]["source"], "jobspy:linkedin")

    def test_rate_limit_does_not_crash(self):
        _install_stub([], [], raise_429=True)
        self.assertEqual(extractors.extract_jobspy(self.cfg(), {}), [])


if __name__ == "__main__":
    unittest.main()
