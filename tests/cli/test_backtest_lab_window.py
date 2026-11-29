"""P2-4: the backtest report's strategy-lab steps come from the same curve as the metrics."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from pumpgrok.backtest.evaluate import CandidateParams, EvalWindow, evaluate_window
from pumpgrok.cli.backtest_holdout import _fills_from_rows, _window_curve, _window_lab
from pumpgrok.ledger.reducer import initial_state
from pumpgrok.ledger.store import LedgerStore
from pumpgrok.replay.fixtures import event_epoch, load_dataset

SMOKE = Path(__file__).resolve().parents[1] / "fixtures" / "replay" / "smoke"


def test_lab_steps_pair_with_fills_and_sum_to_the_window_net(tmp_path: Path) -> None:
    stamps = [event_epoch(event) for event in load_dataset(SMOKE).events]
    window = EvalWindow(window_id="smoke-full", start_ts=min(stamps), end_ts=float("inf"))
    path = tmp_path / "replay.sqlite"
    evaluate_window("smoke", CandidateParams(), seed=20260101, ledger_path=path, window=window)
    store = LedgerStore(str(path))
    try:
        rows = store.read(limit=None)
        opening = int(store.get_meta("initial_equity_lamports") or 0)
    finally:
        store.close()
    genesis = initial_state(source="backtest", initial_equity_lamports=opening, day_utc="")
    fills, _ = _fills_from_rows(rows)
    assert fills, "the smoke replay must fill at least once"
    lab, steps = _window_lab(fills, genesis=genesis, rows=rows, elapsed_days=Decimal("1"))
    curve = _window_curve(genesis, rows)
    assert len(steps) == len(fills) == lab.trade_count
    assert sum(steps) == curve[-1] - opening == lab.realized_net_lamports
    assert lab.expectancy_lamports == Decimal(sum(steps)) / Decimal(len(steps))


def test_no_fills_gives_no_steps() -> None:
    genesis = initial_state(source="backtest", initial_equity_lamports=1_000, day_utc="")
    lab, steps = _window_lab([], genesis=genesis, rows=[], elapsed_days=Decimal("0"))
    assert steps == ()
    assert lab.expectancy_lamports is None
