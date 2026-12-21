"""Gemini API client wrapper with round-robin key rotation, TTL cache, and rate-limit queue."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

import httpx
from dotenv import dotenv_values

from syntra.event_log import EventLog
from syntra.security import scrub_secrets_from_text

logger = logging.getLogger("syntra.gemini")

KeyStatus = Literal["available", "cooling_down"]
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_RPM_PER_KEY = 15
DEFAULT_TPM_PER_KEY = 250_000
DEFAULT_RPD_PER_KEY = 500


class RateLimitError(RuntimeError):
    """Raised by a transport when Gemini returns HTTP 429 or a quota/rate-limit error."""

    def __init__(self, message: str, status_code: int = 429) -> None:
        self.status_code = status_code
        super().__init__(message)


class AllKeysExhausted(RuntimeError):
    """Raised when no API key is available or retries are exhausted after rate limits."""

    def __init__(self, message: str, attempts: int, keys_snapshot: list[dict[str, Any]]) -> None:
        self.attempts = attempts
        self.keys_snapshot = keys_snapshot
        super().__init__(message)


def mask_key(raw_key: str) -> str:
    """Return a safe masked representation showing at most the last 4 characters."""
    cleaned = raw_key.strip()
    if len(cleaned) <= 4:
        return "****"
    return f"****{cleaned[-4:]}"


def is_rate_limit_message(text: str) -> bool:
    lowered = text.lower()
    return any(
        token in lowered
        for token in ("429", "quota", "rate limit", "rate_limit", "resource_exhausted", "too many requests")
    )


GEMINI_KEY_NAME_RE = re.compile(r"^GEMINI_(?:API_)?KEY_?\d+$")


def load_gemini_keys(env_files: list[Path] | None = None) -> list[str]:
    """Load GEMINI_KEY_1..N or GEMINI_API_KEY1..N from process env and optional .env files (never logs values)."""
    combined: dict[str, str] = {}
    if env_files is None:
        env_files = [Path(".env.local"), Path(".env")]

    for path in env_files:
        if path.exists():
            values = dotenv_values(path)
            for k, v in values.items():
                if k and v and GEMINI_KEY_NAME_RE.match(k) and k not in combined:
                    combined[k] = v.strip()

    for k, v in os.environ.items():
        if GEMINI_KEY_NAME_RE.match(k) and v.strip():
            combined[k] = v.strip()

    def sort_key(name: str) -> tuple[int, str]:
        match = re.search(r"(\d+)$", name)
        return (int(match.group(1)) if match else 9999, name)

    keys = [combined[name] for name in sorted(combined.keys(), key=sort_key) if combined[name]]
    # Deduplicate preserving order
    deduped: list[str] = []
    for key in keys:
        if key not in deduped:
            deduped.append(key)
    return deduped


@dataclass
class KeyRecord:
    slot: int
    raw_key: str = field(repr=False)
    status: KeyStatus = "available"
    last_used: float | None = None
    cooldown_until: float = 0.0
    consecutive_failures: int = 0
    total_calls: int = 0
    total_rotations: int = 0
    total_tokens_est: int = 0
    recent_timestamps: deque[float] = field(default_factory=deque)

    @property
    def masked_id(self) -> str:
        return mask_key(self.raw_key)

    def to_snapshot(self, now: float) -> dict[str, Any]:
        effective_status: KeyStatus = (
            "cooling_down" if self.cooldown_until > now else "available"
        )
        return {
            "slot": self.slot,
            "masked_id": self.masked_id,
            "status": effective_status,
            "last_used": self.last_used,
            "cooldown_remaining_s": round(max(0.0, self.cooldown_until - now), 2),
            "consecutive_failures": self.consecutive_failures,
            "total_calls": self.total_calls,
            "total_rotations": self.total_rotations,
            "total_tokens_est": self.total_tokens_est,
        }


@dataclass
class CacheEntry:
    value: dict[str, Any]
    expires_at: float


TransportFn = Callable[[str, str, str, dict[str, Any] | None], Awaitable[dict[str, Any]]]


async def default_gemini_transport(
    api_key: str,
    model: str,
    prompt: str,
    system_instruction: str | None = None,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Real HTTP call to Google Gemini generateContent endpoint."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2},
    }
    if system_instruction:
        body["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    if extra and extra.get("response_mime_type"):
        body["generationConfig"]["responseMimeType"] = extra["response_mime_type"]

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, headers={"x-goog-api-key": api_key}, json=body)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Gemini transport error: {scrub_secrets_from_text(str(exc))}") from None

    if resp.status_code in (429, 500, 502, 503, 504) or is_rate_limit_message(resp.text):
        raise RateLimitError(f"Gemini transient/rate-limit error (status={resp.status_code})", status_code=resp.status_code)
    if resp.status_code >= 400:
        raise RuntimeError(f"Gemini API error (status={resp.status_code})")
    data = resp.json()
    text = ""
    candidates = data.get("candidates") or []
    if candidates:
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts)
    usage = data.get("usageMetadata") or {}
    return {
        "text": text,
        "usage": {
            "prompt_tokens": int(usage.get("promptTokenCount", max(1, len(prompt) // 4))),
            "completion_tokens": int(usage.get("candidatesTokenCount", max(1, len(text) // 4))),
        },
        "model": model,
    }


class GeminiClient:
    """Client-side rotating, caching, rate-limited wrapper around Gemini calls."""

    def __init__(
        self,
        keys: list[str] | None = None,
        *,
        model: str | None = None,
        event_log: EventLog | None = None,
        rpm_per_key: int = DEFAULT_RPM_PER_KEY,
        tpm_per_key: int = DEFAULT_TPM_PER_KEY,
        rpd_per_key: int = DEFAULT_RPD_PER_KEY,
        base_backoff_s: float = 2.0,
        max_backoff_s: float = 60.0,
        max_retries: int | None = None,
        cache_ttl_s: float = 300.0,
        transport: TransportFn | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        resolved_keys = keys if keys is not None else load_gemini_keys()
        if not resolved_keys:
            raise ValueError(
                "No Gemini API keys configured. Set GEMINI_KEY_1..GEMINI_KEY_N in .env.local or env."
            )

        self.model = model or os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
        self.event_log = event_log
        self.rpm_per_key = rpm_per_key
        self.tpm_per_key = tpm_per_key
        self.rpd_per_key = rpd_per_key
        self.base_backoff_s = base_backoff_s
        self.max_backoff_s = max_backoff_s
        self.max_retries = max_retries if max_retries is not None else max(3, len(resolved_keys) * 2)
        self.cache_ttl_s = cache_ttl_s
        self._transport = transport or self._default_transport_adapter
        self._clock = clock
        self._sleep = sleep_fn
        self._lock = asyncio.Lock()
        self._cursor = 0
        self._cache: dict[str, CacheEntry] = {}
        self.cache_hits = 0
        self.cache_misses = 0
        self._keys: list[KeyRecord] = [
            KeyRecord(slot=i + 1, raw_key=k) for i, k in enumerate(resolved_keys)
        ]

    @staticmethod
    async def _default_transport_adapter(
        api_key: str,
        model: str,
        prompt: str,
        meta: dict[str, Any] | None,
    ) -> dict[str, Any]:
        sys_inst = meta.get("system_instruction") if meta else None
        return await default_gemini_transport(api_key, model, prompt, sys_inst, extra=meta)

    def _cache_key(self, prompt: str, system_instruction: str | None, agent: str | None) -> str:
        payload = json.dumps(
            {
                "model": self.model,
                "prompt": prompt,
                "system_instruction": system_instruction or "",
                "agent": agent or "",
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _refresh_statuses(self, now: float) -> None:
        for rec in self._keys:
            if rec.status == "cooling_down" and rec.cooldown_until <= now:
                rec.status = "available"
            # Prune timestamps older than 60 seconds for RPM tracking
            while rec.recent_timestamps and (now - rec.recent_timestamps[0]) >= 60.0:
                rec.recent_timestamps.popleft()

    def _pick_next_key(self, now: float) -> KeyRecord | None:
        self._refresh_statuses(now)
        total = len(self._keys)
        for offset in range(total):
            idx = (self._cursor + offset) % total
            candidate = self._keys[idx]
            if candidate.status == "available" and len(candidate.recent_timestamps) < self.rpm_per_key:
                self._cursor = (idx + 1) % total
                return candidate
        return None

    def _mark_rate_limited(self, rec: KeyRecord, now: float) -> float:
        rec.consecutive_failures += 1
        rec.total_rotations += 1
        rec.status = "cooling_down"
        backoff = min(self.max_backoff_s, self.base_backoff_s * (2 ** (rec.consecutive_failures - 1)))
        rec.cooldown_until = now + backoff
        return backoff

    def _log_event(
        self,
        *,
        run_id: str | None,
        event_type: str,
        message: str,
        agent: str | None,
        data: dict[str, Any] | None = None,
    ) -> None:
        if self.event_log is not None and run_id is not None:
            self.event_log.append(
                run_id=run_id,
                event_type=event_type,  # type: ignore[arg-type]
                agent=agent,
                message=message,
                data=data or {},
            )

    def status_snapshot(self) -> dict[str, Any]:
        """Safe status snapshot exposing only masked key IDs (last 4 chars)."""
        now = self._clock()
        self._refresh_statuses(now)
        return {
            "model": self.model,
            "limits_per_key": {
                "rpm": self.rpm_per_key,
                "tpm": self.tpm_per_key,
                "rpd": self.rpd_per_key,
            },
            "cache": {
                "hits": self.cache_hits,
                "misses": self.cache_misses,
                "entries": len(self._cache),
                "ttl_s": self.cache_ttl_s,
            },
            "keys": [k.to_snapshot(now) for k in self._keys],
        }

    async def generate(
        self,
        prompt: str,
        *,
        system_instruction: str | None = None,
        run_id: str | None = None,
        agent: str | None = None,
        use_cache: bool = True,
        response_mime_type: str | None = None,
    ) -> dict[str, Any]:
        key_hash = self._cache_key(prompt, system_instruction, agent)
        now = self._clock()

        if use_cache:
            entry = self._cache.get(key_hash)
            if entry and entry.expires_at > now:
                self.cache_hits += 1
                self._log_event(
                    run_id=run_id,
                    event_type="model_cache_hit",
                    agent=agent,
                    message=f"Cache hit for {agent or 'client'} request",
                    data={"cache_key": key_hash[:10]},
                )
                return {**entry.value, "cached": True}
            self.cache_misses += 1

        meta: dict[str, Any] = {}
        if system_instruction:
            meta["system_instruction"] = system_instruction
        if response_mime_type:
            meta["response_mime_type"] = response_mime_type

        attempts = 0
        last_error: str = ""
        while attempts < self.max_retries:
            async with self._lock:
                now = self._clock()
                rec = self._pick_next_key(now)
                if rec is None:
                    # Wait briefly if a key is just over the per-minute window; otherwise exhaust
                    soonest_cooldown = min((k.cooldown_until for k in self._keys), default=now)
                    if all(k.cooldown_until > now for k in self._keys):
                        snap = [k.to_snapshot(now) for k in self._keys]
                        self._log_event(
                            run_id=run_id,
                            event_type="keys_exhausted",
                            agent=agent,
                            message="All Gemini keys are cooling down",
                            data={"attempts": attempts, "keys": snap},
                        )
                        raise AllKeysExhausted(
                            f"All {len(self._keys)} Gemini keys exhausted after {attempts} attempts.",
                            attempts=attempts,
                            keys_snapshot=snap,
                        )
                    wait_s = max(0.05, soonest_cooldown - now)
                else:
                    wait_s = 0.0
                    rec.last_used = now
                    rec.recent_timestamps.append(now)

            if rec is None:
                await self._sleep(wait_s)
                continue

            attempts += 1
            self._log_event(
                run_id=run_id,
                event_type="model_call",
                agent=agent,
                message=f"Calling {self.model} using key {rec.masked_id} (attempt {attempts})",
                data={"slot": rec.slot, "masked_id": rec.masked_id, "attempt": attempts, "model": self.model},
            )

            try:
                result = await self._transport(rec.raw_key, self.model, prompt, meta)
                usage = result.get("usage") or {
                    "prompt_tokens": max(1, len(prompt) // 4),
                    "completion_tokens": max(1, len(str(result.get("text", ""))) // 4),
                }
                total_tokens = int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))
                rec.consecutive_failures = 0
                rec.total_calls += 1
                rec.total_tokens_est += total_tokens

                payload = {
                    "text": result.get("text", ""),
                    "usage": usage,
                    "model": result.get("model", self.model),
                    "masked_key": rec.masked_id,
                    "cached": False,
                }
                if use_cache:
                    self._cache[key_hash] = CacheEntry(value=payload, expires_at=self._clock() + self.cache_ttl_s)
                return payload
            except Exception as exc:
                err_text = scrub_secrets_from_text(str(exc))
                for k in self._keys:
                    if k.raw_key:
                        err_text = err_text.replace(k.raw_key, "[REDACTED]")
                last_error = err_text
                if isinstance(exc, RateLimitError) or is_rate_limit_message(err_text):
                    backoff = self._mark_rate_limited(rec, self._clock())
                    logger.warning(
                        json.dumps(
                            {
                                "event": "gemini_key_rotated",
                                "masked_id": rec.masked_id,
                                "slot": rec.slot,
                                "backoff_s": backoff,
                                "consecutive_failures": rec.consecutive_failures,
                                "attempt": attempts,
                            }
                        )
                    )
                    self._log_event(
                        run_id=run_id,
                        event_type="key_rotation",
                        agent=agent,
                        message=f"Key {rec.masked_id} rate-limited; cooling down {backoff:.1f}s and rotating",
                        data={
                            "masked_id": rec.masked_id,
                            "slot": rec.slot,
                            "backoff_s": backoff,
                            "consecutive_failures": rec.consecutive_failures,
                        },
                    )
                    self._log_event(
                        run_id=run_id,
                        event_type="model_retry",
                        agent=agent,
                        message=f"Retrying request after rate limit (attempt {attempts}/{self.max_retries})",
                        data={"attempt": attempts, "max_retries": self.max_retries},
                    )
                    continue
                if err_text != str(exc):
                    raise RuntimeError(err_text) from None
                raise

        snap = [k.to_snapshot(self._clock()) for k in self._keys]
        self._log_event(
            run_id=run_id,
            event_type="keys_exhausted",
            agent=agent,
            message=f"Retries exhausted across Gemini keys: {last_error}",
            data={"attempts": attempts, "keys": snap},
        )
        raise AllKeysExhausted(
            f"All Gemini keys exhausted after {attempts} attempts (last error: {last_error}).",
            attempts=attempts,
            keys_snapshot=snap,
        )
