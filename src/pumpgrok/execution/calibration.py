"""Calibration measurements over recorded live datasets (ROADMAP P1-6).

Measures what a passive pump.fun log recording can show about the REVIEW execution
constants in ``execution/fees.py`` and ``execution/latency.py``, and says plainly what it
cannot. The recordings carry curve reserves (``S`` lamports, ``T`` token units) and a
receive timestamp per tick; they carry no fee transfer, trade size, signature or slot, and
the desk submitted nothing while recording. So venue fee, base and priority fee, landing
latency and drop probability are not observable here; only the curve move a fill would
see after a given latency (the adverse move the replay fill already prices) and the data
quality of the ticks are.

Deterministic: same files in, same report out. Reads files only; no network. Nothing here
changes a constant; ``docs/CALIBRATION.md`` is generated from :func:`render_calibration`.
"""

from __future__ import annotations

import itertools
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pumpgrok.backtest.manifest import dataset_digest
from pumpgrok.engine.models import PRICE_SCALE
from pumpgrok.execution.fees import BASE_FEE_LAMPORTS, COMPUTE_UNITS, VENUE_FEE_BPS
from pumpgrok.execution.latency import (
    LATENCY_MAX_S,
    LATENCY_MIN_S,
    LATENCY_MU,
    LATENCY_SIGMA,
    P_DROP,
)
from pumpgrok.replay.clock import parse_ts_utc

__all__ = ["HORIZONS_S", "CalibrationMeasure", "measure_calibration", "render_calibration"]

#: A standard pump.fun curve opens with 30 SOL of virtual SOL reserve. Mayhem-mode curves
#: run far below it (read off mainnet 2026-11-29, P1-1), so a smaller ``S`` is counted as a
#: Mayhem-mode tick, not a decode error, and is still priced.
INITIAL_VIRTUAL_SOL_LAMPORTS = 30_000_000_000

#: Latency horizons from the current model: the clip floor, the lognormal median and the
#: lognormal 95th percentile (z = 1.645), rounded to the millisecond.
HORIZONS_S: tuple[float, ...] = (
    LATENCY_MIN_S,
    round(math.exp(LATENCY_MU), 3),
    round(min(LATENCY_MAX_S, math.exp(LATENCY_MU + 1.645 * LATENCY_SIGMA)), 3),
)


@dataclass(frozen=True)
class MoveStats:
    """Signed curve move in bps from an entry tick to the curve state after ``horizon_s``."""

    horizon_s: float
    samples: int
    median_bps: int | None
    p90_abs_bps: int | None
    p95_abs_bps: int | None


@dataclass(frozen=True)
class CalibrationMeasure:
    dataset: str
    digest: str
    ticks: int
    mints: int
    priced_ticks: int
    small_s_ticks: int
    whole_second_stamps: bool
    median_gap_s: float | None
    moves: tuple[MoveStats, ...]


def _rank(values: Sequence[int], q: float) -> int | None:
    """Nearest-rank quantile over sorted values; None when empty."""
    if not values:
        return None
    return values[max(0, math.ceil(q * len(values)) - 1)]


def _price(event: dict[str, object]) -> int:
    """Scaled price from the virtual reserves; 0 when either reserve is missing or zero."""
    sol, tokens = int(str(event.get("S") or 0)), int(str(event.get("T") or 0))
    if sol <= 0 or tokens <= 0:
        return 0
    return sol * PRICE_SCALE // tokens


