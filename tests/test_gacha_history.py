"""Tests for persistent Gacha pull history archive, stats, CSV export, and bridge sync (Issue #7)."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from muvluv_assist.solver.account_sync import (
    load_account_snapshot,
    parse_account_snapshot,
    save_account_snapshot,
)
from muvluv_assist.solver.gacha_history import (
    CSV_COLUMNS,
    GachaHistoryStore,
    compute_summary,
    export_gacha_history_csv,
    load_gacha_history,
    save_gacha_history,
    summarize_by_banner,
)
from muvluv_assist.win32.input import DirectBridgeInputController


def _roll(
    roll_id: int,
    *,
    banner_name: str = "Pickup Gacha",
    banner_type: str = "Pickup",
    rolled_at: str = "2026-12-17T02:30:00+00:00",
    results: list[dict[str, Any]] | None = None,
    is_free: bool = False,
    is_paid_only: bool = False,
) -> dict[str, Any]:
    return {
        "id": roll_id,
        "rolled_at": rolled_at,
        "gacha_detail_master_id": 1001,
        "gacha_master_id": 100,
        "banner_name": banner_name,
        "banner_type": banner_type,
        "is_free": is_free,
        "is_paid_only": is_paid_only,
        "results": results
        if results is not None
        else [
            {
                "slot": 1,
                "character_master_id": 100000 + roll_id,
                "character_name": f"Unit {roll_id}",
                "rarity": 1,
                "is_style_card": False,
            }
        ],
    }


def test_overlapping_five_roll_window_preserves_full_archive_and_deduplicates():
    store = GachaHistoryStore()

    first_window = [_roll(i, rolled_at=f"2026-12-17T01:0{i}:00+00:00") for i in range(1, 6)]
    added, total = store.merge_rolls(first_window)
    assert (added, total) == (5, 5)

    # Second window evicts rolls 1..2 and introduces 6..7 while overlapping 3..5
    second_window = [_roll(i, rolled_at=f"2026-12-17T01:0{i}:00+00:00") for i in range(3, 8)]
    added2, total2 = store.merge_rolls(second_window)
    assert (added2, total2) == (2, 7)

    # Re-merging duplicate rolls adds nothing
    added3, total3 = store.merge_rolls(second_window)
    assert (added3, total3) == (0, 7)

    # Sorted descending by integer id
    assert [r.id for r in store.rolls] == [7, 6, 5, 4, 3, 2, 1]


def test_per_banner_stats_and_pity_counter():
    store = GachaHistoryStore()
    store.merge_rolls(
        [
            _roll(
                10,
                banner_name="Pickup A",
                rolled_at="2026-12-17T01:00:00+00:00",
                results=[
                    {"slot": 1, "character_master_id": 1, "character_name": "R1", "rarity": 1, "is_style_card": False},
                    {"slot": 2, "character_master_id": 2, "character_name": "SSR1", "rarity": 5, "is_style_card": False},
                    {"slot": 3, "character_master_id": 3, "character_name": "SR1", "rarity": 3, "is_style_card": True},
                ],
            ),
            _roll(
                12,
                banner_name="Pickup A",
                rolled_at="2026-12-17T02:00:00+00:00",
                results=[
                    {"slot": 1, "character_master_id": 4, "character_name": "SR2", "rarity": 3, "is_style_card": False},
                    {"slot": 2, "character_master_id": 5, "character_name": "R2", "rarity": 1, "is_style_card": False},
                ],
            ),
            _roll(
                11,
                banner_name="Standard",
                banner_type="Standard",
                rolled_at="2026-12-17T01:30:00+00:00",
                results=[
                    {"slot": 1, "character_master_id": 6, "character_name": "R3", "rarity": 1, "is_style_card": False},
                ],
            ),
        ]
    )

    overall = compute_summary(store.rolls)
    assert overall.total_rolls == 3
    assert overall.total_pulls == 6
    assert overall.ssr_count == 1
    assert overall.sr_count == 2
    assert overall.r_count == 3
    assert overall.style_card_count == 1
    assert overall.ssr_rate_pct == round((1 / 6) * 100.0, 2)
    # Newest -> oldest: roll 12 (slot 2 R2, slot 1 SR2), roll 11 (slot 1 R3), roll 10 (slot 3 SR1, slot 2 SSR1!)
    assert overall.pulls_since_last_ssr == 4
    assert overall.latest_rolled_at == "2026-12-17T02:00:00+00:00"

    by_banner = summarize_by_banner(store)
    assert [s.banner_name for s in by_banner] == ["Pickup A", "Standard"]

    pickup = summarize_by_banner(store, "Pickup A")[0]
    assert pickup.total_rolls == 2
    assert pickup.total_pulls == 5
    assert pickup.ssr_count == 1
    assert pickup.pulls_since_last_ssr == 3

    standard = summarize_by_banner(store, "Standard")[0]
    assert standard.ssr_count == 0
    assert standard.pulls_since_last_ssr == 1


def test_json_roundtrip_and_csv_export(tmp_path: Path):
    store = GachaHistoryStore()
    store.merge_rolls(
        [
            _roll(1, banner_name="Banner A", results=[{"slot": 1, "character_master_id": 101, "character_name": "Meiya", "rarity": 5, "is_style_card": False}]),
            _roll(2, banner_name="Banner B", is_free=True, results=[{"slot": 1, "character_master_id": 102, "character_name": "Sumika", "rarity": 3, "is_style_card": True}]),
        ]
    )

    json_path = tmp_path / "nested" / "gacha_history.json"
    save_gacha_history(store, json_path)
    reloaded = load_gacha_history(json_path)
    assert [r.id for r in reloaded.rolls] == [2, 1]
    assert reloaded.rolls[0].is_free is True
    assert reloaded.rolls[1].results[0].character_name == "Meiya"

    csv_all = tmp_path / "all.csv"
    count_all = export_gacha_history_csv(reloaded, csv_all)
    assert count_all == 2
    with csv_all.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    assert tuple(rows[0]) == CSV_COLUMNS
    assert len(rows) == 3

    csv_filtered = tmp_path / "banner_a.csv"
    count_a = export_gacha_history_csv(reloaded, csv_filtered, banner_name="Banner A")
    assert count_a == 1
    with csv_filtered.open("r", encoding="utf-8", newline="") as fh:
        rows_a = list(csv.reader(fh))
    assert len(rows_a) == 2
    assert rows_a[1][2] == "Banner A"
    assert rows_a[1][6] == "Meiya"


def test_account_snapshot_gacha_rolls_and_bridge_endpoint(tmp_path: Path, monkeypatch):
    roll = _roll(99, banner_name="Limited Pickup")
    snap = parse_account_snapshot({"ok": True, "gacha_rolls": [roll]})
    assert snap.gacha_rolls == [roll]

    out = tmp_path / "account_snapshot.json"
    save_account_snapshot(snap, out)
    loaded = load_account_snapshot(out)
    assert loaded is not None
    assert loaded.gacha_rolls == [roll]

    ctrl = DirectBridgeInputController(cooldown_sec=0.0, bridge_url="http://127.0.0.1:8766")
    called: list[str] = []

    def fake_get(path: str):
        called.append(path)
        return {"ok": True, "memory_db_ready": True, "gacha_rolls": [roll]}

    monkeypatch.setattr(ctrl, "_get_json", fake_get)
    res = ctrl.get_gacha_history()
    assert called == ["/gacha/history"]
    assert res == {"ok": True, "memory_db_ready": True, "gacha_rolls": [roll]}


def test_character_rarities_enum_mapping():
    store = GachaHistoryStore()
    store.merge_rolls(
        [
            _roll(
                100,
                banner_name="Live Roll Structure",
                rolled_at="2026-12-21T03:00:00+00:00",
                results=[
                    {"slot": 1, "character_master_id": 10, "character_name": "RUnit", "rarity": 1, "is_style_card": False},
                    {"slot": 2, "character_master_id": 11, "character_name": "RPlusUnit", "rarity": 2, "is_style_card": False},
                    {"slot": 3, "character_master_id": 12, "character_name": "SrUnit", "rarity": 3, "is_style_card": False},
                    {"slot": 4, "character_master_id": 13, "character_name": "SrPlusUnit", "rarity": 4, "is_style_card": False},
                    {"slot": 5, "character_master_id": 14, "character_name": "SsrUnit", "rarity": 5, "is_style_card": False},
                    {"slot": 6, "character_master_id": 15, "character_name": "SsrPlusUnit", "rarity": 6, "is_style_card": False},
                    {"slot": 7, "character_master_id": 16, "character_name": "UrUnit", "rarity": 7, "is_style_card": False},
                ],
            ),
        ]
    )
    summary = compute_summary(store.rolls)
    assert summary.total_pulls == 7
    assert summary.ssr_count == 3  # rarities 5, 6, 7
    assert summary.sr_count == 2   # rarities 3, 4
    assert summary.r_count == 2    # rarities 1, 2
    assert summary.pulls_since_last_ssr == 0
