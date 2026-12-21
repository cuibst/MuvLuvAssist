"""Fast mocked unit tests for all 12 route types, smart event scorer, and ItemSelection/Workshop."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from muvluv_assist.config import (
    VALID_MAZE_ROUTE_TYPES,
    AppConfig,
    EventConfig,
    RouteConfig,
    WindowConfig,
)
from muvluv_assist.logging_setup import AssistLogger
from muvluv_assist.maze.policies import (
    RouteNode,
    _normalize_route_type,
    choose_event_option_from_decision,
    choose_route_node,
    choose_route_option_from_memory,
    score_route_reward_bonus,
)
from muvluv_assist.maze.runner import MazeRunner
from muvluv_assist.maze.states import ScreenState
from muvluv_assist.maze.ui_graph import resolve_ui_graph
from muvluv_assist.nav import ACTIVE_RUN_BARRIER_NODES, NavigationGraph, NavStatus, ScreenNavigator
from muvluv_assist.ui.app import _ROUTE_KEYS, _ROUTE_LABELS
from muvluv_assist.vision.ocr import OcrLine
from muvluv_assist.vision.roi import CANONICAL_SIZE, Box, RELIC_CARD_BOXES, ROUTE_SELECT_BTN_PT, SUPPORT_LEAVE_PT
from muvluv_assist.win32.window import WindowInfo


class _NoopWindowController:
    def __init__(self) -> None:
        self.capture_calls = 0

    def find_window(self) -> WindowInfo:
        return WindowInfo(
            hwnd=202,
            pid=9999,
            title="MUV-LUV GIRLS GARDEN X",
            iconic=False,
            foreground=False,
            client_size=CANONICAL_SIZE,
        )

    def capture_rgb(self, _hwnd: int):
        self.capture_calls += 1
        return None


class _FakeOcr:
    def __init__(self, lines_queue: list[list[OcrLine]] | None = None) -> None:
        self.lines_queue = list(lines_queue or [])
        self.calls = 0

    def read_lines(self, _bgr, enhance: bool = True) -> list[OcrLine]:
        self.calls += 1
        if self.lines_queue:
            return self.lines_queue.pop(0)
        return []

    def read_text(self, _bgr, enhance: bool = True) -> str:
        self.calls += 1
        return ""

    def read_int(self, _bgr) -> int | None:
        self.calls += 1
        return None


class _MockBridgeInput:
    def __init__(
        self,
        *,
        ui_sequence: list[dict[str, Any] | None],
        state_sequence: list[dict[str, Any] | None],
        click_button_returns: bool = True,
    ) -> None:
        self.ui_sequence = ui_sequence
        self.state_sequence = state_sequence
        self.step_idx = 0
        self.click_button_returns = click_button_returns
        self.button_clicks: list[tuple[str, tuple[int, int] | None, tuple[int, int] | None, str]] = []
        self.client_clicks: list[tuple[int, tuple[int, int], tuple[int, int]]] = []

    def get_ui(self) -> dict[str, Any] | None:
        return self.ui_sequence[min(self.step_idx, len(self.ui_sequence) - 1)]

    def get_state(self) -> dict[str, Any] | None:
        return self.state_sequence[min(self.step_idx, len(self.state_sequence) - 1)]

    def click_button(
        self,
        path: str,
        fallback_canonical_xy: tuple[int, int] | None = None,
        client_size: tuple[int, int] | None = None,
        text: str = "",
    ) -> bool:
        self.button_clicks.append((path, fallback_canonical_xy, client_size, text))
        if self.click_button_returns:
            self.step_idx += 1
            return True
        return False

    def click_client(
        self,
        hwnd: int,
        canonical_xy: tuple[int, int],
        client_size: tuple[int, int],
    ) -> bool:
        self.client_clicks.append((hwnd, canonical_xy, client_size))
        self.step_idx += 1
        return True


def _route_node(node_type: str, idx: int, *, selected: bool = False) -> RouteNode:
    y1 = 120 + idx * 220
    box = Box(965, y1, 1275, y1 + 190)
    return RouteNode(node_type=node_type, center_xy=box.center, box=box, is_selected=selected)


@pytest.mark.parametrize(
    ("raw_text", "expected"),
    [
        ("Disaster Battle", "DISASTER_BATTLE"),
        ("DISASTERBATTLE", "DISASTER_BATTLE"),
        ("DISASTER_BATTLE", "DISASTER_BATTLE"),
        ("Risky Battle", "RISKY_BATTLE"),
        ("EliteBattle", "RISKY_BATTLE"),
        ("Boss Battle", "BOSS_BATTLE"),
        ("Workshop", "WORKSHOP"),
        ("Craft", "WORKSHOP"),
        ("Item Selection", "ITEM_SELECTION"),
        ("ITEM_SELECTION", "ITEM_SELECTION"),
        ("ItemSelection", "ITEM_SELECTION"),
        ("Random", "RANDOM"),
        ("???", "RANDOM"),
        ("Mystery", "RANDOM"),
        ("Escape", "ESCAPE"),
        ("Evacuate", "ESCAPE"),
        ("Support", "SUPPORT"),
        ("Help", "SUPPORT"),
        ("Shop", "SHOP"),
        ("Rest", "REST"),
        ("Event", "EVENT"),
        ("Battle", "BATTLE"),
        ("SELECT", None),
        ("", None),
    ],
)
def test_normalize_route_type_all_12_types(raw_text: str, expected: str | None) -> None:
    assert _normalize_route_type(raw_text) == expected


def test_config_and_ui_expose_all_12_route_types_compatibly() -> None:
    # Default RouteConfig priority preserves the original 7 routes for backward compatibility
    default_cfg = RouteConfig()
    assert len(default_cfg.priority) == 7
    assert default_cfg.priority == [
        "SHOP",
        "REST",
        "EVENT",
        "BATTLE",
        "RISKY_BATTLE",
        "SUPPORT",
        "BOSS_BATTLE",
    ]
    assert len(VALID_MAZE_ROUTE_TYPES) == 12
    assert set(_ROUTE_LABELS.keys()) == set(VALID_MAZE_ROUTE_TYPES)
    assert _ROUTE_LABELS["DISASTER_BATTLE"] == "Disaster Battle"
    assert _ROUTE_LABELS["RANDOM"] == "Random"
    assert _ROUTE_LABELS["ESCAPE"] == "Escape"
    assert _ROUTE_LABELS["ITEM_SELECTION"] == "Item Selection"
    assert _ROUTE_LABELS["WORKSHOP"] == "Workshop"
    assert len(_ROUTE_KEYS) == 12


def test_smart_risk_routing_demotes_disaster_and_prioritizes_item_and_workshop() -> None:
    # High risk (min_hp=50 -> risk_score >= 55) demotes BOTH RISKY_BATTLE and DISASTER_BATTLE
    cfg = RouteConfig(
        priority=["DISASTER_BATTLE", "RISKY_BATTLE", "BATTLE", "EVENT"],
        rest_hp_threshold=30,
        smart_risk_routing=True,
        risky_battle_min_hp=70,
    )
    nodes = [_route_node("DISASTER_BATTLE", 0), _route_node("BATTLE", 1)]
    chosen = choose_route_node(nodes, min_hp_pct=50, cfg=cfg, avg_hp_pct=45)
    assert chosen is not None and chosen.node_type == "BATTLE"

    # Critical risk (risk_score >= 75) puts ITEM_SELECTION and WORKSHOP in safe_first ahead of BATTLE
    cfg_crit = RouteConfig(
        priority=["BATTLE", "WORKSHOP", "ITEM_SELECTION"],
        rest_hp_threshold=10,
        smart_risk_routing=True,
    )
    crit_nodes = [_route_node("BATTLE", 0), _route_node("WORKSHOP", 1)]
    chosen_crit = choose_route_node(crit_nodes, min_hp_pct=20, cfg=cfg_crit, avg_hp_pct=20)
    assert chosen_crit is not None and chosen_crit.node_type == "WORKSHOP"

    crit_item_nodes = [_route_node("BATTLE", 0), _route_node("ITEM_SELECTION", 1)]
    chosen_item = choose_route_node(crit_item_nodes, min_hp_pct=20, cfg=cfg_crit, avg_hp_pct=20)
    assert chosen_item is not None and chosen_item.node_type == "ITEM_SELECTION"


def test_score_route_reward_bonus_and_disaster_battle_pacing(tmp_path: Path) -> None:
    prio = ["Double Strike", "Explosion"]
    opt_prio = {
        "ore_amount": 50,
        "rewards": [{"relic_master_id": 10, "name": "Double Strike", "rarity": "SSR"}],
        "relic_options": ["Double Strike"],
    }
    opt_plain = {
        "ore_amount": 50,
        "rewards": [{"relic_master_id": 11, "name": "Iron Plate", "rarity": "R"}],
        "relic_options": [],
    }
    assert score_route_reward_bonus(opt_prio, prio) > score_route_reward_bonus(opt_plain, prio)
    assert score_route_reward_bonus({"ore_amount": 100}, prio) > score_route_reward_bonus({"ore_amount": 20}, prio)
    assert score_route_reward_bonus({}, prio) == 0.0

    # Verify DISASTER_BATTLE enforces battle pacing and updates _last_battle_at in runner
    sleep_calls: list[float] = []
    now_holder = [10.0]

    def _fake_monotonic() -> float:
        return now_holder[0]

    def _fake_sleep(sec: float) -> None:
        sleep_calls.append(sec)
        now_holder[0] += sec

    inp = _MockBridgeInput(
        ui_sequence=[
            {
                "ok": True,
                "active_screen": "Maze",
                "buttons": [
                    {
                        "name": "SelectRouteButton",
                        "path": "SafeArea/RouteSelection/Footer/SelectRouteButton",
                        "text": "Select Route",
                        "x": 1697,
                        "y": 924,
                        "interactable": True,
                    }
                ],
            }
        ],
        state_sequence=[
            {
                "ok": True,
                "in_battle": False,
                "maze": {
                    "phase": "RouteSelection",
                    "area": 25,
                    "ore": 100,
                    "min_hp_pct": 95,
                    "route_options": [
                        {"option_id": 1, "type": "DisasterBattle"},
                        {"option_id": 2, "type": "Battle"},
                    ],
                },
            }
        ],
    )
    ocr = _FakeOcr(
        lines_queue=[
            [
                OcrLine(text="SELECT", score=0.95, box=Box(100, 60, 200, 90)),
                OcrLine(text="DISASTER BATTLE", score=0.95, box=Box(60, 15, 240, 45)),
            ]
        ]
    )
    cfg = AppConfig(
        window=WindowConfig(screenshot_interval_sec=0.0, min_battle_interval_sec=4.0),
        route=RouteConfig(priority=["DISASTER_BATTLE", "BATTLE"]),
    )
    logger = AssistLogger(tmp_path / "disaster_pacing")
    try:
        runner = MazeRunner(
            cfg,
            _NoopWindowController(),  # type: ignore[arg-type]
            inp,  # type: ignore[arg-type]
            ocr,  # type: ignore[arg-type]
            logger,
            hotkey_checker=lambda _vk: False,
            sleep_fn=_fake_sleep,
            monotonic_fn=_fake_monotonic,
        )
        # Pretend a battle occurred 1.5s ago
        runner._last_battle_at = 8.5
        # Override _ensure_bgr path by passing synthetic route frame directly to _handle_select_route
        runner._tick_live_state = inp.get_state()
        runner._tick_ui_match = resolve_ui_graph(inp.get_ui(), runner._tick_live_state)
        res = runner._handle_select_route(
            np.zeros((1013, 1920, 3), dtype=np.uint8),
            202,
            CANONICAL_SIZE,
        )
        assert res == "Route confirm DISASTER_BATTLE"
        assert sleep_calls == [pytest.approx(2.5)]
        assert runner._last_battle_at == pytest.approx(12.5)
    finally:
        logger.close()


def test_semantic_event_scorer_tiers_penalties_and_compat() -> None:
    default_cfg = EventConfig()  # priority=["Take Ore", "Escape"], escape_hp_threshold=35

    # Default "Escape" is treated as fallback so rich benefits beat it when HP is healthy
    chosen_relic, reason_relic = choose_event_option_from_decision(
        {
            "title": "Forgotten Armory",
            "body": "Ancient gear lies ahead.",
            "options": [
                {"option_id": 1, "text": "Escape"},
                {"option_id": 2, "text": "Gain 150 Tatsumiya Ore"},
                {"option_id": 3, "text": "Receive a Relic"},
            ],
        },
        default_cfg,
        min_hp_pct=85,
    )
    assert chosen_relic == "Receive a Relic"
    assert "relic" in reason_relic

    # Item (+85) > Ore (+75) > Heal (+70 at >=70% HP) > Buff (+60) > Battle (+40) > Leave (+10)
    chosen_item, _ = choose_event_option_from_decision(
        {
            "title": "Supply Pod",
            "body": "",
            "options": [
                {"option_id": 1, "text": "Gain 150 Tatsumiya Ore"},
                {"option_id": 2, "text": "Gain Maze Item"},
            ],
        },
        default_cfg,
        min_hp_pct=85,
    )
    assert chosen_item == "Gain Maze Item"

    chosen_ore, _ = choose_event_option_from_decision(
        {
            "title": "Mineral Vein",
            "body": "",
            "options": [
                {"option_id": 1, "text": "Recover 30% HP"},
                {"option_id": 2, "text": "Gain 150 Tatsumiya Ore"},
            ],
        },
        default_cfg,
        min_hp_pct=85,
    )
    assert chosen_ore == "Gain 150 Tatsumiya Ore"

    # When HP < 70%, Heal boosts to +110 and beats Relic (+100)
    chosen_heal, _ = choose_event_option_from_decision(
        {
            "title": "Field Clinic",
            "body": "",
            "options": [
                {"option_id": 1, "text": "Receive a Relic"},
                {"option_id": 2, "text": "Recover 30% HP"},
            ],
        },
        default_cfg,
        min_hp_pct=55,
    )
    assert chosen_heal == "Recover 30% HP"

    # Gain Attack Buff scores as Buff (+60) > Challenge Guarder (+40) > Leave (+10)
    chosen_buff, _ = choose_event_option_from_decision(
        {
            "title": "Training Terminal",
            "body": "",
            "options": [
                {"option_id": 1, "text": "Leave"},
                {"option_id": 2, "text": "Challenge Guarder"},
                {"option_id": 3, "text": "Gain Attack Buff"},
            ],
        },
        default_cfg,
        min_hp_pct=85,
    )
    assert chosen_buff == "Gain Attack Buff"

    # At HP < 60% (>= escape_hp_threshold), Battle is penalized (-50 -> -10), so Leave (+10) beats it
    chosen_leave, _ = choose_event_option_from_decision(
        {
            "title": "Ambush",
            "body": "",
            "options": [
                {"option_id": 1, "text": "Challenge Guarder"},
                {"option_id": 2, "text": "Leave"},
            ],
        },
        default_cfg,
        min_hp_pct=50,
    )
    assert chosen_leave == "Leave"

    # HP sacrifice penalty (-45 when min_hp < 65) and must NOT trigger Heal on "Lose 20% HP"
    chosen_no_sac, _ = choose_event_option_from_decision(
        {
            "title": "Blood Altar",
            "body": "",
            "options": [
                {"option_id": 1, "text": "Lose 20% HP to receive a Relic"},
                {"option_id": 2, "text": "Gain 100 Tatsumiya Ore"},
            ],
        },
        default_cfg,
        min_hp_pct=50,
    )
    assert chosen_no_sac == "Gain 100 Tatsumiya Ore"

    # Spend Ore penalty (-30 when ore < 100) and must NOT trigger Ore gain on "Spend 80 Ore"
    chosen_no_spend, _ = choose_event_option_from_decision(
        {
            "title": "Peddler",
            "body": "",
            "options": [
                {"option_id": 1, "text": "Spend 80 Ore for Supply Item"},
                {"option_id": 2, "text": "Gain Attack Buff"},
            ],
        },
        default_cfg,
        min_hp_pct=85,
        ore=50,
    )
    assert chosen_no_spend == "Gain Attack Buff"

    # Word-boundary guard: "Ignore" must not match "ore"; contextual title disambiguates generic option
    chosen_ctx, _ = choose_event_option_from_decision(
        {
            "title": "Ancient Relic Shrine",
            "body": "A glowing artifact rests inside.",
            "options": [
                {"option_id": 1, "text": "Ignore it"},
                {"option_id": 2, "text": "Inspect the pedestal"},
            ],
        },
        default_cfg,
        min_hp_pct=85,
    )
    assert chosen_ctx == "Inspect the pedestal"

    # Explicit leading Escape still respected when user puts Escape first
    chosen_explicit_esc, _ = choose_event_option_from_decision(
        {
            "title": "Shrine",
            "body": "",
            "options": [
                {"option_id": 1, "text": "Receive a Relic"},
                {"option_id": 2, "text": "Escape"},
            ],
        },
        EventConfig(priority=["Escape", "Take Ore"]),
        min_hp_pct=90,
    )
    assert chosen_explicit_esc == "Escape"

    # Emergency low HP (< escape_hp_threshold): heal > escape > non-combat
    chosen_emerg_heal, _ = choose_event_option_from_decision(
        {
            "title": "Crossroads",
            "body": "",
            "options": [
                {"option_id": 1, "text": "Escape"},
                {"option_id": 2, "text": "Recover 25% HP"},
            ],
        },
        default_cfg,
        min_hp_pct=20,
    )
    assert chosen_emerg_heal == "Recover 25% HP"


def test_maze_runner_event_decision_logs_title_and_reason_zero_ocr(tmp_path: Path) -> None:
    inp = _MockBridgeInput(
        ui_sequence=[{"ok": True, "active_screen": "Maze", "buttons": []}],
        state_sequence=[
            {
                "ok": True,
                "in_battle": False,
                "maze": {
                    "phase": "EncounterDecision",
                    "area": 25,
                    "ore": 120,
                    "min_hp_pct": 85,
                    "event_decision": {
                        "title": "Mysterious Cache",
                        "body": "Choose one reward.",
                        "options": [
                            {"option_id": 1, "text": "Leave"},
                            {"option_id": 2, "text": "Receive a Relic"},
                        ],
                    },
                },
            }
        ],
    )
    win = _NoopWindowController()
    ocr = _FakeOcr()
    logger = AssistLogger(tmp_path / "event_log")
    try:
        runner = MazeRunner(
            AppConfig(window=WindowConfig(screenshot_interval_sec=0.0)),
            win,  # type: ignore[arg-type]
            inp,  # type: ignore[arg-type]
            ocr,  # type: ignore[arg-type]
            logger,
            hotkey_checker=lambda _vk: False,
            sleep_fn=lambda _s: None,
        )
        res = runner.step_once()
        assert res == "Event -> Receive a Relic (MemoryDB)"
        assert win.capture_calls == 0
        assert ocr.calls == 0
        assert inp.button_clicks[-1][3] == "Receive a Relic"
    finally:
        logger.close()

    status_log = (tmp_path / "event_log" / "status.log").read_text(encoding="utf-8")
    assert "Event (Mysterious Cache) -> Receive a Relic" in status_log


def test_item_selection_and_workshop_resolution_barriers_and_handlers(tmp_path: Path) -> None:
    # 1. Graph barrier and resolution invariants
    graph = NavigationGraph.load_default()
    assert "MazeItemSelection" in ACTIVE_RUN_BARRIER_NODES
    assert "MazeWorkshop" in ACTIVE_RUN_BARRIER_NODES
    assert graph.is_active_run_barrier("MazeItemSelection")
    assert graph.is_active_run_barrier("MazeWorkshop")
    assert graph.shortest_path("MazeItemSelection", "Home") is None
    assert graph.shortest_path("MazeWorkshop", "Home") is None

    for phase, exp_state, exp_node in (
        ("ItemSelection", ScreenState.SELECT_RELIC, "MazeItemSelection"),
        ("Workshop", ScreenState.SHOP, "MazeWorkshop"),
    ):
        ui = {"ok": True, "nav": {"in_transition": False, "active_node": "GameUi/Maze"}, "buttons": []}
        st = {"ok": True, "in_battle": False, "maze": {"phase": phase}}
        match = resolve_ui_graph(ui, st)
        assert match.state == exp_state
        assert match.node_id == exp_node

    logger_nav = AssistLogger(tmp_path / "nav_barriers")
    try:
        nav = ScreenNavigator(graph, _MockBridgeInput(ui_sequence=[], state_sequence=[]), logger_nav)
        for node_id, state in (("MazeItemSelection", ScreenState.SELECT_RELIC), ("MazeWorkshop", ScreenState.SHOP)):
            loc = graph.resolve_location(
                {"ok": True, "nav": {"in_transition": False, "active_node": "GameUi/Maze"}, "buttons": []},
                {"ok": True, "in_battle": False, "maze": {"phase": node_id.replace("Maze", "")}},
            )
            assert loc.node_id == node_id
            assert nav.step_toward("Home", loc, hwnd=202, client_size=CANONICAL_SIZE).status == NavStatus.BLOCKED_IN_ACTIVE_RUN
    finally:
        logger_nav.close()

    # 2. ItemSelection runner picks highest rarity_rank, clicks by text + Next if present, zero OCR
    item_ui = {
        "ok": True,
        "active_screen": "Maze",
        "nav": {"in_transition": False, "active_node": "GameUi/Maze"},
        "buttons": [
            {
                "name": "NextButton",
                "path": "SafeArea/GameUi/Maze/ItemSelection/NextButton",
                "text": "Next",
                "x": 1720,
                "y": 935,
                "interactable": True,
            }
        ],
    }
    item_state = {
        "ok": True,
        "in_battle": False,
        "maze": {
            "phase": "ItemSelection",
            "area": 25,
            "ore": 100,
            "item_selection": [
                {
                    "option_id": 1,
                    "name": "Common Medkit",
                    "asset_id": "item_1",
                    "description": "Minor heal",
                    "rarity": "R",
                    "rarity_rank": 1,
                },
                {
                    "option_id": 2,
                    "name": "Overdrive Core",
                    "asset_id": "item_2",
                    "description": "Boosts ATK by 20%",
                    "rarity": "SSR",
                    "rarity_rank": 3,
                },
            ],
        },
    }
    # 3. Workshop runner exits cleanly via Leave button, zero OCR
    workshop_ui = {
        "ok": True,
        "active_screen": "Maze",
        "nav": {"in_transition": False, "active_node": "GameUi/Maze"},
        "buttons": [
            {
                "name": "LeaveButton",
                "path": "SafeArea/GameUi/Maze/Workshop/Footer/LeaveButton",
                "text": "Leave",
                "x": 1760,
                "y": 930,
                "interactable": True,
            }
        ],
    }
    workshop_state = {
        "ok": True,
        "in_battle": False,
        "maze": {"phase": "Workshop", "area": 25, "ore": 100},
    }

    inp = _MockBridgeInput(
        ui_sequence=[item_ui, item_ui, workshop_ui],
        state_sequence=[item_state, item_state, workshop_state],
    )
    win = _NoopWindowController()
    ocr = _FakeOcr()
    logger = AssistLogger(tmp_path / "item_workshop")
    try:
        runner = MazeRunner(
            AppConfig(window=WindowConfig(screenshot_interval_sec=0.0)),
            win,  # type: ignore[arg-type]
            inp,  # type: ignore[arg-type]
            ocr,  # type: ignore[arg-type]
            logger,
            hotkey_checker=lambda _vk: False,
            sleep_fn=lambda _s: None,
        )
        res_item = runner.step_once()
        assert res_item == "ItemSelection -> Overdrive Core (MemoryDB)"
        assert inp.button_clicks[0][3] == "Overdrive Core"
        assert inp.button_clicks[1][0] == "SafeArea/GameUi/Maze/ItemSelection/NextButton"

        res_ws = runner.step_once()
        assert res_ws == "Workshop -> leave"
        assert inp.button_clicks[-1][0] == "SafeArea/GameUi/Maze/Workshop/Footer/LeaveButton"
        assert win.capture_calls == 0
        assert ocr.calls == 0
    finally:
        logger.close()

    # 4. Fallback when click_button returns False in ItemSelection & empty buttons in Workshop
    fb_inp = _MockBridgeInput(
        ui_sequence=[
            {"ok": True, "nav": {"in_transition": False, "active_node": "GameUi/Maze"}, "buttons": []},
            {"ok": True, "nav": {"in_transition": False, "active_node": "GameUi/Maze"}, "buttons": []},
        ],
        state_sequence=[item_state, workshop_state],
        click_button_returns=False,
    )
    logger_fb = AssistLogger(tmp_path / "item_workshop_fb")
    try:
        fb_runner = MazeRunner(
            AppConfig(window=WindowConfig(screenshot_interval_sec=0.0)),
            win,  # type: ignore[arg-type]
            fb_inp,  # type: ignore[arg-type]
            ocr,  # type: ignore[arg-type]
            logger_fb,
            hotkey_checker=lambda _vk: False,
            sleep_fn=lambda _s: None,
        )
        assert fb_runner.step_once() == "ItemSelection -> Overdrive Core (fallback)"
        assert fb_inp.client_clicks[0][1] == RELIC_CARD_BOXES[1].center
        assert fb_runner.step_once() == "Workshop -> Leave"
        assert fb_inp.client_clicks[1][1] == SUPPORT_LEAVE_PT
    finally:
        logger_fb.close()


def test_workshop_finish_crafting_scoping_and_exit_issue_11(tmp_path: Path) -> None:
    assert not hasattr(ScreenState, "WORKSHOP")

    # Exact Issue #11 /ui payload: MazeCraft Leave Button labeled "Finish Crafting"
    issue_11_ui = {
        "ok": True,
        "nav": {"in_transition": False, "active_node": "GameUi/Maze"},
        "buttons": [
            {
                "name": "Leave Button",
                "path": "GameUi/Maze/MazeCraft/Container/Leave Button",
                "text": "Finish Crafting",
                "x": 1760,
                "y": 930,
                "interactable": True,
            }
        ],
    }
    issue_11_state = {
        "ok": True,
        "in_battle": False,
        "maze": {"phase": "Workshop", "area": 25, "ore": 100},
    }
    match = resolve_ui_graph(issue_11_ui, issue_11_state)
    assert match.state == ScreenState.SHOP
    assert match.node_id == "MazeWorkshop"
    assert match.buttons["leave"] == (1760, 930)
    assert match.button_paths["leave"] == "GameUi/Maze/MazeCraft/Container/Leave Button"
    assert "finish_crafting" not in match.buttons

    # Negative scoping: unrelated "Finish Crafting" outside MazeCraft must NOT map to "leave"
    unrelated_ui = {
        "ok": True,
        "nav": {"in_transition": False, "active_node": "GameUi/Home"},
        "buttons": [
            {
                "name": "SomeButton",
                "path": "GameUi/SomeModal/Container/Confirm Button",
                "text": "Finish Crafting",
                "x": 960,
                "y": 540,
                "interactable": True,
            }
        ],
    }
    unrelated_match = resolve_ui_graph(unrelated_ui, {"ok": True, "in_battle": False})
    assert "leave" not in unrelated_match.buttons
    assert "finish_crafting" not in unrelated_match.buttons

    # MazeRunner exits Workshop cleanly via scoped "leave" button with zero OCR
    inp = _MockBridgeInput(
        ui_sequence=[issue_11_ui],
        state_sequence=[issue_11_state],
    )
    win = _NoopWindowController()
    ocr = _FakeOcr()
    logger = AssistLogger(tmp_path / "workshop_issue_11")
    try:
        runner = MazeRunner(
            AppConfig(window=WindowConfig(screenshot_interval_sec=0.0)),
            win,  # type: ignore[arg-type]
            inp,  # type: ignore[arg-type]
            ocr,  # type: ignore[arg-type]
            logger,
            hotkey_checker=lambda _vk: False,
            sleep_fn=lambda _s: None,
        )
        assert runner.step_once() == "Workshop -> leave"
        assert inp.button_clicks[-1][0] == "GameUi/Maze/MazeCraft/Container/Leave Button"
        assert win.capture_calls == 0
        assert ocr.calls == 0
    finally:
        logger.close()


def test_maze_runner_multi_option_route_zero_ocr_and_older_dll_fallback(tmp_path: Path) -> None:
    # 1. Multi-option MemoryDB zero-OCR selection with reward tie-break & screen_size scaling
    route_ui_unselected = {
        "ok": True,
        "active_screen": "Maze",
        "screen_width": 960,
        "screen_height": 506,
        "nav": {"in_transition": False, "active_node": "GameUi/Maze"},
        "buttons": [
            {
                "name": "SelectRouteButton",
                "path": "SafeArea/RouteSelection/Footer/SelectRouteButton",
                "text": "Select Route",
                "x": 848,
                "y": 462,
                "interactable": True,
            }
        ],
    }
    route_state_unselected = {
        "ok": True,
        "in_battle": False,
        "maze": {
            "phase": "RouteSelection",
            "area": 30,
            "ore": 200,
            "min_hp_pct": 88,
            "avg_hp_pct": 92,
            "alive_count": 5,
            "squad_hp_pcts": [95, 92, 90, 95, 88],
            "relic_ids": [1, 2],
            "route_options": [
                {
                    "option_id": 1,
                    "type": "Battle",
                    "description": "Plain fight",
                    "ore_amount": 10,
                    "rewards": [{"relic_master_id": 10, "name": "Iron Plate", "rarity": "R"}],
                    "relic_options": [],
                    "x": 550,
                    "y": 150,
                    "button_path": "SafeArea/GameUi/Maze/RouteSelection/Card1",
                    "is_selected": False,
                    "card_name": "Battle",
                },
                {
                    "option_id": 2,
                    "type": "Battle",
                    "description": "SSR relic fight",
                    "ore_amount": 80,
                    "rewards": [{"relic_master_id": 20, "name": "Double Strike", "rarity": "SSR"}],
                    "relic_options": ["Double Strike"],
                    "x": 550,
                    "y": 270,
                    "button_path": "SafeArea/GameUi/Maze/RouteSelection/Card2",
                    "is_selected": False,
                    "card_name": "Battle",
                },
            ],
        },
    }

    inp_sel = _MockBridgeInput(
        ui_sequence=[route_ui_unselected],
        state_sequence=[route_state_unselected],
    )
    win = _NoopWindowController()
    ocr = _FakeOcr()
    logger_sel = AssistLogger(tmp_path / "route_mem_select")
    try:
        cfg = AppConfig(
            window=WindowConfig(screenshot_interval_sec=0.0),
            relic_priority=["Double Strike"],
        )
        runner = MazeRunner(
            cfg,
            win,  # type: ignore[arg-type]
            inp_sel,  # type: ignore[arg-type]
            ocr,  # type: ignore[arg-type]
            logger_sel,
            hotkey_checker=lambda _vk: False,
            sleep_fn=lambda _s: None,
        )
        res = runner.step_once()
        assert res == "Route select BATTLE"
        assert win.capture_calls == 0
        assert ocr.calls == 0
        assert len(inp_sel.button_clicks) == 1
        clicked_path, clicked_xy, _, _ = inp_sel.button_clicks[0]
        assert clicked_path == "SafeArea/GameUi/Maze/RouteSelection/Card2"
        assert clicked_xy == (
            int(round(550 * CANONICAL_SIZE[0] / 960.0)),
            int(round(270 * CANONICAL_SIZE[1] / 506.0)),
        )
    finally:
        logger_sel.close()

    # 2. Pre-selected DisasterBattle enforces battle pacing and clicks select_route with zero OCR
    sleep_calls: list[float] = []
    now_holder = [10.0]

    def _fake_monotonic() -> float:
        return now_holder[0]

    def _fake_sleep(sec: float) -> None:
        sleep_calls.append(sec)
        now_holder[0] += sec

    route_ui_confirm = {
        "ok": True,
        "active_screen": "Maze",
        "nav": {"in_transition": False, "active_node": "GameUi/Maze"},
        "buttons": [
            {
                "name": "SelectRouteButton",
                "path": "SafeArea/RouteSelection/Footer/SelectRouteButton",
                "text": "Select Route",
                "x": 1697,
                "y": 924,
                "interactable": True,
            }
        ],
    }
    route_state_confirm = {
        "ok": True,
        "in_battle": False,
        "maze": {
            "phase": "RouteSelection",
            "area": 30,
            "ore": 200,
            "min_hp_pct": 95,
            "route_options": [
                {
                    "option_id": 1,
                    "type": "DisasterBattle",
                    "ore_amount": 100,
                    "rewards": [],
                    "relic_options": [],
                    "x": 1100,
                    "y": 320,
                    "button_path": "SafeArea/GameUi/Maze/RouteSelection/Card1",
                    "is_selected": True,
                    "card_name": "DisasterBattle",
                },
                {
                    "option_id": 2,
                    "type": "Battle",
                    "ore_amount": 20,
                    "rewards": [],
                    "relic_options": [],
                    "x": 1100,
                    "y": 540,
                    "button_path": "SafeArea/GameUi/Maze/RouteSelection/Card2",
                    "is_selected": False,
                    "card_name": "Battle",
                },
            ],
        },
    }
    inp_conf = _MockBridgeInput(
        ui_sequence=[route_ui_confirm],
        state_sequence=[route_state_confirm],
    )
    logger_conf = AssistLogger(tmp_path / "route_mem_confirm")
    try:
        cfg_conf = AppConfig(
            window=WindowConfig(screenshot_interval_sec=0.0, min_battle_interval_sec=4.0),
            route=RouteConfig(
                priority=["DISASTER_BATTLE", "BATTLE"],
                smart_risk_routing=False,
            ),
        )
        runner_conf = MazeRunner(
            cfg_conf,
            win,  # type: ignore[arg-type]
            inp_conf,  # type: ignore[arg-type]
            ocr,  # type: ignore[arg-type]
            logger_conf,
            hotkey_checker=lambda _vk: False,
            sleep_fn=_fake_sleep,
            monotonic_fn=_fake_monotonic,
        )
        runner_conf._last_battle_at = 9.0
        res_conf = runner_conf.step_once()
        assert res_conf == "Route confirm DISASTER_BATTLE"
        assert win.capture_calls == 0
        assert ocr.calls == 0
        assert sleep_calls == [pytest.approx(3.0, abs=0.01)]
        assert runner_conf._last_battle_at == pytest.approx(13.0, abs=0.01)
        assert inp_conf.button_clicks[-1][0] == "SafeArea/RouteSelection/Footer/SelectRouteButton"
    finally:
        logger_conf.close()

    # 3. Older DLL without card coords/button_path falls back cleanly to OCR detect_route_nodes
    old_dll_state = {
        "ok": True,
        "in_battle": False,
        "maze": {
            "phase": "RouteSelection",
            "area": 30,
            "ore": 200,
            "min_hp_pct": 90,
            "route_options": [
                {"option_id": 1, "type": "Shop"},
                {"option_id": 2, "type": "Battle"},
            ],
        },
    }

    class _CaptureWindow(_NoopWindowController):
        def capture_rgb(self, _hwnd: int):
            from PIL import Image

            self.capture_calls += 1
            return Image.new("RGB", CANONICAL_SIZE, (0, 0, 0))

    win_cap = _CaptureWindow()
    ocr_fb = _FakeOcr(
        lines_queue=[
            [OcrLine(text="SHOP", score=0.99, box=Box(60, 15, 240, 45))],
        ]
    )
    inp_fb = _MockBridgeInput(
        ui_sequence=[route_ui_confirm],
        state_sequence=[old_dll_state],
    )
    logger_fb_old = AssistLogger(tmp_path / "route_old_dll_fb")
    try:
        runner_fb = MazeRunner(
            AppConfig(window=WindowConfig(screenshot_interval_sec=0.0)),
            win_cap,  # type: ignore[arg-type]
            inp_fb,  # type: ignore[arg-type]
            ocr_fb,  # type: ignore[arg-type]
            logger_fb_old,
            hotkey_checker=lambda _vk: False,
            sleep_fn=lambda _s: None,
        )
        res_fb = runner_fb.step_once()
        assert res_fb == "Route select SHOP"
        assert win_cap.capture_calls == 1
        assert ocr_fb.calls >= 1
        assert len(inp_fb.client_clicks) == 1
    finally:
        logger_fb_old.close()


def test_select_route_enriches_missing_card_coords_from_live_ui_rputemapcard_buttons(
    tmp_path: Path,
) -> None:
    """When route_options lack x/y/button_path, live /ui RputeMapCard BackImage buttons drive Zero-OCR click."""
    route_ui = {
        "ok": True,
        "active_screen": "Maze",
        "screen_width": 1920,
        "screen_height": 1013,
        "nav": {"in_transition": False, "active_node": "GameUi/Maze"},
        "buttons": [
            {
                "name": "BackImage",
                "path": "Container/Layout/BottomRputeMapCard Variant/BackImage",
                "text": "RISKY_BATTLE",
                "x": 1100,
                "y": 689,
                "interactable": True,
            },
            {
                "name": "BackImage",
                "path": "Container/Layout/TopRputeMapCard/BackImage",
                "text": "BATTLE",
                "x": 1100,
                "y": 234,
                "interactable": True,
            },
            {
                "name": "BackImage",
                "path": "Container/Layout/CenterRputeMapCard Variant/BackImage",
                "text": "EVENT",
                "x": 1100,
                "y": 461,
                "interactable": True,
            },
            {
                "name": "SelectRouteButton",
                "path": "SafeArea/RouteSelection/Footer/SelectRouteButton",
                "text": "Select Route",
                "x": 1697,
                "y": 924,
                "interactable": True,
            },
        ],
    }
    route_state = {
        "ok": True,
        "in_battle": False,
        "maze": {
            "phase": "RouteSelection",
            "area": 120,
            "ore": 50,
            "min_hp_pct": 100,
            "route_options": [
                {"option_id": 1, "type": "Battle", "x": None, "y": None, "button_path": None},
                {"option_id": 2, "type": "Event", "x": None, "y": None, "button_path": None},
                {"option_id": 3, "type": "RiskyBattle", "x": None, "y": None, "button_path": None},
            ],
        },
    }
    inp = _MockBridgeInput(ui_sequence=[route_ui], state_sequence=[route_state])
    win = _NoopWindowController()
    ocr = _FakeOcr()
    logger = AssistLogger(tmp_path / "route_ui_rputemapcard_fallback")
    try:
        cfg = AppConfig(
            window=WindowConfig(screenshot_interval_sec=0.0),
            route=RouteConfig(priority=["EVENT", "BATTLE"], smart_risk_routing=False),
        )
        runner = MazeRunner(
            cfg,
            win,  # type: ignore[arg-type]
            inp,  # type: ignore[arg-type]
            ocr,  # type: ignore[arg-type]
            logger,
            hotkey_checker=lambda _vk: False,
            sleep_fn=lambda _s: None,
        )
        res = runner.step_once()
        assert res == "Route select EVENT"
        assert win.capture_calls == 0
        assert ocr.calls == 0
        assert len(inp.button_clicks) == 1
        assert inp.button_clicks[0][0] == "Container/Layout/CenterRputeMapCard Variant/BackImage"
        assert inp.button_clicks[0][1] == (1100, 461)
    finally:
        logger.close()
