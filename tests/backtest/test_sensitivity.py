"""P2-4: sensitivity report over declared candidates on walk-forward folds (no holdout)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from pumpgrok.backtest.evaluate import fold_windows
from pumpgrok.backtest.sensitivity import (
    CandidateSensitivity,
    render_sensitivity,
    sensitivity_report,
)
from pumpgrok.cli import main
from pumpgrok.replay.fixtures import event_epoch, load_dataset

SMOKE_10M = Path(__file__).resolve().parents[1] / "fixtures" / "replay" / "smoke-10m"
CANDIDATE = {"filter": {"min_unique_buyers": 3}}


def test_report_covers_defaults_and_each_candidate_on_fold_windows_only() -> None:
    report = sensitivity_report(SMOKE_10M, [CANDIDATE], seed=20260101, n_folds=2)
    stamps = sorted({event_epoch(e) for e in load_dataset(SMOKE_10M).events})
    windows = fold_windows(stamps, "smoke-10m", 2)
    assert report.fold_ids == tuple(w.window_id for w in windows.folds)
    assert windows.holdout.window_id not in report.fold_ids
    assert [row.label for row in report.rows] == ["default", "candidate-1"]
    assert report.rows[1].overrides == CANDIDATE
    assert all(len(row.fold_net_lamports) == 2 for row in report.rows)
    again = sensitivity_report(SMOKE_10M, [CANDIDATE], seed=20260101, n_folds=2)
    assert again == report
    text = render_sensitivity(report)
    assert "holdout not used" in text
    assert "filter.min_unique_buyers=3" in text
    assert "| default | desk defaults |" in text


def test_row_statistics() -> None:
    row = CandidateSensitivity("candidate-1", {}, (-50, 100, 250))
    assert (row.min_net, row.max_net, row.spread, row.positive_folds) == (-50, 250, 300, 2)
    assert row.median_net == 100


def test_undeclarable_candidate_is_refused() -> None:
    with pytest.raises(ValidationError):
        sensitivity_report(SMOKE_10M, [{"filter": {"no_such_knob": 1}}], seed=1, n_folds=2)


def test_cli_prints_the_report(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["backtest", "--fixture", "smoke-10m", "--sensitivity", "2"]) == 0
    out = capsys.readouterr().out
    assert "# Sensitivity: smoke-10m" in out
    assert "| default | desk defaults |" in out
