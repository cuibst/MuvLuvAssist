"""Canonical Unity UI navigation graph, ego-graph queries, and screen resolver."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import heapq
import json
from pathlib import Path
from typing import Any

from muvluv_assist.maze.states import ScreenObservation, ScreenState
from muvluv_assist.maze.ui_graph import UiNodeMatch, resolve_ui_graph
from muvluv_assist.paths import find_resource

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

_DEFAULT_GRAPH_REL_PATHS: tuple[str, ...] = (
    "muvluv_assist/data/ui_graph_map.json",
    "src/muvluv_assist/data/ui_graph_map.json",
)


@dataclass(frozen=True)
class NavNode:
    """A canonical screen or modal window node in the UI graph."""

    node_id: str
    screen_state: str
    kind: str
    nav_key: str
    scene: str
    signature_paths: tuple[str, ...]
    buttons: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class NavEdge:
    """A directed UI transition edge between two canonical nodes."""

    src: str
    dst: str
    role: str
    button_path: str
    fallback_xy: tuple[int, int] | None
    cost: int = 1
    kind: str = "forward"


@dataclass(frozen=True)
class EgoGraph:
    """Bounded-radius neighborhood around a focal node."""

    focal_node: str
    radius: int
    nodes: tuple[str, ...]
    incoming: tuple[NavEdge, ...]
    outgoing: tuple[NavEdge, ...]
    edges: tuple[NavEdge, ...]
    distances_from_focal: dict[str, int]
    distances_to_focal: dict[str, int]

    def to_mermaid(self) -> str:
        """Render the ego-graph as a Mermaid `flowchart LR` diagram."""
        lines: list[str] = ["flowchart LR", f'  {self.focal_node}(["{self.focal_node}"])']
        for edge in self.edges:
            label = (edge.role or edge.kind).replace('"', "'")
            lines.append(f'  {edge.src} -->|"{label}"| {edge.dst}')
        return "\n".join(lines)


@dataclass(frozen=True)
class ResolvedLocation:
    """Canonical UI node + screen state resolved from bridge and/or OCR signals."""

    node_id: str | None
    screen_state: ScreenState
    in_transition: bool = False
    window_stack: tuple[str, ...] = ()
    ui_stack: tuple[str, ...] = ()
    ui_match: UiNodeMatch | None = None


def _parse_screen_state(raw: str | None) -> ScreenState:
    if not raw:
        return ScreenState.UNKNOWN
    try:
        return ScreenState(raw)
    except ValueError:
        return ScreenState.UNKNOWN


def _parse_fallback_xy(raw: Any) -> tuple[int, int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return (int(raw[0]), int(raw[1]))
    return None


def _button_canvas_order(btn: dict[str, Any]) -> int:
    val = btn.get("canvas_order")
    return val if isinstance(val, int) and not isinstance(val, bool) else 0


def _sig_matches_path(sig_low: str, path_low: str) -> bool:
    return (
        path_low == sig_low
        or path_low.startswith(sig_low + "/")
        or path_low.endswith("/" + sig_low)
    )


class NavigationGraph:
    """Directed graph of Unity UI screens/modals with shortest-path and ego-graph queries."""

    def __init__(
        self,
        nodes: dict[str, NavNode],
        edges: tuple[NavEdge, ...],
    ) -> None:
        self.nodes: dict[str, NavNode] = dict(nodes)
        self.edges: tuple[NavEdge, ...] = tuple(edges)
        self._outgoing: dict[str, list[NavEdge]] = {node_id: [] for node_id in self.nodes}
        self._incoming: dict[str, list[NavEdge]] = {node_id: [] for node_id in self.nodes}
        for edge in self.edges:
            self._outgoing.setdefault(edge.src, []).append(edge)
            self._incoming.setdefault(edge.dst, []).append(edge)

    @classmethod
    def load_default(cls) -> NavigationGraph:
        """Load the bundled `ui_graph_map.json` via `find_resource`."""
        for rel_path in _DEFAULT_GRAPH_REL_PATHS:
            resolved = find_resource(rel_path, anchor_file=__file__)
            if resolved is not None:
                return cls.from_file(resolved)
        raise FileNotFoundError(
            f"Could not locate ui_graph_map.json via paths {_DEFAULT_GRAPH_REL_PATHS!r}"
        )

    @classmethod
    def from_file(cls, path: Path) -> NavigationGraph:
        """Load a `NavigationGraph` from a JSON file path."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NavigationGraph:
        """Construct a `NavigationGraph` from a parsed `ui_graph_map.json` dict."""
        raw_nodes = data.get("nodes") or {}
        nodes: dict[str, NavNode] = {}
        for key, raw in raw_nodes.items():
            if not isinstance(raw, dict):
                continue
            node_id = str(raw.get("node_id") or key)
            nodes[node_id] = NavNode(
                node_id=node_id,
                screen_state=str(raw.get("screen_state") or ScreenState.UNKNOWN.value),
                kind=str(raw.get("kind") or "screen"),
                nav_key=str(raw.get("nav_key") or ""),
                scene=str(raw.get("scene") or ""),
                signature_paths=tuple(str(p) for p in (raw.get("signature_paths") or ())),
                buttons=tuple(dict(b) for b in (raw.get("buttons") or ()) if isinstance(b, dict)),
            )

        raw_edges = data.get("edges") or ()
        edges: list[NavEdge] = []
        for raw in raw_edges:
            if not isinstance(raw, dict):
                continue
            src = str(raw.get("from") if "from" in raw else raw.get("src", ""))
            dst = str(raw.get("to") if "to" in raw else raw.get("dst", ""))
            edges.append(
                NavEdge(
                    src=src,
                    dst=dst,
                    role=str(raw.get("role") or ""),
                    button_path=str(raw.get("button_path") or ""),
                    fallback_xy=_parse_fallback_xy(raw.get("fallback_xy")),
                    cost=1 if raw.get("cost") is None else int(raw.get("cost")),
                    kind=str(raw.get("kind") or "forward"),
                )
            )
        return cls(nodes=nodes, edges=tuple(edges))

    def is_active_run_barrier(self, node_id: str | None) -> bool:
        """Return True if `node_id` is an unroutable mid-run gameplay screen."""
        return node_id is not None and node_id in ACTIVE_RUN_BARRIER_NODES

    def shortest_path(
        self,
        src: str,
        dst: str | set[str] | frozenset[str],
        *,
        allowed_kinds: set[str] | None = None,
        excluded_first_edges: set[tuple[str, str, str]] | frozenset[tuple[str, str, str]] | None = None,
    ) -> list[NavEdge] | None:
        """Compute minimum-cost path from `src` to `dst` using Dijkstra."""
        targets = {dst} if isinstance(dst, str) else set(dst)
        if not targets:
            return None
        if src in targets:
            return []
        if src not in self.nodes or self.is_active_run_barrier(src):
            return None

        dist: dict[str, int] = {src: 0}
        prev: dict[str, tuple[NavEdge, str]] = {}
        counter = 0
        pq: list[tuple[int, int, str]] = [(0, counter, src)]

        while pq:
            cur_cost, _, node = heapq.heappop(pq)
            if node in targets:
                path: list[NavEdge] = []
                cur = node
                while cur != src:
                    edge, parent = prev[cur]
                    path.append(edge)
                    cur = parent
                path.reverse()
                return path

            if cur_cost > dist.get(node, 10**12):
                continue

            for edge in self._outgoing.get(node, ()):
                if (
                    excluded_first_edges
                    and node == src
                    and (edge.src, edge.dst, edge.role) in excluded_first_edges
                ):
                    continue
                if allowed_kinds is not None and edge.kind not in allowed_kinds:
                    continue
                if self.is_active_run_barrier(edge.dst) and edge.dst not in targets:
                    continue
                if edge.dst not in self.nodes and edge.dst not in targets:
                    continue
                next_cost = cur_cost + max(0, edge.cost)
                if next_cost < dist.get(edge.dst, 10**12):
                    dist[edge.dst] = next_cost
                    prev[edge.dst] = (edge, node)
                    counter += 1
                    heapq.heappush(pq, (next_cost, counter, edge.dst))

        return None

    def ego_graph(self, focal_node: str, *, radius: int = 1) -> EgoGraph:
        """Return the `radius`-hop incoming and outgoing neighborhood of `focal_node`."""
        if focal_node not in self.nodes:
            raise KeyError(f"Unknown node_id: {focal_node!r}")
        if radius < 0:
            raise ValueError(f"radius must be non-negative, got {radius}")

        distances_from_focal: dict[str, int] = {focal_node: 0}
        fwd_q: deque[str] = deque([focal_node])
        while fwd_q:
            cur = fwd_q.popleft()
            d = distances_from_focal[cur]
            if d >= radius:
                continue
            for edge in self._outgoing.get(cur, ()):
                if edge.dst not in distances_from_focal:
                    distances_from_focal[edge.dst] = d + 1
                    fwd_q.append(edge.dst)

        distances_to_focal: dict[str, int] = {focal_node: 0}
        rev_q: deque[str] = deque([focal_node])
        while rev_q:
            cur = rev_q.popleft()
            d = distances_to_focal[cur]
            if d >= radius:
                continue
            for edge in self._incoming.get(cur, ()):
                if edge.src not in distances_to_focal:
                    distances_to_focal[edge.src] = d + 1
                    rev_q.append(edge.src)

        node_set = set(distances_from_focal) | set(distances_to_focal)
        ordered_nodes = tuple(
            sorted(
                node_set,
                key=lambda nid: (
                    0 if nid == focal_node else 1,
                    min(distances_from_focal.get(nid, 999), distances_to_focal.get(nid, 999)),
                    nid,
                ),
            )
        )
        incoming = tuple(self._incoming.get(focal_node, ()))
        outgoing = tuple(self._outgoing.get(focal_node, ()))
        induced_edges = tuple(
            edge for edge in self.edges if edge.src in node_set and edge.dst in node_set
        )
        return EgoGraph(
            focal_node=focal_node,
            radius=radius,
            nodes=ordered_nodes,
            incoming=incoming,
            outgoing=outgoing,
            edges=induced_edges,
            distances_from_focal=distances_from_focal,
            distances_to_focal=distances_to_focal,
        )

    def _match_by_signature_paths(self, ui_payload: dict[str, Any] | None) -> str | None:
        if not isinstance(ui_payload, dict) or not ui_payload.get("ok"):
            return None
        raw_btns = ui_payload.get("buttons")
        if not isinstance(raw_btns, list) or not raw_btns:
            return None

        live_buttons: list[tuple[str, int]] = []
        for btn in raw_btns:
            if not isinstance(btn, dict):
                continue
            raw_path = str(btn.get("path") or "").strip()
            if not raw_path:
                continue
            live_buttons.append((raw_path.lower(), _button_canvas_order(btn)))

        if not live_buttons:
            return None

        non_overlay = [(p, o) for p, o in live_buttons if "erolabs sdk" not in p]
        candidates = non_overlay if non_overlay else live_buttons

        best_score: tuple[int, float, int, int, str] | None = None
        best_node_id: str | None = None
        for node in self.nodes.values():
            if not node.signature_paths:
                continue
            matched_orders: list[int] = []
            matched_sigs = 0
            for sig in node.signature_paths:
                sig_low = sig.strip().lower()
                if not sig_low:
                    continue
                sig_orders = [order for path_low, order in candidates if _sig_matches_path(sig_low, path_low)]
                if sig_orders:
                    matched_sigs += 1
                    matched_orders.append(max(sig_orders))
            if not matched_sigs:
                continue
            max_order = max(matched_orders)
            ratio = round(matched_sigs / float(len(node.signature_paths)), 4)
            window_bias = 1 if node.kind == "window" else 0
            score = (max_order // 5, ratio, matched_sigs, window_bias, node.node_id)
            if best_score is None or score > best_score:
                best_score = score
                best_node_id = node.node_id

        return best_node_id

    def resolve_location(
        self,
        ui_payload: dict[str, Any] | None,
        state_payload: dict[str, Any] | None = None,
        ocr_obs: ScreenObservation | None = None,
        *,
        ui_match: UiNodeMatch | None = None,
    ) -> ResolvedLocation:
        """Resolve canonical `node_id` and `ScreenState` from bridge UI/state and OCR."""
        match = ui_match if ui_match is not None else resolve_ui_graph(ui_payload, state_payload)

        if match.in_transition or match.state == ScreenState.TRANSITION:
            return ResolvedLocation(
                node_id=None,
                screen_state=ScreenState.TRANSITION,
                in_transition=True,
                window_stack=match.window_stack,
                ui_stack=match.nav_stack,
                ui_match=match,
            )

        node_id = match.node_id
        screen_state = match.state

        if node_id is None:
            sig_node_id = self._match_by_signature_paths(ui_payload)
            if sig_node_id is not None:
                node_id = sig_node_id
                node_state = _parse_screen_state(self.nodes[sig_node_id].screen_state)
                if screen_state is None or node_state != ScreenState.UNKNOWN:
                    screen_state = node_state

        if node_id is None and ocr_obs is not None:
            if ocr_obs.state == ScreenState.TRANSITION:
                return ResolvedLocation(
                    node_id=None,
                    screen_state=ScreenState.TRANSITION,
                    in_transition=True,
                    window_stack=match.window_stack,
                    ui_stack=match.nav_stack,
                    ui_match=match,
                )
            if ocr_obs.node_id is not None:
                node_id = ocr_obs.node_id
            if (
                screen_state is None or screen_state == ScreenState.UNKNOWN
            ) and ocr_obs.state != ScreenState.UNKNOWN:
                screen_state = ocr_obs.state

        if node_id is not None and (screen_state is None or screen_state == ScreenState.UNKNOWN):
            if node_id in self.nodes:
                screen_state = _parse_screen_state(self.nodes[node_id].screen_state)

        if screen_state is None or (screen_state == ScreenState.UNKNOWN and ocr_obs is not None):
            screen_state = ocr_obs.state if ocr_obs is not None else ScreenState.UNKNOWN

        return ResolvedLocation(
            node_id=node_id,
            screen_state=screen_state,
            in_transition=False,
            window_stack=match.window_stack,
            ui_stack=match.nav_stack,
            ui_match=match,
        )
