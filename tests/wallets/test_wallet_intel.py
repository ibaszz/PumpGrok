"""P2-1: wallet intelligence over hand-built swap records (offline, deterministic)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from pumpgrok.replay.clock import FixtureClock
from pumpgrok.wallets import MIN_CLOSED_POSITIONS, WalletHistory, WalletTrade, analyze_wallet

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
NOW = 1_769_100_000.0
T0 = 1_769_000_000
SOL = 1_000_000_000


def _addr(n: int) -> str:
    return B58[n % 58] * 43 + B58[(n // 58) % 58 + 1]


def _sig(n: int) -> str:
    return (B58[n % 58] + B58[(n // 58) % 58]) * 44


WALLET = _addr(1)


class _Builder:
    def __init__(self) -> None:
        self.trades: list[WalletTrade] = []

    def add(self, mint: int, side: str, sol: int, units: int, at: int) -> None:
        n = len(self.trades)
        self.trades.append(
            WalletTrade(
                signature=_sig(n),
                mint=_addr(mint),
                side=side,  # type: ignore[arg-type]
                sol_lamports=sol,
                token_units=units,
                block_time=T0 + at,
                slot=1_000 + at,
            )
        )

    def history(self, **extra: Any) -> WalletHistory:
        return WalletHistory(wallet=WALLET, trades=tuple(self.trades), **extra)


def _round_trips(proceeds: list[int]) -> _Builder:
    builder = _Builder()
    for i, out in enumerate(proceeds):
        builder.add(10 + i, "buy", SOL, 1_000_000, at=100 * i)
        builder.add(10 + i, "sell", out, 1_000_000, at=100 * i + 30 + i)
    return builder


def _analyze(history: WalletHistory) -> Any:
    return analyze_wallet(history, clock=FixtureClock(NOW))


def test_six_round_trips_give_a_scored_report() -> None:
    proceeds = [15, 12, 8, 20, 6, 11]  # tenths of a SOL back per 1 SOL in
    builder = _round_trips([p * SOL // 10 for p in proceeds])
    builder.add(40, "buy", SOL // 2, 10, at=900)  # still open
    report = _analyze(builder.history())
    assert report.status == "ok"
    assert (report.closed_positions, report.open_positions, report.wins) == (6, 1, 4)
    assert report.realized_pnl_lamports == (sum(proceeds) * SOL // 10) - 6 * SOL
    assert report.closed_cost_lamports == 6 * SOL
    assert report.win_rate == Decimal(4) / Decimal(6)
    assert report.median_hold_s == Decimal("32.5")  # holds are 30..35 s
    assert report.completeness == Decimal(1)
    assert report.confidence == Decimal(6) / Decimal(20)
    roi = Decimal(report.realized_pnl_lamports) / Decimal(6 * SOL)
    expected = Decimal("0.5") * report.win_rate + Decimal("0.5") * (
        Decimal("0.5") + roi * Decimal("0.5")
    )
    assert report.score == expected
    assert report.computed_at_utc.startswith("2026-")
    assert _analyze(builder.history()) == report


def test_few_closed_positions_is_insufficient_history_without_a_score() -> None:
    report = _analyze(_round_trips([2 * SOL] * (MIN_CLOSED_POSITIONS - 1)).history())
    assert report.status == "insufficient_history"
    assert report.score is None
    assert report.win_rate == Decimal(1)
    assert "closed positions 4 < 5" in report.reasons


def test_empty_history_is_insufficient_and_has_zero_confidence() -> None:
    report = _analyze(WalletHistory(wallet=WALLET))
    assert report.status == "insufficient_history"
    assert (report.win_rate, report.median_hold_s, report.score) == (None, None, None)
    assert report.confidence == Decimal(0)


def test_fifo_partial_sells_keep_lamports_exact() -> None:
    builder = _Builder()
    builder.add(10, "buy", 1_000, 3, at=0)
    builder.add(10, "buy", 2_000, 3, at=1)
    builder.add(10, "sell", 1_000, 2, at=2)  # 2 of lot 1: cost 666
    builder.add(10, "sell", 4_000, 4, at=3)  # 1 of lot 1 (334) + lot 2 (2000)
    report = _analyze(builder.history())
    assert report.closed_cost_lamports == 3_000
    assert report.realized_pnl_lamports == 5_000 - 3_000
    assert report.closed_positions == 1


def test_sell_without_buys_in_the_window_is_not_guessed() -> None:
    builder = _Builder()
    builder.add(10, "sell", 5 * SOL, 1_000, at=0)
    report = _analyze(builder.history(truncated=True, unparsed_signatures=1))
    assert report.realized_pnl_lamports == 0
    assert report.closed_positions == 0
    assert report.unmatched_sell_units == 1_000
    assert report.completeness == Decimal(0)
    assert "history truncated at the fetch limit" in report.reasons
    assert any("earlier buys missing" in reason for reason in report.reasons)


def test_partly_unmatched_sell_counts_only_the_matched_slice() -> None:
    builder = _Builder()
    builder.add(10, "buy", 1_000, 1, at=0)
    builder.add(10, "sell", 3_000, 3, at=1)  # 1 unit matched: proceeds 1000
    report = _analyze(builder.history())
    assert report.realized_pnl_lamports == 0
    assert report.unmatched_sell_units == 2
    assert report.completeness == Decimal(1) / Decimal(3)


def test_zero_cost_cycle_closes_without_leaking_into_the_next() -> None:
    builder = _Builder()
    builder.add(10, "buy", 0, 5, at=0)  # airdrop-like
    builder.add(10, "sell", 900, 5, at=1)
    builder.add(10, "buy", 1_000, 5, at=2)
    builder.add(10, "sell", 1_500, 5, at=3)
    report = _analyze(builder.history())
    assert report.closed_positions == 1
    assert report.realized_pnl_lamports == 500


def test_untrusted_rows_are_refused() -> None:
    builder = _round_trips([SOL])
    with pytest.raises(ValidationError, match="repeats a trade signature"):
        WalletHistory(wallet=WALLET, trades=(builder.trades[0], builder.trades[0]))
    with pytest.raises(ValidationError):
        WalletTrade(
            signature="not-base58!",
            mint=_addr(3),
            side="buy",
            sol_lamports=1,
            token_units=1,
            block_time=0,
            slot=0,
        )
    with pytest.raises(ValidationError):
        WalletTrade.model_validate({**builder.trades[0].model_dump(), "sol_lamports": -1})
    future = _Builder()
    future.add(10, "buy", 1, 1, at=int(NOW - T0) + 3_600)
    with pytest.raises(ValueError, match="stamped after the clock"):
        _analyze(future.history())
