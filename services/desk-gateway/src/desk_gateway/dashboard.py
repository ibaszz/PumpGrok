"""Read-only research dashboard (ROADMAP P3-1, strategy-lab half of P3-3).

Server-rendered ASCII HTML over the paper ledger, opened with a read-only sqlite URI
(``read_events_readonly``), so a page view never writes the ledger or creates files.
Screens: overview, candidates, positions, journal, health, lab. Every page carries a
SIMULATED banner and a freshness stamp (render time, last ledger event, its age).
Ledger text is untrusted: the console primitives escape every cell. No script, no
external asset, a ``default-src 'none'`` CSP, and the console's paper-only check on
the finished page. Auth and routing live in ``server.py``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any

from desk_gateway.console import (
    FORBIDDEN_SUBSTRINGS,
    _assert_ascii_paper_only,
    page_css,
    render_badge,
    render_table,
)
from pumpgrok.ledger.reducer import LedgerState, initial_state, reduce
from pumpgrok.ledger.views import equity_lamports, positions
from pumpgrok.reporting.daily import read_events_readonly, read_initial_equity_readonly

__all__ = ["DASHBOARD_SCREENS", "DashboardSources", "render_dashboard"]

DASHBOARD_SCREENS: tuple[str, ...] = (
    "overview",
    "candidates",
    "positions",
    "journal",
    "health",
    "lab",
)

#: Newest rows shown on the candidates and journal screens.
ROW_LIMIT = 50
#: Ledger text cells are cut to this many characters (untrusted, possibly long).
TEXT_LIMIT = 160
SIMULATED = "SIMULATED"
CANDIDATE_KINDS = frozenset({"signal", "verdict", "lead"})

# console.token_css needs docs/design/tokens.json, which this repo does not ship; these
# literals fill the same custom properties page_css references.
_ROOT_CSS = (
    ":root{--color-background-primary:#ffffff;--color-text-default:#1a1a1a;"
    "--color-text-muted:#4a4a4a;--color-action-primary:#0b4f9c;--color-action-focus:#0b4f9c;"
    "--color-status-success:#1b6e20;--color-status-danger:#a11a1a;"
    "--color-status-warning:#7a4b00;--color-border-default:#6b6b6b;--space-0:0;"
    "--space-1:1px;--space-2:4px;--space-3:8px;--space-4:12px;--space-6:16px;"
    "--space-8:24px;--space-10:32px;--space-12:160px;--size-target-min:24px;"
    "--size-target-small:16px;--size-icon:16px;--font-family-mono:monospace;"
    "--font-size-base:16px;--font-size-small:14px;--motion-fade:none;--motion-slide:none;"
    "--motion-max:0s;}"
)


_FORBIDDEN_RE = re.compile("|".join(re.escape(w) for w in FORBIDDEN_SUBSTRINGS), re.IGNORECASE)


@dataclass(frozen=True)
class DashboardSources:
    """Where the dashboard reads: the paper ledger, the kill latch, backtest runs."""

    ledger_path: Path
    killswitch_path: Path
    backtest_dir: Path


@dataclass(frozen=True)
class _Snapshot:
    events: list[dict[str, Any]]
    state: LedgerState
    initial_equity: int


def _ascii(value: object, limit: int = TEXT_LIMIT) -> str:
    """Untrusted text as single-line ASCII within ``limit`` (escaping happens at render)."""
    text = " ".join(str(value).split())
    text = text.encode("ascii", "replace").decode("ascii")
    # The page-level paper-only check refuses these words; ledger text must not trip it.
    text = _FORBIDDEN_RE.sub("[redacted]", text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _snapshot(ledger_path: Path) -> _Snapshot:
    # shortcut: folds the whole ledger per page view; add a cached fold if pages get slow.
    events = read_events_readonly(ledger_path)
    initial = read_initial_equity_readonly(ledger_path) if events else 0
    state = initial_state(source="paper", initial_equity_lamports=initial, day_utc="")
    for event in events:
        state = reduce(state, event)
    return _Snapshot(events=events, state=state, initial_equity=initial)


def _stamp(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _age_s(ts_utc: str, now: float) -> str:
    try:
        then = datetime.fromisoformat(ts_utc.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return "unknown"
    return str(max(0, int(now - then)))


def _freshness(snapshot: _Snapshot, now: float) -> str:
    if not snapshot.events:
        return f"rendered {_stamp(now)}; ledger empty or absent"
    last = str(snapshot.events[-1]["ts_utc"])
    return f"rendered {_stamp(now)}; last ledger event {_ascii(last)} (age {_age_s(last, now)}s)"


def _table(table_id: str, columns: tuple[str, ...], rows: list[list[str]]) -> str:
    if not rows:
        return f'<p class="muted">No {escape(table_id)} rows.</p>'
    labelled = tuple(f"{column} ({SIMULATED})" for column in columns)
    return render_table(table_id, labelled, rows)


def _notes(snapshot: _Snapshot, kinds: frozenset[str] | None) -> list[Mapping[str, Any]]:
    notes = [
        event
        for event in snapshot.events
        if event["type"] == "JournalNote"
        and (kinds is None or str(event["payload"].get("note_kind", "")) in kinds)
    ]
    return list(reversed(notes))[:ROW_LIMIT]


def _overview(snapshot: _Snapshot, sources: DashboardSources) -> str:
    state = snapshot.state
    rows = [
        ["equity_lamports", str(equity_lamports(state))],
        ["cash_lamports", str(state.cash_lamports)],
        ["initial_equity_lamports", str(snapshot.initial_equity)],
        ["peak_equity_lamports", str(state.peak_equity_lamports)],
        ["open_positions", str(len(positions(state)))],
        ["trades_today", str(state.counters.trades_today)],
        ["ledger_events", str(len(snapshot.events))],
        ["halt_active", str(state.halt.active).lower()],
        ["kill_switch_active", str(state.kill_switch.active).lower()],
    ]
    return _table("overview", ("figure", "value"), rows)


def _candidates(snapshot: _Snapshot, sources: DashboardSources) -> str:
    rows = []
    for event in _notes(snapshot, CANDIDATE_KINDS):
        payload = event["payload"]
        refs = payload.get("refs") or [""]
        rows.append(
            [
                _ascii(event["ts_utc"]),
                _ascii(payload.get("seat", "")),
                _ascii(payload.get("note_kind", "")),
                _ascii(refs[0] if isinstance(refs, list) and refs else ""),
                _ascii(payload.get("text", "")),
            ]
        )
    return _table("candidates", ("ts_utc", "seat", "kind", "subject", "text"), rows)


def _positions(snapshot: _Snapshot, sources: DashboardSources) -> str:
    rows = [
        [
            _ascii(pos.mint),
            str(pos.token_units),
            str(pos.cost_basis_lamports),
            str(pos.last_mtm_lamports),
            _ascii(pos.last_mtm_ts_utc or "none"),
            str(pos.mtm_frozen).lower(),
        ]
        for pos in sorted(positions(snapshot.state).values(), key=lambda p: p.mint)
    ]
    columns = ("mint", "token_units", "cost_basis_lamports", "mark_lamports", "mark_ts", "frozen")
    return _table("positions", columns, rows)


def _journal(snapshot: _Snapshot, sources: DashboardSources) -> str:
    rows = [
        [
            _ascii(event["ts_utc"]),
            _ascii(event["payload"].get("seat", "")),
            _ascii(event["payload"].get("note_kind", "")),
            _ascii(event["payload"].get("text", "")),
        ]
        for event in _notes(snapshot, None)
    ]
    return _table("journal", ("ts_utc", "seat", "kind", "text"), rows)


def _health(snapshot: _Snapshot, sources: DashboardSources) -> str:
    state = snapshot.state
    breakers = ",".join(f"{k}={v.state}" for k, v in sorted(state.breakers.items())) or "none"
    rows = [
        ["ledger_present", str(sources.ledger_path.exists()).lower()],
        ["ledger_events", str(len(snapshot.events))],
        ["last_event_ts", _ascii(snapshot.events[-1]["ts_utc"]) if snapshot.events else "none"],
        ["last_mark_ts", _ascii(state.last_mtm_ts_utc or "none")],
        ["halt", _ascii(f"{state.halt.active} {state.halt.reason}".strip()).lower()],
        ["kill_latch_file", str(sources.killswitch_path.exists()).lower()],
        ["breakers", _ascii(breakers)],
        ["unknown_event_types", str(len(state.unknown_events))],
    ]
    return _table("health", ("check", "value"), rows)


def _lab_row(run_dir: Path) -> list[str] | None:
    """One backtest run: manifest identity, trial count and the holdout equity change."""
    trials_path = run_dir / "trials.jsonl"
    try:
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        trials_text = trials_path.read_text(encoding="utf-8") if trials_path.exists() else ""
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, dict):
        return None
    trials = len(trials_text.splitlines())
    holdout = _snapshot(run_dir / "holdout.sqlite")
    net = equity_lamports(holdout.state) - holdout.initial_equity if holdout.events else None
    return [
        _ascii(manifest.get("run_id", run_dir.name), 64),
        _ascii(manifest.get("dataset", "")),
        _ascii(manifest.get("seed", "")),
        str(trials),
        "not-applicable" if net is None else str(net),
        _ascii(manifest.get("param_set_hash", ""), 16),
    ]


def _lab(snapshot: _Snapshot, sources: DashboardSources) -> str:
    del snapshot
    run_dirs = sorted(p for p in sources.backtest_dir.glob("*") if p.is_dir())
    rows = [row for row in (_lab_row(path) for path in run_dirs) if row is not None]
    columns = ("run_id", "dataset", "seed", "trials", "holdout_net_lamports", "param_set_hash")
    note = (
        '<p class="muted">Recorded backtest runs under the backtest directory; realized '
        "replay history, not a forecast. Sensitivity reports print to stdout only: run "
        "pumpgrok backtest --fixture DATASET --sensitivity FOLDS.</p>"
    )
    return note + _table("lab", columns, rows)


_RENDERERS = {
    "overview": _overview,
    "candidates": _candidates,
    "positions": _positions,
    "journal": _journal,
    "health": _health,
    "lab": _lab,
}


def _nav(current: str) -> str:
    links = [
        f"<strong>{name}</strong>" if name == current else f'<a href="/dashboard/{name}">{name}</a>'
        for name in DASHBOARD_SCREENS
    ]
    return "<nav>" + " | ".join(links) + "</nav>"


def render_dashboard(screen: str, sources: DashboardSources, *, now: float) -> str | None:
    """One dashboard page as ASCII HTML, or None for an unknown screen."""
    renderer = _RENDERERS.get(screen)
    if renderer is None:
        return None
    snapshot = _snapshot(sources.ledger_path)
    parts: Sequence[str] = (
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        f"<title>{screen} - PumpGrok research dashboard</title>",
        f"<style>{_ROOT_CSS}\n{page_css()}</style>",
        "</head>",
        "<body>",
        f"<h1>PumpGrok research dashboard: {screen}</h1>",
        _nav(screen),
        render_badge(f"{SIMULATED}: paper desk data, read-only, no real funds"),
        f'<p class="muted">{escape(_freshness(snapshot, now))}</p>',
        "<main>",
        renderer(snapshot, sources),
        "</main>",
        "</body>",
        "</html>",
    )
    page = "\n".join(parts)
    _assert_ascii_paper_only(page)
    return page
