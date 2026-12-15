"""Tests for persistent area-aware TuneUpTracker and fast-exit integration."""

from __future__ import annotations

from pathlib import Path

from muvluv_assist.config import TuneUpConfig, TuneUpRule
from muvluv_assist.logging_setup import AssistLogger
from muvluv_assist.maze.tuneup import TuneUpSpender
from muvluv_assist.maze.tuneup_tracker import TuneUpTracker, parse_level_ratio
from muvluv_assist.vision.ocr import OcrEngine
from muvluv_assist.vision.roi import pil_to_bgr
from tests.test_runner import RecordingInput, _make_tuneup_frame


def test_parse_level_ratio():
    assert parse_level_ratio("Lv20/50") == (20, 50)
    assert parse_level_ratio("Lv 40 / 60") == (40, 60)
    assert parse_level_ratio("LvMAX") == (None, None)


def test_tracker_persistence_area_invalidation_and_daily_rollover(tmp_path: Path):
    state_path = tmp_path / "tuneup_state.json"
    tracker = TuneUpTracker.load(state_path)
    tracker.on_area_seen(49)
    tracker.record_item("Mining", None, "Mining Rate (Funds)", current_lv=20, max_lv=20, is_maxed=True)
    tracker.record_item("Artifacts", "Physical", "Artifact - ATK", current_lv=15, max_lv=20, is_maxed=False)
    tracker.mark_daily_exhausted("Skill Report I")

    reloaded = TuneUpTracker.load(state_path)
    assert reloaded.last_area == 49
    assert reloaded.is_item_done("Mining", None, "Mining Rate (Funds)") is True
    assert reloaded.is_item_done("Artifacts", "Physical", "Artifact - ATK", target_mode="level", target_level=15) is True
    assert reloaded.is_item_done("Artifacts", "Physical", "Artifact - ATK", target_mode="level", target_level=18) is False
    assert reloaded.is_item_done("Artifacts", "Physical", "Artifact - ATK", target_mode="skip") is True
    assert reloaded.is_item_done("Daily", "Skill Report I", "Aggressive Skill Report I") is True

    # Advancing to Area 50 invalidates is_maxed flags so new caps are re-checked.
    assert reloaded.on_area_seen(50) is True
    assert reloaded.is_item_done("Mining", None, "Mining Rate (Funds)") is False

    # Date rollover clears daily_exhausted.
    assert reloaded.rollover_daily_if_needed("2099-01-01") is True
    assert reloaded.is_item_done("Daily", "Skill Report I", "Aggressive Skill Report I") is False

    reloaded.reset()
    assert reloaded.last_area == 0
    assert reloaded.items == {}


def test_tuneup_spender_fast_exits_when_all_targets_done_in_tracker(tmp_path: Path):
    state_path = tmp_path / "tuneup_state.json"
    tracker = TuneUpTracker.load(state_path)
    tracker.record_item("Mining", None, "Mining Rate (Funds)", current_lv=20, max_lv=20, is_maxed=True)

    cfg = TuneUpConfig(
        use_tracker=True,
        sweep_type_gear_fallback=False,
        priority_queue=[TuneUpRule(tab="Mining", item="Mining Rate (Funds)")],
    )
    frame = pil_to_bgr(_make_tuneup_frame(500))
    inp = RecordingInput()
    logger = AssistLogger(tmp_path / "logs")
    try:
        spender = TuneUpSpender(
            cfg,
            OcrEngine(),
            inp,  # type: ignore[arg-type]
            logger,
            settle_sec=0.0,
            sleep_fn=lambda _s: None,
            tracker=tracker,
        )
        rem = spender.run_spend_session(101, (1920, 1013), lambda: frame)
        assert rem == 500
        # Fast exit only clicks Done (1755, 931), zero tab/sub-tab clicks.
        assert [xy for _, xy, _ in inp.clicks] == [(1755, 931)]
    finally:
        logger.close()


