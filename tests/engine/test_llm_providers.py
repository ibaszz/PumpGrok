"""P2-5: provider seam (Grok default, OpenAI-compatible, Ollama, Anthropic), per-agent models,
per-call token and latency tracking. Every response comes from httpx.MockTransport: no network.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from pumpgrok.config.sections.core import LLM_AGENT_NAMES
from pumpgrok.config.settings import GrokSettings
from pumpgrok.core.budget import CallBudget
from pumpgrok.core.llm import GrokOps, provider_for
from pumpgrok.core.ratelimit import RateLimiter
from pumpgrok.engine.agents import AuditorAgent, CheckerAgent, NarrativeAgent, TimingAgent
from pumpgrok.engine.models import Token
from pumpgrok.replay.rng import make_rng

KEY = "test-key-not-real"  # pragma: allowlist secret: test placeholder
NARRATIVE = {
    "trend_fit": 1.0,
    "virality": 1.0,
    "community_signals": 1.0,
    "launch_timing": 1.0,
    "reasoning": "ok",
}


class StepClock:
    """Monotonic time advances 0.25 s per read, so one call measures 0.25 s."""

    def __init__(self) -> None:
        self._t = 100.0

    def now(self) -> float:
        return 1_767_225_600.0

    def monotonic(self) -> float:
        self._t += 0.25
        return self._t

    def utc_iso(self) -> str:
        return "2026-01-01T00:00:00.000000Z"

    async def sleep(self, seconds: float) -> None:
        return None

    def timeout(self, seconds: float) -> AbstractAsyncContextManager[None]:
        @asynccontextmanager
        async def _scope() -> AsyncIterator[None]:
            yield

        return _scope()


def _ops(clock: StepClock) -> GrokOps:
    return GrokOps(RateLimiter(6000, 100.0, clock=clock), CallBudget(100, clock=clock))


async def _run_narrative(
    grok: GrokSettings, reply: dict[str, Any]
) -> tuple[Any, httpx.Request, GrokOps]:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=reply)

    clock = StepClock()
    ops = _ops(clock)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    agent = NarrativeAgent(grok, clock=clock, rng=make_rng(7), client=client, ops=ops)
    result = await agent.run(Token(mint="M", name="n", image_uri="i"))
    await client.aclose()
    return result, seen[-1], ops


def _chat(content: object) -> dict[str, Any]:
    return {
        "choices": [{"message": {"role": "assistant", "content": json.dumps(content)}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


async def test_grok_default_request_is_byte_identical_to_the_legacy_shape() -> None:
    grok = GrokSettings(api_key=KEY)
    result, request, ops = await _run_narrative(grok, _chat(NARRATIVE))
    assert result.trend_fit == 1.0
    agent = NarrativeAgent(grok, clock=StepClock(), rng=make_rng(7))
    legacy = {
        "model": "grok-4.20-0309-non-reasoning",
        "temperature": 0,
        "messages": [
            {"role": "system", "content": agent.prompt},
            {"role": "user", "content": json.loads(request.content)["messages"][1]["content"]},
        ],
    }
    expected = httpx.Request("POST", "https://api.x.ai/v1/chat/completions", json=legacy)
    assert request.content == expected.content
    assert str(request.url) == "https://api.x.ai/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert ops.snapshot()["tokens_by_agent"] == {"narrative": [10, 5]}
    assert ops.snapshot()["latency_s_total"] == {"narrative": 0.25}


async def test_anthropic_uses_messages_api_with_key_in_header_only() -> None:
    grok = GrokSettings(
        provider="anthropic",
        base_url="https://api.anthropic.com/v1",
        api_key=KEY,
        agent_models={"narrative": "claude-haiku-5-5"},
    )
    reply = {
        "content": [{"type": "text", "text": json.dumps(NARRATIVE)}],
        "usage": {"input_tokens": 12, "output_tokens": 4},
    }
    result, request, ops = await _run_narrative(grok, reply)
    assert result.trend_fit == 1.0
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert KEY not in str(request.url)
    assert request.headers["x-api-key"] == KEY
    assert "authorization" not in request.headers
    body = json.loads(request.content)
    assert body["model"] == "claude-haiku-5-5"
    assert body["max_tokens"] == 1024
    assert body["system"]
    assert [m["role"] for m in body["messages"]] == ["user"]
    assert ops.snapshot()["tokens_by_agent"] == {"narrative": [12, 4]}


async def test_anthropic_reply_without_text_falls_back() -> None:
    grok = GrokSettings(provider="anthropic", base_url="https://api.anthropic.com/v1")
    result, _, ops = await _run_narrative(grok, {"content": [], "usage": {}})
    assert "no text block" in result.reasoning
    assert ops.snapshot()["failures"] == {"narrative": 3}
    assert ops.snapshot()["tokens_by_agent"] == {}


async def test_ollama_on_loopback_http_uses_chat_completions() -> None:
    grok = GrokSettings(
        provider="ollama", base_url="http://127.0.0.1:11434/v1", fast_model="llama3.1"
    )
    result, request, _ = await _run_narrative(grok, _chat(NARRATIVE))
    assert result.trend_fit == 1.0
    assert str(request.url) == "http://127.0.0.1:11434/v1/chat/completions"
    assert json.loads(request.content)["model"] == "llama3.1"


@pytest.mark.parametrize(
    "fields",
    [
        {"provider": "ollama", "base_url": "http://10.0.0.5:11434/v1"},
        {"provider": "openai_compatible", "base_url": "http://127.0.0.1:8000/v1"},
        {"provider": "grok", "base_url": "http://localhost/v1"},
        {"provider": "anthropic"},
        {"agent_models": {"sniper": "x"}},
        {"agent_models": {"checker": " "}},
    ],
)
def test_bad_provider_settings_are_refused(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        GrokSettings(**fields)


def test_agent_model_override_beats_strong_and_fast() -> None:
    grok = GrokSettings(agent_models={"checker": "grok-x"})
    clock = StepClock()
    checker = CheckerAgent(grok, clock=clock, rng=make_rng(1))
    timing = TimingAgent(grok, clock=clock, rng=make_rng(1), cache_seconds=1.0)
    assert checker.model == "grok-x"
    assert timing.model == grok.fast_model


def test_agent_names_match_the_model_calling_agents() -> None:
    agents = (AuditorAgent, CheckerAgent, NarrativeAgent, TimingAgent)
    assert tuple(sorted(agent.name for agent in agents)) == LLM_AGENT_NAMES


def test_unknown_provider_name_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown LLM provider"):
        provider_for("nope")
