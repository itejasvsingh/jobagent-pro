# JobAgent Pro

A lightweight, macOS-native AI job-operations app combining **direct ATS discovery**, **Zero-LLM ATS pre-scoring**, **`pdfminer` PDF auditing**, **1-page tailored HTML/PDF resume export with before/after diffs**, and a **4-tab local web UI** — with **zero Docker, zero Node build step, and zero manual YAML editing**.

## Highlights

- **Zero-YAML Local Control Center (`python agent.py ui --open`):** 4-tab FastAPI web app (`Pipeline Board`, `Setup & Groq`, `Master Resume & PDF Audit`, `Sources & Run`) with live readiness checklist and console logs.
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
git clone https://github.com/<your-username>/jobagent-pro.git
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

1. **Tab 2 (`Setup & Groq`):** Paste your `GROQ_API_KEY` (saved locally to `.env`) and click **Test LLM Connection** — or switch to Gemini / Ollama / OpenRouter / OpenAI with 1 click.
2. **Tab 3 (`Master Resume & PDF Audit`):** Enter your 1-page corporate resume once (saved to gitignored `master_resume.yaml`) and audit your existing PDF via `pdfminer`.
3. **Tab 4 (`Sources & Run`):** Add Greenhouse, Lever, Ashby, Workday, or BambooHR company boards (or paste a JD directly) and click **Run Full Pipeline**.
4. **Tab 1 (`Pipeline Board`):** Drag cards across `Shortlisted → Tailored → Applied → Interview → Offer`, tailor 1-page resumes with before/after diffs, and download PDFs.

---

## CLI Commands

```bash
python agent.py ui --open               # launch 4-tab local web app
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
Enable Phase-2 in **Tab 2 (`Setup & Groq`)**, then run `python agent.py apply` (dry-run screenshots) or `python agent.py apply --submit` (strictly for `apply: auto` ATS boards; `apply: manual` job boards always remain dry-run).

## License

MIT — see [LICENSE](LICENSE).
