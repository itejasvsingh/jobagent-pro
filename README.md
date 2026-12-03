# JobAgent Pro

A lightweight, macOS-native AI job-operations app combining **direct ATS discovery**, **Zero-LLM ATS pre-scoring**, **`pdfminer` PDF auditing**, **1-page tailored HTML/PDF resume export with before/after diffs**, and a **simple 4-tab local web UI** — with **zero Docker, zero Node build step, and zero manual YAML editing**.

## Highlights

- **Zero-YAML Local Control Center (`python agent.py ui --open`):** FastAPI web app with four tabs (`Jobs`, `Add jobs`, `Resume`, `Settings`). A short get-started checklist shows until you've added an AI key, a resume and some jobs, then disappears.
- **Direct Public ATS APIs (No Fragile Browser Scraping):** Fetches openings directly from **Greenhouse**, **Lever**, **Ashby**, **Workday CXS**, and **BambooHR**, plus optional **JobSpy** (Naukri/Indeed), **Adzuna India**, direct URLs, and pasted JDs.
- **Two-Stage Scoring (Token-Saving):**
  1. **Stage 1 (Zero-LLM):** Deterministic Python keyword & phrase ATS pre-scorer (0–100) filters poor fits at zero API cost.
  2. **Stage 2 (LLM-Agnostic):** Pre-configured for **Groq** (`llama-3.1-8b-instant` + `llama-3.3-70b-versatile`) with 1-click presets for **Gemini API**, **Ollama (local/free)**, **OpenRouter**, and **OpenAI**, plus configurable rate-limit cooldowns (0–60s).
- **Grounded 1-Page HTML/PDF Tailoring + Before/After Diffs:** Employers, roles, dates, and education stay programmatically immutable while bullets/summary/skills are tailored to each JD, rendered to ATS-safe single-column HTML/PDF (`executive` or `modern`, A4/Letter), with inline editing in the UI.
- **`pdfminer` PDF ATS-Parse Auditor:** Upload any PDF from your Mac to verify machine-readability (detects scanned PDFs, `(cid:...)` glyph issues, multi-column text boxes, page count, contact fields, and section headings).
- **Safe by Default for GitHub:** `.env`, `config.yaml`, `master_resume.yaml`, `resume.txt`, `jobs.db`, `drafts/`, and `screenshots/` are gitignored. On first run, local working copies are auto-created from `*.example.*` templates so personal data and API keys never leak into commits.
- **Phase-2 Browser Auto-Apply Pre-Wired (OFF by Default):** `modules/applier.py` stays disabled until you install `requirements-apply.txt` and flip it on later.

---

## Quick Start (macOS / Linux)

```bash
git clone https://github.com/itejasvsingh/jobagent-pro.git
cd jobagent-pro
./start_mac.command
```

*(On macOS, you can also double-click `start_mac.command` in Finder. It creates `.venv`, installs `requirements.txt` on first run, auto-copies the `*.example.*` templates locally, and opens `http://127.0.0.1:8765`.)*

### Or run manually in Terminal
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python agent.py ui --open
```

---

## 3-Minute Setup Inside the UI

1. **Settings:** pick a provider (Gemini and Groq have free tiers), paste your API key and click **Save & test**.
2. **Resume:** upload your resume (PDF, Word or text). The AI fills in your details using only what is written in the file, and flags any employer or school name it cannot find in it. Review, then click **Save resume**. You can also type it in by hand.
3. **Add jobs:** say what you are looking for (roles, cities, experience level, expected CTC). Tick **Search LinkedIn, Naukri & Indeed** to search them for you (review-only results, every role in every city you list, plus one all-India pass; more cities means a longer run), and/or paste a job description or add Greenhouse, Lever, Ashby, Workday or BambooHR company boards.
4. **Jobs:** click **Find & score jobs** at the top. Drag cards across `Shortlisted → Tailored → Applied → Interview → Offer`, tailor resumes with before/after diffs, and download PDFs.

---

## CLI Commands

```bash
python agent.py ui --open               # launch the local web app
python agent.py doctor                  # verify packages, API key, resume & PDF engine
python agent.py run                     # find -> ATS pre-score -> LLM score -> report
python agent.py score --ats-only        # free 0-token ATS pre-scoring pass
python agent.py tailor --id 1           # generate 1-page HTML/PDF + diff + cover letter/DM
python agent.py check-pdf ~/resume.pdf  # pdfminer ATS-parse audit
python -m unittest discover -s tests -v # run offline test suite
```

---

## Enabling Phase-2 Apply Automation (Later)

```bash
pip install -r requirements-apply.txt
python -m playwright install chromium
```
Enable it in **Settings → Advanced**, then run `python agent.py apply` (dry-run screenshots) or `python agent.py apply --submit` (strictly for `apply: auto` ATS boards; `apply: manual` job boards always remain dry-run).

## License

MIT — see [LICENSE](LICENSE).
