"""Tests for the safety-guarded live UI discovery crawler and base graph builder."""

from __future__ import annotations

from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.discover_ui_graph import (  # noqa: E402
    ACTIVE_RUN_BARRIER_NODES,
    UNSAFE_BUTTON_KEYWORDS,
    BridgeClient,
    _classify_edge_kind,
    _upsert_node,
    build_base_graph,
    discover_live_graph,
    is_safe_navigation_button,
    merge_gameplay_subgraph,
)


def _reachable_from(edges: list[dict[str, Any]], start: str) -> set[str]:
    adj: dict[str, list[str]] = {}
    for edge in edges:
        adj.setdefault(edge["from"], []).append(edge["to"])
    visited: set[str] = {start}
    queue: deque[str] = deque([start])
    while queue:
        cur = queue.popleft()
        for nxt in adj.get(cur, ()):
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return visited


@pytest.mark.parametrize(
    "label",
    [
        "Buy",
        "Purchase",
        "Exchange",
        "Recruit 10",
        "Retire",
        "Clear Cache",
        "Logout",
        "Deploy",
        "Explore",
        "Collect All",
        "Do All",
        "Skip",
        "WebViewButton",
        "Gem",
        "Use",
        "Sortie",
        "Upgrade",
        "Sell",
        "Dismantle",
        "Withdraw",
        "Erolabs",
        "Gift",
        "Present",
        "BatchDownload",
        "TitleButton",
    ],
)
def test_is_safe_navigation_button_blocks_destructive_controls(label: str) -> None:
    assert isinstance(UNSAFE_BUTTON_KEYWORDS, frozenset)
    btn_by_text = {
        "name": "ActionButton",
        "path": "SafeArea/GameUi/Panel/ActionButton",
        "text": label,
        "interactable": True,
    }
    btn_by_name = {
        "name": label.replace(" ", ""),
        "path": f"SafeArea/GameUi/Panel/{label.replace(' ', '')}",
        "text": "",
        "interactable": True,
    }
    assert is_safe_navigation_button(btn_by_text) is False
    assert is_safe_navigation_button(btn_by_name) is False


@pytest.mark.parametrize(
    "name,path,text",
    [
        ("QuestButton", "FooterUi/FooterFrame/QuestButtonContainer/QuestButton", "Quest"),
        ("HomeButton", "FooterUi/FooterFrame/HomeButtonContainer/HomeButton", "Home"),
        ("Simulate", "GameUi/QuestTop/Container/Simulate/Simulate", "Battle Simulation"),
        ("TacticExercises", "GameUi/QuestTop/Container/TacticExercises/TacticExercises", "Exercises"),
        ("Maze", "GameUi/QuestTop/Container/Maze/Maze", "Maze Dive"),
        ("MenuButton", "HeaderUi/RightTop/MenuButton", "Menu"),
        ("BackButton", "HeaderUi/LeftTop/Title/BackButton", ""),
        ("DialogCloseButton", "Frame/UpperRight/DialogCloseButtonContainer/DialogCloseButton", ""),
        ("Settings", "SafeArea/GameUi/MenuWindow/Container/Settings", "Settings"),
        ("ShopButton", "FooterUi/FooterFrame/ShopButtonContainer/ShopButton", "Shop"),
        ("Mining", "GameUi/QuestTop/Container/Mining/Mining", "Extracurricular"),
        (
            "IdleActivityButton Variant",
            "ContentPanelUi/Layout/IdleActivityButtonContainer/IdleActivityButton Variant",
            "",
        ),
    ],
)
def test_is_safe_navigation_button_allows_safe_nav_controls(
    name: str, path: str, text: str
) -> None:
    btn = {
        "name": name,
        "path": path,
        "text": text,
        "interactable": True,
    }
    assert is_safe_navigation_button(btn) is True


