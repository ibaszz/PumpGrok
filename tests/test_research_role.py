"""P2-6: the STRATEGY_RESEARCHER role is read-only and the registry enforces it."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[0]))

from pumpgrok.core.errors import PermissionDenied
from pumpgrok.core.manifests import (
    EXPECTED_SEAT_IDS,
    RESEARCH_HOST_SEAT,
    STRATEGY_RESEARCHER_TOOLS,
    load_bot_manifests,
    research_manifest,
)
from pumpgrok.core.side_effect import SideEffect
from registry_harness import ROSTERS_DIR, build_full_registry, resolve

WRITE_PREFIXES = (
    "exec.place",
    "exec.cancel",
    "notify.",
    "journal.append",
    "portfolio.ledger_write",
)


def test_roster_is_read_only_with_no_write_exec_or_alert_tool() -> None:
    role = research_manifest(load_bot_manifests(ROSTERS_DIR))
    names = [grant.name for grant in role.allowed_tools]
    assert names == list(STRATEGY_RESEARCHER_TOOLS)
    assert all(grant.side_effect is SideEffect.READ for grant in role.allowed_tools)
    assert not [name for name in names if name.startswith(WRITE_PREFIXES)]
    assert role.writes_to_exchange is False
    assert role.id == RESEARCH_HOST_SEAT


def test_desk_stays_ten_seats() -> None:
    assert len(EXPECTED_SEAT_IDS) == 10
    assert RESEARCH_HOST_SEAT in EXPECTED_SEAT_IDS


def test_registry_resolves_reads_and_refuses_the_hosts_writes(tmp_path: Path) -> None:
    reg, _, manifests = build_full_registry(tmp_path)
    role = research_manifest(manifests)
    for name in STRATEGY_RESEARCHER_TOOLS:
        assert resolve(reg, role, name, max_side_effect=SideEffect.READ).spec.name == name
    for name in ("notify.alert", "journal.append", "desk.memory_retain", "exec.place"):
        with pytest.raises(PermissionDenied):
            resolve(reg, role, name)


def test_a_declared_tool_without_a_read_grant_fails_closed() -> None:
    manifests = load_bot_manifests(ROSTERS_DIR)
    host = manifests[RESEARCH_HOST_SEAT]
    narrowed = host.model_copy(
        update={"allowed_tools": [g for g in host.allowed_tools if g.name != "portfolio.pnl"]}
    )
    with pytest.raises(ValueError, match=r"portfolio\.pnl is not a read grant"):
        research_manifest({**manifests, RESEARCH_HOST_SEAT: narrowed})
