"""Tests for Maze Dive Auto Give Up after N battles (Issue #9)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from muvluv_assist.config import AppConfig, RouteConfig, load_config, save_config, validate_config
from muvluv_assist.logging_setup import AssistLogger
from muvluv_assist.maze.runner import MazeRunner
from muvluv_assist.maze.states import ScreenState
from muvluv_assist.maze.ui_graph import resolve_ui_graph
from muvluv_assist.vision.roi import MAZE_SUSPEND_BTN_PT


class _FakeWindowCtrl:
    def __init__(self) -> None:
        self.info = SimpleNamespace(hwnd=42, client_size=(1920, 1013), title="MUV-LUV", iconic=False)
        self.frame = Image.new("RGB", (1920, 1013), (20, 20, 30))

    def find_window(self):
        return self.info

    def capture_rgb(self, _hwnd: int):
        return self.frame


class _FakeInputCtrl:
    def __init__(self) -> None:
        self.clicks: list[tuple[str, object]] = []
        self.state_payload: dict = {}
        self.ui_payload: dict = {}

    def get_state(self) -> dict:
        return self.state_payload

    def get_ui(self) -> dict:
        return self.ui_payload

    def click_client(self, _hwnd: int, xy: tuple[int, int], _size: tuple[int, int]) -> bool:
        self.clicks.append(("client", xy))
        return True

    def click_button(
        self,
        path: str,
        fallback_canonical_xy: tuple[int, int] | None = None,
        client_size: tuple[int, int] | None = None,
        text: str = "",
    ) -> bool:
        self.clicks.append(("button", path or text))
        return True


class _FakeOcr:
    def read_text(self, _img) -> str:
        return ""


def _make_runner(tmp_path: Path, auto_give_up: int) -> tuple[MazeRunner, _FakeInputCtrl, AssistLogger]:
    cfg = AppConfig()
    cfg.route.auto_give_up_after_battles = auto_give_up
    cfg.window.min_battle_interval_sec = 0.0
    logger = AssistLogger(tmp_path / "logs")
    inp = _FakeInputCtrl()
    runner = MazeRunner(cfg, _FakeWindowCtrl(), inp, _FakeOcr(), logger)
    return runner, inp, logger


def test_auto_give_up_config_defaults_roundtrip_and_validation(tmp_path: Path):
    cfg = AppConfig()
    assert cfg.route.auto_give_up_after_battles == 0

    cfg.route.auto_give_up_after_battles = 1
    out = tmp_path / "cfg.yaml"
    save_config(cfg, out)
    reloaded = load_config(out)
    assert reloaded.route.auto_give_up_after_battles == 1

    with pytest.raises(ValueError, match="auto_give_up_after_battles"):
        validate_config(AppConfig(route=RouteConfig(auto_give_up_after_battles=-1)))

    bad = tmp_path / "bad.yaml"
    bad.write_text("route:\n  auto_give_up_after_battles: -2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="auto_give_up_after_battles"):
        load_config(bad)


def test_ui_graph_scopes_maze_give_up_and_modal_ok():
    # Inside Maze: StopSearchButton and MazeHeader Suspend map to maze_give_up
    in_maze = resolve_ui_graph(
        {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze"},
            "buttons": [
                {
                    "name": "StopSearchButton",
                    "text": "Suspend",
                    "path": "SafeArea/GameUi/Maze/MazeComponent/MazeHeader/StopSearchButton",
                    "x": 1440,
                    "y": 935,
                    "canvas_order": 1,
                },
                {
                    "name": "SelectRouteButton",
                    "text": "Select Route",
                    "path": "SafeArea/GameUi/Maze/MazeComponent/SelectRouteButton",
                    "x": 1697,
                    "y": 924,
                    "canvas_order": 1,
                },
            ],
        },
        {"maze": {"phase": "RouteSelection"}},
    )
    assert in_maze.state == ScreenState.SELECT_ROUTE
    assert in_maze.buttons["maze_give_up"] == (1440, 935)
    assert in_maze.button_paths["maze_give_up"].endswith("StopSearchButton")

    # Outside Maze: bare "Suspend" text must NOT map to maze_give_up
    outside = resolve_ui_graph(
        {
            "ok": True,
            "nav": {"active_node": "GameUi/Home"},
            "buttons": [
                {
                    "name": "SomeButton",
                    "text": "Suspend",
                    "path": "SafeArea/GameUi/Home/SomePanel/SomeButton",
                    "x": 500,
                    "y": 500,
                    "canvas_order": 1,
                }
            ],
        }
    )
    assert "maze_give_up" not in outside.buttons

    # TextModalWindow on top of Maze: maps OK -> modal_ok AND popup_close, ignores Cancel/Close
    modal = resolve_ui_graph(
        {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze", "active_window": "TextModalWindow"},
            "buttons": [
                {
                    "name": "CancelButton",
                    "text": "Cancel",
                    "path": "SafeArea/GameUi/TextModalWindow/ModalFrame/Buttons/CancelButton",
                    "x": 800,
                    "y": 700,
                    "canvas_order": 10,
                },
                {
                    "name": "CloseButton",
                    "text": "Close",
                    "path": "SafeArea/GameUi/TextModalWindow/ModalFrame/UpperRight/CloseButton",
                    "x": 1400,
                    "y": 200,
                    "canvas_order": 10,
                },
                {
                    "name": "OkButton",
                    "text": "OK",
                    "path": "SafeArea/GameUi/TextModalWindow/ModalFrame/Buttons/OkButton",
                    "x": 1120,
                    "y": 700,
                    "canvas_order": 10,
                },
            ],
        },
        {"maze": {"phase": "RouteSelection"}},
    )
    assert modal.state == ScreenState.PROMO_POPUP
    assert modal.node_id == "TextModalWindow"
    assert modal.buttons["modal_ok"] == (1120, 700)
    # Existing popup_close behavior stays intact (picks first close/ok button)
    assert modal.buttons["popup_close"] == (1400, 200)
    assert "maze_give_up" not in modal.buttons

    # TextModalWindow sitting over Maze without active_window reported still resolves to PROMO_POPUP
    modal_no_win = resolve_ui_graph(
        {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze"},
            "buttons": [
                {
                    "name": "ConfirmBtn",
                    "text": "End Dive",
                    "path": "SafeArea/GameUi/TextModalWindow/ModalFrame/Buttons/ConfirmBtn",
                    "x": 1120,
                    "y": 700,
                    "canvas_order": 10,
                },
                {
                    "name": "CancelBtn",
                    "text": "Cancel",
                    "path": "SafeArea/GameUi/TextModalWindow/ModalFrame/Buttons/CancelBtn",
                    "x": 800,
                    "y": 700,
                    "canvas_order": 10,
                },
            ],
        },
        {"maze": {"phase": "RouteSelection"}},
    )
    assert modal_no_win.state == ScreenState.PROMO_POPUP
    assert modal_no_win.buttons["modal_ok"] == (1120, 700)
    assert "maze_give_up" not in modal_no_win.buttons


def test_live_verified_end_dive_modal_and_suspend_path(tmp_path: Path):
    assert MAZE_SUSPEND_BTN_PT == (1440, 921)

    # Exact live MazeRouteSelection Suspend button payload
    route_match = resolve_ui_graph(
        {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze"},
            "buttons": [
                {
                    "canvas_order": 10,
                    "name": "Button Variant Cancel",
                    "path": "GameUi/Maze/Header/CancelButtonContainer/Button Variant Cancel",
                    "text": "Suspend",
                    "x": 1440,
                    "y": 921,
                },
            ],
        },
        {"maze": {"phase": "RouteSelection"}},
    )
    assert route_match.state == ScreenState.SELECT_ROUTE
    assert route_match.buttons["maze_give_up"] == (1440, 921)
    assert (
        route_match.button_paths["maze_give_up"]
        == "GameUi/Maze/Header/CancelButtonContainer/Button Variant Cancel"
    )

    # Exact live TextModalWindow payload after clicking Suspend
    live_modal_payload = {
        "ok": True,
        "nav": {
            "active_node": "GameUi/TextModalWindow",
            "active_window": "GameUi/TextModalWindow",
        },
        "buttons": [
            {
                "canvas_order": 20,
                "name": "Custom First Button",
                "path": "Frame/UnderCenter/Buttons/Custom First Button",
                "text": "Suspend Dive",
                "x": 960,
                "y": 771,
            },
            {
                "canvas_order": 20,
                "name": "Cancel Button Variant",
                "path": "Frame/UnderCenter/Buttons/Cancel Button Variant",
                "text": "Cancel",
                "x": 645,
                "y": 771,
            },
            {
                "canvas_order": 20,
                "name": "DialogCloseButton",
                "path": "Frame/UpperRight/DialogCloseButtonContainer/DialogCloseButton",
                "text": "",
                "x": 1400,
                "y": 200,
            },
            {
                "canvas_order": 20,
                "name": "Ok Button Variant",
                "path": "Frame/UnderCenter/Buttons/Ok Button Variant",
                "text": "End Dive",
                "x": 1275,
                "y": 771,
            },
        ],
    }
    modal_match = resolve_ui_graph(live_modal_payload, {"maze": {"phase": "RouteSelection"}})
    assert modal_match.state == ScreenState.PROMO_POPUP
    assert modal_match.node_id == "TextModalWindow"
    assert modal_match.buttons["modal_ok"] == (1275, 771)
    assert modal_match.button_paths["modal_ok"] == "Frame/UnderCenter/Buttons/Ok Button Variant"
    assert "maze_give_up" not in modal_match.buttons

    # Verify MazeRunner clicks "End Dive" and NEVER "Suspend Dive" or "Cancel"
    runner, inp, logger = _make_runner(tmp_path, auto_give_up=1)
    try:
        runner._pending_give_up_confirm = True
        inp.state_payload = {"in_battle": False, "maze": {"phase": "RouteSelection"}}
        inp.ui_payload = live_modal_payload
        assert runner.step_once() == "Auto Give Up -> Confirm"
        assert inp.clicks == [("button", "Frame/UnderCenter/Buttons/Ok Button Variant")]

        # If "End Dive" / Ok Button Variant is absent, NEVER click "Suspend Dive" or "Cancel"
        inp.clicks.clear()
        inp.ui_payload = {
            "ok": True,
            "nav": {
                "active_node": "GameUi/TextModalWindow",
                "active_window": "GameUi/TextModalWindow",
            },
            "buttons": [
                {
                    "canvas_order": 20,
                    "name": "Custom First Button",
                    "path": "Frame/UnderCenter/Buttons/Custom First Button",
                    "text": "Suspend Dive",
                    "x": 960,
                    "y": 771,
                },
                {
                    "canvas_order": 20,
                    "name": "Cancel Button Variant",
                    "path": "Frame/UnderCenter/Buttons/Cancel Button Variant",
                    "text": "Cancel",
                    "x": 645,
                    "y": 771,
                },
            ],
        }
        assert runner.step_once() == "WAIT"
        assert inp.clicks == []
    finally:
        logger.close()


def test_runner_auto_give_up_end_to_end(tmp_path: Path):
    runner, inp, logger = _make_runner(tmp_path, auto_give_up=1)
    try:
        # 1. Combat
        inp.state_payload = {"in_battle": True, "maze": {"phase": "Battle", "area": 20, "progress": "1/8"}}
        inp.ui_payload = {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze"},
            "buttons": [
                {"name": "Skip Button", "text": "Skip", "path": "Navigation HUD/Skip Button", "x": 1800, "y": 95, "canvas_order": 1}
            ],
        }
        assert "SKIP" in runner.step_once()
        assert runner._in_battle_this_step is True
        assert runner._run_battles_won == 0

        # 2. Victory (count increments once even if seen twice)
        inp.state_payload = {"in_battle": False, "last_battle_outcome": "victory", "maze": {"phase": "Battle", "area": 20, "progress": "1/8"}}
        inp.ui_payload = {
            "ok": True,
            "nav": {"active_node": "GameUi/ResultVictory"},
            "buttons": [
                {"name": "Next Button", "text": "Next", "path": "Result Navigation/Next Button", "x": 1720, "y": 935, "canvas_order": 5}
            ],
        }
        assert "Victory" in runner.step_once()
        assert runner._run_battles_won == 1
        runner.step_once()
        assert runner._run_battles_won == 1

        # 3. SELECT_ROUTE triggers Suspend (maze_give_up)
        stop_path = "SafeArea/GameUi/Maze/MazeComponent/MazeHeader/StopSearchButton"
        inp.clicks.clear()
        inp.state_payload = {
            "in_battle": False,
            "maze": {
                "phase": "RouteSelection",
                "area": 20,
                "progress": "2/8",
                "route_options": [{"type": "Battle", "is_selected": True}],
            },
        }
        inp.ui_payload = {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze"},
            "buttons": [
                {"name": "StopSearchButton", "text": "Suspend", "path": stop_path, "x": 1440, "y": 935, "canvas_order": 1},
                {"name": "SelectRouteButton", "text": "Select Route", "path": "SafeArea/GameUi/Maze/SelectRouteButton", "x": 1697, "y": 924, "canvas_order": 1},
            ],
        }
        assert runner.step_once() == "Auto Give Up -> Suspend"
        assert runner._pending_give_up_confirm is True
        assert inp.clicks == [("button", stop_path)]

        # 4. TextModalWindow confirms OK (NOT Cancel/Close)
        ok_path = "SafeArea/GameUi/TextModalWindow/ModalFrame/Buttons/OkButton"
        inp.clicks.clear()
        inp.ui_payload = {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze", "active_window": "TextModalWindow"},
            "buttons": [
                {"name": "CancelButton", "text": "Cancel", "path": "SafeArea/GameUi/TextModalWindow/ModalFrame/Buttons/CancelButton", "x": 800, "y": 700, "canvas_order": 10},
                {"name": "CloseButton", "text": "Close", "path": "SafeArea/GameUi/TextModalWindow/ModalFrame/UpperRight/CloseButton", "x": 1400, "y": 200, "canvas_order": 10},
                {"name": "OkButton", "text": "OK", "path": ok_path, "x": 1120, "y": 700, "canvas_order": 10},
            ],
        }
        assert runner.step_once() == "Auto Give Up -> Confirm"
        assert inp.clicks == [("button", ok_path)]

        # 5. SEARCH_RESULTS clears pending flag and resets battle counter
        inp.clicks.clear()
        inp.state_payload = {"in_battle": False, "maze": {"phase": "SearchResults", "area": 20, "progress": "2/8"}}
        inp.ui_payload = {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze"},
            "buttons": [
                {"name": "Next Button", "text": "Next", "path": "SafeArea/GameUi/Maze/SearchResults/Next Button", "x": 1720, "y": 935, "canvas_order": 2}
            ],
        }
        assert runner.step_once() == "Search Results -> Next"
        assert runner._pending_give_up_confirm is False
        assert runner._run_battles_won == 0
    finally:
        logger.close()


def test_runner_auto_give_up_never_clicks_cancel_when_ok_missing(tmp_path: Path):
    runner, inp, logger = _make_runner(tmp_path, auto_give_up=1)
    try:
        runner._pending_give_up_confirm = True
        inp.state_payload = {"in_battle": False, "maze": {"phase": "RouteSelection"}}
        inp.ui_payload = {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze", "active_window": "TextModalWindow"},
            "buttons": [
                {"name": "CancelButton", "text": "Cancel", "path": "SafeArea/GameUi/TextModalWindow/ModalFrame/Buttons/CancelButton", "x": 800, "y": 700, "canvas_order": 10},
                {"name": "CloseButton", "text": "Close", "path": "SafeArea/GameUi/TextModalWindow/ModalFrame/UpperRight/CloseButton", "x": 1400, "y": 200, "canvas_order": 10},
            ],
        }
        assert runner.step_once() == "WAIT"
        assert inp.clicks == []
    finally:
        logger.close()


def test_runner_auto_give_up_disabled_never_triggers(tmp_path: Path):
    runner, inp, logger = _make_runner(tmp_path, auto_give_up=0)
    try:
        runner._run_battles_won = 5
        select_path = "SafeArea/GameUi/Maze/SelectRouteButton"
        inp.state_payload = {
            "in_battle": False,
            "maze": {
                "phase": "RouteSelection",
                "area": 20,
                "progress": "5/8",
                "route_options": [{"type": "Battle", "is_selected": True}],
            },
        }
        inp.ui_payload = {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze"},
            "buttons": [
                {"name": "StopSearchButton", "text": "Suspend", "path": "SafeArea/GameUi/Maze/StopSearchButton", "x": 1440, "y": 935, "canvas_order": 1},
                {"name": "SelectRouteButton", "text": "Select Route", "path": select_path, "x": 1697, "y": 924, "canvas_order": 1},
            ],
        }
        res = runner.step_once()
        assert res != "Auto Give Up -> Suspend"
        assert "Route confirm" in res
        assert inp.clicks == [("button", select_path)]
    finally:
        logger.close()


def test_runner_auto_give_up_fallback_roi_and_direct_combat_transition(tmp_path: Path):
    runner, inp, logger = _make_runner(tmp_path, auto_give_up=1)
    try:
        runner._in_battle_this_step = True
        inp.state_payload = {"in_battle": False, "maze": {"phase": "RouteSelection", "area": 25, "progress": "2/8"}}
        inp.ui_payload = {
            "ok": True,
            "nav": {"active_node": "GameUi/Maze"},
            "buttons": [
                {"name": "SelectRouteButton", "text": "Select Route", "path": "SafeArea/GameUi/Maze/SelectRouteButton", "x": 1697, "y": 924, "canvas_order": 1},
            ],
        }
        assert runner.step_once() == "Auto Give Up -> Suspend"
        assert runner._run_battles_won == 1
        assert inp.clicks == [("client", MAZE_SUSPEND_BTN_PT)]
    finally:
        logger.close()
