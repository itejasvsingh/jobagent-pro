"""Configuration, .env read/write, and master resume (YAML + plain-text) helpers."""
from __future__ import annotations

import os
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent



def ensure_local_files(root: pathlib.Path | None = None) -> None:
    """Auto-copy committed *.example.* templates to gitignored local files on first run."""
    base = root or ROOT
    pairs = [
        ("config.example.yaml", "config.yaml"),
        ("master_resume.example.yaml", "master_resume.yaml"),
        ("resume.example.txt", "resume.txt"),
    ]
    for src_name, dst_name in pairs:
        src = base / src_name
        dst = base / dst_name
        if src.exists() and not dst.exists():
            dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")


def load_dotenv(env_path: pathlib.Path | None = None) -> None:
    """Zero-dependency .env loader (does not overwrite existing shell exports)."""
    path = env_path or (ROOT / ".env")
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def save_env_var(key: str, value: str, env_path: pathlib.Path | None = None) -> pathlib.Path:
    """Safely upsert an environment variable into `.env` and update os.environ live."""
    key = key.strip()
    value = value.strip()
    if not key:
        raise ValueError("Environment variable name cannot be empty.")
    path = env_path or (ROOT / ".env")
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    replaced = False
    new_lines: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k == key:
                new_lines.append(f"{key}={value}")
                replaced = True
                continue
        new_lines.append(raw)
    if not replaced:
        new_lines.append(f"{key}={value}")
    path.write_text("\n".join(new_lines).strip() + "\n", encoding="utf-8")
    if value:
        os.environ[key] = value
    return path


def mask_secret(val: str | None) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}...{s[-4:]}"


def load_config(config_path: pathlib.Path | None = None) -> dict[str, Any]:
    import yaml

    ensure_local_files(config_path.parent if config_path else ROOT)
    load_dotenv()
    path = config_path or (ROOT / "config.yaml")
    if not path.exists():
        sys.exit(f"Missing {path}. Ensure config.yaml is in the project root.")
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(cfg, dict):
        sys.exit("config.yaml must parse to a YAML mapping.")
    return cfg


def save_config(cfg: dict[str, Any], config_path: pathlib.Path | None = None) -> pathlib.Path:
    import yaml

    path = config_path or (ROOT / "config.yaml")
    dumped = yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True, width=100)
    path.write_text(dumped, encoding="utf-8")
    return path


def load_master_resume(path: pathlib.Path | None = None, allow_placeholder: bool = False) -> dict[str, Any] | None:
    """Load structured master_resume.yaml if populated."""
    import yaml

    ensure_local_files(path.parent if path else ROOT)

    p = path or (ROOT / "master_resume.yaml")
    if not p.exists():
        return None
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        return None
    if data.get("template_placeholder") and not allow_placeholder:
        return None
    return data


def save_master_resume(data: dict[str, Any], path: pathlib.Path | None = None) -> pathlib.Path:
    import yaml

    p = path or (ROOT / "master_resume.yaml")
    clean = dict(data)
    clean["template_placeholder"] = False
    dumped = yaml.safe_dump(clean, sort_keys=False, allow_unicode=True, width=100)
    p.write_text(dumped, encoding="utf-8")
    return p


def master_resume_to_text(master: dict[str, Any]) -> str:
    """Render structured master_resume.yaml into clean ATS-friendly plain text."""
    lines: list[str] = []
    basics = master.get("basics") or {}
    name = (basics.get("name") or "").strip()
    if name:
        lines.append(name.upper())
    headline = (basics.get("headline") or "").strip()
    if headline:
        lines.append(headline)
    contact_parts = [
        (basics.get(k) or "").strip()
        for k in ("location", "phone", "email", "linkedin", "portfolio")
    ]
    contact_line = " | ".join(p for p in contact_parts if p)
    if contact_line:
        lines.append(contact_line)

    summary = (master.get("summary") or "").strip()
    if summary:
        lines.extend(["", "SUMMARY", summary])

    edu = master.get("education") or []
    if edu:
        lines.extend(["", "EDUCATION"])
        for e in edu:
            head = " | ".join(
                p for p in [(e.get("degree") or "").strip(), (e.get("institution") or "").strip(), (e.get("dates") or "").strip()] if p
            )
            if head:
                lines.append(head)
            if (e.get("details") or "").strip():
                lines.append(f"  {e['details'].strip()}")

    exp = master.get("experience") or []
    if exp:
        lines.extend(["", "EXPERIENCE"])
        for x in exp:
            head = " | ".join(
                p for p in [
                    (x.get("role") or "").strip(),
                    (x.get("company") or "").strip(),
                    (x.get("location") or "").strip(),
                    (x.get("dates") or "").strip(),
                ] if p
            )
            if head:
                lines.append(head)
            for b in x.get("bullets") or []:
                if str(b).strip():
                    lines.append(f"- {str(b).strip()}")

    for key, heading in (("positions", "POSITIONS OF RESPONSIBILITY"),):
        items = master.get(key) or []
        if items:
            lines.extend(["", heading])
            for it in items:
                head = " | ".join(p for p in [(it.get("title") or "").strip(), (it.get("org") or "").strip(), (it.get("dates") or "").strip()] if p)
                if head:
                    lines.append(head)
                for b in it.get("bullets") or []:
                    if str(b).strip():
                        lines.append(f"- {str(b).strip()}")
    achs = [str(a).strip() for a in (master.get("achievements") or []) if str(a).strip()]
    if achs:
        lines.extend(["", "ACHIEVEMENTS"] + [f"- {a}" for a in achs])

    projs = master.get("projects") or []
    if projs:
        lines.extend(["", "PROJECTS"])
        for pr in projs:
            head = " | ".join(
                p for p in [(pr.get("title") or "").strip(), (pr.get("org") or "").strip(), (pr.get("dates") or "").strip()] if p
            )
            if head:
                lines.append(head)
            for b in pr.get("bullets") or []:
                if str(b).strip():
                    lines.append(f"- {str(b).strip()}")

    skills = master.get("skills") or {}
    if skills:
        lines.extend(["", "SKILLS & CERTIFICATIONS"])
        if isinstance(skills, dict):
            for cat, items in skills.items():
                joined = ", ".join(str(i).strip() for i in (items or []) if str(i).strip())
                if joined:
                    lines.append(f"- {cat}: {joined}")
        elif isinstance(skills, list):
            lines.append(", ".join(str(i).strip() for i in skills if str(i).strip()))

    return "\n".join(lines).strip()


def load_resume() -> str:
    """Return resume text from master_resume.yaml (preferred) or resume.txt fallback."""
    master = load_master_resume()
    if master:
        text = master_resume_to_text(master)
        if text:
            return text

    path = ROOT / "resume.txt"
    text = path.read_text(encoding="utf-8").strip() if path.exists() else ""
    if not text or text.startswith("[OPTIONAL PLAIN-TEXT FALLBACK") or text.startswith("[REPLACE THIS TEMPLATE"):
        sys.exit(
            "No resume content found.\n"
            "Open the Web UI (`./start_mac.command` or `python agent.py ui --open`) and save your resume in the Resume tab."
        )
    return text