def test_merge_gameplay_subgraph_preserves_discovered_nodes_and_adds_result_and_barrier_nodes() -> None:
    discovered = {
        "schema_version": 1,
        "captured_at": "2026-12-13T00:00:00Z",
        "screen_size": [1920, 1013],
        "nodes": {
            "Home": {
                "node_id": "Home",
                "screen_state": "OUTSIDE_MAZE",
                "kind": "screen",
                "nav_key": "Home",
                "scene": "Home",
                "signature_paths": ["FooterUi/FooterFrame/QuestButtonContainer/QuestButton"],
                "buttons": [],
            },
            "CustomDiscoveredNode": {
                "node_id": "CustomDiscoveredNode",
                "screen_state": "OUTSIDE_MAZE",
                "kind": "screen",
                "nav_key": "CustomDiscoveredNode",
                "scene": "Home",
                "signature_paths": ["GameUi/CustomDiscoveredNode"],
                "buttons": [],
            },
        },
        "edges": [
            {
                "from": "Home",
                "to": "CustomDiscoveredNode",
                "role": "custom_tab",
                "button_path": "GameUi/CustomButton",
                "fallback_xy": [100, 100],
                "cost": 1,
                "kind": "tab",
            },
            # Accidental edge from a barrier node should be stripped by merge_gameplay_subgraph
            {
                "from": "Combat",
                "to": "Home",
                "role": "illegal_exit",
                "button_path": "HeaderUi/BackButton",
                "fallback_xy": [70, 50],
                "cost": 1,
                "kind": "back",
            },
        ],
    }

    merged = merge_gameplay_subgraph(discovered)

    # Preserves discovered nodes and edges
    assert "Home" in merged["nodes"]
    assert "CustomDiscoveredNode" in merged["nodes"]
    assert any(
        e["from"] == "Home" and e["to"] == "CustomDiscoveredNode" for e in merged["edges"]
    )

    # Adds all required gameplay/result/barrier nodes
    barrier_nodes = {
        "Combat",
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
    result_nodes = {"ResultVictory", "ResultDefeat", "ResultFinish"}
    for node_id in barrier_nodes | result_nodes:
        assert node_id in merged["nodes"], f"Missing node {node_id}"

    # Result nodes have result_exit edges to Home via Result Navigation/Home Button
    for r_node in result_nodes:
        home_exits = [
            e
            for e in merged["edges"]
            if e["from"] == r_node
            and e["to"] == "Home"
            and e["kind"] == "result_exit"
            and "Result Navigation/Home Button" in e["button_path"]
        ]
        assert home_exits, f"{r_node} must have result_exit edge to Home"

    # Combat + all in-maze barrier nodes have ZERO outgoing edges
    for b_node in barrier_nodes:
        outgoing = [e for e in merged["edges"] if e["from"] == b_node]
        assert outgoing == [], f"Barrier node {b_node} must have zero outgoing edges, got {outgoing}"


def test_build_base_graph_connects_all_daily_hubs() -> None:
    graph = build_base_graph()
    assert graph["schema_version"] == 1
    assert graph["screen_size"] == [1920, 1013]

    expected_nodes = {
        "Title",
        "Home",
        "QuestTop",
        "VolunteerWindow",
        "VolunteerBulkActivityWindow",
        "IdleActivityWindow",
        "Simulate",
        "SimulateStageSelection",
        "SchoolTacticalExercise",
        "MazeTopWindow",
        "MazeTop",
        "QuestPreparation",
        "AutoPartyWindow",
        "SystemSettingWindow",
        "MenuWindow",
        "RewardModalWindow",
        "Combat",
        "ResultVictory",
        "ResultDefeat",
        "ResultFinish",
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
    assert expected_nodes.issubset(set(graph["nodes"].keys()))

    edges = graph["edges"]
    # Footer tab jumps Home <-> QuestTop
    assert any(
        e["from"] == "Home" and e["to"] == "QuestTop" and e["kind"] == "tab" for e in edges
    )
    assert any(
        e["from"] == "QuestTop" and e["to"] == "Home" and e["kind"] == "tab" for e in edges
    )

    # BackButton exits and close_modal exits exist
    assert any(e["kind"] == "back" and "BackButton" in e["button_path"] for e in edges)
    assert any(e["from"] == "RewardModalWindow" and e["kind"] == "close_modal" for e in edges)
    assert any(e["from"] == "IdleActivityWindow" and e["kind"] == "close_modal" for e in edges)
    assert any(e["from"] == "VolunteerWindow" and e["kind"] == "close_modal" for e in edges)

    # Result exits -> Home
    for r_node in ("ResultVictory", "ResultDefeat", "ResultFinish"):
        assert any(
            e["from"] == r_node and e["to"] == "Home" and e["kind"] == "result_exit"
            for e in edges
        )

    # Every daily hub is mutually reachable starting from Home (and can return to Home)
    daily_hubs = {
        "Home",
        "QuestTop",
        "VolunteerWindow",
        "IdleActivityWindow",
        "Simulate",
        "SimulateStageSelection",
        "SchoolTacticalExercise",
        "MazeTopWindow",
        "MazeTop",
        "QuestPreparation",
        "MenuWindow",
        "SystemSettingWindow",
    }
    from_home = _reachable_from(edges, "Home")
    assert daily_hubs.issubset(from_home)
    for hub in daily_hubs:
        assert "Home" in _reachable_from(edges, hub), f"Cannot reach Home from {hub}"


def test_discover_live_graph_dry_run_and_safe_crawl() -> None:
    state = {"node": "Home"}
    click_log: list[dict[str, Any]] = []

    screens: dict[str, list[dict[str, Any]]] = {
        "Home": [
            {
                "name": "QuestButton",
                "path": "FooterUi/FooterFrame/QuestButtonContainer/QuestButton",
                "text": "Quest",
                "x": 1147,
                "y": 946,
                "canvas_order": 0,
                "interactable": True,
            },
            {
                "name": "RecruitButton",
                "path": "FooterUi/FooterFrame/RecruitButtonContainer/RecruitButton",
                "text": "Recruit 10",
                "x": 1400,
                "y": 946,
                "canvas_order": 0,
                "interactable": True,
            },
        ],
        "QuestTop": [
            {
                "name": "HomeButton",
                "path": "FooterUi/FooterFrame/HomeButtonContainer/HomeButton",
                "text": "Home",
                "x": 682,
                "y": 946,
                "canvas_order": 0,
                "interactable": True,
            },
            {
                "name": "Simulate",
                "path": "GameUi/QuestTop/Container/Simulate/Simulate",
                "text": "Battle Simulation",
                "x": 1245,
                "y": 590,
                "canvas_order": 0,
                "interactable": True,
            },
        ],
        "Simulate": [
            {
                "name": "BackButton",
                "path": "HeaderUi/LeftTop/Title/BackButton",
                "text": "",
                "x": 70,
                "y": 50,
                "canvas_order": 0,
                "interactable": True,
            },
            {
                "name": "HomeButton",
                "path": "FooterUi/FooterFrame/HomeButtonContainer/HomeButton",
                "text": "Home",
                "x": 682,
                "y": 946,
                "canvas_order": 0,
                "interactable": True,
            },
        ],
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            cur = state["node"]
            nav = {
                "in_transition": False,
                "active_node": cur,
                "active_window": None,
                "ui_stack": [{"type": "Component", "key": cur, "scene": "Home"}],
                "window_stack": [],
            }
            if self.path == "/health":
                self._send({"ok": True, "width": 1920, "height": 1013})
            elif self.path == "/state":
                self._send({"ok": True, "active_screen": "Home", "in_battle": False, "nav": nav})
            elif self.path == "/ui":
                self._send(
                    {
                        "ok": True,
                        "active_screen": "Home",
                        "screen_width": 1920,
                        "screen_height": 1013,
                        "nav": nav,
                        "has_result_nav": False,
                        "buttons": screens[cur],
                    }
                )
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            click_log.append(body)
            path = body.get("path", "")
            if "QuestButton" in path:
                state["node"] = "QuestTop"
            elif "Simulate" in path:
                state["node"] = "Simulate"
            elif "BackButton" in path and state["node"] == "Simulate":
                state["node"] = "QuestTop"
            elif "HomeButton" in path:
                state["node"] = "Home"
            self._send({"ok": True, "clicked": True})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        # Dry run must not send any click POSTs
        dry_graph = discover_live_graph(base_url, max_steps=10, dry_run=True)
        assert click_log == []
        assert "Home" in dry_graph["nodes"]

        # Live crawl clicks only safe buttons and discovers QuestTop & Simulate
        live_graph = discover_live_graph(base_url, max_steps=12, dry_run=False)
        assert len(click_log) > 0
        assert all("Recruit" not in c.get("path", "") for c in click_log)
        assert "QuestTop" in live_graph["nodes"]
        assert "Simulate" in live_graph["nodes"]
        assert any(
            e["from"] == "Home" and e["to"] == "QuestTop" for e in live_graph["edges"]
        )
        assert any(
            e["from"] == "QuestTop" and e["to"] == "Simulate" for e in live_graph["edges"]
        )
    finally:
        server.shutdown()
        server.server_close()


def test_shop_top_window_unification_and_button_coord_refresh() -> None:
    graph = build_base_graph()
    assert "ShopTop" not in graph["nodes"]
    assert "ShopTopWindow" in graph["nodes"]
    shop_win = graph["nodes"]["ShopTopWindow"]
    assert shop_win["kind"] == "window"
    assert shop_win["nav_key"] == "GameUi/ShopTopWindow"
    assert shop_win["screen_state"] == "OUTSIDE_MAZE"

    home_shop_btns = [
        b for b in graph["nodes"]["Home"]["buttons"] if b["name"] == "ShopButton"
    ]
    assert home_shop_btns and (home_shop_btns[0]["x"], home_shop_btns[0]["y"]) == (1767, 946)
    assert any(
        e["from"] == "Home"
        and e["to"] == "ShopTopWindow"
        and e["fallback_xy"] == [1767, 946]
        for e in graph["edges"]
    )
    assert any(
        e["from"] == "ShopTopWindow" and e["to"] == "Home" and e["kind"] == "close_modal"
        for e in graph["edges"]
    )

    # _upsert_node updates coordinates/text/canvas_order on path match while preserving role
    nodes = {
        "Home": {
            "node_id": "Home",
            "screen_state": "OUTSIDE_MAZE",
            "kind": "screen",
            "nav_key": "Home",
            "scene": "Home",
            "signature_paths": [],
            "buttons": [
                {
                    "role": "shop_tab",
                    "name": "ShopButton",
                    "path": "FooterUi/FooterFrame/ShopButtonContainer/ShopButton",
                    "text": "Shop",
                    "x": 1610,
                    "y": 946,
                    "canvas_order": 0,
                }
            ],
        }
    }
    _upsert_node(
        nodes,
        {
            "node_id": "Home",
            "screen_state": "OUTSIDE_MAZE",
            "kind": "screen",
            "nav_key": "Home",
            "scene": "Home",
            "signature_paths": [],
            "buttons": [
                {
                    "role": "",
                    "name": "ShopButton",
                    "path": "FooterUi/FooterFrame/ShopButtonContainer/ShopButton",
                    "text": "Shop",
                    "x": 1767,
                    "y": 946,
                    "canvas_order": 11,
                }
            ],
        },
    )
    updated_btn = nodes["Home"]["buttons"][0]
    assert (updated_btn["x"], updated_btn["y"]) == (1767, 946)
    assert updated_btn["canvas_order"] == 11
    assert updated_btn["role"] == "shop_tab"


def test_close_edge_classification_and_persistent_exit_synthesis() -> None:
    assert (
        _classify_edge_kind(
            "ShopTopWindow",
            "ChallengeEvent",
            {"name": "CloseButton", "path": "Overlay Canvas/SafeArea/GameUi/ShopTopWindow/CloseButton", "text": ""},
        )
        == "close_modal"
    )
    assert (
        _classify_edge_kind(
            "PartyBuffDetailWindow",
            "QuestPreparation",
            {
                "name": "Close Scale Button",
                "path": "Overlay Canvas/SafeArea/GameUi/PartyBuffDetailWindow/Close Scale Button",
                "text": "",
            },
        )
        == "close_modal"
    )

    sample = {
        "schema_version": 1,
        "screen_size": [1920, 1013],
        "nodes": {
            "Home": build_base_graph()["nodes"]["Home"],
            "QuestTop": build_base_graph()["nodes"]["QuestTop"],
            "Episode": {
                "node_id": "Episode",
                "screen_state": "EXERCISES",
                "kind": "screen",
                "nav_key": "GameUi/Episode",
                "scene": "Home",
                "signature_paths": [],
                "buttons": [
                    {
                        "role": "",
                        "name": "HomeButton",
                        "path": "FooterUi/FooterFrame/HomeButtonContainer/HomeButton",
                        "text": "Home",
                        "x": 682,
                        "y": 946,
                        "canvas_order": 11,
                    },
                    {
                        "role": "",
                        "name": "QuestButton",
                        "path": "FooterUi/FooterFrame/QuestButtonContainer/QuestButton",
                        "text": "Quest",
                        "x": 1147,
                        "y": 946,
                        "canvas_order": 11,
                    },
                    {
                        "role": "",
                        "name": "BackButton",
                        "path": "HeaderUi/LeftTop/Title/BackButton",
                        "text": "",
                        "x": 83,
                        "y": 56,
                        "canvas_order": 11,
                    },
                ],
            },
            "ChallengeEvent": {
                "node_id": "ChallengeEvent",
                "screen_state": "EXERCISES",
                "kind": "screen",
                "nav_key": "GameUi/ChallengeEvent",
                "scene": "Home",
                "signature_paths": [],
                "buttons": [],
            },
            "Mission": {
                "node_id": "Mission",
                "screen_state": "EXTRACURRICULAR",
                "kind": "screen",
                "nav_key": "GameUi/Mission",
                "scene": "Home",
                "signature_paths": [],
                "buttons": [],
            },
        },
        "edges": [
            {
                "from": "ShopTopWindow",
                "to": "ChallengeEvent",
                "role": "closebutton",
                "button_path": "Overlay Canvas/SafeArea/GameUi/ShopTopWindow/CloseButton",
                "fallback_xy": [1800, 60],
                "cost": 1,
                "kind": "forward",
            }
        ],
    }

    normalized = merge_gameplay_subgraph(sample)
    assert normalized["nodes"]["Episode"]["screen_state"] == "OUTSIDE_MAZE"
    assert normalized["nodes"]["ChallengeEvent"]["screen_state"] == "OUTSIDE_MAZE"
    assert normalized["nodes"]["Mission"]["screen_state"] == "OUTSIDE_MAZE"
    assert any(
        e["from"] == "Episode" and e["to"] == "Home" and e["kind"] == "tab"
        for e in normalized["edges"]
    )
    assert any(
        e["from"] == "Episode" and e["to"] == "QuestTop" and e["kind"] == "tab"
        for e in normalized["edges"]
    )
    assert any(
        e["from"] == "Episode" and e["to"] == "Home" and e["kind"] == "back"
        for e in normalized["edges"]
    )
    assert any(
        e["from"] == "ShopTopWindow"
        and e["to"] == "ChallengeEvent"
        and e["kind"] == "close_modal"
        for e in normalized["edges"]
    )


def test_bridge_client_post_returns_none_on_network_error() -> None:
    client = BridgeClient("http://127.0.0.1:1", timeout_sec=0.1)
    assert client.click_button("HeaderUi/LeftTop/Title/BackButton") is None


def test_bundled_ui_graph_map_invariants() -> None:
    map_path = ROOT / "src" / "muvluv_assist" / "data" / "ui_graph_map.json"
    data = json.loads(map_path.read_text(encoding="utf-8"))
    assert "ShopTop" not in data["nodes"]
    assert "ShopTopWindow" in data["nodes"]
    for outer in (
        "ChallengeEvent",
        "CharacterTopWindow",
        "ShopTopWindow",
        "Mission",
        "EventMission",
        "Episode",
        "Friend",
        "Gacha",
        "ItemList",
        "MainQuest",
    ):
        assert data["nodes"][outer]["screen_state"] == "OUTSIDE_MAZE"

    # Episode has exit edges and every non-barrier node can reach Home
    assert any(e["from"] == "Episode" and e["to"] == "Home" for e in data["edges"])
    radj: dict[str, list[str]] = {}
    for edge in data["edges"]:
        radj.setdefault(edge["to"], []).append(edge["from"])
    reachable_to_home = {"Home"}
    q = deque(["Home"])
    while q:
        cur = q.popleft()
        for prev in radj.get(cur, ()):
            if prev not in reachable_to_home:
                reachable_to_home.add(prev)
                q.append(prev)
    for node_id in data["nodes"]:
        if node_id not in ACTIVE_RUN_BARRIER_NODES:
            assert node_id in reachable_to_home, f"{node_id} cannot reach Home"

