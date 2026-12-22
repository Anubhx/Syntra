"""SearchTool: Gemini native Google Search grounding (primary) with Tavily fallback."""

from __future__ import annotations

import os
from functools import partial
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

import httpx
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field

from syntra.event_log import EventLog
from syntra.gemini_client import DEFAULT_MODEL, load_gemini_keys
from syntra.security import scrub_secrets_from_text

SearchSource = Literal["gemini_grounding", "tavily"]


class SearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1)
    url: str = Field(..., min_length=1)
    snippet: str = ""
    source: SearchSource


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    results: list[SearchResult] = Field(default_factory=list)
    grounded: bool = False
    source_used: SearchSource | None = None
    fallback_reason: str | None = None


def load_tavily_key(env_files: list[Path] | None = None) -> str | None:
    """Load TAVILY_API_KEY from .env.local, .env, or process env (never logs values)."""
    if env_files is None:
        env_files = [Path(".env.local"), Path(".env")]
    for path in env_files:
        if path.exists():
            vals = dotenv_values(path)
            raw = vals.get("TAVILY_API_KEY")
            if raw and raw.strip():
                return raw.strip()
    env_val = os.getenv("TAVILY_API_KEY")
    return env_val.strip() if env_val and env_val.strip() else None


# Where single openings are published, for a second, narrower search.
JOB_SITES = [
    "boards.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com", "apply.workable.com", "jobs.smartrecruiters.com",
    "wellfound.com", "linkedin.com/jobs", "internshala.com", "cutshort.io", "instahyre.com", "hirist.tech", "foundit.in",
]

GroundingFn = Callable[[str], Awaitable[list[dict[str, Any]]]]
TavilyFn = Callable[[str], Awaitable[list[dict[str, Any]]]]


async def default_gemini_grounding(query: str, *, model: str | None = None) -> list[dict[str, Any]]:
    """Attempt Gemini native Google Search grounding via generateContent tools."""
    keys = load_gemini_keys()
    if not keys:
        raise RuntimeError("No Gemini API keys configured for grounding.")
    chosen_model = model or os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{chosen_model}:generateContent"
    body = {
        "contents": [{"role": "user", "parts": [{"text": query}]}],
        "tools": [{"google_search": {}}],
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, headers={"x-goog-api-key": keys[0]}, json=body)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Gemini grounding transport error: {scrub_secrets_from_text(str(exc))}") from None
    if resp.status_code != 200:
        raise RuntimeError(f"Gemini grounding returned HTTP {resp.status_code}")
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        return []
    gm = candidates[0].get("groundingMetadata") or {}
    chunks = gm.get("groundingChunks") or []
    results: list[dict[str, Any]] = []
    for ch in chunks:
        web = ch.get("web") or {}
        uri = web.get("uri") or ""
        title = web.get("title") or uri
        if uri:
            results.append({"title": title, "url": uri, "snippet": "", "source": "gemini_grounding"})
    return results


async def default_tavily_search(query: str, *, api_key: str | None = None, recent: bool = False, sites: list[str] | None = None) -> list[dict[str, Any]]:
    """Fallback search via Tavily's REST API."""
    key = api_key or load_tavily_key()
    if not key:
        raise RuntimeError("TAVILY_API_KEY not configured.")
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://api.tavily.com/search",
            json={
                "api_key": key,
                "query": query,
                "search_depth": "basic",
                "max_results": 15 if recent else 8,
                **({"time_range": "month"} if recent else {}),
                **({"include_domains": sites} if sites else {}),
            },
        )
    if resp.status_code != 200:
        raise RuntimeError(f"Tavily search returned HTTP {resp.status_code}")
    data = resp.json()
    out: list[dict[str, Any]] = []
    for item in data.get("results") or []:
        url = item.get("url") or ""
        title = item.get("title") or url
        snippet = item.get("content") or ""
        if url:
            out.append({"title": title, "url": url, "snippet": snippet, "source": "tavily"})
    return out


