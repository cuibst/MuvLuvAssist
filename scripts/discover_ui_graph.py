"""Safety-guarded live UI discovery crawler and canonical UI graph builder."""

from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import time
from typing import Any
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

try:
    from muvluv_assist.maze.ui_graph import resolve_ui_graph
except Exception:  # pragma: no cover - standalone fallback when package unavailable
    resolve_ui_graph = None  # type: ignore[assignment]

DEFAULT_BRIDGE_URL = "http://127.0.0.1:8766"
DEFAULT_OUTPUT_PATH = Path("src/muvluv_assist/data/ui_graph_map.json")
CANONICAL_SCREEN_SIZE: list[int] = [1920, 1013]

# Hard safety denylist blocking all spending, gacha, purchase, exchange, retire/forfeit,
# delete, cache-clear, logout, deploy/sortie, collect/claim, upgrade/sell, and external links.
UNSAFE_BUTTON_KEYWORDS: frozenset[str] = frozenset(
    {
        "buy",
        "purchase",
        "exchange",
        "recruit",
        "gacha",
        "summon",
        "draw",
        "pull",
        "pay",
        "gem",
        "crystal",
        "diamond",
        "spend",
        "consume",
        "use",
        "retire",
        "give up",
        "forfeit",
        "delete",
        "clear",
        "cache",
        "logout",
        "sign out",
        "withdraw",
        "deploy",
        "explore",
        "sortie",
        "start battle",
        "skip",
        "collect",
        "do all",
        "receive",
        "claim",
        "upgrade",
        "enhance",
        "limit break",
        "sell",
        "dismantle",
        "webview",
        "erolabs",
        "link",
        "twitter",
        "discord",
        "support",
        "contact",
        "privacy",
        "terms",
        "replay",
        "retry",
        "reset",
        "confirm",
        "flashsale",
        "gift",
        "present",
        "batchdownload",
        "titlebutton",
    }
)

_COMPOUND_SUBSTRING_KEYWORDS: tuple[str, ...] = tuple(
    sorted(
        kw
        for kw in UNSAFE_BUTTON_KEYWORDS
        if " " not in kw and len(kw) >= 5
    )
)

_MULTIWORD_KEYWORDS: tuple[str, ...] = tuple(
    sorted(kw for kw in UNSAFE_BUTTON_KEYWORDS if " " in kw)
)

_TOKEN_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|\d+")

ACTIVE_RUN_BARRIER_NODES: frozenset[str] = frozenset(
    {
        "Combat",
        "Scenario",
        "MazeRelicSelection",
        "MazeRouteSelection",
        "MazeEvent",
        "MazeRest",
        "MazeShop",
        "MazeTuneUp",
        "MazeSearchResults",
        "MazeItemSelection",
        "MazeWorkshop",
    }
)

