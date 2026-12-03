"""Browser-free modular job extractors.

Supports:
  - Direct ATS JSON APIs: Greenhouse, Lever, Ashby, Workday CXS, BambooHR
  - Optional Job Boards: JobSpy (Naukri, Indeed, LinkedIn) & Adzuna India API
  - Direct job URLs & local `jds/*.txt` files
"""
from __future__ import annotations

import time

import html
import os
import pathlib
import re
from typing import Any
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
HTTP_HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/json,text/html,*/*"}


def html_to_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    soup = BeautifulSoup(html.unescape(raw_html), "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "svg"]):
        tag.decompose()
    lines = [ln.strip() for ln in soup.get_text("\n").splitlines()]
    return "\n".join(ln for ln in lines if ln)


def fetch_url_text(url: str, timeout: int = 20) -> str:
    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    resp.raise_for_status()
    return html_to_text(resp.text)


RUN_NOTES: list[str] = []
ON_NOTE = None  # optional callback so the web UI can show progress live


def _note(msg: str) -> None:
    """Print to the terminal and keep for the web UI log."""
    print(msg, flush=True)
    RUN_NOTES.append(msg.strip())
    if ON_NOTE:
        try:
            ON_NOTE(msg.strip())
        except Exception:
            pass


def passes_filters(title: str, location: str, filters: dict[str, Any]) -> bool:
    """Fast local pre-filter so irrelevant titles/locations never hit LLM scoring."""
    if not filters:
        return True
    t = (title or "").lower()
    loc = (location or "").lower()

    inc = [k.lower() for k in (filters.get("include_titles") or []) if k]
    if inc and t and not any(k in t for k in inc):
        return False

    exc = [k.lower() for k in (filters.get("exclude_titles") or []) if k]
    if exc and t and any(k in t for k in exc):
        return False

    locs = [k.lower() for k in (filters.get("locations") or []) if k]
    if locs and loc and not any(k in loc for k in locs):
        return False

    return True


def parse_greenhouse_board(board_or_url: str) -> str:
    s = board_or_url.strip().rstrip("/")
    if "greenhouse.io" in s:
        parts = [p for p in urlparse(s).path.split("/") if p]
        return parts[0] if parts else s
    return s


def extract_greenhouse(entries: list[dict[str, Any]], filters: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in entries:
        token = parse_greenhouse_board(entry["board"])
        company = entry.get("company") or token.replace("-", " ").title()
        apply_mode = entry.get("apply", "auto")
        api_url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
        try:
            r = requests.get(api_url, headers=HTTP_HEADERS, timeout=20)
            r.raise_for_status()
            jobs = r.json().get("jobs") or []
        except Exception as e:
            print(f"  [greenhouse] skipped {token}: {e}")
            continue

        matched = 0
        for j in jobs:
            title = j.get("title") or ""
            loc = (j.get("location") or {}).get("name") or ""
            if not passes_filters(title, loc, filters):
                continue
            out.append(
                {
                    "source": "greenhouse",
                    "company": company,
                    "title": title,
                    "location": loc,
                    "url": j.get("absolute_url") or "",
                    "jd": html_to_text(j.get("content") or ""),
                    "apply_mode": apply_mode,
                }
            )
            matched += 1
        print(f"  [greenhouse] {company}: {matched} matched (of {len(jobs)} open)")
    return out


def parse_lever_slug(slug_or_url: str) -> str:
    s = slug_or_url.strip().rstrip("/")
    if "lever.co" in s:
        parts = [p for p in urlparse(s).path.split("/") if p]
        return parts[0] if parts else s
    return s


def extract_lever(entries: list[dict[str, Any]], filters: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in entries:
        slug = parse_lever_slug(entry["slug"])
        company = entry.get("company") or slug.replace("-", " ").title()
        apply_mode = entry.get("apply", "auto")
        api_url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
        try:
            r = requests.get(api_url, headers=HTTP_HEADERS, timeout=20)
            r.raise_for_status()
            jobs = r.json()
            if not isinstance(jobs, list):
                continue
        except Exception as e:
            print(f"  [lever] skipped {slug}: {e}")
            continue

        matched = 0
        for j in jobs:
            title = j.get("text") or ""
            cats = j.get("categories") or {}
            loc = cats.get("location") or ""
            if not passes_filters(title, loc, filters):
                continue
            sections = [j.get("descriptionPlain") or ""]
            for lst in j.get("lists") or []:
                sections.append(lst.get("text") or "")
                sections.append(html_to_text(lst.get("content") or ""))
            sections.append(j.get("additionalPlain") or "")
            jd = "\n\n".join(s.strip() for s in sections if s and s.strip())
            out.append(
                {
                    "source": "lever",
                    "company": company,
                    "title": title,
                    "location": loc,
                    "url": j.get("hostedUrl") or j.get("applyUrl") or "",
                    "jd": jd,
                    "apply_mode": apply_mode,
                }
            )
            matched += 1
        print(f"  [lever] {company}: {matched} matched (of {len(jobs)} open)")
    return out


def parse_ashby_slug(slug_or_url: str) -> str:
    s = slug_or_url.strip().rstrip("/")
    if "ashbyhq.com" in s:
        parts = [p for p in urlparse(s).path.split("/") if p]
        return parts[0] if parts else s
    return s


def extract_ashby(entries: list[dict[str, Any]], filters: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in entries:
        slug = parse_ashby_slug(entry["slug"])
        company = entry.get("company") or slug.replace("-", " ").title()
        apply_mode = entry.get("apply", "auto")
        api_url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
        try:
            r = requests.get(api_url, headers=HTTP_HEADERS, timeout=20)
            r.raise_for_status()
            jobs = r.json().get("jobs") or []
        except Exception as e:
            print(f"  [ashby] skipped {slug}: {e}")
            continue

        matched = 0
        for j in jobs:
            title = j.get("title") or ""
            loc = j.get("location") or ""
            if not passes_filters(title, loc, filters):
                continue
            jd = j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml") or "")
            out.append(
                {
                    "source": "ashby",
                    "company": company,
                    "title": title,
                    "location": loc,
                    "url": j.get("jobUrl") or j.get("applyUrl") or "",
                    "jd": jd,
                    "apply_mode": apply_mode,
                }
            )
            matched += 1
        print(f"  [ashby] {company}: {matched} matched (of {len(jobs)} open)")
    return out


def workday_url_to_cxs(board_url: str) -> tuple[str, str]:
    parsed = urlparse(board_url.strip().rstrip("/"))
    host = parsed.netloc
    tenant = host.split(".")[0]
    parts = [p for p in parsed.path.split("/") if p]
    if parts and re.match(r"^[a-z]{2}-[A-Z]{2}$", parts[0]):
        site_parts = parts[1:]
    else:
        site_parts = parts
    if not site_parts:
        raise ValueError(f"Could not determine Workday site ID from URL: {board_url}")
    site_id = site_parts[0]
    cxs_base = f"https://{host}/wday/cxs/{tenant}/{site_id}"
    public_prefix = parts[:2] if len(parts) > len(site_parts) else parts[:1]
    public_base = f"https://{host}/{'/'.join(public_prefix)}"
    return cxs_base, public_base


def extract_workday(entries: list[dict[str, Any]], filters: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in entries:
        company = entry.get("company") or "Workday"
        apply_mode = entry.get("apply", "manual")
        max_fetch = int(entry.get("limit", 20))
        search_text = entry.get("search_text", "")
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        try:
            cxs_base, public_base = workday_url_to_cxs(entry["url"])
            postings: list[dict[str, Any]] = []
            offset = 0
            while len(postings) < max_fetch:
                batch_size = min(20, max_fetch - len(postings))
                payload = {
                    "appliedFacets": {},
                    "limit": batch_size,
                    "offset": offset,
                    "searchText": search_text,
                }
                r = requests.post(f"{cxs_base}/jobs", json=payload, headers=headers, timeout=20)
                r.raise_for_status()
                batch = r.json().get("jobPostings") or []
                if not batch:
                    break
                postings.extend(batch)
                if len(batch) < batch_size:
                    break
                offset += batch_size
        except Exception as e:
            print(f"  [workday] skipped {company}: {e}")
            continue

        matched = 0
        for p in postings:
            title = p.get("title") or ""
            loc = p.get("locationsText") or ""
            if not passes_filters(title, loc, filters):
                continue
            ext_path = p.get("externalPath") or ""
            job_url = f"{public_base}{ext_path}" if ext_path else entry["url"]
            jd = ""
            if ext_path:
                try:
                    dr = requests.get(f"{cxs_base}{ext_path}", headers=headers, timeout=15)
                    if dr.ok:
                        info = dr.json().get("jobPostingInfo") or {}
                        jd = html_to_text(info.get("jobDescription") or "")
                        job_url = info.get("externalUrl") or job_url
                except Exception:
                    pass
            out.append(
                {
                    "source": "workday",
                    "company": company,
                    "title": title,
                    "location": loc,
                    "url": job_url,
                    "jd": jd,
                    "apply_mode": apply_mode,
                }
            )
            matched += 1
        print(f"  [workday] {company}: {matched} matched (of {len(postings)} fetched)")
    return out


def extract_bamboohr(entries: list[dict[str, Any]], filters: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in entries:
        sub = entry["subdomain"].strip()
        company = entry.get("company") or sub.replace("-", " ").title()
        apply_mode = entry.get("apply", "auto")
        base = f"https://{sub}.bamboohr.com/careers"
        try:
            r = requests.get(f"{base}/list", headers=HTTP_HEADERS, timeout=20)
            r.raise_for_status()
            jobs = r.json().get("result") or []
        except Exception as e:
            print(f"  [bamboohr] skipped {sub}: {e}")
            continue

        matched = 0
        for j in jobs:
            title = j.get("jobOpeningName") or ""
            loc_obj = j.get("location") or {}
            loc = ", ".join(filter(None, [loc_obj.get("city"), loc_obj.get("state"), loc_obj.get("country")]))
            if not passes_filters(title, loc, filters):
                continue
            jid = j.get("id")
            jd = ""
            if jid:
                try:
                    dr = requests.get(f"{base}/{jid}/detail", headers=HTTP_HEADERS, timeout=15)
                    if dr.ok:
                        jd = html_to_text(
                            ((dr.json().get("result") or {}).get("jobOpening") or {}).get("description") or ""
                        )
                except Exception:
                    pass
            out.append(
                {
                    "source": "bamboohr",
                    "company": company,
                    "title": title,
                    "location": loc,
                    "url": f"{base}/{jid}" if jid else base,
                    "jd": jd,
                    "apply_mode": apply_mode,
                }
            )
            matched += 1
        print(f"  [bamboohr] {company}: {matched} matched (of {len(jobs)} open)")
    return out


def extract_jobspy(cfg: dict[str, Any], filters: dict[str, Any]) -> list[dict[str, Any]]:
    """Search LinkedIn / Naukri / Indeed through python-jobspy. Results are review-only (never auto-applied)."""
    js_cfg = cfg.get("jobspy") or {}
    if not js_cfg.get("enabled"):
        return []
    try:
        from jobspy import scrape_jobs  # type: ignore
    except ImportError:
        _note("  [jobspy] enabled, but python-jobspy is not installed. Run: pip install python-jobspy")
        return []

    sites = js_cfg.get("sites") or ["linkedin", "naukri"]
    terms = list(js_cfg.get("search_terms") or [])
    cities = list(js_cfg.get("locations") or []) or [js_cfg.get("location") or "India"]
    if "india" not in [c.lower() for c in cities]:
        cities.append("India")  # one nationwide pass on top of the named cities
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    first = True
    for term in terms:
        for city in cities:
            if not first:
                time.sleep(float(js_cfg.get("pause_seconds", 3)))
            first = False
            _note(f"  [jobspy] searching '{term}' in {city} ({', '.join(sites)})... this can take up to a minute")
            kwargs = dict(
                site_name=sites,
                search_term=term,
                location=city,
                results_wanted=int(js_cfg.get("results_wanted", 15)),
                hours_old=int(js_cfg.get("hours_old", 72)),
                country_indeed=js_cfg.get("country_indeed", "India"),
            )
            try:
                try:
                    # LinkedIn results carry no description unless asked; scoring needs one.
                    df = scrape_jobs(linkedin_fetch_description=True, **kwargs)
                except TypeError:
                    df = scrape_jobs(**kwargs)
            except Exception as ex:
                msg = str(ex)
                hint = " (the site is rate-limiting; wait a minute and run again)" if "429" in msg else ""
                _note(f"  [jobspy] '{term}' in {city}: {msg[:160]}{hint}")
                continue

            matched = 0
            raw = 0
            for row in df.to_dict(orient="records"):
                title = str(row.get("title") or "")
                loc = str(row.get("location") or "")
                raw += 1
                if any(k.lower() in title.lower() for k in (filters.get("exclude_titles") or []) if k):
                    continue
                url = str(row.get("job_url_direct") or row.get("job_url") or "")
                if not url or url == "nan" or url in seen:
                    continue
                seen.add(url)
                jd = str(row.get("description") or "")
                if jd == "nan":
                    jd = ""
                out.append(
                    {
                        "source": f"jobspy:{row.get('site', 'board')}",
                        "company": str(row.get("company") or ""),
                        "title": title,
                        "location": loc,
                        "url": url,
                        "jd": jd,
                        "apply_mode": "manual",
                    }
                )
                matched += 1
            _note(f"  [jobspy] '{term}' in {city}: {raw} found, {matched} new to review")
    return out


def extract_adzuna(cfg: dict[str, Any], filters: dict[str, Any]) -> list[dict[str, Any]]:
    az_cfg = cfg.get("adzuna") or {}
    if not az_cfg.get("enabled"):
        return []
    app_id = os.environ.get("ADZUNA_APP_ID")
    app_key = os.environ.get("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        _note("  [adzuna] enabled, but ADZUNA_APP_ID / ADZUNA_APP_KEY env vars are missing.")
        return []

    country = az_cfg.get("country", "in")
    rpp = int(az_cfg.get("results_per_query", 15))
    out: list[dict[str, Any]] = []
    for q in az_cfg.get("queries") or []:
        params = {
            "app_id": app_id,
            "app_key": app_key,
            "results_per_page": rpp,
            "what": q.get("what", ""),
            "where": q.get("where", ""),
        }
        try:
            r = requests.get(
                f"https://api.adzuna.com/v1/api/jobs/{country}/search/1",
                params=params,
                headers=HTTP_HEADERS,
                timeout=20,
            )
            r.raise_for_status()
            results = r.json().get("results") or []
        except Exception as e:
            _note(f"  [adzuna] error for {q}: {e}")
            continue

        matched = 0
        for item in results:
            title = item.get("title") or ""
            loc = (item.get("location") or {}).get("display_name") or ""
            if not passes_filters(title, loc, filters):
                continue
            out.append(
                {
                    "source": "adzuna",
                    "company": (item.get("company") or {}).get("display_name") or "",
                    "title": title,
                    "location": loc,
                    "url": item.get("redirect_url") or "",
                    "jd": item.get("description") or "",
                    "apply_mode": "manual",
                }
            )
            matched += 1
        _note(f"  [adzuna] '{q.get('what', '')}': {matched} matched")
    return out


def extract_direct_and_local(cfg: dict[str, Any], root: pathlib.Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in cfg.get("job_urls") or []:
        if isinstance(entry, str):
            url, company, title, apply_mode = entry, "", "", "manual"
        else:
            url = entry["url"]
            company = entry.get("company", "")
            title = entry.get("title", "")
            apply_mode = entry.get("apply", "manual")
        jd = ""
        try:
            jd = fetch_url_text(url)
        except Exception as e:
            print(f"  [direct] could not pre-fetch {url} (will retry during score): {e}")
        out.append(
            {
                "source": "direct",
                "company": company,
                "title": title,
                "location": "",
                "url": url,
                "jd": jd,
                "apply_mode": apply_mode,
            }
        )

    jds_dir = root / "jds"
    if jds_dir.exists():
        for f in sorted(jds_dir.glob("*.txt")):
            out.append(
                {
                    "source": "local_jd",
                    "company": "",
                    "title": f.stem.replace("_", " ").replace("-", " "),
                    "location": "",
                    "url": "",
                    "jd": f.read_text(encoding="utf-8"),
                    "apply_mode": "manual",
                }
            )
    return out


def discover_all(cfg: dict[str, Any], root: pathlib.Path) -> list[dict[str, Any]]:
    filters = cfg.get("filters") or {}
    wl = cfg.get("watchlist") or {}
    jobs: list[dict[str, Any]] = []
    if wl.get("greenhouse"):
        jobs += extract_greenhouse(wl["greenhouse"], filters)
    if wl.get("lever"):
        jobs += extract_lever(wl["lever"], filters)
    if wl.get("ashby"):
        jobs += extract_ashby(wl["ashby"], filters)
    if wl.get("workday"):
        jobs += extract_workday(wl["workday"], filters)
    if wl.get("bamboohr"):
        jobs += extract_bamboohr(wl["bamboohr"], filters)
    jobs += extract_jobspy(cfg, filters)
    jobs += extract_adzuna(cfg, filters)
    jobs += extract_direct_and_local(cfg, root)
    if not (cfg.get("jobspy") or {}).get("enabled") and not (cfg.get("adzuna") or {}).get("enabled") and not any(wl.get(k) for k in ("greenhouse", "lever", "ashby", "workday", "bamboohr")):
        _note("  No job source is switched on. Open the Sources tab, tick 'Search these sites', and click Save.")
    return jobs
