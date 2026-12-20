"""Unit & integration tests for Stage 3: GeminiClient key rotation, cache, backoff, and event logging."""

from __future__ import annotations

import pytest

from syntra.event_log import EventLog
from syntra.gemini_client import AllKeysExhausted, GeminiClient, RateLimitError, mask_key


def test_mask_key_never_exposes_full_secret():
    assert mask_key("AIzaSyFakeSecret1234567890") == "****7890"
    assert mask_key("ab") == "****"


async def test_429_triggers_rotation_and_logs_events():
    log = EventLog()
    calls: list[str] = []

    async def mock_transport(api_key: str, model: str, prompt: str, meta):
        calls.append(mask_key(api_key))
        if api_key.endswith("1111"):
            raise RateLimitError("HTTP 429 quota exceeded")
        return {"text": "ok-from-key-2", "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

    now = [100.0]
    client = GeminiClient(
        keys=["fake_key_1111", "fake_key_2222"],
        model="gemini-3.5-flash-lite",
        event_log=log,
        base_backoff_s=2.0,
        transport=mock_transport,
        clock=lambda: now[0],
    )
    res = await client.generate("hello", run_id="run_rot", agent="planner")
    assert res["text"] == "ok-from-key-2"
    assert res["masked_key"] == "****2222"
    assert calls == ["****1111", "****2222"]

    events = [e.event_type for e in log.get_by_run("run_rot")]
    assert "model_call" in events
    assert "key_rotation" in events
    assert "model_retry" in events

    snap = client.status_snapshot()
    assert snap["keys"][0]["masked_id"] == "****1111"
    assert snap["keys"][0]["status"] == "cooling_down"
    assert snap["keys"][1]["status"] == "available"


async def test_all_keys_exhausted_raises_typed_error():
    log = EventLog()

    async def always_429(api_key: str, model: str, prompt: str, meta):
        raise RateLimitError("429 RESOURCE_EXHAUSTED")

    now = [0.0]
    client = GeminiClient(
        keys=["fake_aaaa", "fake_bbbb"],
        event_log=log,
        max_retries=4,
        transport=always_429,
        clock=lambda: now[0],
    )
    with pytest.raises(AllKeysExhausted) as exc:
        await client.generate("test", run_id="run_exh", agent="researcher")
    assert exc.value.attempts == 2
    assert any(e.event_type == "keys_exhausted" for e in log.get_by_run("run_exh"))


async def test_cache_hit_skips_transport():
    log = EventLog()
    count = [0]

    async def mock_transport(api_key: str, model: str, prompt: str, meta):
        count[0] += 1
        return {"text": f"reply-{count[0]}", "usage": {"prompt_tokens": 8, "completion_tokens": 4}}

    now = [10.0]
    client = GeminiClient(
        keys=["fake_cccc"],
        event_log=log,
        cache_ttl_s=60.0,
        transport=mock_transport,
        clock=lambda: now[0],
    )
    r1 = await client.generate("same prompt", run_id="r_cache", agent="planner")
    r2 = await client.generate("same prompt", run_id="r_cache", agent="planner")
    assert r1["cached"] is False
    assert r2["cached"] is True
    assert r1["text"] == r2["text"] == "reply-1"
    assert count[0] == 1
    assert any(e.event_type == "model_cache_hit" for e in log.get_by_run("r_cache"))


async def test_exponential_backoff_increases_on_repeated_failures():
    now = [0.0]

    async def always_429(api_key: str, model: str, prompt: str, meta):
        raise RateLimitError("rate limit")

    client = GeminiClient(
        keys=["fake_dddd"],
        base_backoff_s=2.0,
        max_backoff_s=32.0,
        transport=always_429,
        clock=lambda: now[0],
    )
    with pytest.raises(AllKeysExhausted):
        await client.generate("t1")
    first_cooldown = client.status_snapshot()["keys"][0]["cooldown_remaining_s"]
    assert first_cooldown == 2.0

    now[0] = 3.0  # cooldown expired
    with pytest.raises(AllKeysExhausted):
        await client.generate("t2")
    second_cooldown = client.status_snapshot()["keys"][0]["cooldown_remaining_s"]
    assert second_cooldown == 4.0

    now[0] = 8.0
    with pytest.raises(AllKeysExhausted):
        await client.generate("t3")
    third_cooldown = client.status_snapshot()["keys"][0]["cooldown_remaining_s"]
    assert third_cooldown == 8.0
