"""P3-1 read-only research dashboard and the P3-3 strategy-lab screen."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from desk_gateway.dashboard import DASHBOARD_SCREENS, DashboardSources, render_dashboard
from pumpgrok.ledger.store import LedgerStore

NOW = 1_769_900_000.0
HTTP_OK = 200
HTTP_UNAUTHORIZED = 401
HTTP_NOT_FOUND = 404
HOSTILE = "<script>alert(1)</script> leaks a private key"


def _note(store: LedgerStore, key: str, kind: str, text: str) -> None:
    store.append(
        ts_utc="2026-02-01T00:00:00Z",
        source="paper",
        correlation_id="dash-test",
        idempotency_key=key,
        type="JournalNote",
        payload={
            "source": "paper",
            "seat": "bot-08-signal",
            "note_kind": kind,
            "text": text,
            "refs": ["MintAAA"],
        },
    )


def _get(base_url: str, path: str, token: str | None) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    return httpx.get(f"{base_url}{path}", headers=headers)


@pytest.mark.parametrize("token", [None, "wrong-token"])
def test_dashboard_refuses_without_a_seat_token(gateway: Any, token: str | None) -> None:
    base_url, *_ = gateway
    for screen in ("", "/overview", "/lab", "/nope"):
        assert _get(base_url, f"/dashboard{screen}", token).status_code == HTTP_UNAUTHORIZED


def test_every_screen_renders_simulated_and_stamped(gateway: Any) -> None:
    base_url, tokens, *_ = gateway
    token = next(iter(tokens.values()))
    for screen in DASHBOARD_SCREENS:
        response = _get(base_url, f"/dashboard/{screen}", token)
        assert response.status_code == HTTP_OK, screen
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-store"
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert "SIMULATED" in response.text
        assert "rendered " in response.text
        assert "<script" not in response.text.lower()
    assert _get(base_url, "/dashboard/unknown", token).status_code == HTTP_NOT_FOUND


def test_dashboard_has_no_write_verbs(gateway: Any) -> None:
    base_url, tokens, *_ = gateway
    token = next(iter(tokens.values()))
    headers = {"Authorization": f"Bearer {token}"}
    for verb in ("POST", "PUT", "DELETE", "PATCH"):
        status = httpx.request(verb, f"{base_url}/dashboard/overview", headers=headers).status_code
        assert status in (HTTP_NOT_FOUND, 405), verb


def test_ledger_text_is_escaped_and_redacted(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.sqlite"
    store = LedgerStore(str(ledger))
    try:
        _note(store, "k1", "signal", HOSTILE)
        _note(store, "k2", "note", "plain journal line")
    finally:
        store.close()
    sources = DashboardSources(ledger, tmp_path / "KILLSWITCH", tmp_path / "backtest")
    candidates = render_dashboard("candidates", sources, now=NOW)
    journal = render_dashboard("journal", sources, now=NOW)
    assert candidates is not None and journal is not None
    for page in (candidates, journal):
        assert "<script>" not in page
        assert "&lt;script&gt;" in page
        assert "[redacted]" in page
        assert "private key" not in page.lower()
    assert "plain journal line" in journal
    assert "plain journal line" not in candidates  # only signal / verdict / lead kinds
    assert "last ledger event 2026-02-01T00:00:00Z" in journal


def test_absent_ledger_renders_and_creates_nothing(tmp_path: Path) -> None:
    sources = DashboardSources(tmp_path / "ledger.sqlite", tmp_path / "K", tmp_path / "bt")
    page = render_dashboard("overview", sources, now=NOW)
    assert page is not None
    assert "ledger empty or absent" in page
    assert list(tmp_path.iterdir()) == []
    assert render_dashboard("nope", sources, now=NOW) is None


def test_lab_lists_recorded_backtest_runs(tmp_path: Path) -> None:
    run = tmp_path / "backtest" / "run-1"
    run.mkdir(parents=True)
    manifest = {"run_id": "run-1", "dataset": "smoke-10m", "seed": 7, "param_set_hash": "ab" * 32}
    (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (run / "trials.jsonl").write_text('{"n": 1}\n{"n": 2}\n', encoding="utf-8")
    (tmp_path / "backtest" / "broken").mkdir()
    (tmp_path / "backtest" / "broken" / "manifest.json").write_text("{", encoding="utf-8")
    sources = DashboardSources(tmp_path / "ledger.sqlite", tmp_path / "K", tmp_path / "backtest")
    page = render_dashboard("lab", sources, now=NOW)
    assert page is not None
    assert "<td>run-1</td><td>smoke-10m</td><td>7</td><td>2</td><td>not-applicable</td>" in page
    assert "broken" not in page
    assert "not a forecast" in page
