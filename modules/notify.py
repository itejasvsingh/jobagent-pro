"""Optional webhook alerts (Discord / Slack / generic JSON) for new top matches."""
from __future__ import annotations

import os
from typing import Any

import requests

from .db import JobDB


def send_notifications(cfg: dict[str, Any], db: JobDB) -> int:
    ncfg = cfg.get("notifications") or {}
    if not ncfg.get("enabled"):
        return 0
    webhook = os.environ.get(ncfg.get("webhook_env", "NOTIFY_WEBHOOK_URL"), "").strip()
    if not webhook:
        print("  [notify] enabled in config.yaml, but webhook env var is empty.")
        return 0

    min_score = int((cfg.get("scoring") or {}).get("min_score", 4))
    matches = db.get_unnotified_matches(min_score)
    if not matches:
        return 0

    lines = [f"**JobAgent Pro — {len(matches)} new {min_score}+/5 match(es)**"]
    for j in matches[:15]:
        ats_lbl = f" | ATS {j['ats_score']}%" if j.get("ats_score") is not None else ""
        lines.append(
            f"- **{j['score']}/5{ats_lbl}** #{j['id']} {j['title']} @ {j['company']} ({j['location'] or 'India'})\n"
            f"  {j['reason']}\n  {j['url']}"
        )
    message = "\n".join(lines)[:1950]

    provider = (ncfg.get("provider") or "discord").lower()
    payload = {"content": message} if provider == "discord" else {"text": message}

    try:
        r = requests.post(webhook, json=payload, timeout=15)
        r.raise_for_status()
        db.mark_notified([int(j["id"]) for j in matches])
        print(f"  [notify] sent alert for {len(matches)} match(es).")
        return len(matches)
    except Exception as e:
        print(f"  [notify] webhook failed: {e}")
        return 0