def _move_stats(series: dict[str, list[tuple[float, int]]], horizon_s: float) -> MoveStats:
    """Every priced tick is a hypothetical entry; the fill sees the last price at t + horizon.

    An entry counts only when the recording covers its horizon (a later tick of the mint
    exists at or past t + horizon), so the end of a recording never reads as a flat curve.
    """
    moves: list[int] = []
    for points in series.values():
        for i, (ts, price) in enumerate(points):
            target = ts + horizon_s
            if points[-1][0] < target:
                continue
            landed = price
            for later_ts, later_price in points[i + 1 :]:
                if later_ts > target:
                    break
                landed = later_price
            moves.append((landed - price) * 10_000 // price)
    moves.sort()
    magnitudes = sorted(abs(m) for m in moves)
    return MoveStats(
        horizon_s=horizon_s,
        samples=len(moves),
        median_bps=_rank(moves, 0.5),
        p90_abs_bps=_rank(magnitudes, 0.9),
        p95_abs_bps=_rank(magnitudes, 0.95),
    )


def measure_calibration(dataset_dir: Path) -> CalibrationMeasure:
    """Measure one recorded dataset directory holding ``events.jsonl``."""
    lines = (dataset_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines if line.strip()]
    series: dict[str, list[tuple[float, int]]] = {}
    priced = 0
    for event in sorted(events, key=lambda e: str(e["ts_utc"])):
        price = _price(event)
        if price <= 0:
            continue
        priced += 1
        series.setdefault(str(event["mint"]), []).append(
            (parse_ts_utc(str(event["ts_utc"])), price)
        )
    gaps = sorted(b[0] - a[0] for points in series.values() for a, b in itertools.pairwise(points))
    # Recorder stamps are whole seconds plus a microsecond tie-break counter.
    whole = all(str(e["ts_utc"])[20:26] < "001000" for e in events)
    return CalibrationMeasure(
        dataset=dataset_dir.name,
        digest=dataset_digest(dataset_dir),
        ticks=len(events),
        mints=len({str(e.get("mint")) for e in events}),
        priced_ticks=priced,
        small_s_ticks=sum(
            1 for e in events if 0 < int(str(e.get("S") or 0)) < INITIAL_VIRTUAL_SOL_LAMPORTS
        ),
        whole_second_stamps=whole,
        median_gap_s=round(gaps[len(gaps) // 2], 3) if gaps else None,
        moves=tuple(_move_stats(series, h) for h in HORIZONS_S),
    )


def _cell(value: object) -> str:
    return "n/a" if value is None else str(value)


def render_calibration(measures: Sequence[CalibrationMeasure]) -> str:
    """The ``docs/CALIBRATION.md`` body for the given datasets."""
    out = [
        "# Execution calibration (P1-6)",
        "",
        "Generated by `pumpgrok.execution.calibration.render_calibration` over the recorded",
        "live datasets; `tests/execution/test_calibration_doc.py` fails when this file and the",
        "generator disagree. Realized recordings only; nothing here is a forecast. No constant",
        "was changed.",
        "",
        "## Calibration datasets",
        "",
        "| dataset | dataset_digest | ticks | mints | priced ticks | S below 30 SOL "
        "| whole-second stamps | median tick gap s |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m in measures:
        out.append(
            f"| {m.dataset} | `{m.digest}` | {m.ticks} | {m.mints} | {m.priced_ticks} "
            f"| {m.small_s_ticks} "
            f"| {'yes' if m.whole_second_stamps else 'no'} | {_cell(m.median_gap_s)} |"
        )
    out += [
        "",
        "Priced ticks carry a virtual SOL and token reserve above zero; `S = 0` gives no",
        "price. `S below 30 SOL` counts Mayhem-mode curves: on 2026-11-29 their trade events",
        "(`mayhem_mode = true`, fee 0 bps) and a mainnet curve account showed virtual SOL far",
        "below the 30 SOL a standard curve opens with, with the same 279.9M-token gap between",
        "virtual and real token reserves, so the decode is consistent (P1-1). These ticks are",
        "priced. A mint can switch between modes within one recording.",
        "",
        "## Constants: measured vs current vs proposed",
        "",
        "| constant | current (REVIEW) | measured | proposed |",
        "|---|---|---|---|",
        f"| VENUE_FEE_BPS | {VENUE_FEE_BPS} | not observable: no fee transfer or trade size "
        "in the logs | keep |",
        f"| BASE_FEE_LAMPORTS | {BASE_FEE_LAMPORTS} | not observable: no transactions | keep |",
        f"| COMPUTE_UNITS | {COMPUTE_UNITS} | not observable: no transactions | keep |",
        f"| LATENCY_MU / LATENCY_SIGMA | ln({round(math.exp(LATENCY_MU), 3)}) / {LATENCY_SIGMA}"
        " | not observable: the desk submitted nothing | keep |",
        f"| LATENCY_MIN_S / LATENCY_MAX_S | {LATENCY_MIN_S} / {LATENCY_MAX_S} | not observable "
        "| keep |",
        f"| P_DROP | {P_DROP} | not observable: no submissions | keep |",
        "| partial fills | liquidity cap in the paper adapter | not observable | keep |",
        "",
        "Verdict: the data is too thin to support any proposed value. Every constant stays",
        "REVIEW.",
        "",
        "## What the recordings do show: curve move over the latency horizon",
        "",
        "Every priced tick is a hypothetical entry. The fill sees the last recorded price of",
        "the same mint at or before entry + horizon; entries whose horizon runs past the end",
        "of the recording are left out. Horizons are the current latency model's clip floor,",
        "median and 95th percentile. Signed median in bps (positive: the curve rose against",
        "a buyer), and the 90th / 95th percentile of the magnitude.",
        "",
        "| dataset | horizon s | samples | median bps | p90 abs bps | p95 abs bps |",
        "|---|---|---|---|---|---|",
    ]
    for m in measures:
        for s in m.moves:
            out.append(
                f"| {m.dataset} | {s.horizon_s} | {s.samples} | {_cell(s.median_bps)} "
                f"| {_cell(s.p90_abs_bps)} | {_cell(s.p95_abs_bps)} |"
            )
    out += [
        "",
        "The replay fill already prices this move: the paper adapter reads the curve after",
        "the drawn latency, so these figures need no constant of their own. They show how",
        "much the latency assumption matters.",
        "",
        "## Caveats",
        "",
        "- Stamps are receive times at whole-second resolution with a microsecond tie-break,",
        "  so moves at the 0.4 s floor only separate ticks by recorded order.",
        "- Datasets overlap: live-01thin samples live-01, live-04partial is a snapshot of",
        "  live-04. They are not independent samples.",
        "- All recordings come from one afternoon (2026-11-23 UTC) on one public RPC.",
        "- Mayhem-mode curves hold little virtual SOL, so one trade moves their price far",
        "  more than a standard curve's; they widen the tails. Fresh pump.fun curves also",
        "  move fast. Read the tails per curve mode before using them to size slippage.",
        "",
        "## Data needed to calibrate",
        "",
        "- Fees: confirmed pump.fun buy and sell transactions (`getTransaction`) with the fee",
        "  recipient transfer and the trade amounts (needs RPC access, see P1-1).",
        "- Latency and drop: the send time, landing slot and `blockTime` of submitted",
        "  transactions. A paper desk submits nothing, so this needs a signer boundary",
        "  (P4-4) and explicit approval.",
        "",
    ]
    return "\n".join(out)