def test_sync_from_live_options_clears_stale_is_maxed_on_cap_increase_and_limit_flag(tmp_path: Path):
    state_path = tmp_path / "tuneup_state.json"
    tracker = TuneUpTracker.load(state_path)
    tracker.on_area_seen(124)
    tracker.record_item("Mining", None, "Mining Rate (Funds)", current_lv=110, max_lv=110, is_maxed=True, last_cost=50)
    tracker.record_item("Type Gear", "EN", "EN Type Sensor", current_lv=110, max_lv=110, is_maxed=True, last_cost=40)

    rules = [
        TuneUpRule(tab="Mining", item="Mining Rate (Funds)"),
        TuneUpRule(tab="Type Gear", sub_tab="EN", item="EN Type Sensor"),
    ]
    live_options = [
        {
            "option_id": 10,
            "kind": "type_gear",
            "category": "TypeEquipment",
            "name": "EN Type Sensor",
            "sub_tab": "Energy",
            "current_level": 110,
            "max_level": 120,
            "cost_x1": 55,
            "remaining_limit": None,
        }
    ]

    changed = tracker.sync_from_live_options(live_options, rules, limit_was_increased=False)
    assert changed is True
    assert tracker.is_item_done("Type Gear", "EN", "EN Type Sensor") is False
    assert tracker.items["Type Gear|EN|EN Type Sensor"].max_lv == 120
    assert tracker.items["Type Gear|EN|EN Type Sensor"].last_cost == 55
    # Mining wasn't in live_options yet, so still maxed until limit_was_increased=True
    assert tracker.is_item_done("Mining", None, "Mining Rate (Funds)") is True

    reloaded = TuneUpTracker.load(state_path)
    assert reloaded.is_item_done("Type Gear", "EN", "EN Type Sensor") is False

    # limit_was_increased=True clears is_maxed on all tracked items
    assert reloaded.sync_from_live_options([], rules, limit_was_increased=True) is True
    assert reloaded.is_item_done("Mining", None, "Mining Rate (Funds)") is False


def test_tuneup_spender_does_not_skip_when_stale_tracker_maxed_but_live_phase_shows_cap_opened(
    tmp_path: Path, monkeypatch
):
    from muvluv_assist.maze.tuneup import TuneUpCard

    state_path = tmp_path / "tuneup_state.json"
    tracker = TuneUpTracker.load(state_path)
    tracker.on_area_seen(124)
    tracker.record_item("Mining", None, "Mining Rate (Funds)", current_lv=110, max_lv=110, is_maxed=True, last_cost=50)
    for sub_tab in ("Physical", "EN", "Agile"):
        prefix = "Phys." if sub_tab == "Physical" else sub_tab
        for suffix in ("Sensor", "Actuator", "Battery", "Jet Engine"):
            tracker.record_item("Type Gear", sub_tab, f"{prefix} Type {suffix}", current_lv=110, max_lv=110, is_maxed=True)

    cfg = TuneUpConfig(
        spend_mode="single",
        use_tracker=True,
        sweep_type_gear_fallback=True,
        priority_queue=[TuneUpRule(tab="Mining", item="Mining Rate (Funds)")],
    )
    frame = pil_to_bgr(_make_tuneup_frame(80))
    btn_funds = (906, 326)
    state = {"ore": 80, "lv": 110}

    class _BridgeInput(RecordingInput):
        def get_state(self):
            return {
                "ok": True,
                "maze": {
                    "ore": state["ore"],
                    "tuneup_store": {
                        "active": True,
                        "ore": state["ore"],
                        "category": "Mining",
                        "magnification": "Single",
                        "limit_was_increased": False,
                    },
                    "tuneup_phase": {
                        "exchange_limits": [],
                        "min_option_cost": 50,
                        "affordable_count": 1 if state["ore"] >= 50 else 0,
                        "options_count": 1,
                        "options": [
                            {
                                "option_id": 1,
                                "kind": "mining",
                                "category": "Mining",
                                "name": "Mining Rate (Funds)",
                                "sub_tab": "",
                                "current_level": state["lv"],
                                "max_level": 120,
                                "cost_x1": 50,
                                "remaining_limit": None,
                            }
                        ],
                    },
                },
            }

    inp = _BridgeInput()
    inp.on_click = lambda xy: (
        state.__setitem__("ore", state["ore"] - 50) or state.__setitem__("lv", state["lv"] + 1)
        if xy == btn_funds and state["ore"] >= 50
        else None
    )
    logger = AssistLogger(tmp_path / "logs")
    try:
        spender = TuneUpSpender(
            cfg,
            OcrEngine(),
            inp,  # type: ignore[arg-type]
            logger,
            settle_sec=0.0,
            toast_wait_sec=0.0,
            sleep_fn=lambda _s: None,
            tracker=tracker,
        )
        monkeypatch.setattr(
            spender,
            "inspect_cards",
            lambda _bgr: [
                TuneUpCard(
                    title="Mining Rate (Funds)",
                    level_text=f"Lv{state['lv']}/120",
                    button_state="action" if state["ore"] >= 50 else "not_enough",
                    button_xy=btn_funds,
                    cost=50 if state["ore"] >= 50 else None,
                )
            ],
        )
        rem = spender.run_spend_session(101, (1920, 1013), lambda: frame)
        assert rem == 30
        assert state["lv"] == 111
        assert tracker.is_item_done("Mining", None, "Mining Rate (Funds)") is False
        assert btn_funds in [xy for _, xy, _ in inp.clicks]
        assert inp.clicks[-1][1] == (1755, 931)
    finally:
        logger.close()


