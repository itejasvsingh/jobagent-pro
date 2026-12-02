"""LLM-agnostic OpenAI-compatible client with rate-limit cooldowns, retries & token logging."""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from typing import Any, Callable

from .db import JobDB


class LLMClient:
    def __init__(
        self,
        cfg: dict[str, Any],
        db: JobDB | None = None,
        clock: Callable[[], float] | None = None,
        sleeper: Callable[[float], None] | None = None,
        client_override: Any | None = None,
    ):
        llm_cfg = cfg.get("llm") or {}
        self.base_url: str | None = llm_cfg.get("base_url")
        self.model: str = llm_cfg.get("model", "gemini-2.5-flash")
        self.tailor_model: str = (llm_cfg.get("tailor_model") or "").strip() or self.model
        self.api_key_env: str = llm_cfg.get("api_key_env", "GEMINI_API_KEY")
        self.cooldown_seconds: float = max(0.0, min(60.0, float(llm_cfg.get("cooldown_seconds", 3) or 0)))
        self.max_retries: int = max(1, int(llm_cfg.get("max_retries", 3) or 3))
        self.is_local = bool(
            self.base_url and ("localhost" in self.base_url or "127.0.0.1" in self.base_url)
        )
        self.api_key = os.environ.get(self.api_key_env) or ("ollama" if self.is_local else "")
        self.db = db
        self._client = client_override
        self._clock = clock or time.monotonic
        self._sleep = sleeper or time.sleep
        self._last_call_ts: float | None = None
        self._lock = threading.Lock()

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.api_key and not self.is_local:
            sys.exit(
                f"Missing API key: environment variable `{self.api_key_env}` is not set.\n"
                f"Run: export {self.api_key_env}='your-key-here'  (or add it to .env, or switch to Ollama in config.yaml)."
            )
        from openai import OpenAI  # lazy import so offline commands/tests never require openai

        self._client = OpenAI(base_url=self.base_url, api_key=self.api_key)
        return self._client

    def _enforce_cooldown(self) -> None:
        """Sleep remaining cooldown window between consecutive LLM calls (thread-safe)."""
        if self.cooldown_seconds <= 0:
            return
        with self._lock:
            now = self._clock()
            if self._last_call_ts is not None:
                elapsed = now - self._last_call_ts
                remaining = self.cooldown_seconds - elapsed
                if remaining > 0:
                    self._sleep(remaining)
            self._last_call_ts = self._clock()

    def ask_text(
        self,
        system: str,
        payload: str | dict[str, Any] | list[Any],
        max_tokens: int = 2500,
        model: str | None = None,
        temperature: float = 0.2,
        task: str = "general",
    ) -> str:
        client = self._get_client()
        chosen_model = model or self.model
        user_msg = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        last_err: Exception | None = None

        for attempt in range(self.max_retries):
            try:
                self._enforce_cooldown()
                resp = client.chat.completions.create(
                    model=chosen_model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user_msg},
                    ],
                )
                usage = getattr(resp, "usage", None)
                if self.db and usage:
                    self.db.log_usage(
                        chosen_model,
                        task,
                        getattr(usage, "prompt_tokens", 0) or 0,
                        getattr(usage, "completion_tokens", 0) or 0,
                    )
                return (resp.choices[0].message.content or "").strip()
            except Exception as e:
                last_err = e
                if attempt < self.max_retries - 1:
                    # Back off longer if rate-limited (HTTP 429)
                    backoff = (2 ** attempt) * (3 if "429" in str(e) or "rate" in str(e).lower() else 1)
                    self._sleep(backoff)
        raise RuntimeError(f"LLM request failed after {self.max_retries} attempt(s): {last_err}")

    def ask_json(
        self,
        system: str,
        payload: str | dict[str, Any] | list[Any],
        max_tokens: int = 2500,
        model: str | None = None,
        task: str = "json",
    ) -> Any:
        text = self.ask_text(
            system=system + "\nReply with valid JSON only. Do not include markdown fences or prose.",
            payload=payload,
            max_tokens=max_tokens,
            model=model,
            temperature=0.1,
            task=task,
        )
        # Strip accidental <think>...</think> blocks from local reasoning models (e.g., qwen3)
        cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        m = re.search(r"[\[{].*[\]}]", cleaned, re.S)
        if not m:
            raise ValueError(f"Model did not return valid JSON:\n{cleaned[:400]}")
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON from model ({e}):\n{m.group(0)[:400]}") from e