_CANONICAL_SCREEN_STATE_BY_NODE: dict[str, str] = {
    "Title": "TITLE_SCREEN",
    "Start": "TITLE_SCREEN",
    "Home": "OUTSIDE_MAZE",
    "QuestTop": "OUTSIDE_MAZE",
    "VolunteerWindow": "EXTRACURRICULAR",
    "VolunteerBulkActivityWindow": "EXTRACURRICULAR",
    "IdleActivityWindow": "IDLE_ACTIVITY",
    "Simulate": "SIM_HUB",
    "SimulateStageSelection": "SIM_STAGE",
    "SchoolTacticalExercise": "EXERCISES",
    "MazeTopWindow": "OUTSIDE_MAZE",
    "MazeTop": "LOBBY",
    "QuestPreparation": "QUEST_PREP",
    "AutoPartyWindow": "QUEST_PREP",
    "MenuWindow": "OUTSIDE_MAZE",
    "SystemSettingWindow": "OUTSIDE_MAZE",
    "RewardModalWindow": "PROMO_POPUP",
    "ShopTopWindow": "OUTSIDE_MAZE",
    "ChallengeEvent": "OUTSIDE_MAZE",
    "CharacterTopWindow": "OUTSIDE_MAZE",
    "Mission": "OUTSIDE_MAZE",
    "EventMission": "OUTSIDE_MAZE",
    "Episode": "OUTSIDE_MAZE",
    "Friend": "OUTSIDE_MAZE",
    "Gacha": "OUTSIDE_MAZE",
    "ItemList": "OUTSIDE_MAZE",
    "MainQuest": "OUTSIDE_MAZE",
    "Combat": "COMBAT",
    "ResultVictory": "VICTORY",
    "ResultDefeat": "DEFEAT",
    "ResultFinish": "VICTORY",
    "MazeRelicSelection": "SELECT_RELIC",
    "MazeRouteSelection": "SELECT_ROUTE",
    "MazeEvent": "EVENT",
    "MazeRest": "REST",
    "MazeShop": "SHOP",
    "MazeTuneUp": "TUNE_UP",
    "MazeSearchResults": "SEARCH_RESULTS",
    "MazeItemSelection": "SELECT_RELIC",
    "MazeWorkshop": "SHOP",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _text_matches_unsafe_keyword(raw: str) -> bool:
    if not raw:
        return False
    tokens = [tok.lower() for tok in _TOKEN_RE.findall(raw)]
    token_set = set(tokens)
    for kw in UNSAFE_BUTTON_KEYWORDS:
        if " " not in kw and kw in token_set:
            return True

    normalized = " ".join(tokens)
    padded = f" {normalized} "
    for phrase in _MULTIWORD_KEYWORDS:
        if f" {phrase} " in padded:
            return True

    compact = re.sub(r"[^a-z0-9]+", "", raw.lower())
    for compound_kw in _COMPOUND_SUBSTRING_KEYWORDS:
        if compound_kw in compact:
            return True
    return False


def is_safe_navigation_button(button: dict[str, Any]) -> bool:
    """Return True only if `button` is interactable and passes the hard safety denylist."""
    if not isinstance(button, dict):
        return False
    if button.get("interactable") is False:
        return False

    for field in ("name", "text", "path"):
        val = str(button.get(field) or "").strip()
        if _text_matches_unsafe_keyword(val):
            return False
    return True


def _make_button_entry(
    role: str,
    name: str,
    path: str,
    text: str,
    xy: tuple[int, int] | list[int],
    canvas_order: int = 0,
) -> dict[str, Any]:
    return {
        "role": role,
        "name": name,
        "path": path,
        "text": text,
        "x": int(xy[0]),
        "y": int(xy[1]),
        "canvas_order": int(canvas_order),
    }


def _make_node(
    node_id: str,
    screen_state: str,
    kind: str,
    nav_key: str,
    scene: str,
    signature_paths: list[str] | None = None,
    buttons: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "node_id": node_id,
        "screen_state": screen_state,
        "kind": kind,
        "nav_key": nav_key,
        "scene": scene,
        "signature_paths": list(signature_paths or []),
        "buttons": list(buttons or []),
    }


def _make_edge(
    src: str,
    dst: str,
    role: str,
    button_path: str,
    fallback_xy: tuple[int, int] | list[int],
    *,
    cost: int = 1,
    kind: str = "forward",
) -> dict[str, Any]:
    return {
        "from": src,
        "to": dst,
        "role": role,
        "button_path": button_path,
        "fallback_xy": [int(fallback_xy[0]), int(fallback_xy[1])],
        "cost": int(cost),
        "kind": kind,
    }


def _upsert_node(nodes: dict[str, dict[str, Any]], node: dict[str, Any]) -> None:
    node_id = node["node_id"]
    existing = nodes.get(node_id)
    if existing is None:
        nodes[node_id] = copy.deepcopy(node)
        return

    existing_sigs = list(existing.get("signature_paths") or [])
    for sig in node.get("signature_paths") or []:
        if sig and sig not in existing_sigs:
            existing_sigs.append(sig)
    existing["signature_paths"] = existing_sigs

    existing_btns = list(existing.get("buttons") or [])
    idx_by_path: dict[str, int] = {
        str(b.get("path") or ""): i
        for i, b in enumerate(existing_btns)
        if b.get("path")
    }
    for btn in node.get("buttons") or []:
        b_path = str(btn.get("path") or "")
        if not b_path:
            continue
        if b_path in idx_by_path:
            cur = existing_btns[idx_by_path[b_path]]
            if btn.get("name"):
                cur["name"] = btn["name"]
            if "text" in btn:
                cur["text"] = btn["text"]
            if "x" in btn:
                cur["x"] = int(btn["x"])
            if "y" in btn:
                cur["y"] = int(btn["y"])
            if "canvas_order" in btn:
                cur["canvas_order"] = int(btn["canvas_order"])
            if btn.get("role"):
                cur["role"] = btn["role"]
        else:
            idx_by_path[b_path] = len(existing_btns)
            existing_btns.append(copy.deepcopy(btn))
    existing["buttons"] = existing_btns


def _add_unique_edge(edges: list[dict[str, Any]], edge: dict[str, Any]) -> None:
    key = (edge["from"], edge["to"], edge["role"], edge["button_path"])
    for existing in edges:
        e_key = (
            existing.get("from"),
            existing.get("to"),
            existing.get("role"),
            existing.get("button_path"),
        )
        if e_key == key:
            return
    edges.append(copy.deepcopy(edge))


def _gameplay_nodes_and_edges() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nodes = [
        _make_node(
            "Combat",
            "COMBAT",
            "battle",
            "Battle",
            "Battle",
            signature_paths=["Safe Area/Right Top Anchor/Navigation Hud/Skip Button"],
            buttons=[
                _make_button_entry(
                    "skip",
                    "Skip Button",
                    "Safe Area/Right Top Anchor/Navigation Hud/Skip Button",
                    "SKIP",
                    (1802, 96),
                )
            ],
        ),
        _make_node(
            "ResultVictory",
            "VICTORY",
            "result",
            "ResultVictory",
            "Battle",
            signature_paths=[
                "Safe Area/Center Anchor/Result Navigation/Next Button",
                "Safe Area/Center Anchor/Result Navigation/Home Button",
            ],
            buttons=[
                _make_button_entry(
                    "next",
                    "Next Button",
                    "Safe Area/Center Anchor/Result Navigation/Next Button",
                    "Next",
                    (1720, 935),
                    canvas_order=20,
                ),
                _make_button_entry(
                    "result_home",
                    "Home Button",
                    "Safe Area/Center Anchor/Result Navigation/Home Button",
                    "Home",
                    (238, 943),
                    canvas_order=20,
                ),
            ],
        ),
        _make_node(
            "ResultDefeat",
            "DEFEAT",
            "result",
            "ResultDefeat",
            "Battle",
            signature_paths=[
                "Safe Area/Center Anchor/Result Navigation/Replay Button",
                "Safe Area/Center Anchor/Result Navigation/Home Button",
            ],
            buttons=[
                _make_button_entry(
                    "result_retry",
                    "Replay Button",
                    "Safe Area/Center Anchor/Result Navigation/Replay Button",
                    "Retry",
                    (1720, 935),
                    canvas_order=20,
                ),
                _make_button_entry(
                    "result_home",
                    "Home Button",
                    "Safe Area/Center Anchor/Result Navigation/Home Button",
                    "Home",
                    (238, 943),
                    canvas_order=20,
                ),
            ],
        ),
        _make_node(
            "ResultFinish",
            "VICTORY",
            "result",
            "ResultFinish",
            "Battle",
            signature_paths=[
                "Safe Area/Center Anchor/Result Navigation/Next Button",
                "Safe Area/Center Anchor/Result Navigation/Home Button",
            ],
            buttons=[
                _make_button_entry(
                    "next",
                    "Next Button",
                    "Safe Area/Center Anchor/Result Navigation/Next Button",
                    "Next",
                    (1720, 935),
                    canvas_order=20,
                ),
                _make_button_entry(
                    "result_home",
                    "Home Button",
                    "Safe Area/Center Anchor/Result Navigation/Home Button",
                    "Home",
                    (238, 943),
                    canvas_order=20,
                ),
            ],
        ),
        _make_node(
            "MazeRelicSelection",
            "SELECT_RELIC",
            "screen",
            "MazeRelicSelection",
            "Maze",
        ),
        _make_node(
            "MazeRouteSelection",
            "SELECT_ROUTE",
            "screen",
            "MazeRouteSelection",
            "Maze",
            signature_paths=["SafeArea/RouteSelection/Footer/SelectRouteButton"],
            buttons=[
                _make_button_entry(
                    "select_route",
                    "SelectRouteButton",
                    "SafeArea/RouteSelection/Footer/SelectRouteButton",
                    "Select Route",
                    (1697, 924),
                )
            ],
        ),
        _make_node(
            "MazeEvent",
            "EVENT",
            "screen",
            "MazeEvent",
            "Maze",
        ),
        _make_node(
            "MazeRest",
            "REST",
            "screen",
            "MazeRest",
            "Maze",
        ),
        _make_node(
            "MazeShop",
            "SHOP",
            "screen",
            "MazeShop",
            "Maze",
            signature_paths=["SafeArea/MazeShop/Footer/LeaveButton"],
            buttons=[
                _make_button_entry(
                    "leave",
                    "LeaveButton",
                    "SafeArea/MazeShop/Footer/LeaveButton",
                    "Leave",
                    (1760, 930),
                )
            ],
        ),
        _make_node(
            "MazeTuneUp",
            "TUNE_UP",
            "screen",
            "MazeTuneUp",
            "Maze",
            buttons=[
                _make_button_entry(
                    "done",
                    "DoneButton",
                    "SafeArea/TuneUp/Footer/DoneButton",
                    "Done",
                    (1755, 931),
                )
            ],
        ),
        _make_node(
            "MazeSearchResults",
            "SEARCH_RESULTS",
            "screen",
            "MazeSearchResults",
            "Maze",
        ),
        _make_node(
            "MazeItemSelection",
            "SELECT_RELIC",
            "maze_phase",
            "MazeItemSelection",
            "Maze",
        ),
        _make_node(
            "MazeWorkshop",
            "SHOP",
            "maze_phase",
            "MazeWorkshop",
            "Maze",
        ),
    ]

    result_home_path = "Safe Area/Center Anchor/Result Navigation/Home Button"
    result_next_path = "Safe Area/Center Anchor/Result Navigation/Next Button"
    edges = [
        _make_edge(
            "ResultVictory",
            "Home",
            "result_home",
            result_home_path,
            (238, 943),
            cost=1,
            kind="result_exit",
        ),
        _make_edge(
            "ResultVictory",
            "QuestTop",
            "next",
            result_next_path,
            (1720, 935),
            cost=2,
            kind="result_exit",
        ),
        _make_edge(
            "ResultDefeat",
            "Home",
            "result_home",
            result_home_path,
            (238, 943),
            cost=1,
            kind="result_exit",
        ),
        _make_edge(
            "ResultFinish",
            "Home",
            "result_home",
            result_home_path,
            (238, 943),
            cost=1,
            kind="result_exit",
        ),
        _make_edge(
            "ResultFinish",
            "SchoolTacticalExercise",
            "next",
            result_next_path,
            (1720, 935),
            cost=1,
            kind="result_exit",
        ),
    ]
    return nodes, edges


def _synthesize_persistent_nav_edges(
    nodes: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
) -> None:
    """Ensure non-barrier screen nodes expose persistent Home/Quest/Back exit edges."""
    for node_id, node in nodes.items():
        if node_id in ACTIVE_RUN_BARRIER_NODES or node.get("kind") != "screen":
            continue
        buttons = [b for b in (node.get("buttons") or []) if isinstance(b, dict)]
        has_back_edge = any(
            e.get("from") == node_id and e.get("kind") == "back" for e in edges
        )
        for btn in buttons:
            b_name = str(btn.get("name") or "").strip().lower()
            b_path = str(btn.get("path") or "").strip()
            b_path_lower = b_path.lower()
            bx = int(btn.get("x") or 0)
            by = int(btn.get("y") or 0)

            if node_id != "Home" and (
                b_name == "homebutton" or "homebuttoncontainer/homebutton" in b_path_lower
            ):
                if not any(e.get("from") == node_id and e.get("to") == "Home" for e in edges):
                    _add_unique_edge(
                        edges,
                        _make_edge(
                            node_id,
                            "Home",
                            "home_tab",
                            b_path,
                            (bx, by),
                            cost=1,
                            kind="tab",
                        ),
                    )
            elif node_id != "QuestTop" and (
                b_name == "questbutton" or "questbuttoncontainer/questbutton" in b_path_lower
            ):
                if not any(e.get("from") == node_id and e.get("to") == "QuestTop" for e in edges):
                    _add_unique_edge(
                        edges,
                        _make_edge(
                            node_id,
                            "QuestTop",
                            "quest_tab",
                            b_path,
                            (bx, by),
                            cost=1,
                            kind="tab",
                        ),
                    )
            elif (
                not has_back_edge
                and node_id not in ("Home", "Title")
                and (b_name == "backbutton" or "lefttop/title/backbutton" in b_path_lower)
            ):
                _add_unique_edge(
                    edges,
                    _make_edge(
                        node_id,
                        "Home",
                        "back",
                        b_path,
                        (bx, by),
                        cost=1,
                        kind="back",
                    ),
                )
                has_back_edge = True


def _normalize_graph_invariants(graph: dict[str, Any]) -> None:
    """Enforce canonical node IDs, screen_state tags, close_modal kinds, and exit edges."""
    nodes: dict[str, dict[str, Any]] = graph["nodes"]
    edges: list[dict[str, Any]] = graph["edges"]

    # Unify legacy ShopTop -> ShopTopWindow if present.
    if "ShopTop" in nodes:
        shop_top = nodes.pop("ShopTop")
        if "ShopTopWindow" not in nodes:
            shop_top["node_id"] = "ShopTopWindow"
            shop_top["kind"] = "window"
            shop_top["nav_key"] = "GameUi/ShopTopWindow"
            nodes["ShopTopWindow"] = shop_top

    deduped_edges: list[dict[str, Any]] = []
    for edge in edges:
        if edge.get("from") == "ShopTop":
            # Drop phantom ShopTop outgoing edges (ShopTopWindow closes via CloseButton).
            continue
        if edge.get("to") == "ShopTop":
            edge["to"] = "ShopTopWindow"
            if edge.get("role") == "shop_tab":
                edge["fallback_xy"] = [1767, 946]
        b_path_lower = str(edge.get("button_path") or "").lower()
        role_lower = str(edge.get("role") or "").lower()
        if (
            "closebutton" in b_path_lower
            or "close scale button" in b_path_lower
            or "dialogclosebutton" in b_path_lower
            or role_lower in ("closebutton", "close_scale_button", "close_x")
        ):
            edge["kind"] = "close_modal"
        _add_unique_edge(deduped_edges, edge)
    graph["edges"] = deduped_edges

    for node_id, node in nodes.items():
        if node_id in _CANONICAL_SCREEN_STATE_BY_NODE:
            node["screen_state"] = _CANONICAL_SCREEN_STATE_BY_NODE[node_id]

    _synthesize_persistent_nav_edges(nodes, graph["edges"])


def merge_gameplay_subgraph(graph_data: dict[str, Any]) -> dict[str, Any]:
    """Merge verified combat, result, and active in-maze barrier nodes cleanly into `graph_data`."""
    merged: dict[str, Any] = {
        "schema_version": int(graph_data.get("schema_version") or 1),
        "captured_at": str(graph_data.get("captured_at") or _utc_now_iso()),
        "screen_size": list(graph_data.get("screen_size") or CANONICAL_SCREEN_SIZE),
        "nodes": copy.deepcopy(graph_data.get("nodes") or {}),
        "edges": [
            copy.deepcopy(e)
            for e in (graph_data.get("edges") or [])
            if e.get("from") not in ACTIVE_RUN_BARRIER_NODES
        ],
    }

    gp_nodes, gp_edges = _gameplay_nodes_and_edges()
    for node in gp_nodes:
        _upsert_node(merged["nodes"], node)
    for edge in gp_edges:
        _add_unique_edge(merged["edges"], edge)
    _normalize_graph_invariants(merged)
    return merged


def build_base_graph() -> dict[str, Any]:
    """Build a complete baseline UI graph across all known daily hubs, modals, and gameplay nodes."""
    home_btn_path = "FooterUi/FooterFrame/HomeButtonContainer/HomeButton"
    home_header_path = "Layout/Menu/HomeButtonConatiner/Scale Button Variant Home"
    quest_btn_path = "FooterUi/FooterFrame/QuestButtonContainer/QuestButton"
    shop_btn_path = "FooterUi/FooterFrame/ShopButtonContainer/ShopButton"
    back_btn_path = "HeaderUi/LeftTop/Title/BackButton"
    menu_btn_path = "HeaderUi/RightTop/MenuButton"
    dialog_close_path = "Frame/UpperRight/DialogCloseButtonContainer/DialogCloseButton"

    home_tab_btn = _make_button_entry("home_tab", "HomeButton", home_btn_path, "Home", (682, 946))
    home_header_btn = _make_button_entry(
        "home_header",
        "Scale Button Variant Home",
        home_header_path,
        "",
        (1652, 51),
        canvas_order=11,
    )
    quest_tab_btn = _make_button_entry("quest_tab", "QuestButton", quest_btn_path, "Quest", (1147, 946))
    shop_tab_btn = _make_button_entry("shop_tab", "ShopButton", shop_btn_path, "Shop", (1767, 946))
    back_btn = _make_button_entry("back", "BackButton", back_btn_path, "", (70, 50))
    menu_btn = _make_button_entry("menu", "MenuButton", menu_btn_path, "Menu", (1845, 55))

    nodes: dict[str, dict[str, Any]] = {}
    base_nodes = [
        _make_node(
            "Title",
            "TITLE_SCREEN",
            "title",
            "Start",
            "Start",
            buttons=[],
        ),
        _make_node(
            "Home",
            "OUTSIDE_MAZE",
            "screen",
            "Home",
            "Home",
            signature_paths=[
                "ContentPanelUi/Layout/IdleActivityButtonContainer/IdleActivityButton Variant",
                quest_btn_path,
            ],
            buttons=[
                quest_tab_btn,
                shop_tab_btn,
                menu_btn,
                _make_button_entry(
                    "home_idle_activity",
                    "IdleActivityButton Variant",
                    "ContentPanelUi/Layout/IdleActivityButtonContainer/IdleActivityButton Variant",
                    "",
                    (1484, 712),
                ),
            ],
        ),
        _make_node(
            "QuestTop",
            "OUTSIDE_MAZE",
            "screen",
            "QuestTop",
            "Home",
            signature_paths=[
                "GameUi/QuestTop/Container/Simulate/Simulate",
                "GameUi/QuestTop/Container/Maze/Maze",
                "GameUi/QuestTop/Container/Mining/Mining",
                "GameUi/QuestTop/Container/TacticExercises/TacticExercises",
            ],
            buttons=[
                home_tab_btn,
                shop_tab_btn,
                menu_btn,
                _make_button_entry(
                    "quest_extracurricular",
                    "Mining",
                    "GameUi/QuestTop/Container/Mining/Mining",
                    "Extracurricular",
                    (1580, 784),
                ),
                _make_button_entry(
                    "simulate_battle",
                    "Simulate",
                    "GameUi/QuestTop/Container/Simulate/Simulate",
                    "Battle Simulation",
                    (1245, 590),
                ),
                _make_button_entry(
                    "quest_exercises",
                    "TacticExercises",
                    "GameUi/QuestTop/Container/TacticExercises/TacticExercises",
                    "Tactical Exercises",
                    (1477, 602),
                ),
                _make_button_entry(
                    "maze_dive",
                    "Maze",
                    "GameUi/QuestTop/Container/Maze/Maze",
                    "Maze Dive",
                    (1577, 400),
                ),
            ],
        ),
        _make_node(
            "VolunteerWindow",
            "EXTRACURRICULAR",
            "window",
            "VolunteerWindow",
            "Home",
            signature_paths=[
                "SafeArea/GameUi/VolunteerWindow/ModalFrame Variant/BackGround",
                "Frame/UnderCenter/Buttons/Ok Button Variant",
            ],
            buttons=[
                _make_button_entry(
                    "volunteer_close",
                    "DialogCloseButton",
                    dialog_close_path,
                    "Close",
                    (626, 915),
                    canvas_order=10,
                ),
                _make_button_entry(
                    "volunteer_collect_all",
                    "Ok Button Variant",
                    "Frame/UnderCenter/Buttons/Ok Button Variant",
                    "Collect All",
                    (1294, 915),
                    canvas_order=10,
                ),
                _make_button_entry(
                    "volunteer_do_all",
                    "Custom First Button",
                    "Frame/UnderCenter/Buttons/Custom First Button",
                    "Do All",
                    (960, 915),
                    canvas_order=10,
                ),
            ],
        ),
        _make_node(
            "VolunteerBulkActivityWindow",
            "EXTRACURRICULAR",
            "window",
            "VolunteerBulkActivityWindow",
            "Home",
            signature_paths=[
                "SafeArea/GameUi/VolunteerBulkActivityWindow/ModalFrame Variant/BackGround",
            ],
            buttons=[
                _make_button_entry(
                    "volunteer_bulk_cancel",
                    "Cancel Button Variant",
                    "Frame/UnderCenter/Buttons/Cancel Button Variant",
                    "Close",
                    (800, 760),
                    canvas_order=15,
                ),
                _make_button_entry(
                    "volunteer_bulk_ok",
                    "Ok Button Variant",
                    "Frame/UnderCenter/Buttons/Ok Button Variant",
                    "OK",
                    (1127, 915),
                    canvas_order=15,
                ),
            ],
        ),
        _make_node(
            "IdleActivityWindow",
            "IDLE_ACTIVITY",
            "window",
            "IdleActivityWindow",
            "Home",
            signature_paths=[
                "SafeArea/GameUi/IdleActivityWindow/IdleActivityModalFrame Variant/BackGround",
                "Frame/UnderCenter/Buttons/Receive Button Variant",
            ],
            buttons=[
                _make_button_entry(
                    "idle_close",
                    "Cancel Button Variant",
                    "Frame/UnderCenter/Buttons/Cancel Button Variant",
                    "Close",
                    (960, 915),
                    canvas_order=10,
                ),
                _make_button_entry(
                    "idle_collect",
                    "Receive Button Variant",
                    "Frame/UnderCenter/Buttons/Receive Button Variant",
                    "Collect",
                    (1408, 796),
                    canvas_order=10,
                ),
            ],
        ),
        _make_node(
            "Simulate",
            "SIM_HUB",
            "screen",
            "Simulate",
            "Home",
            signature_paths=[
                "SimHub/Button Variant Attribute All",
                "SimHub/Button Variant Attribute Aggressive",
            ],
            buttons=[
                back_btn,
                home_tab_btn,
                home_header_btn,
                quest_tab_btn,
                _make_button_entry(
                    "sim_tower_all_attributes",
                    "Button Variant Attribute All",
                    "SimHub/Button Variant Attribute All",
                    "",
                    (960, 355),
                ),
                _make_button_entry(
                    "sim_tower_aggressive",
                    "Button Variant Attribute Aggressive",
                    "SimHub/Button Variant Attribute Aggressive",
                    "",
                    (500, 590),
                ),
                _make_button_entry(
                    "sim_tower_smart",
                    "Button Variant Attribute Smart",
                    "SimHub/Button Variant Attribute Smart",
                    "",
                    (1400, 590),
                ),
                _make_button_entry(
                    "sim_tower_shy",
                    "Button Variant Attribute Shy",
                    "SimHub/Button Variant Attribute Shy",
                    "",
                    (500, 755),
                ),
                _make_button_entry(
                    "sim_tower_cute",
                    "Button Variant Attribute Cute",
                    "CuteButtonContainer/Cute/Button Variant Attribute Cute",
                    "",
                    (1400, 755),
                ),
            ],
        ),
        _make_node(
            "SimulateStageSelection",
            "SIM_STAGE",
            "screen",
            "SimulateStageSelection",
            "Home",
            signature_paths=["Footer/Preparation Scale Button"],
            buttons=[
                _make_button_entry("back", "BackButton", back_btn_path, "", (83, 56), canvas_order=11),
                home_header_btn,
                _make_button_entry(
                    "sim_ready",
                    "Preparation Scale Button",
                    "Footer/Preparation Scale Button",
                    "Ready",
                    (1740, 940),
                ),
            ],
        ),
        _make_node(
            "SchoolTacticalExercise",
            "EXERCISES",
            "screen",
            "SchoolTacticalExercise",
            "Home",
            signature_paths=[
                "Footer/Scale Button Variant Preparation",
                "SchoolTacticalExercise/Scale Button Variant Exchange",
            ],
            buttons=[
                back_btn,
                home_tab_btn,
                home_header_btn,
                quest_tab_btn,
                _make_button_entry(
                    "exercises_ready",
                    "Scale Button Variant Preparation",
                    "Footer/Scale Button Variant Preparation",
                    "Ready",
                    (1693, 831),
                ),
                _make_button_entry(
                    "exercises_right_arrow",
                    "RightArrow",
                    "Center/MiddleRight/Container/RightArrow",
                    "",
                    (1810, 651),
                ),
            ],
        ),
        _make_node(
            "MazeTopWindow",
            "OUTSIDE_MAZE",
            "window",
            "MazeTopWindow",
            "Home",
            signature_paths=["SafeArea/GameUi/MazeTopWindow/ModalFrame/Container/Normal"],
            buttons=[
                _make_button_entry(
                    "maze_mode_normal",
                    "Normal",
                    "SafeArea/GameUi/MazeTopWindow/ModalFrame/Container/Normal",
                    "Normal",
                    (715, 752),
                    canvas_order=10,
                ),
                _make_button_entry(
                    "popup_close",
                    "DialogCloseButton",
                    "SafeArea/GameUi/MazeTopWindow/ModalFrame/UpperRight/DialogCloseButton",
                    "",
                    (1805, 65),
                    canvas_order=10,
                ),
            ],
        ),
        _make_node(
            "MazeTop",
            "LOBBY",
            "screen",
            "MazeTop",
            "Home",
            signature_paths=[
                "Panel/Buttons/PreparationButtonContainer/Button Variant Preparation (1)",
                "Panel/Buttons/PreparationButton",
            ],
            buttons=[
                back_btn,
                home_tab_btn,
                home_header_btn,
                quest_tab_btn,
                _make_button_entry(
                    "prepare",
                    "Button Variant Preparation (1)",
                    "Panel/Buttons/PreparationButtonContainer/Button Variant Preparation (1)",
                    "Prepare",
                    (1669, 835),
                ),
                _make_button_entry(
                    "prepare",
                    "PreparationButton",
                    "Panel/Buttons/PreparationButton",
                    "Prepare",
                    (1720, 830),
                ),
            ],
        ),
        _make_node(
            "QuestPreparation",
            "QUEST_PREP",
            "screen",
            "QuestPreparation",
            "Home",
            signature_paths=[
                "Footer/ExploreButton",
                "Footer/Buttons/Sortie Button Container/Sortie Scale Button",
            ],
            buttons=[
                back_btn,
                _make_button_entry(
                    "sim_auto",
                    "AutoPartyButton",
                    "Footer/AutoPartyButton",
                    "Auto",
                    (1740, 835),
                ),
                _make_button_entry(
                    "explore",
                    "ExploreButton",
                    "Footer/ExploreButton",
                    "Explore",
                    (1728, 942),
                ),
                _make_button_entry(
                    "sim_deploy",
                    "Sortie Scale Button",
                    "Footer/Buttons/Sortie Button Container/Sortie Scale Button",
                    "Deploy",
                    (1740, 940),
                ),
            ],
        ),
        _make_node(
            "AutoPartyWindow",
            "QUEST_PREP",
            "window",
            "AutoPartyWindow",
            "Home",
            signature_paths=[
                "SafeArea/GameUi/AutoPartyWindow/AutoPartyModalFrame/BackGround",
                "AutoPartyWindow/Cancel Button Variant",
            ],
            buttons=[
                _make_button_entry(
                    "auto_cancel",
                    "Cancel Button Variant",
                    "AutoPartyWindow/Cancel Button Variant",
                    "Cancel",
                    (960, 745),
                    canvas_order=10,
                )
            ],
        ),
        _make_node(
            "MenuWindow",
            "OUTSIDE_MAZE",
            "window",
            "MenuWindow",
            "Home",
            signature_paths=["SafeArea/GameUi/MenuWindow"],
            buttons=[
                _make_button_entry(
                    "popup_close",
                    "DialogCloseButton",
                    dialog_close_path,
                    "",
                    (1805, 65),
                    canvas_order=10,
                ),
                _make_button_entry(
                    "settings",
                    "Settings",
                    "SafeArea/GameUi/MenuWindow/Container/Settings",
                    "Settings",
                    (960, 500),
                    canvas_order=10,
                ),
            ],
        ),
        _make_node(
            "SystemSettingWindow",
            "OUTSIDE_MAZE",
            "window",
            "SystemSettingWindow",
            "Home",
            signature_paths=["SafeArea/GameUi/SystemSettingWindow"],
            buttons=[
                _make_button_entry(
                    "popup_close",
                    "DialogCloseButton",
                    dialog_close_path,
                    "",
                    (1805, 65),
                    canvas_order=15,
                ),
                back_btn,
            ],
        ),
        _make_node(
            "RewardModalWindow",
            "PROMO_POPUP",
            "window",
            "RewardModalWindow",
            "Home",
            signature_paths=[
                "SafeArea/GameUi/RewardModalWindow/ModalFrame Reward Variant/Frame/UnderCenter/Buttons/Ok Button Variant"
            ],
            buttons=[
                _make_button_entry(
                    "popup_close",
                    "Ok Button Variant",
                    "SafeArea/GameUi/RewardModalWindow/ModalFrame Reward Variant/Frame/UnderCenter/Buttons/Ok Button Variant",
                    "OK",
                    (960, 900),
                    canvas_order=20,
                )
            ],
        ),
        _make_node(
            "ShopTopWindow",
            "OUTSIDE_MAZE",
            "window",
            "GameUi/ShopTopWindow",
            "Home",
            signature_paths=["Overlay Canvas/SafeArea/GameUi/ShopTopWindow/CloseButton"],
            buttons=[
                _make_button_entry(
                    "popup_close",
                    "CloseButton",
                    "Overlay Canvas/SafeArea/GameUi/ShopTopWindow/CloseButton",
                    "",
                    (1800, 60),
                    canvas_order=20,
                )
            ],
        ),
    ]
    for node in base_nodes:
        _upsert_node(nodes, node)

    edges = [
        _make_edge("Title", "Home", "title_start", "", (960, 870), cost=1, kind="forward"),
        # Home transitions
        _make_edge("Home", "QuestTop", "quest_tab", quest_btn_path, (1147, 946), cost=1, kind="tab"),
        _make_edge(
            "Home",
            "IdleActivityWindow",
            "home_idle_activity",
            "ContentPanelUi/Layout/IdleActivityButtonContainer/IdleActivityButton Variant",
            (1484, 712),
            cost=1,
            kind="forward",
        ),
        _make_edge("Home", "MenuWindow", "menu", menu_btn_path, (1845, 55), cost=2, kind="forward"),
        _make_edge("Home", "ShopTopWindow", "shop_tab", shop_btn_path, (1767, 946), cost=2, kind="tab"),
        # QuestTop transitions
        _make_edge("QuestTop", "Home", "home_tab", home_btn_path, (682, 946), cost=1, kind="tab"),
        _make_edge("QuestTop", "ShopTopWindow", "shop_tab", shop_btn_path, (1767, 946), cost=2, kind="tab"),
        _make_edge("QuestTop", "MenuWindow", "menu", menu_btn_path, (1845, 55), cost=2, kind="forward"),
        _make_edge(
            "QuestTop",
            "VolunteerWindow",
            "quest_extracurricular",
            "GameUi/QuestTop/Container/Mining/Mining",
            (1580, 784),
            cost=1,
            kind="forward",
        ),
        _make_edge(
            "QuestTop",
            "Simulate",
            "simulate_battle",
            "GameUi/QuestTop/Container/Simulate/Simulate",
            (1245, 590),
            cost=1,
            kind="forward",
        ),
        _make_edge(
            "QuestTop",
            "SchoolTacticalExercise",
            "quest_exercises",
            "GameUi/QuestTop/Container/TacticExercises/TacticExercises",
            (1477, 602),
            cost=1,
            kind="forward",
        ),
        _make_edge(
            "QuestTop",
            "MazeTopWindow",
            "maze_dive",
            "GameUi/QuestTop/Container/Maze/Maze",
            (1577, 400),
            cost=1,
            kind="forward",
        ),
        # Volunteer windows
        _make_edge(
            "VolunteerWindow",
            "QuestTop",
            "volunteer_close",
            dialog_close_path,
            (626, 915),
            cost=1,
            kind="close_modal",
        ),
        _make_edge(
            "VolunteerWindow",
            "VolunteerBulkActivityWindow",
            "volunteer_do_all",
            "Frame/UnderCenter/Buttons/Custom First Button",
            (960, 915),
            cost=2,
            kind="forward",
        ),
        _make_edge(
            "VolunteerBulkActivityWindow",
            "VolunteerWindow",
            "volunteer_bulk_cancel",
            "Frame/UnderCenter/Buttons/Cancel Button Variant",
            (800, 760),
            cost=1,
            kind="close_modal",
        ),
        # Idle activity window
        _make_edge(
            "IdleActivityWindow",
            "Home",
            "idle_close",
            "Frame/UnderCenter/Buttons/Cancel Button Variant",
            (960, 915),
            cost=1,
            kind="close_modal",
        ),
        # Simulation hub & stage selection
        _make_edge("Simulate", "QuestTop", "back", back_btn_path, (70, 50), cost=1, kind="back"),
        _make_edge("Simulate", "Home", "home_tab", home_btn_path, (682, 946), cost=1, kind="tab"),
        _make_edge("Simulate", "Home", "home_header", home_header_path, (1652, 51), cost=2, kind="tab"),
        _make_edge("Simulate", "QuestTop", "quest_tab", quest_btn_path, (1147, 946), cost=1, kind="tab"),
        _make_edge(
            "Simulate",
            "SimulateStageSelection",
            "sim_tower_all_attributes",
            "SimHub/Button Variant Attribute All",
            (960, 355),
            cost=1,
            kind="forward",
        ),
        _make_edge(
            "SimulateStageSelection",
            "Simulate",
            "back",
            back_btn_path,
            (83, 56),
            cost=1,
            kind="back",
        ),
        _make_edge(
            "SimulateStageSelection",
            "Home",
            "home_header",
            home_header_path,
            (1652, 51),
            cost=2,
            kind="tab",
        ),
        _make_edge(
            "SimulateStageSelection",
            "QuestPreparation",
            "sim_ready",
            "Footer/Preparation Scale Button",
            (1740, 940),
            cost=1,
            kind="forward",
        ),
        # Tactical exercises
        _make_edge(
            "SchoolTacticalExercise",
            "QuestTop",
            "back",
            back_btn_path,
            (70, 50),
            cost=1,
            kind="back",
        ),
        _make_edge(
            "SchoolTacticalExercise",
            "Home",
            "home_tab",
            home_btn_path,
            (682, 946),
            cost=1,
            kind="tab",
        ),
        _make_edge(
            "SchoolTacticalExercise",
            "Home",
            "home_header",
            home_header_path,
            (1652, 51),
            cost=2,
            kind="tab",
        ),
        _make_edge(
            "SchoolTacticalExercise",
            "QuestTop",
            "quest_tab",
            quest_btn_path,
            (1147, 946),
            cost=1,
            kind="tab",
        ),
        _make_edge(
            "SchoolTacticalExercise",
            "QuestPreparation",
            "exercises_ready",
            "Footer/Scale Button Variant Preparation",
            (1693, 831),
            cost=1,
            kind="forward",
        ),
        # Maze mode window & lobby
        _make_edge(
            "MazeTopWindow",
            "MazeTop",
            "maze_mode_normal",
            "SafeArea/GameUi/MazeTopWindow/ModalFrame/Container/Normal",
            (715, 752),
            cost=1,
            kind="forward",
        ),
        _make_edge(
            "MazeTopWindow",
            "QuestTop",
            "popup_close",
            "SafeArea/GameUi/MazeTopWindow/ModalFrame/UpperRight/DialogCloseButton",
            (1805, 65),
            cost=1,
            kind="close_modal",
        ),
        _make_edge("MazeTop", "QuestTop", "back", back_btn_path, (70, 50), cost=1, kind="back"),
        _make_edge("MazeTop", "Home", "home_tab", home_btn_path, (682, 946), cost=1, kind="tab"),
        _make_edge("MazeTop", "Home", "home_header", home_header_path, (1652, 51), cost=2, kind="tab"),
        _make_edge("MazeTop", "QuestTop", "quest_tab", quest_btn_path, (1147, 946), cost=1, kind="tab"),
        _make_edge(
            "MazeTop",
            "QuestPreparation",
            "prepare",
            "Panel/Buttons/PreparationButtonContainer/Button Variant Preparation (1)",
            (1669, 835),
            cost=1,
            kind="forward",
        ),
        # Quest preparation & AutoPartyWindow
        _make_edge("QuestPreparation", "QuestTop", "back", back_btn_path, (70, 50), cost=1, kind="back"),
        _make_edge(
            "QuestPreparation",
            "AutoPartyWindow",
            "sim_auto",
            "Footer/AutoPartyButton",
            (1740, 835),
            cost=1,
            kind="forward",
        ),
        _make_edge(
            "AutoPartyWindow",
            "QuestPreparation",
            "auto_cancel",
            "AutoPartyWindow/Cancel Button Variant",
            (960, 745),
            cost=1,
            kind="close_modal",
        ),
        # Menu, Settings, RewardModal, ShopTop
        _make_edge("MenuWindow", "Home", "popup_close", dialog_close_path, (1805, 65), cost=1, kind="close_modal"),
        _make_edge(
            "MenuWindow",
            "SystemSettingWindow",
            "settings",
            "SafeArea/GameUi/MenuWindow/Container/Settings",
            (960, 500),
            cost=1,
            kind="forward",
        ),
        _make_edge(
            "SystemSettingWindow",
            "MenuWindow",
            "popup_close",
            dialog_close_path,
            (1805, 65),
            cost=1,
            kind="close_modal",
        ),
        _make_edge("SystemSettingWindow", "Home", "back", back_btn_path, (70, 50), cost=1, kind="back"),
        _make_edge(
            "RewardModalWindow",
            "Home",
            "popup_close",
            "SafeArea/GameUi/RewardModalWindow/ModalFrame Reward Variant/Frame/UnderCenter/Buttons/Ok Button Variant",
            (960, 900),
            cost=1,
            kind="close_modal",
        ),
        _make_edge(
            "ShopTopWindow",
            "Home",
            "popup_close",
            "Overlay Canvas/SafeArea/GameUi/ShopTopWindow/CloseButton",
            (1800, 60),
            cost=1,
            kind="close_modal",
        ),
    ]

    raw = {
        "schema_version": 1,
        "captured_at": _utc_now_iso(),
        "screen_size": list(CANONICAL_SCREEN_SIZE),
        "nodes": nodes,
        "edges": edges,
    }
    return merge_gameplay_subgraph(raw)


class BridgeClient:
    """Minimal stdlib HTTP client for `MuvLuvBridge.dll` (`http://127.0.0.1:8766`)."""

    def __init__(self, bridge_url: str = DEFAULT_BRIDGE_URL, timeout_sec: float = 2.5) -> None:
        self.bridge_url = bridge_url.rstrip("/")
        self.timeout_sec = float(timeout_sec)

    def _get(self, path: str) -> dict[str, Any] | None:
        req = urllib.request.Request(f"{self.bridge_url}{path}", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return None

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.bridge_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return None

    def get_health(self) -> dict[str, Any] | None:
        return self._get("/health")

    def get_state(self) -> dict[str, Any] | None:
        return self._get("/state")

    def get_ui(self) -> dict[str, Any] | None:
        return self._get("/ui")

    def click_button(
        self,
        path: str,
        x: int | None = None,
        y: int | None = None,
        text: str = "",
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {"path": path}
        if text:
            payload["text"] = text
        if x is not None and y is not None:
            payload["x"] = int(x)
            payload["y"] = int(y)
        return self._post("/click_button", payload)


def _wait_settled(
    client: BridgeClient,
    *,
    timeout_sec: float = 5.0,
    poll_sec: float = 0.2,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    deadline = time.monotonic() + timeout_sec
    last_ui: dict[str, Any] | None = None
    last_state: dict[str, Any] | None = None
    while True:
        last_ui = client.get_ui()
        last_state = client.get_state()
        nav = (last_ui or {}).get("nav") or (last_state or {}).get("nav")
        if not isinstance(nav, dict) or not nav.get("in_transition"):
            return last_ui, last_state
        if time.monotonic() >= deadline:
            return last_ui, last_state
        time.sleep(poll_sec)


def _normalize_node_id(raw_key: str) -> str:
    key = raw_key.strip()
    if key == "Start":
        return "Title"
    if key.startswith("GameUi/"):
        return key[len("GameUi/") :]
    return key


def _raw_nav_key(ui_payload: dict[str, Any] | None, state_payload: dict[str, Any] | None, fallback: str) -> str:
    ui = ui_payload or {}
    state = state_payload or {}
    nav = ui.get("nav") or state.get("nav")
    if isinstance(nav, dict):
        active_window = str(nav.get("active_window") or "").strip()
        if active_window:
            return active_window
        active_node = str(nav.get("active_node") or "").strip()
        if active_node:
            return active_node
    return fallback


def _infer_node_id(ui_payload: dict[str, Any] | None, state_payload: dict[str, Any] | None) -> str:
    ui = ui_payload or {}
    state = state_payload or {}
    if ui.get("has_result_nav"):
        battle_type = str(state.get("last_battle_type") or "").strip().lower()
        outcome = str(state.get("last_battle_outcome") or "").strip().lower()
        if battle_type == "scoreattack":
            return "ResultFinish"
        if outcome == "defeat":
            return "ResultDefeat"
        return "ResultVictory"

    nav = ui.get("nav") or state.get("nav")
    if isinstance(nav, dict):
        active_window = str(nav.get("active_window") or "").strip()
        if active_window:
            return _normalize_node_id(active_window)
        active_node = str(nav.get("active_node") or "").strip()
        if active_node:
            return _normalize_node_id(active_node)

    active_screen = str(ui.get("active_screen") or state.get("active_screen") or "Unknown").strip()
    return _normalize_node_id(active_screen or "Unknown")


def _infer_node_kind(node_id: str, ui_payload: dict[str, Any] | None, state_payload: dict[str, Any] | None) -> str:
    ui = ui_payload or {}
    state = state_payload or {}
    if node_id in ("Title", "Start"):
        return "title"
    if ui.get("has_result_nav") or node_id.startswith("Result"):
        return "result"
    if state.get("in_battle") or node_id == "Combat":
        return "battle"
    nav = ui.get("nav") or state.get("nav")
    if isinstance(nav, dict) and nav.get("active_window"):
        return "window"
    if node_id.endswith("Window"):
        return "window"
    return "screen"


def _infer_screen_state(
    node_id: str,
    ui_payload: dict[str, Any] | None,
    state_payload: dict[str, Any] | None,
) -> str:
    if node_id in _CANONICAL_SCREEN_STATE_BY_NODE:
        return _CANONICAL_SCREEN_STATE_BY_NODE[node_id]
    if resolve_ui_graph is not None and ui_payload is not None:
        match = resolve_ui_graph(ui_payload, state_payload)
        if match.state is not None:
            return match.state.value
    return "OUTSIDE_MAZE"


def _extract_scene(ui_payload: dict[str, Any] | None, state_payload: dict[str, Any] | None) -> str:
    ui = ui_payload or {}
    state = state_payload or {}
    nav = ui.get("nav") or state.get("nav")
    if isinstance(nav, dict):
        ui_stack = nav.get("ui_stack") or []
        for entry in reversed(ui_stack):
            if isinstance(entry, dict) and entry.get("scene"):
                return str(entry["scene"])
    return str(ui.get("active_screen") or state.get("active_screen") or "Home")


def _snapshot_node(
    node_id: str,
    ui_payload: dict[str, Any] | None,
    state_payload: dict[str, Any] | None,
) -> dict[str, Any]:
    ui = ui_payload or {}
    role_by_path: dict[str, str] = {}
    if resolve_ui_graph is not None and ui_payload is not None:
        match = resolve_ui_graph(ui_payload, state_payload)
        role_by_path = {v: k for k, v in match.button_paths.items() if v}

    raw_buttons = ui.get("buttons") or []
    recorded_buttons: list[dict[str, Any]] = []
    signature_paths: list[str] = []
    for btn in raw_buttons:
        if not isinstance(btn, dict):
            continue
        b_path = str(btn.get("path") or "").strip()
        b_name = str(btn.get("name") or "").strip()
        b_text = str(btn.get("text") or "").strip()
        bx = int(btn.get("x") or 0)
        by = int(btn.get("y") or 0)
        c_order = int(btn.get("canvas_order") or 0)
        role = role_by_path.get(b_path, "")
        recorded_buttons.append(
            _make_button_entry(role, b_name, b_path, b_text, (bx, by), canvas_order=c_order)
        )
        if b_path and "footer" not in b_path.lower() and "header" not in b_path.lower():
            if b_path not in signature_paths and len(signature_paths) < 6:
                signature_paths.append(b_path)

    return _make_node(
        node_id=node_id,
        screen_state=_infer_screen_state(node_id, ui_payload, state_payload),
        kind=_infer_node_kind(node_id, ui_payload, state_payload),
        nav_key=_raw_nav_key(ui_payload, state_payload, node_id),
        scene=_extract_scene(ui_payload, state_payload),
        signature_paths=signature_paths,
        buttons=recorded_buttons,
    )


def _is_unwind_button(button: dict[str, Any]) -> bool:
    name = str(button.get("name") or "").lower()
    path = str(button.get("path") or "").lower()
    text = str(button.get("text") or "").strip().lower()
    return (
        "backbutton" in name
        or "backbutton" in path
        or "dialogclosebutton" in name
        or "dialogclosebutton" in path
        or ("close" in name and "button" in name)
        or "cancel" in name
        or text in ("close", "cancel", "back")
    )


def _is_non_nav_decoration(button: dict[str, Any]) -> bool:
    name = str(button.get("name") or "").strip().lower()
    path = str(button.get("path") or "").strip().lower()
    if name in (
        "background",
        "swipepanel",
        "screenclosebutton",
        "idbutton",
        "backgroundswitchbutton",
        "screenonbutton",
        "chatframebutton",
        "button",
        "changelvbutton",
        "additive",
        "player buff",
        "enemy buff",
    ):
        return True
    if "switchgeneralbackground" in name or "overlayframe/button" in path:
        return True
    return False


def _classify_edge_kind(src_node: str, dst_node: str, button: dict[str, Any]) -> str:
    name = str(button.get("name") or "").lower()
    path = str(button.get("path") or "").lower()
    text = str(button.get("text") or "").strip().lower()
    if "result navigation" in path or src_node.startswith("Result"):
        return "result_exit"
    if "footerframe" in path or name in ("homebutton", "questbutton", "shopbutton"):
        return "tab"
    if (
        "dialogclosebutton" in name
        or "closebutton" in name
        or "close scale button" in name
        or ("close" in name and "button" in name and "screenclose" not in name)
        or "cancel" in name
        or text in ("close", "cancel")
    ):
        return "close_modal"
    if "backbutton" in name or "backbutton" in path:
        return "back"
    if dst_node == "Home" and "home" in name:
        return "tab"
    return "forward"


def _is_tab_button(button: dict[str, Any]) -> bool:
    name = str(button.get("name") or "").lower()
    path = str(button.get("path") or "").lower()
    return "footerframe" in path or name in ("homebutton", "questbutton", "shopbutton")


def _candidate_buttons(
    ui_payload: dict[str, Any] | None,
    *,
    is_modal: bool,
    visited_nodes: set[str] | None = None,
) -> list[dict[str, Any]]:
    raw_buttons = [b for b in ((ui_payload or {}).get("buttons") or []) if isinstance(b, dict)]
    if not raw_buttons:
        return []
    if is_modal:
        max_order = max(int(b.get("canvas_order") or 0) for b in raw_buttons)
        raw_buttons = [b for b in raw_buttons if int(b.get("canvas_order") or 0) >= max_order]

    forward_buttons: list[dict[str, Any]] = []
    tab_buttons: list[dict[str, Any]] = []
    for btn in raw_buttons:
        if not is_safe_navigation_button(btn):
            continue
        if _is_unwind_button(btn) or _is_non_nav_decoration(btn):
            continue
        if _is_tab_button(btn):
            # Avoid cycling back to Home via HomeButton when Home is already snapshotted.
            if (
                visited_nodes is not None
                and "Home" in visited_nodes
                and "homebutton" in str(btn.get("name") or "").lower()
            ):
                continue
            tab_buttons.append(btn)
        else:
            forward_buttons.append(btn)
    return forward_buttons + tab_buttons


def _find_unwind_button(ui_payload: dict[str, Any] | None, *, prefer_home: bool = False) -> dict[str, Any] | None:
    raw_buttons = [b for b in ((ui_payload or {}).get("buttons") or []) if isinstance(b, dict)]
    safe_buttons = [b for b in raw_buttons if is_safe_navigation_button(b)]
    if not safe_buttons:
        return None
    max_order = max(int(b.get("canvas_order") or 0) for b in safe_buttons)
    top_buttons = [b for b in safe_buttons if int(b.get("canvas_order") or 0) >= max_order]

    def _pick(pool: list[dict[str, Any]]) -> dict[str, Any] | None:
        for matcher in (
            lambda b: "dialogclosebutton" in str(b.get("name") or "").lower(),
            lambda b: str(b.get("name") or "").strip().lower() in ("closebutton", "close scale button"),
            lambda b: "close" in str(b.get("name") or "").lower()
            and "button" in str(b.get("name") or "").lower()
            and "screenclose" not in str(b.get("name") or "").lower(),
            lambda b: "cancel" in str(b.get("name") or "").lower()
            or str(b.get("text") or "").strip().lower() in ("close", "cancel"),
            lambda b: "backbutton" in str(b.get("name") or "").lower()
            or "backbutton" in str(b.get("path") or "").lower(),
        ):
            for btn in pool:
                if matcher(btn):
                    return btn
        if prefer_home:
            for btn in pool:
                bname = str(btn.get("name") or "").lower()
                if "homebutton" in bname or "scale button variant home" in bname:
                    return btn
        return None

    return _pick(top_buttons) or _pick(safe_buttons)


def discover_live_graph(
    bridge_url: str,
    *,
    max_steps: int = 120,
    dry_run: bool = False,
    base_graph: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Safely crawl a running game over the local bridge and return a merged schema-v1 graph."""
    client = BridgeClient(bridge_url)
    health = client.get_health()
    if not health or not health.get("ok"):
        raise RuntimeError(f"Live bridge unreachable at {bridge_url}/health")

    if base_graph is not None:
        graph: dict[str, Any] = {
            "schema_version": int(base_graph.get("schema_version") or 1),
            "captured_at": _utc_now_iso(),
            "screen_size": list(base_graph.get("screen_size") or CANONICAL_SCREEN_SIZE),
            "nodes": copy.deepcopy(base_graph.get("nodes") or {}),
            "edges": copy.deepcopy(base_graph.get("edges") or []),
        }
    else:
        graph = {
            "schema_version": 1,
            "captured_at": _utc_now_iso(),
            "screen_size": [
                int(health.get("width") or CANONICAL_SCREEN_SIZE[0]),
                int(health.get("height") or CANONICAL_SCREEN_SIZE[1]),
            ],
            "nodes": {},
            "edges": [],
        }

    ui_payload, state_payload = _wait_settled(client)
    if not ui_payload or not ui_payload.get("ok"):
        raise RuntimeError(f"Failed to read UI snapshot from {bridge_url}/ui")

    if ui_payload.get("screen_width") and ui_payload.get("screen_height"):
        graph["screen_size"] = [int(ui_payload["screen_width"]), int(ui_payload["screen_height"])]

    start_node = _infer_node_id(ui_payload, state_payload)
    _upsert_node(graph["nodes"], _snapshot_node(start_node, ui_payload, state_payload))

    if dry_run:
        is_modal = _infer_node_kind(start_node, ui_payload, state_payload) == "window"
        planned = _candidate_buttons(ui_payload, is_modal=is_modal)
        for btn in planned[: max(0, max_steps)]:
            print(
                f"[DRY-RUN] node={start_node} planned_click name={btn.get('name')!r} "
                f"text={btn.get('text')!r} path={btn.get('path')!r}"
            )
        return merge_gameplay_subgraph(graph)

    tried: set[tuple[str, str]] = set()
    visited_nodes: set[str] = {start_node}
    steps_used = 0
    stagnant_streak = 0

    while steps_used < max_steps:
        ui_payload, state_payload = _wait_settled(client)
        if not ui_payload or not ui_payload.get("ok"):
            break

        cur_node = _infer_node_id(ui_payload, state_payload)
        visited_nodes.add(cur_node)
        _upsert_node(graph["nodes"], _snapshot_node(cur_node, ui_payload, state_payload))

        if cur_node in ACTIVE_RUN_BARRIER_NODES:
            break

        is_modal = _infer_node_kind(cur_node, ui_payload, state_payload) == "window"
        candidates = [
            btn
            for btn in _candidate_buttons(
                ui_payload, is_modal=is_modal, visited_nodes=visited_nodes
            )
            if (cur_node, str(btn.get("path") or "")) not in tried
        ]

        chosen: dict[str, Any] | None = candidates[0] if candidates else None
        is_unwind = False
        if chosen is None:
            if cur_node == "Home":
                break
            chosen = _find_unwind_button(ui_payload, prefer_home=True)
            is_unwind = True
            if chosen is None:
                break

        b_path = str(chosen.get("path") or "")
        b_name = str(chosen.get("name") or "")
        b_text = str(chosen.get("text") or "")
        bx = int(chosen.get("x") or 0)
        by = int(chosen.get("y") or 0)
        if not is_unwind:
            tried.add((cur_node, b_path))

        res = client.click_button(b_path, x=bx, y=by, text=b_text)
        steps_used += 1
        if not res or not res.get("clicked"):
            stagnant_streak += 1
            if stagnant_streak >= 12:
                break
            continue

        time.sleep(0.25)
        next_ui, next_state = _wait_settled(client)
        if not next_ui or not next_ui.get("ok"):
            break

        next_node = _infer_node_id(next_ui, next_state)
        _upsert_node(graph["nodes"], _snapshot_node(next_node, next_ui, next_state))

        if next_node != cur_node:
            stagnant_streak = 0
            role = ""
            if resolve_ui_graph is not None:
                match = resolve_ui_graph(ui_payload, state_payload)
                role = next((k for k, v in match.button_paths.items() if v == b_path), "")
            if not role:
                role = re.sub(r"[^a-z0-9]+", "_", b_name.lower()).strip("_") or "nav"
            _add_unique_edge(
                graph["edges"],
                _make_edge(
                    cur_node,
                    next_node,
                    role,
                    b_path,
                    (bx, by),
                    cost=1,
                    kind=_classify_edge_kind(cur_node, next_node, chosen),
                ),
            )
            if next_node in ACTIVE_RUN_BARRIER_NODES:
                break
        else:
            stagnant_streak += 1
            if stagnant_streak >= 12:
                break

    # Leave the game cleanly on Home when safe unwind controls remain available.
    for _ in range(6):
        if steps_used >= max_steps:
            break
        ui_payload, state_payload = _wait_settled(client)
        if not ui_payload:
            break
        cur_node = _infer_node_id(ui_payload, state_payload)
        if cur_node == "Home" or cur_node in ACTIVE_RUN_BARRIER_NODES:
            break
        unwind = _find_unwind_button(ui_payload, prefer_home=True)
        if unwind is None:
            break
        client.click_button(
            str(unwind.get("path") or ""),
            x=int(unwind.get("x") or 0),
            y=int(unwind.get("y") or 0),
            text=str(unwind.get("text") or ""),
        )
        steps_used += 1
        time.sleep(0.25)

    return merge_gameplay_subgraph(graph)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Safety-guarded live UI discovery crawler and ui_graph_map.json builder."
    )
    parser.add_argument(
        "--bridge-url",
        default=DEFAULT_BRIDGE_URL,
        help=f"Local bridge base URL (default: {DEFAULT_BRIDGE_URL})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output JSON path (default: {DEFAULT_OUTPUT_PATH})",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=120,
        help="Maximum click steps during live discovery (default: 120)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect planned safe clicks on current screen without clicking.",
    )
    parser.add_argument(
        "--merge",
        action="store_true",
        help="Merge live crawl results into existing graph (or build_base_graph() seed).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    base_graph: dict[str, Any] | None = None
    if args.merge:
        if args.output.is_file():
            loaded = json.loads(args.output.read_text(encoding="utf-8"))
            base_graph = merge_gameplay_subgraph(loaded)
        else:
            base_graph = build_base_graph()

    client = BridgeClient(args.bridge_url)
    health = client.get_health()
    if not health or not health.get("ok"):
        if args.merge and not args.dry_run:
            fallback_graph = base_graph if base_graph is not None else build_base_graph()
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                json.dumps(fallback_graph, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            print(
                f"[OFFLINE] Bridge at {args.bridge_url} unreachable; wrote baseline merged graph "
                f"({len(fallback_graph['nodes'])} nodes, {len(fallback_graph['edges'])} edges) "
                f"to {args.output}"
            )
            return 0
        print(
            f"[ERROR] Live bridge unreachable at {args.bridge_url}/health. "
            "Launch the game or pass --merge to generate baseline ui_graph_map.json.",
            file=sys.stderr,
        )
        return 1

    graph = discover_live_graph(
        args.bridge_url,
        max_steps=args.max_steps,
        dry_run=args.dry_run,
        base_graph=base_graph,
    )
    if args.dry_run:
        print(
            f"[DRY-RUN] Snapshot complete ({len(graph['nodes'])} nodes, {len(graph['edges'])} edges); "
            "no file written."
        )
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(graph, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(
        f"[OK] Saved UI graph ({len(graph['nodes'])} nodes, {len(graph['edges'])} edges) "
        f"to {args.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
