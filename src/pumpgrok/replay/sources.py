"""Ordered fixture event source and fixture curve reads (paper-engine.md 4.3, PAPER-004).

:class:`FixtureEventSource` is a thin view over a verified
:class:`FixtureDataset`: events are already sha256-checked and ts_utc-ordered
by :func:`load_dataset`. :class:`FixtureCurveSource` binds the paper adapter's
curve reads to those same ticks: the latest tick for a mint at or before the
virtual clock, so a fill and its risk check price from recorded reserves only.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterator
from typing import Any

from pumpgrok.core.ids import Clock
from pumpgrok.execution.paper_adapter import CurveSnapshot
from pumpgrok.replay.fixtures import FixtureDataset, event_epoch

__all__ = ["FixtureCurveSource", "FixtureEventSource"]


class FixtureEventSource:
    """Yield verified fixture events in manifest order."""

    def __init__(self, dataset: FixtureDataset) -> None:
        self._dataset = dataset

    @property
    def name(self) -> str:
        """Dataset name from the manifest."""
        return self._dataset.manifest.dataset

    def __len__(self) -> int:
        return len(self._dataset.events)

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self._dataset.events)

    def timestamps(self) -> list[float]:
        """Epoch stamp of every event, in stored order."""
        return [event_epoch(event) for event in self._dataset.events]


class FixtureCurveSource:
    """Curve reads from fixture ticks: the latest tick per mint at or before ``now``.

    Satisfies the paper adapter's ``PriceSource`` protocol and the synchronous
    reserves lookup the risk engine uses. A tick without integer reserves never
    prices; a mint with no tick at or before ``now`` has no curve (fail closed).
    """

    def __init__(self, dataset: FixtureDataset, clock: Clock) -> None:
        self._clock = clock
        # Per-mint ticks in dataset order (already ts-sorted), searched by bisect.
        self._by_mint: dict[str, _Series] = {}
        self._open_by_mint: dict[str, _Series] = {}
        for event in dataset.events:
            if not _has_reserves(event):
                continue
            stamp, mint = event_epoch(event), event.get("mint")
            _append(self._by_mint, mint, stamp, event)
            if not event.get("complete", False):
                _append(self._open_by_mint, mint, stamp, event)

    def _at_or_before(
        self, index: dict[str, _Series], mint: str
    ) -> tuple[float, dict[str, Any]] | None:
        series = index.get(mint)
        if series is None:
            return None
        i = bisect.bisect_right(series[0], self._clock.now())
        return None if i == 0 else (series[0][i - 1], series[1][i - 1])

    def _latest(self, mint: str) -> CurveSnapshot | None:
        best = self._at_or_before(self._by_mint, mint)
        if best is None:
            return None
        stamp, event = best
        return CurveSnapshot(
            mint=mint,
            s_lamports=int(event["S"]),
            t_units=int(event["T"]),
            complete=bool(event.get("complete", False)),
            source="fixture",
            ts=stamp,
        )

    async def curve(self, mint: str) -> CurveSnapshot | None:
        """Adapter curve read at the current virtual time."""
        return self._latest(mint)

    def reserves(self, mint: str) -> tuple[int, int] | None:
        """Synchronous ``(sol_lamports, token_units)`` for the risk liquidity floor."""
        snapshot = self._latest(mint)
        if snapshot is None:
            return None
        return snapshot.s_lamports, snapshot.t_units

    def last_open_reserves(self, mint: str) -> tuple[int, int] | None:
        """Reserves of the latest tick at or before ``now`` that still had the curve open.

        A graduated position closes at these reserves, the last price before the curve
        completed (``close_on_graduation``). None when no open tick exists yet.
        """
        best = self._at_or_before(self._open_by_mint, mint)
        if best is None:
            return None
        return int(best[1]["S"]), int(best[1]["T"])


#: Parallel (stamps, events) lists for one mint.
_Series = tuple[list[float], list[dict[str, Any]]]


def _append(index: dict[str, _Series], mint: Any, stamp: float, event: dict[str, Any]) -> None:
    stamps, events = index.setdefault(mint, ([], []))
    stamps.append(stamp)
    events.append(event)


def _has_reserves(event: dict[str, Any]) -> bool:
    for key in ("S", "T"):
        value = event.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            return False
    return True
