"""Wallet intelligence over already-fetched swap records (ROADMAP P2-1, D-017).

Pure and deterministic: the caller fetches a wallet's swaps (RPC signatures, an
indexer, a recording) and hands them in as :class:`WalletHistory`. Nothing here does
I/O. Chain data is untrusted, so the input models validate every field and the
analysis refuses duplicates, foreign rows and trades stamped in the future.

Realized PnL is reconstructed per mint with FIFO lots, in integer lamports. A sell
whose units exceed the lots bought inside the history (a buy before the window) is
not reconstructable: its unmatched part is counted in ``unmatched_sell_units`` and
lowers completeness instead of being guessed. A closed position is a mint whose held
units return to zero; it is one outcome for win rate and hold time.

Every figure describes realized history; the score is a heuristic summary, not a
forecast. Below ``MIN_CLOSED_POSITIONS`` the status is ``insufficient_history`` and
the score is None.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pumpgrok.replay.clock import Clock, format_ts_utc
from pumpgrok.tools._common import MINT_RE

__all__ = [
    "CONFIDENT_CLOSED_POSITIONS",
    "FUTURE_TOLERANCE_S",
    "MIN_CLOSED_POSITIONS",
    "WalletHistory",
    "WalletReport",
    "WalletTrade",
    "analyze_wallet",
]

#: Fewer closed positions than this and no score is given.
MIN_CLOSED_POSITIONS = 5
#: Closed positions at which the sample-size part of confidence reaches 1.
CONFIDENT_CLOSED_POSITIONS = 20
#: Block times this far past the injected clock are refused as untrusted.
FUTURE_TOLERANCE_S = 60.0

SIGNATURE_RE = r"^[1-9A-HJ-NP-Za-km-z]{64,88}$"

_ZERO = Decimal(0)
_ONE = Decimal(1)
_HALF = Decimal("0.5")


class WalletTrade(BaseModel):
    """One decoded swap of the wallet. ``sol_lamports`` is SOL paid (buy) or received (sell)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    signature: str = Field(pattern=SIGNATURE_RE)
    mint: str = Field(pattern=MINT_RE)
    side: Literal["buy", "sell"]
    sol_lamports: int = Field(ge=0)
    token_units: int = Field(gt=0)
    block_time: int = Field(ge=0)
    slot: int = Field(ge=0)


class WalletHistory(BaseModel):
    """A wallet's fetched swaps plus what the fetch could not cover.

    ``unparsed_signatures`` counts swap-looking signatures the caller could not decode;
    ``truncated`` is True when the fetch hit its page limit, so older history is missing.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    wallet: str = Field(pattern=MINT_RE)
    trades: tuple[WalletTrade, ...] = ()
    unparsed_signatures: int = Field(default=0, ge=0)
    truncated: bool = False

    @model_validator(mode="after")
    def _unique_signatures(self) -> WalletHistory:
        seen = [trade.signature for trade in self.trades]
        if len(seen) != len(set(seen)):
            raise ValueError("wallet history repeats a trade signature")
        return self


Status = Literal["ok", "insufficient_history"]


class WalletReport(BaseModel):
    """Realized-history summary of one wallet. Ratios are Decimal, money int lamports."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    wallet: str
    computed_at_utc: str
    status: Status
    trade_count: int
    closed_positions: int
    open_positions: int
    wins: int
    realized_pnl_lamports: int
    closed_cost_lamports: int
    win_rate: Decimal | None
    median_hold_s: Decimal | None
    unmatched_sell_units: int
    completeness: Decimal
    score: Decimal | None
    confidence: Decimal
    reasons: tuple[str, ...]


@dataclass
class _Book:
    """FIFO lots of one mint plus the open cycle's running figures."""

    lots: list[list[int]] = field(default_factory=list)  # [units, cost_lamports]
    held: int = 0
    cycle_pnl: int = 0
    cycle_cost: int = 0
    cycle_start: int | None = None


@dataclass
class _Tally:
    pnl: int = 0
    cost: int = 0
    wins: int = 0
    holds: list[int] = field(default_factory=list)
    sell_units: int = 0
    unmatched_units: int = 0


def _buy(book: _Book, trade: WalletTrade) -> None:
    book.lots.append([trade.token_units, trade.sol_lamports])
    book.held += trade.token_units
    if book.cycle_start is None:
        book.cycle_start = trade.block_time


