"""P3-2 daily summary: ``report --daily --notify`` sends the rendered report once per period."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

import pytest

from pumpgrok.cli import main, verbs_ops
from pumpgrok.replay.clock import FixtureClock
from pumpgrok.tools.notify.notifier import PAPER_PREFIX, Notifier

CHAT = "123456"


class _Recording(Notifier):
    def __init__(self, alert_file: Path, *, fail: bool = False) -> None:
        super().__init__(
            allowlist=[CHAT], clock=FixtureClock(1_769_900_000.0), alert_file=alert_file
        )
        self.sent: list[str] = []
        self.fail = fail

    async def send_telegram(self, chat_id: str, text: str) -> None:
        if self.fail:
            raise RuntimeError("down")
        self.sent.append(text)

    async def send_webhook(self, url: str, payload: dict[str, Any]) -> None:
        raise AssertionError("no webhook in this test")


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> tuple[int, str]:
    monkeypatch.chdir(tmp_path)
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, err.getvalue()


def _patch(monkeypatch: pytest.MonkeyPatch, notifier: Notifier) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake(settings: Any, **kwargs: Any) -> Notifier:
        calls.append(kwargs)
        return notifier

    monkeypatch.setattr(verbs_ops, "build_notifier", fake)
    return calls


def test_daily_report_is_sent_as_a_report_alert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notifier = _Recording(tmp_path / "alerts.jsonl")
    _patch(monkeypatch, notifier)
    code, _ = _run(tmp_path, monkeypatch, ["report", "--daily", "--day", "2026-11-28", "--notify"])
    assert code == 0
    assert len(notifier.sent) == 1
    assert notifier.sent[0].startswith(f"{PAPER_PREFIX}# PumpGrok paper report - daily - ")
    record = json.loads((tmp_path / "alerts.jsonl").read_text().splitlines()[0])
    assert record["kind"] == "report"


def test_failed_sink_exits_nonzero_and_names_the_sink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, _Recording(tmp_path / "alerts.jsonl", fail=True))
    code, err = _run(tmp_path, monkeypatch, ["report", "--weekly", "--notify"])
    assert code == 1
    assert f"report notify: {CHAT} failed: RuntimeError" in err


def test_long_report_is_truncated_for_telegram(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notifier = _Recording(tmp_path / "alerts.jsonl")
    _patch(monkeypatch, notifier)
    monkeypatch.setattr(verbs_ops, "render_daily", lambda report: "x" * 9000)
    code, _ = _run(tmp_path, monkeypatch, ["report", "--daily", "--notify"])
    assert code == 0
    text = notifier.sent[0].removeprefix(PAPER_PREFIX)
    assert len(text) == verbs_ops.REPORT_NOTIFY_MAX_CHARS
    assert text.endswith("full report via report --out)")


def test_empty_allowlist_records_locally_and_touches_no_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real builder: no allowlist means stdout plus var/desk/alerts.jsonl only."""
    monkeypatch.delenv("PUMPGROK_NOTIFY__ALLOWLIST", raising=False)
    code, _ = _run(tmp_path, monkeypatch, ["report", "--daily", "--notify"])
    assert code == 0
    record = json.loads((tmp_path / "var" / "desk" / "alerts.jsonl").read_text())
    assert record["kind"] == "report"


def test_without_notify_nothing_is_sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch(monkeypatch, _Recording(tmp_path / "alerts.jsonl"))
    code, _ = _run(tmp_path, monkeypatch, ["report", "--daily"])
    assert code == 0
    assert calls == []
