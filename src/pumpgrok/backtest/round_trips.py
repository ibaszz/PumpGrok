"""Round-trip win rate over a whole recording (ROADMAP P0-3 measurement, D-022).

The backtest verb scores only the holdout slice, which on a 10-60 minute recording is a
few minutes and one or two trades. This replays the full recording once through the
same paper path (filter, risk, PaperAdapter, exit rules) and reads the closed positions
off the ledger: each ``PositionClosed`` row is one round trip with its realized PnL in
lamports. Positions still open at the end are counted, never scored.

This is replay history on recorded data, not a forecast, and it is not a promotion
input: the holdout split and its gates stay with the backtest verb.
"""

from __future__ import annotations

import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from pumpgrok.backtest.evaluate import CandidateParams, EvalWindow, evaluate_window
from pumpgrok.backtest.manifest import _resolve_dataset_dir
from pumpgrok.core.risk_budget import RiskBudget
from pumpgrok.ledger.reducer import initial_state, reduce
from pumpgrok.ledger.store import LedgerStore
from pumpgrok.replay.fixtures import event_epoch, load_dataset
from pumpgrok.risk.limits import EngineLimits

__all__ = ["RoundTripSummary", "render_round_trips", "replay_round_trips", "summarize_round_trips"]


@dataclass(frozen=True)
class RoundTripSummary:
    dataset: str
    closed: int
    wins: int
    losses: int
    open_positions: int
    net_realized_lamports: int
    gross_win_lamports: int
    gross_loss_lamports: int
    exit_reasons: tuple[tuple[str, int], ...]
    #: Open positions at their last mark (or cost when unmarked) minus cost basis.
    open_unrealized_lamports: int = 0

    @property
    def win_rate(self) -> Decimal | None:
        return Decimal(self.wins) / Decimal(self.closed) if self.closed else None


def summarize_round_trips(dataset: str, rows: Sequence[Mapping[str, Any]]) -> RoundTripSummary:
    """Score every PositionClosed row; a flat (zero PnL) close is neither win nor loss."""
    pnls: list[int] = []
    reasons: Counter[str] = Counter()
    opened: Counter[str] = Counter()
    state = initial_state(source="replay", initial_equity_lamports=0, day_utc="")
    for row in rows:
        state = reduce(state, row)
        payload = row.get("payload") or {}
        if row.get("type") == "PositionOpened":
            opened[str(payload.get("mint"))] += 1
        elif row.get("type") == "PositionClosed":
            opened[str(payload.get("mint"))] -= 1
            pnls.append(int(payload["realized_pnl_lamports"]))
            reasons[str(payload.get("reason") or "unknown")] += 1
    return RoundTripSummary(
        dataset=dataset,
        closed=len(pnls),
        wins=sum(1 for pnl in pnls if pnl > 0),
        losses=sum(1 for pnl in pnls if pnl < 0),
        open_positions=sum(count for count in opened.values() if count > 0),
        net_realized_lamports=sum(pnls),
        gross_win_lamports=sum(pnl for pnl in pnls if pnl > 0),
        gross_loss_lamports=-sum(pnl for pnl in pnls if pnl < 0),
        exit_reasons=tuple(sorted(reasons.items())),
        open_unrealized_lamports=_open_unrealized(state),
    )


def _open_unrealized(state: Any) -> int:
    """Same valuation as ``backtest.equity``: last mark when marked, else cost (zero)."""
    total = 0
    for pos in state.positions.values():
        if pos.token_units > 0 and pos.last_mtm_ts_utc:
            total += int(pos.last_mtm_lamports) - int(pos.cost_basis_lamports)
    return total


def replay_round_trips(
    dataset: str | Path,
    *,
    seed: int,
    risk_budget: RiskBudget | None = None,
    limits: EngineLimits | None = None,
) -> RoundTripSummary:
    """Replay the whole recording with the desk defaults into a scratch ledger and score it."""
    directory = _resolve_dataset_dir(str(dataset))
    source = load_dataset(directory)
    start = min(event_epoch(event) for event in source.events)
    window = EvalWindow(
        window_id=f"{source.manifest.dataset}-full", start_ts=start, end_ts=float("inf")
    )
    with tempfile.TemporaryDirectory(prefix="pumpgrok-round-trips-") as scratch:
        ledger = Path(scratch) / "replay.sqlite"
        evaluate_window(
            directory,
            CandidateParams(),
            seed=seed,
            ledger_path=ledger,
            window=window,
            risk_budget=risk_budget,
            limits=limits,
        )
        store = LedgerStore(str(ledger))
        try:
            rows = store.read(limit=None)
        finally:
            store.close()
    return summarize_round_trips(source.manifest.dataset, rows)


def _lamports(value: int) -> str:
    return f"{value} ({Decimal(value) / Decimal(1_000_000_000):.6f} SOL)"


def _ratio(value: Decimal | None) -> str:
    return "not-applicable" if value is None else format(value.quantize(Decimal("0.0001")), "f")


def render_round_trips(summary: RoundTripSummary) -> str:
    rate = summary.win_rate
    lines = [
        f"# Round trips: {summary.dataset} (full recording, desk defaults)",
        "",
        "Paper replay history on recorded data; not a forecast; not a promotion input.",
        "",
        f"closed_round_trips: {summary.closed}",
        f"wins: {summary.wins}",
        f"losses: {summary.losses}",
        f"win_rate: {_ratio(rate)}",
        f"open_at_end: {summary.open_positions}",
        f"open_unrealized_at_last_mark: {_lamports(summary.open_unrealized_lamports)}",
        f"net_realized: {_lamports(summary.net_realized_lamports)}",
        f"gross_win: {_lamports(summary.gross_win_lamports)}",
        f"gross_loss: {_lamports(summary.gross_loss_lamports)}",
        "exit_reasons: "
        + (", ".join(f"{reason}={count}" for reason, count in summary.exit_reasons) or "none"),
        "",
    ]
    return "\n".join(lines)
