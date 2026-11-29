"""P1-6: docs/CALIBRATION.md is the generator's output over the recorded live datasets."""

from __future__ import annotations

from pathlib import Path

from pumpgrok.execution.calibration import (
    HORIZONS_S,
    measure_calibration,
    render_calibration,
)

ROOT = Path(__file__).resolve().parents[2]
REPLAY = ROOT / "tests" / "fixtures" / "replay"
DATASETS = ("live-01", "live-01thin", "live-02", "live-03", "live-04", "live-04partial")


def _render() -> str:
    return render_calibration([measure_calibration(REPLAY / name) for name in DATASETS])


def test_calibration_doc_matches_the_generator() -> None:
    doc = (ROOT / "docs" / "CALIBRATION.md").read_text(encoding="utf-8")
    assert doc == _render(), "regenerate: uv run python -m tests.execution.test_calibration_doc"


def test_measure_is_deterministic_and_counts_only_covered_horizons(tmp_path: Path) -> None:
    rows = [
        '{"S": 30000000000, "T": 1000, "mint": "m", "ts_utc": "2026-01-01T00:00:00.000000Z"}',
        '{"S": 0, "T": 1000, "mint": "m", "ts_utc": "2026-01-01T00:00:00.000001Z"}',
        '{"S": 33000000000, "T": 1000, "mint": "m", "ts_utc": "2026-01-01T00:00:01.000000Z"}',
        '{"S": 36300000000, "T": 1000, "mint": "m", "ts_utc": "2026-01-01T00:00:05.000000Z"}',
    ]
    (tmp_path / "events.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    first = measure_calibration(tmp_path)
    assert first == measure_calibration(tmp_path)
    assert (first.ticks, first.priced_ticks, first.whole_second_stamps) == (4, 3, True)
    assert first.small_s_ticks == 0
    floor = first.moves[0]
    assert floor.horizon_s == HORIZONS_S[0]
    # entries at 0 s and 1 s have a later tick past +0.4 s; the 5 s tick does not
    assert floor.samples == 2
    assert floor.median_bps == 0  # 0.4 s after 0 s and 1 s nothing new has landed
    # at the 1.2 s median horizon the 0 s entry lands on the 1 s tick: +10%
    assert first.moves[1].p90_abs_bps == 1000


def test_mayhem_reserve_is_priced_and_zero_is_not(tmp_path: Path) -> None:
    rows = [
        '{"S": 1974642465, "T": 1073000000000000, "mint": "m", "ts_utc": "2026-01-01T00:00:00Z"}',
        '{"S": 0, "T": 1073000000000000, "mint": "n", "ts_utc": "2026-01-01T00:00:01Z"}',
    ]
    (tmp_path / "events.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    measure = measure_calibration(tmp_path)
    assert (measure.priced_ticks, measure.small_s_ticks) == (1, 1)


if __name__ == "__main__":
    (ROOT / "docs" / "CALIBRATION.md").write_text(_render(), encoding="utf-8")