def test_tuneup_spender_clears_stale_tracker_when_limit_was_increased_even_without_options(
    tmp_path: Path, monkeypatch
):
    from muvluv_assist.maze.tuneup import TuneUpCard

    state_path = tmp_path / "tuneup_state.json"
    tracker = TuneUpTracker.load(state_path)
    tracker.on_area_seen(124)
    tracker.record_item("Mining", None, "Mining Rate (Funds)", current_lv=110, max_lv=110, is_maxed=True)

    cfg = TuneUpConfig(
        spend_mode="single",
        use_tracker=True,
        sweep_type_gear_fallback=False,
        priority_queue=[TuneUpRule(tab="Mining", item="Mining Rate (Funds)")],
    )
    frame = pil_to_bgr(_make_tuneup_frame(80))
    btn_funds = (906, 326)
    state = {"ore": 80, "lv": 110}

    class _LimitIncreasedInput(RecordingInput):
        def get_state(self):
            return {
                "ok": True,
                "maze": {
                    "ore": state["ore"],
                    "tuneup_store": {
                        "active": True,
                        "ore": state["ore"],
                        "category": "Mining",
                        "magnification": "Single",
                        "limit_was_increased": True,
                    },
                },
            }

    inp = _LimitIncreasedInput()
    inp.on_click = lambda xy: (
        state.__setitem__("ore", state["ore"] - 50) or state.__setitem__("lv", state["lv"] + 1)
        if xy == btn_funds and state["ore"] >= 50
        else None
    )
    logger = AssistLogger(tmp_path / "logs")
    try:
        spender = TuneUpSpender(
            cfg,
            OcrEngine(),
            inp,  # type: ignore[arg-type]
            logger,
            settle_sec=0.0,
            toast_wait_sec=0.0,
            sleep_fn=lambda _s: None,
            tracker=tracker,
        )
        monkeypatch.setattr(
            spender,
            "inspect_cards",
            lambda _bgr: [
                TuneUpCard(
                    title="Mining Rate (Funds)",
                    level_text=f"Lv{state['lv']}/120",
                    button_state="action" if state["ore"] >= 50 else "not_enough",
                    button_xy=btn_funds,
                    cost=50 if state["ore"] >= 50 else None,
                )
            ],
        )
        rem = spender.run_spend_session(102, (1920, 1013), lambda: frame)
        assert rem == 30
        assert state["lv"] == 111
        assert btn_funds in [xy for _, xy, _ in inp.clicks]
    finally:
        logger.close()


def test_tracker_matches_daily_aliases_and_empty_subtab_on_older_dll():
    from muvluv_assist.maze.tuneup_tracker import _match_live_option_for_target

    opts = [
        {"kind": "daily", "name": "Update Disc", "sub_tab": "", "cost_x1": 50},
        {"kind": "daily", "name": "Update Unit", "sub_tab": "Unit", "cost_x1": 40},
        {"kind": "daily", "name": "Aggressive Skill Report II", "sub_tab": "", "cost_x1": 30},
    ]
    m_disk = _match_live_option_for_target("Daily", "Disk", "Disk", opts)
    assert m_disk is not None and m_disk["name"] == "Update Disc"

    m_unit = _match_live_option_for_target("Daily", "Unit", "Unit", opts)
    assert m_unit is not None and m_unit["name"] == "Update Unit"

    # Loose partial substring must NOT match when sub_tab is empty on older DLL
    m_ambig = _match_live_option_for_target("Daily", "Skill Report I", "Skill Report", opts)
    assert m_ambig is None
