"""Dense live recordings replay without a sniper cycle timeout.

live-01 has 253 BUY verdicts. Placing every due BUY in one cycle summed their simulated
confirm latencies past the 30 s cycle timeout and crashed the run; the sniper now places
one order per cycle.
"""

from __future__ import annotations

from pathlib import Path

from pumpgrok.backtest.evaluate import CandidateParams, EvalWindow, evaluate_window
from pumpgrok.replay.fixtures import event_epoch, load_dataset

LIVE_01 = Path(__file__).resolve().parents[1] / "fixtures" / "replay" / "live-01"


def test_live_01_replays_without_a_crash(tmp_path: Path) -> None:
    stamps = [event_epoch(event) for event in load_dataset(LIVE_01).events]
    window = EvalWindow(window_id="live-01-full", start_ts=min(stamps), end_ts=float("inf"))
    net = evaluate_window(
        str(LIVE_01),
        CandidateParams(),
        seed=20260101,
        ledger_path=tmp_path / "l.sqlite",
        window=window,
    )
    assert isinstance(net, int)
