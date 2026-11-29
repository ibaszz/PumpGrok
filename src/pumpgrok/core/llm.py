"""Shared Grok call guards: rate limit, daily budget, concurrency.

Port of the vendor ``ops.py`` ``GrokOps`` minus the circuit breaker and the
metrics sink, both Phase 4 per R52. ``precheck`` therefore reports only the
daily budget; the fail-closed behavior on a blown budget is unchanged (the
agent falls back to its pessimistic result). Concurrency still flows through
one semaphore plus the token bucket, on the injected clock.

P2-5 adds per-agent token and latency counters and the chat provider seam
(``provider_for``): Grok, OpenAI-compatible and Ollama share the chat-completions
wire shape; Anthropic uses the messages API.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Protocol

from pumpgrok.core.budget import CallBudget
from pumpgrok.core.ratelimit import RateLimiter


class GrokOps:
    """Process-wide limiters and call counters shared by every agent."""

    def __init__(self, limiter: RateLimiter, budget: CallBudget, max_concurrency: int = 1) -> None:
        self.limiter = limiter
        self.budget = budget
        self.semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self.tokens_in = 0
        self.tokens_out = 0
        self.calls: dict[str, int] = {}
        self.throttled: dict[str, int] = {}
        self.blocked: dict[str, int] = {}
        self.failures: dict[str, int] = {}
        # P2-5: per-agent [tokens_in, tokens_out] and summed call latency (injected clock).
        self.tokens_by_agent: dict[str, list[int]] = {}
        self.latency_s_total: dict[str, float] = {}

    def precheck(self, agent: str) -> str | None:
        """Why not to call Grok right now, or None when calling is fine."""
        if not self.budget.try_spend():
            self.blocked[agent] = self.blocked.get(agent, 0) + 1
            return f"daily call budget exhausted ({self.budget.max_per_day})"
        return None

    @asynccontextmanager
    async def slot(self, agent: str) -> AsyncIterator[None]:
        """One guarded call position: concurrency plus call rate."""
        async with self.semaphore:
            waited = await self.limiter.acquire()
            if waited > 0:
                self.throttled[agent] = self.throttled.get(agent, 0) + 1
            self.calls[agent] = self.calls.get(agent, 0) + 1
            yield

    def record_success(
        self, agent: str, usage: dict[str, Any] | None = None, latency_s: float | None = None
    ) -> None:
        """Account a completed call, folding token usage and latency when reported."""
        if usage:
            prompt = int(usage.get("prompt_tokens") or 0)
            completion = int(usage.get("completion_tokens") or 0)
            self.tokens_in += prompt
            self.tokens_out += completion
            per_agent = self.tokens_by_agent.setdefault(agent, [0, 0])
            per_agent[0] += prompt
            per_agent[1] += completion
        if latency_s is not None:
            self.latency_s_total[agent] = self.latency_s_total.get(agent, 0.0) + latency_s

    def record_failure(self, agent: str) -> None:
        """Account a failed call (transport error, bad shape, 4xx/5xx)."""
        self.failures[agent] = self.failures.get(agent, 0) + 1

    def snapshot(self) -> dict[str, Any]:
        """Operator-visible counters. Nothing secret is ever included."""
        return {
            "budget_spent": self.budget.spent,
            "budget_remaining": self.budget.remaining,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "calls": dict(self.calls),
            "throttled": dict(self.throttled),
            "blocked": dict(self.blocked),
            "failures": dict(self.failures),
            "tokens_by_agent": {agent: list(pair) for agent, pair in self.tokens_by_agent.items()},
            "latency_s_total": dict(self.latency_s_total),
        }


class BudgetSurface:
    """Budget surface only. No transport, no HTTP: agents debit through here."""

    def __init__(self, budget: Any) -> None:
        self._budget = budget

    def try_spend(self, agent: str, cost: int = 1) -> bool:
        """Debit the wrapped layered budget. False when a cap refuses."""
        debit = getattr(self._budget, "try_debit", None)
        if callable(debit):
            return bool(debit(agent, cost))
        try_spend = getattr(self._budget, "try_spend", None)
        if callable(try_spend):
            return bool(try_spend())
        raise TypeError("budget must provide try_debit or try_spend")


#: Anthropic requires max_tokens; agent replies are one small JSON object.
ANTHROPIC_MAX_TOKENS = 1024
ANTHROPIC_VERSION = "2023-06-01"


class ChatProvider(Protocol):
    """Wire shape of one provider: path under base_url, headers, body, reply parse."""

    path: str

    def headers(self, api_key: str) -> dict[str, str]: ...

    def payload(self, model: str, system: str, user: str) -> dict[str, Any]: ...

    def parse(self, body: Any) -> tuple[str, dict[str, Any] | None]:
        """Reply text and usage as prompt_tokens / completion_tokens; raises on bad shape."""
        ...


class OpenAIChat:
    """x.ai Grok, OpenAI-compatible servers and Ollama (``/v1`` chat completions)."""

    path = "/chat/completions"

    def headers(self, api_key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def payload(self, model: str, system: str, user: str) -> dict[str, Any]:
        # Key order is the request body Grok has always received.
        return {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }

    def parse(self, body: Any) -> tuple[str, dict[str, Any] | None]:
        content = body["choices"][0]["message"]["content"]
        usage = body.get("usage") if isinstance(body, dict) else None
        return str(content), usage


class AnthropicMessages:
    """Anthropic messages API; the key travels in the ``x-api-key`` header."""

    path = "/messages"

    def headers(self, api_key: str) -> dict[str, str]:
        return {
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "Content-Type": "application/json",
        }

    def payload(self, model: str, system: str, user: str) -> dict[str, Any]:
        return {
            "model": model,
            "max_tokens": ANTHROPIC_MAX_TOKENS,
            "temperature": 0,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }

    def parse(self, body: Any) -> tuple[str, dict[str, Any] | None]:
        texts = [block["text"] for block in body["content"] if block.get("type") == "text"]
        if not texts:
            raise ValueError("no text block in the reply")
        raw = body.get("usage") or {}
        usage = {
            "prompt_tokens": raw.get("input_tokens"),
            "completion_tokens": raw.get("output_tokens"),
        }
        return "".join(texts), usage


def provider_for(name: str) -> ChatProvider:
    """The wire shape for a configured provider name."""
    if name == "anthropic":
        return AnthropicMessages()
    if name in ("grok", "openai_compatible", "ollama"):
        return OpenAIChat()
    raise ValueError(f"unknown LLM provider: {name!r}")
