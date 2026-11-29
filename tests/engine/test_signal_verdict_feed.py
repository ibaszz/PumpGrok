"""P2-3: stored agent signals lower the research verdict; conflicts become one note."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pumpgrok.core.risk_budget import RiskBudget
from pumpgrok.engine.report import (
    SIGNAL_SEAT,
    AgentReport,
    Finding,
    MalformedSignal,
    disagreement_id_for,
    record_signal,
    signal_recommendations,
)
from pumpgrok.ledger.store import LedgerStore
from pumpgrok.replay.clock import FixtureClock
from pumpgrok.risk.verdict import ResearchVerdict, research_verdict
from pumpgrok.tools.risk.check_limits import CheckLimitsIn, run_check_limits

MINT = "So11111111111111111111111111111111111111112"
OTHER = "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R"
TS = "2026-01-01T00:00:00.000000Z"


def _report(recommendation: str, *, agent: str = "engine.pipeline", subject: str = MINT) -> Any:
    return AgentReport.model_validate(
        {
            "agent": agent,
            "agent_version": "test",
            "subject": subject,
            "ts_utc": TS,
            "findings": (Finding(claim=f"says {recommendation}"),),
            "recommendation": recommendation,
        }
    )


def _record(store: LedgerStore, report: AgentReport) -> str:
    return record_signal(
        store, report, seat=SIGNAL_SEAT, source="replay", ts_utc=TS, correlation_id="t"
    )


def _notes(store: LedgerStore, kind: str) -> list[dict[str, Any]]:
    rows = store.read(types=["JournalNote"], limit=None)
    return [row for row in rows if row["payload"]["note_kind"] == kind]


@pytest.fixture
def store(tmp_path: Path) -> LedgerStore:
    return LedgerStore(str(tmp_path / "ledger.sqlite"))


def test_recommendations_are_read_per_subject(store: LedgerStore) -> None:
    _record(store, _report("WATCH"))
    _record(store, _report("REJECT", subject=OTHER))
    assert signal_recommendations(store, MINT) == ["WATCH"]
    assert signal_recommendations(store, OTHER) == ["REJECT"]
    assert signal_recommendations(store, "nothing") == []


@pytest.mark.parametrize("passed", [True, False])
def test_stored_signals_only_lower_the_verdict(store: LedgerStore, passed: bool) -> None:
    _record(store, _report("RESEARCH"))
    recs = signal_recommendations(store, MINT)
    reason = None if passed else "data_stale"  # WATCH base: RESEARCH must not raise it
    lowered = research_verdict(
        passed=passed, reason=reason, complete=True, agent_recommendations=recs
    )
    if passed:
        assert lowered.verdict is ResearchVerdict.RESEARCH
        assert lowered.lowered_by_agents
    else:
        assert lowered.verdict is ResearchVerdict.WATCH
        assert not lowered.lowered_by_agents


async def test_check_limits_applies_stored_signals(store: LedgerStore) -> None:
    budget = RiskBudget()
    inp = CheckLimitsIn(
        ticket_id="SOL-20260101-001",
        mint=MINT,
        side="sell",
        size_lamports=1_000,
        approval_id="a",
    )
    clock = FixtureClock(1_767_225_600.0)
    before = await run_check_limits(inp, store, budget, clock)
    assert before["research_verdict"] == "RESEARCH"
    assert before["lowered_by_agents"] is False
    _record(store, _report("REJECT"))
    after = await run_check_limits(inp, store, budget, clock)
    assert after["research_verdict"] == "REJECT"
    assert after["lowered_by_agents"] is True


def test_conflict_writes_one_disagreement_note_idempotently(store: LedgerStore) -> None:
    first = _record(store, _report("RESEARCH"))
    assert _notes(store, "disagreement") == []
    second = _record(store, _report("REJECT", agent="seat.rug"))
    _record(store, _report("REJECT", agent="seat.rug"))  # repeat: no second note
    notes = _notes(store, "disagreement")
    assert len(notes) == 1
    assert notes[0]["idempotency_key"] == disagreement_id_for(second)
    body = json.loads(notes[0]["payload"]["text"])
    assert body["subject"] == MINT
    assert [s["signal_id"] for s in body["signals"]] == [second, first]
    assert notes[0]["payload"]["refs"] == [MINT, second, first]
    store.verify()


def test_agreeing_signals_write_no_disagreement(store: LedgerStore) -> None:
    _record(store, _report("WATCH"))
    _record(store, _report("WATCH", agent="seat.whale"))
    assert _notes(store, "disagreement") == []


def test_malformed_stored_signal_is_refused_not_skipped(store: LedgerStore) -> None:
    store.append(
        ts_utc=TS,
        source="replay",
        correlation_id="t",
        idempotency_key="0" * 32,
        type="JournalNote",
        payload={
            "source": "replay",
            "seat": SIGNAL_SEAT,
            "note_kind": "signal",
            "text": '{"subject": "x"}',
            "refs": [MINT],
        },
    )
    with pytest.raises(MalformedSignal):
        signal_recommendations(store, MINT)


def test_unknown_recommendation_is_refused() -> None:
    with pytest.raises(ValueError):
        research_verdict(passed=True, reason=None, complete=True, agent_recommendations=["BUY"])  # type: ignore[list-item]