class SearchTool:
    """Unified search abstraction: tries Gemini grounding first, falls back to Tavily."""

    def __init__(
        self,
        *,
        event_log: EventLog | None = None,
        grounding_fn: GroundingFn | None = None,
        tavily_fn: TavilyFn | None = None,
    ) -> None:
        self.event_log = event_log
        self._grounding_fn = grounding_fn or default_gemini_grounding
        self._tavily_fn = tavily_fn or default_tavily_search

    def _log(self, run_id: str | None, event_type: str, message: str, data: dict[str, Any]) -> None:
        if self.event_log is not None and run_id is not None:
            self.event_log.append(
                run_id=run_id,
                event_type=event_type,  # type: ignore[arg-type]
                agent="researcher",
                message=message,
                data=data,
            )

    async def search(self, query: str, *, run_id: str | None = None, recent: bool = False, sites: list[str] | None = None) -> SearchResponse:
        """`recent` asks for pages from the last month, for things that go out of date such as job openings."""
        self._log(
            run_id,
            "search_query",
            f"Searching: {query}",
            {"query": query},
        )

        fallback_reason: str | None = None
        # 1. Primary: Gemini native Google Search grounding
        try:
            raw_primary = await self._grounding_fn(query)
            validated = [
                SearchResult(
                    title=r["title"],
                    url=r["url"],
                    snippet=r.get("snippet", ""),
                    source="gemini_grounding",
                )
                for r in raw_primary
                if r.get("url") and r.get("title")
            ]
            if validated:
                self._log(
                    run_id,
                    "search_raw_results",
                    f"Received {len(validated)} raw results from gemini_grounding",
                    {"source": "gemini_grounding", "count": len(validated), "results": [v.model_dump() for v in validated]},
                )
                return SearchResponse(query=query, results=validated, grounded=True, source_used="gemini_grounding")
            fallback_reason = "gemini_grounding returned zero results"
        except Exception as exc:
            fallback_reason = f"gemini_grounding error: {scrub_secrets_from_text(str(exc))}"

        # Log explicit fallback before invoking Tavily
        self._log(
            run_id,
            "search_fallback_triggered",
            f"Primary search failed ({fallback_reason}); falling back to tavily",
            {"primary": "gemini_grounding", "fallback": "tavily", "reason": fallback_reason},
        )

        # 2. Fallback: Tavily API
        try:
            tavily = partial(self._tavily_fn, recent=recent, sites=sites) if (recent or sites) and self._tavily_fn is default_tavily_search else self._tavily_fn
            raw_fallback = await tavily(query)
            validated_fb = [
                SearchResult(
                    title=r["title"],
                    url=r["url"],
                    snippet=r.get("snippet", ""),
                    source="tavily",
                )
                for r in raw_fallback
                if r.get("url") and r.get("title")
            ]
            if validated_fb:
                self._log(
                    run_id,
                    "search_raw_results",
                    f"Received {len(validated_fb)} raw results from tavily",
                    {"source": "tavily", "count": len(validated_fb), "results": [v.model_dump() for v in validated_fb]},
                )
                return SearchResponse(
                    query=query,
                    results=validated_fb,
                    grounded=True,
                    source_used="tavily",
                    fallback_reason=fallback_reason,
                )
            fallback_reason = f"{fallback_reason}; tavily returned zero results"
        except Exception as exc:
            fallback_reason = f"{fallback_reason}; tavily error: {scrub_secrets_from_text(str(exc))}"

        # 3. Last resort: honest ungrounded degradation
        self._log(
            run_id,
            "search_raw_results",
            "No grounded search results available from either backend",
            {"source": None, "count": 0, "grounded": False, "reason": fallback_reason},
        )
        return SearchResponse(
            query=query,
            results=[],
            grounded=False,
            source_used=None,
            fallback_reason=fallback_reason,
        )
