"""P3-2: [PAPER] prefix, muted kinds and per-kind cooldowns; critical always delivers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pumpgrok.replay.clock import FixtureClock
from pumpgrok.tools.notify.notifier import PAPER_PREFIX, Notifier

START = 1_769_900_000.0
CHAT = "123456"


class _Recording(Notifier):
    def __init__(self, tmp_path: Path, clock: FixtureClock, **policy: Any) -> None:
        super().__init__(
            allowlist=[CHAT], clock=clock, alert_file=tmp_path / "alerts.jsonl", **policy
        )
        self.sent: list[str] = []

    async def send_telegram(self, chat_id: str, text: str) -> None:
        self.sent.append(text)

    async def send_webhook(self, url: str, payload: dict[str, Any]) -> None:
        raise AssertionError("no webhook in this test")


async def test_every_message_is_prefixed_paper(tmp_path: Path) -> None:
    notifier = _Recording(tmp_path, FixtureClock(START))
    await notifier.send(severity="info", kind="report", text="daily pnl")
    assert notifier.sent == [f"{PAPER_PREFIX}daily pnl"]
    record = json.loads((tmp_path / "alerts.jsonl").read_text().splitlines()[0])
    assert record["text"] == f"{PAPER_PREFIX}daily pnl"


async def test_muted_kind_skips_network_but_keeps_the_audit_file(tmp_path: Path) -> None:
    notifier = _Recording(tmp_path, FixtureClock(START), muted_kinds=["report"])
    out = await notifier.send(severity="info", kind="report", text="noise")
    assert notifier.sent == []
    assert out["network_skipped"] == "muted"
    assert "noise" in (tmp_path / "alerts.jsonl").read_text()


async def test_cooldown_skips_repeats_per_kind_and_ticket(tmp_path: Path) -> None:
    clock = FixtureClock(START)
    notifier = _Recording(tmp_path, clock, cooldown_s={"rug_flag": 600.0})
    await notifier.send(severity="warning", kind="rug_flag", text="a", ticket_id="SOL-20260101-001")
    clock.jump(120.0)  # a new minute, so a new idempotency key: only the cooldown holds it
    again = await notifier.send(
        severity="warning", kind="rug_flag", text="b", ticket_id="SOL-20260101-001"
    )
    other = await notifier.send(
        severity="warning", kind="rug_flag", text="c", ticket_id="SOL-20260101-002"
    )
    assert again["network_skipped"] == "cooldown"
    assert "network_skipped" not in other
    clock.jump(600.0)
    await notifier.send(severity="warning", kind="rug_flag", text="d", ticket_id="SOL-20260101-001")
    assert [t.removeprefix(PAPER_PREFIX) for t in notifier.sent] == ["a", "c", "d"]


async def test_critical_ignores_mute_and_cooldown(tmp_path: Path) -> None:
    clock = FixtureClock(START)
    notifier = _Recording(tmp_path, clock, muted_kinds=["halt"], cooldown_s={"halt": 3600.0})
    await notifier.send(severity="critical", kind="halt", text="h1")
    clock.jump(120.0)
    await notifier.send(severity="critical", kind="halt", text="h2")
    assert len(notifier.sent) == 2


@pytest.mark.parametrize("policy", [{"muted_kinds": ["nope"]}, {"cooldown_s": {"nope": 1.0}}])
def test_unknown_kinds_are_refused_at_build(tmp_path: Path, policy: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="unknown alert kind"):
        _Recording(tmp_path, FixtureClock(START), **policy)


def test_negative_cooldown_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="zero or positive"):
        _Recording(tmp_path, FixtureClock(START), cooldown_s={"report": -1.0})