def _sell(book: _Book, trade: WalletTrade, tally: _Tally) -> None:
    """Match the sell FIFO; proceeds split pro rata by units, remainders kept exact."""
    tally.sell_units += trade.token_units
    remaining, proceeds_left, units_left = trade.token_units, trade.sol_lamports, trade.token_units
    while remaining and book.lots:
        lot = book.lots[0]
        take = min(remaining, lot[0])
        cost = lot[1] if take == lot[0] else lot[1] * take // lot[0]
        if take == units_left:
            proceeds = proceeds_left
        else:
            proceeds = trade.sol_lamports * take // trade.token_units
        lot[0] -= take
        lot[1] -= cost
        if lot[0] == 0:
            book.lots.pop(0)
        remaining -= take
        units_left -= take
        proceeds_left -= proceeds
        book.held -= take
        book.cycle_pnl += proceeds - cost
        book.cycle_cost += cost
    tally.unmatched_units += remaining
    if book.held != 0 or book.cycle_start is None:
        return
    # A zero-cost cycle (airdrop, free mint) has no return base: closed but not scored.
    if book.cycle_cost > 0:
        tally.pnl += book.cycle_pnl
        tally.cost += book.cycle_cost
        tally.wins += 1 if book.cycle_pnl > 0 else 0
        tally.holds.append(trade.block_time - book.cycle_start)
    book.cycle_pnl, book.cycle_cost, book.cycle_start = 0, 0, None


def _checked(history: WalletHistory, now: float) -> list[WalletTrade]:
    """Trades in chain order; future-stamped rows are refused, never silently dropped."""
    for trade in history.trades:
        if trade.block_time > now + FUTURE_TOLERANCE_S:
            raise ValueError(f"trade {trade.signature[:8]} is stamped after the clock")
    return sorted(history.trades, key=lambda t: (t.slot, t.block_time, t.signature))


def _replay(trades: Iterable[WalletTrade]) -> tuple[_Tally, int]:
    books: dict[str, _Book] = defaultdict(_Book)
    tally = _Tally()
    for trade in trades:
        book = books[trade.mint]
        if trade.side == "buy":
            _buy(book, trade)
        else:
            _sell(book, trade, tally)
    open_positions = sum(1 for book in books.values() if book.held > 0)
    return tally, open_positions


def _completeness(history: WalletHistory, tally: _Tally) -> Decimal:
    """Matched sell share times decoded-signature share; halved when the fetch truncated."""
    sells = Decimal(tally.sell_units)
    matched = (sells - tally.unmatched_units) / sells if tally.sell_units else _ONE
    decoded = len(history.trades)
    total = decoded + history.unparsed_signatures
    parsed = Decimal(decoded) / Decimal(total) if total else _ZERO
    value = matched * parsed
    return value * _HALF if history.truncated else value


def _median(values: list[int]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return Decimal(ordered[mid])
    return (Decimal(ordered[mid - 1]) + Decimal(ordered[mid])) / 2


def _score(win_rate: Decimal, pnl: int, cost: int) -> Decimal:
    """Half win rate, half return on closed cost mapped from [-1, 1] onto [0, 1]."""
    roi = max(-_ONE, min(_ONE, Decimal(pnl) / Decimal(cost)))
    return _HALF * win_rate + _HALF * (_HALF + roi * _HALF)


def _reasons(history: WalletHistory, tally: _Tally, closed: int) -> tuple[str, ...]:
    reasons: list[str] = []
    if closed < MIN_CLOSED_POSITIONS:
        reasons.append(f"closed positions {closed} < {MIN_CLOSED_POSITIONS}")
    if tally.unmatched_units:
        reasons.append("sells exceed buys seen in the window (earlier buys missing)")
    if history.unparsed_signatures:
        reasons.append(f"{history.unparsed_signatures} signatures could not be decoded")
    if history.truncated:
        reasons.append("history truncated at the fetch limit")
    return tuple(reasons)


def analyze_wallet(history: WalletHistory, *, clock: Clock) -> WalletReport:
    """Summarize one wallet's realized history; never guesses unreconstructable PnL."""
    now = clock.now()
    tally, open_positions = _replay(_checked(history, now))
    closed = len(tally.holds)
    completeness = _completeness(history, tally)
    sample = min(_ONE, Decimal(closed) / Decimal(CONFIDENT_CLOSED_POSITIONS))
    enough = closed >= MIN_CLOSED_POSITIONS
    win_rate = Decimal(tally.wins) / Decimal(closed) if closed else None
    score = _score(win_rate, tally.pnl, tally.cost) if enough and win_rate is not None else None
    return WalletReport(
        wallet=history.wallet,
        computed_at_utc=format_ts_utc(now),
        status="ok" if enough else "insufficient_history",
        trade_count=len(history.trades),
        closed_positions=closed,
        open_positions=open_positions,
        wins=tally.wins,
        realized_pnl_lamports=tally.pnl,
        closed_cost_lamports=tally.cost,
        win_rate=win_rate,
        median_hold_s=_median(tally.holds),
        unmatched_sell_units=tally.unmatched_units,
        completeness=completeness,
        score=score,
        confidence=completeness * sample,
        reasons=_reasons(history, tally, closed),
    )
