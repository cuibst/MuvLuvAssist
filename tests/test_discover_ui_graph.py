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
    UNSAFE_BUTTON_KEYWORDS,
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
