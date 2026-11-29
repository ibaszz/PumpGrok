"""Round-trip win rate over a whole recording (D-022)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from pumpgrok.backtest.round_trips import (
    render_round_trips,
    replay_round_trips,
    summarize_round_trips,
)
from pumpgrok.cli import main


def _closed(mint: str, pnl: int, reason: str) -> dict[str, object]:
    return {
        "type": "PositionClosed",
        "payload": {"mint": mint, "realized_pnl_lamports": pnl, "reason": reason},
    }


def _opened(mint: str) -> dict[str, object]:
    return {"type": "PositionOpened", "payload": {"mint": mint}}


def test_summary_scores_closed_positions_and_counts_open_ones() -> None:
    rows = [
        _opened("a"),
        _closed("a", 500, "take_profit"),
        _opened("b"),
        _closed("b", -200, "stop_loss"),
        _opened("c"),
        _closed("c", 0, "max_hold"),
        _opened("d"),  # still open at the end
    ]
    summary = summarize_round_trips("x", rows)
    assert (summary.closed, summary.wins, summary.losses, summary.open_positions) == (3, 1, 1, 1)
    assert summary.win_rate == Decimal(1) / Decimal(3)
    assert summary.net_realized_lamports == 300
    assert (summary.gross_win_lamports, summary.gross_loss_lamports) == (500, 200)
    assert summary.exit_reasons == (("max_hold", 1), ("stop_loss", 1), ("take_profit", 1))


def test_no_closed_positions_has_no_win_rate() -> None:
    summary = summarize_round_trips("x", [_opened("a")])
    assert summary.win_rate is None
    assert "win_rate: not-applicable" in render_round_trips(summary)


def test_smoke_replay_closes_its_take_profit_round_trip() -> None:
    summary = replay_round_trips("smoke", seed=20260101)
    assert (summary.closed, summary.wins) == (1, 1)
    assert summary.exit_reasons == (("take_profit", 1),)
    assert summary.net_realized_lamports > 0


def test_cli_prints_round_trips(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["backtest", "--fixture", "smoke", "--round-trips"]) == 0
    out = capsys.readouterr().out
    assert "# Round trips: smoke" in out
    assert "win_rate: 1.0000" in out
