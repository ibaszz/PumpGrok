"""Sensitivity report over the declared parameter space (ROADMAP P2-4).

For the desk defaults and every owner-declared candidate (``config/upgrade_space.toml``,
validated by ``upgrade/space.py``), replay each walk-forward fold window and record the
net realized lamports. The report shows how much a result moves across folds (data
sensitivity) and across candidates (parameter sensitivity). It invents no parameter
values: only the declared candidates run, the same rule the promotion search follows.

The holdout window is never evaluated here, so this report cannot leak the promotion
gate's out-of-sample data. Everything describes realized replay history; nothing here is
a forecast. Deterministic for identical inputs.
"""

from __future__ import annotations

import statistics
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from pumpgrok.backtest.evaluate import evaluate_window, fold_windows
from pumpgrok.backtest.manifest import _resolve_dataset_dir
from pumpgrok.core.risk_budget import RiskBudget
from pumpgrok.replay.fixtures import event_epoch, load_dataset
from pumpgrok.risk.limits import EngineLimits
from pumpgrok.upgrade.params import ParamSet

__all__ = ["CandidateSensitivity", "SensitivityReport", "render_sensitivity", "sensitivity_report"]


@dataclass(frozen=True)
class CandidateSensitivity:
    """One parameter set's fold results. ``label`` is ``default`` or ``candidate-<n>``."""

    label: str
    overrides: Mapping[str, Any]
    fold_net_lamports: tuple[int, ...]

    @property
    def min_net(self) -> int:
        return min(self.fold_net_lamports)

    @property
    def max_net(self) -> int:
        return max(self.fold_net_lamports)

    @property
    def median_net(self) -> Decimal:
        return Decimal(statistics.median(self.fold_net_lamports))

    @property
    def spread(self) -> int:
        """Max minus min fold result: how much this set depends on which data it saw."""
        return self.max_net - self.min_net

    @property
    def positive_folds(self) -> int:
        return sum(1 for net in self.fold_net_lamports if net > 0)


@dataclass(frozen=True)
class SensitivityReport:
    dataset: str
    seed: int
    fold_ids: tuple[str, ...]
    rows: tuple[CandidateSensitivity, ...]

    @property
    def parameter_spread(self) -> int:
        """Max minus min median across parameter sets: how much the parameters matter."""
        medians = [row.median_net for row in self.rows]
        return int(max(medians) - min(medians))


def sensitivity_report(
    dataset: str | Path,
    candidates: Sequence[Mapping[str, Any]],
    *,
    seed: int,
    n_folds: int,
    risk_budget: RiskBudget | None = None,
    limits: EngineLimits | None = None,
) -> SensitivityReport:
    """Evaluate the defaults plus each declared candidate on every fold window."""
    directory = _resolve_dataset_dir(str(dataset))
    source = load_dataset(directory)
    stamps = sorted({event_epoch(event) for event in source.events})
    windows = fold_windows(stamps, source.manifest.dataset, n_folds).folds
    sets: list[tuple[str, Mapping[str, Any]]] = [("default", {})]
    sets += [(f"candidate-{i}", dict(entry)) for i, entry in enumerate(candidates, start=1)]
    rows: list[CandidateSensitivity] = []
    with tempfile.TemporaryDirectory(prefix="pumpgrok-sensitivity-") as scratch:
        for label, overrides in sets:
            params = ParamSet(**overrides).candidate()
            nets = tuple(
                evaluate_window(
                    directory,
                    params,
                    seed=seed,
                    ledger_path=Path(scratch) / f"{label}-{window.window_id}.sqlite",
                    window=window,
                    risk_budget=risk_budget,
                    limits=limits,
                )
                for window in windows
            )
            rows.append(CandidateSensitivity(label, overrides, nets))
    return SensitivityReport(
        dataset=source.manifest.dataset,
        seed=seed,
        fold_ids=tuple(window.window_id for window in windows),
        rows=tuple(rows),
    )


def render_sensitivity(report: SensitivityReport) -> str:
    """Markdown table; lamports are integers, the median may be a half lamport."""
    lines = [
        f"# Sensitivity: {report.dataset} (seed {report.seed}, {len(report.fold_ids)} folds)",
        "",
        "Realized replay history over walk-forward folds; holdout not used; not a forecast.",
        "",
        "| set | overrides | min | median | max | spread | positive folds |",
        "|-----|-----------|-----|--------|-----|--------|----------------|",
    ]
    for row in report.rows:
        overrides = ", ".join(
            f"{section}.{key}={value}"
            for section, values in sorted(row.overrides.items())
            for key, value in sorted(dict(values or {}).items())
        )
        lines.append(
            f"| {row.label} | {overrides or 'desk defaults'} | {row.min_net} | {row.median_net} "
            f"| {row.max_net} | {row.spread} | {row.positive_folds}/{len(row.fold_net_lamports)} |"
        )
    spread = report.parameter_spread
    lines += ["", f"Parameter spread (max minus min median): {spread} lamports", ""]
    return "\n".join(lines)
