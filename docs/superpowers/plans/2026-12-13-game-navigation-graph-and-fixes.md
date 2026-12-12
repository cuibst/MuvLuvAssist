# Full-Game UI Navigation Graph, Ego-Graph Router & Daily/UI Bug Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. **User requested `Model="flash"` for implementation subagents.**

**Goal:** Build an authoritative full-game UI location graph + ego-graph router backed by Unity's `GameNavigator` stacks and a live discovery crawl, unify `DailyRoutineRunner` and all four runners onto `ScreenNavigator`, and fix the four confirmed UI/Simulation/Exercises bugs.

**Architecture:** `MuvLuvBridge.dll` exposes `GameNavigator.uiStack`, `windowStack`, `operationInProcess`, `ResultBackground` `battle_type`, and per-button `canvas_order` over HTTP (`127.0.0.1:8766`). A safety-guarded live crawler maps reachable screens and directed button edges into bundled `src/muvluv_assist/data/ui_graph_map.json`, loaded by `src/muvluv_assist/nav/` (`NavigationGraph`, `EgoGraph`, `ScreenNavigator`) for weighted shortest-path routing and modal unwinding across all runners, while preserving `ScreenState` backward compatibility and OCR fallback.

**Tech Stack:** C# (.NET 6 / BepInEx 6 IL2CPP / HarmonyX), Python 3.14, PySide6 (Qt 6), OpenCV/RapidOCR, pytest, PyInstaller.

**Spec:** `docs/superpowers/specs/2026-12-13-game-navigation-graph-and-fixes-design.md`

## Global Constraints

- Keep existing `ScreenState` enum members unchanged (`OUTSIDE_MAZE` for outer hubs, `SHOP` exclusively for in-maze Transmission Shop, `VICTORY` covering Victory & Exercises Finish); carry fine-grained graph identity in `node_id: str | None`.
- Game installation path for BepInEx interop & plugin deploy: `D:\Games and Apps\MuvLuvGGX` (`UiComponentSystem.dll` in `BepInEx\interop`, plugin in `BepInEx\plugins\MuvLuvBridge.dll`).
- Live discovery crawler must enforce a hard denylist blocking all spending, gacha, purchase, exchange, retire/forfeit, delete, cache-clear, logout, deploy/sortie, and external-link buttons, and run `--dry-run` before live clicking.
- Active mid-run gameplay nodes (`Combat`, `MazeRelicSelection`, `MazeRouteSelection`, `MazeEvent`, `MazeRest`, `MazeShop`, `MazeTuneUp`, `MazeSearchResults`) are unroutable safety barriers (`BLOCKED_IN_ACTIVE_RUN`); post-battle result nodes (`ResultVictory`, `ResultDefeat`, `ResultFinish`) are cleanly routable out.
- `ui_graph_map.json` must resolve via `muvluv_assist.paths.find_resource` and be bundled in `MuvLuvAssist.spec`.
- All Windows commands use PowerShell 5.1 syntax (`;` instead of `&&`).

## Review Focus

- **Windows 11 Dark Mode popup inheritance:** `QComboBox` dropdowns AND `QCompleter` popups (on `relic_search_combo`) inherit dark `QPalette` surfaces if only `MainWindow` is styled; pinned by `test_dropdown_and_completer_light_palette_and_qss` in Task 1.
- **Background canvas bleed during battle results:** Active `SchoolTacticalExercise` or `Skip Button` objects remaining active in lower canvases behind `ResultNavigation` must never hijack `ResultVictory`/`ResultDefeat`/`ResultFinish`; pinned by `test_result_nav_takes_precedence_over_exercises_and_skip` in Task 4.
- **`GameNavigator` reflection failure on future game patch:** If `uiStack` / `windowStack` fields are missing or null, `Plugin.cs` must still return valid JSON (`"nav": null`) and Python must fall back cleanly to `canvas_order` + button signatures + OCR; pinned by `test_resolve_location_falls_back_when_nav_is_null` in Task 5.
- **Headless / empty-window mock tests in `DailyRoutineRunner`:** When `window_ctrl.find_window()` returns `None` or `capture_rgb()` returns `None` in unit tests with no live bridge, `DailyRoutineRunner` must not falsely abort on navigation failure, while live `BLOCKED_IN_ACTIVE_RUN` or navigation stall DOES abort; pinned by `test_daily_routine_aborts_on_blocked_active_run_and_preserves_headless_mocks` in Task 7.
- **Retry count off-by-one (`max_defeat_retries = 0, 1, 2`):** Both `SimulationRunner` and `ExercisesRunner` must retry exactly `max_defeat_retries` times and exit via `result_home` on the `(max_defeat_retries + 1)`-th defeat without stranding the game on the Defeat screen; pinned by `test_simulation_defeat_retry_counts_and_exit_home` and `test_exercises_defeat_retry_counts` in Task 6.

---

### Task 1: Fix Dark-Mode Dropdown Palette & Popup QSS

**Files:**
- Modify: `src/muvluv_assist/ui/theme.py:22-466`
- Modify: `src/muvluv_assist/ui/app.py:70-86`, `src/muvluv_assist/ui/app.py:715-725`, `src/muvluv_assist/ui/app.py:2732-2743`
- Test: `tests/test_ui.py`

**Interfaces:**
- Produces:
  - `muvluv_assist.ui.theme.build_light_palette() -> QPalette`
  - `muvluv_assist.ui.theme.apply_app_theme(app: QApplication | None, qss: str | None = None) -> None`
  - Updated `build_app_qss(...)` containing explicit light-surface / `#122638`-text rules for `QComboBox QAbstractItemView`, `QComboBox QAbstractItemView::item`, `QListView`, and `QComboBoxPrivateContainer`.

- [ ] **Step 1: Write the failing test in `tests/test_ui.py`**

Add `test_dropdown_and_completer_light_palette_and_qss(tmp_path: Path)` asserting:
- `build_app_qss("", "", "")` sets explicit `color: #122638` and `background-color: #eef8fd` inside `QComboBox QAbstractItemView` and `QListView` (covering `QCompleter.popup()`), plus `QComboBoxPrivateContainer`.
- `build_light_palette()` has luminance(`QPalette.ColorRole.Base`) > 200 and luminance(`QPalette.ColorRole.Text`) < 80, and luminance(`QPalette.ColorRole.Window`) > 200 and luminance(`QPalette.ColorRole.WindowText`) < 80.
- `apply_app_theme(app, qss)` sets style `"fusion"` (case-insensitive), installs the light palette on `app`, and applies the stylesheet so `MainWindow.sim_tower_combo.view().palette()` and `MainWindow.relic_search_combo.completer().popup().palette()` resolve to light background + dark text.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_ui.py::test_dropdown_and_completer_light_palette_and_qss -v`
Expected: FAIL with `ImportError` (`build_light_palette` / `apply_app_theme` not defined).

- [ ] **Step 3: Implement light palette, `apply_app_theme`, and popup QSS rules in `src/muvluv_assist/ui/theme.py` and wire in `src/muvluv_assist/ui/app.py`**

- In `src/muvluv_assist/ui/theme.py`:
  - Update `QComboBox QAbstractItemView` and add `QListView`, `QComboBox QAbstractItemView::item`, `QComboBox QAbstractItemView::item:hover`, `QComboBox QAbstractItemView::item:selected`, and `QComboBoxPrivateContainer` rules with `background-color: #eef8fd; color: #122638; selection-background-color: #bce8f7; selection-color: #0e2438; border: 1px solid #7fc3e2; outline: none;`.
  - Implement `build_light_palette() -> QPalette` setting `Window`, `Base`, `AlternateBase`, `Button`, `ToolTipBase` to light ice-blue (`#eef8fd` / `#dceefd`), `Text`, `WindowText`, `ButtonText`, `ToolTipText` to `#122638`, `Highlight` to `#bce8f7`, and `HighlightedText` to `#0e2438`.
  - Implement `apply_app_theme(app: QApplication | None, qss: str | None = None) -> None` setting `app.setStyle("Fusion")`, `app.setPalette(build_light_palette())`, `apply_app_font(app)`, and (when `qss` is provided) `app.setStyleSheet(qss)`.
- In `src/muvluv_assist/ui/app.py`:
  - Import `apply_app_theme` from `muvluv_assist.ui.theme`.
  - In `MainWindow.__init__`, compute `qss = build_app_qss(...)`, call `apply_app_theme(QApplication.instance(), qss)`, and keep `self.setStyleSheet(qss)`.
  - In `launch_ui`, call `apply_app_theme(app)` before constructing `MainWindow`.

- [ ] **Step 4: Run UI tests to verify they pass**

Run: `pytest tests/test_ui.py -v`
Expected: All tests in `tests/test_ui.py` PASS.

- [ ] **Step 5: Commit**

```powershell
git add src/muvluv_assist/ui/theme.py src/muvluv_assist/ui/app.py tests/test_ui.py
git commit -m "fix(ui): force light Fusion palette and style QComboBox/QCompleter popups"
```

---

### Task 2: Upgrade `MuvLuvBridge.dll` for `GameNavigator` Stacks, `ResultBackground` `battle_type`, & `canvas_order`

**Files:**
- Modify: `bridge_plugin/MuvLuvBridge.csproj:9-31`
- Modify: `bridge_plugin/Plugin.cs:45-58`, `bridge_plugin/Plugin.cs:228-247`, `bridge_plugin/Plugin.cs:2015-2189`, `bridge_plugin/Plugin.cs:2314-2361`
- Deploy: `D:\Games and Apps\MuvLuvGGX\BepInEx\plugins\MuvLuvBridge.dll`

**Interfaces:**
- Produces HTTP JSON contract additions on `http://127.0.0.1:8766`:
  - `GET /state`: adds `"last_battle_type": string | null` and `"nav": {"in_transition": bool, "active_node": string | null, "active_window": string | null, "ui_stack": [{"type": string, "key": string, "scene": string | null}], "window_stack": [{"type": string, "key": string}]} | null`.
  - `GET /ui`: adds `"nav"` (same object), `"has_result_nav": bool`, and `"canvas_order": int` on each item in `"buttons"`.

- [ ] **Step 1: Add `UiComponentSystem.dll` reference (or reflection helper) and `LastBattleType` state in `bridge_plugin/Plugin.cs`**

- Update `bridge_plugin/MuvLuvBridge.csproj` default `GameDir` fallback check or add conditional `<Reference Include="$(GameDir)\BepInEx\interop\UiComponentSystem.dll" Condition="Exists('$(GameDir)\BepInEx\interop\UiComponentSystem.dll')" />` while implementing `ReadGameNavigatorState()` via reflection on `AppDomain.CurrentDomain.GetAssemblies()` (`Assets.UiComponentSystem.Runtime.GameNavigator`) so builds never fail even if an environment omits the DLL.
- Add `internal static volatile string LastBattleType = null;` in `Plugin`, cleared in `BattlePatches.BattleCapturePostfix` and `BattlePatches.HudInitPostfix`.
- Update `BattlePatches.ResultBackgroundShowPostfix(Assets.Api.Client.BattleOutcome __0, Assets.Battle.BattleArguments.BattleTypes __1)` to set `Plugin.LastBattleOutcome = __0.ToString(); Plugin.LastBattleType = __1.ToString();` (verify parameter types against `ResultBackground.Show(BattleOutcome, BattleArguments.BattleTypes, Action)` in `re_dump/out_new/dump.cs:1534589`).

- [ ] **Step 2: Implement `ReadGameNavigatorObject(string activeScreen)` and enrich `ReadStateJson` / `ReadUiJson`**

- Reflectively read static fields `uiStack`, `windowStack`, and `operationInProcess` on `Assets.UiComponentSystem.Runtime.GameNavigator` (all wrapped in `try/catch`, returning `null` if unavailable).
- For each `NavigationDescription`, read `Type` (`ToString()`), `Key`, and `SceneInstanceName`. Flatten `uiStack` (each tuple's `Item1` scene description + `Item2` nested component stack, ordered bottom → top) and `windowStack` (ordered bottom → top).
- Set `active_window` = top of `window_stack` (`key`) or `null`; `active_node` = `active_window` ?? top of `ui_stack` (`key`) ?? `activeScreen`.
- In `ReadUiJson()`:
  - Compute `int canvasOrder = canvas != null ? canvas.rootCanvas.sortingOrder : 0;` and include `canvas_order = canvasOrder` on each button entry.
  - Detect `has_result_nav` (true if any active button path contains `"Result Navigation"` or an active `Assets.Battle.Hud.ResultNavigation` component exists in the scene).
  - Include `nav = ReadGameNavigatorObject(activeScreen)` and `has_result_nav` in `/ui`, and `nav` + `last_battle_type = Plugin.LastBattleType` in `/state`.

- [ ] **Step 3: Build `MuvLuvBridge.dll` in Release mode**

Run: `dotnet build bridge_plugin\MuvLuvBridge.csproj -c Release -p:GameDir="D:\Games and Apps\MuvLuvGGX"`
Expected: `Build succeeded. 0 Error(s)` and `bridge_plugin\bin\Release\net6.0\MuvLuvBridge.dll` updated.

- [ ] **Step 4: Deploy DLL & Checkpoint for Live Game Restart**

- Copy `bridge_plugin\bin\Release\net6.0\MuvLuvBridge.dll` to `D:\Games and Apps\MuvLuvGGX\BepInEx\plugins\MuvLuvBridge.dll` (and `dist\MuvLuvAssist\MuvLuvBridge.dll` if `dist\MuvLuvAssist` exists).
- Restart the game (pause for user if needed or confirm restart) so BepInEx loads the new DLL.
- Verify live bridge response:
  Run: `Invoke-RestMethod http://127.0.0.1:8766/state | ConvertTo-Json -Depth 5`
  Expected: `ok: true`, `nav` object present with `ui_stack`, `window_stack`, `active_node`, `in_transition`, and `last_battle_type` field present.

- [ ] **Step 5: Commit**

```powershell
git add bridge_plugin/Plugin.cs bridge_plugin/MuvLuvBridge.csproj
git commit -m "feat(bridge): expose GameNavigator stacks, ResultBackground battle_type, and canvas_order"
```

---

### Task 3: Safety-Guarded Live Discovery Crawler & Full-Game `ui_graph_map.json`

**Files:**
- Create: `scripts/discover_ui_graph.py`
- Create: `src/muvluv_assist/data/ui_graph_map.json`
- Modify: `MuvLuvAssist.spec:7-14`
- Test: `tests/test_discover_ui_graph.py`

**Interfaces:**
- Produces:
  - `scripts/discover_ui_graph.py`:
    - `UNSAFE_BUTTON_KEYWORDS: frozenset[str]`
    - `is_safe_navigation_button(button: dict[str, Any]) -> bool`
    - `merge_gameplay_subgraph(graph_data: dict[str, Any]) -> dict[str, Any]`
    - CLI: `python scripts/discover_ui_graph.py [--bridge-url URL] [--output PATH] [--max-steps N] [--dry-run] [--merge]`
  - `src/muvluv_assist/data/ui_graph_map.json`: schema v1 JSON with `schema_version`, `captured_at`, `screen_size`, `nodes` (dict by `node_id`), and `edges` (list of `{from, to, role, button_path, fallback_xy, cost, kind}`).

- [ ] **Step 1: Write failing unit tests in `tests/test_discover_ui_graph.py`**

Add tests covering:
- `test_is_safe_navigation_button_blocks_destructive_controls`: asserts `False` for buttons whose `name`/`text`/`path` contain `"Buy"`, `"Purchase"`, `"Exchange"`, `"Recruit 10"`, `"Retire"`, `"Clear Cache"`, `"Logout"`, `"Deploy"`, `"Explore"`, `"Collect All"`, `"Do All"`, `"Skip"`, `"WebViewButton"`, `"Gem"`, `"Use"`.
- `test_is_safe_navigation_button_allows_safe_nav_controls`: asserts `True` for `QuestButton`, `HomeButton`, `Simulate`, `TacticExercises`, `Maze`, `MenuButton`, `BackButton`, `DialogCloseButton`, `Settings`, `ShopButton` (tab entry only, not purchase buttons).
- `test_merge_gameplay_subgraph_preserves_discovered_nodes_and_adds_result_and_barrier_nodes`: verifies `Combat`, `ResultVictory`, `ResultDefeat`, `ResultFinish`, `MazeRelicSelection`, `MazeRouteSelection`, `MazeEvent`, `MazeRest`, `MazeShop`, `MazeTuneUp`, `MazeSearchResults` are present with `result_exit` edges (`ResultVictory`/`ResultDefeat`/`ResultFinish` -> `Home`/`QuestTop`) and ZERO outgoing cross-mode edges from `Combat` / in-maze barrier nodes.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_discover_ui_graph.py -v`
Expected: FAIL (`ModuleNotFoundError` for `scripts.discover_ui_graph`).

- [ ] **Step 3: Implement `scripts/discover_ui_graph.py` and add `ui_graph_map.json` to `MuvLuvAssist.spec`**

- Implement `is_safe_navigation_button`, `BridgeClient` (stdlib `urllib.request`), bounded BFS live crawler that:
  - Waits for `nav.in_transition == False` before snapshotting each node.
  - Records every node (`node_id`, `screen_state`, `kind`, `nav_key`, `scene`, `signature_paths`, `buttons`).
  - Clicks safe candidate buttons via `POST /click_button`, waits for settle, records `(from -> to)` edge, and backs out (`BackButton` / `Close` / `DialogCloseButton` / `HomeButton`) to restore state before exploring the next sibling.
  - Calls `merge_gameplay_subgraph(...)` before saving so combat, result (`NextButton`, `ReplayButton`, `HomeButton`), and in-maze nodes are always included cleanly.
- Add `("src/muvluv_assist/data/ui_graph_map.json", "muvluv_assist/data")` to `datas` in `MuvLuvAssist.spec`.

- [ ] **Step 4: Run unit tests, then `--dry-run`, then live crawl against `127.0.0.1:8766`**

- Run: `pytest tests/test_discover_ui_graph.py -v` -> Expected: PASS.
- Run: `python scripts/discover_ui_graph.py --dry-run --max-steps 40` -> inspect planned safe actions.
- Run: `python scripts/discover_ui_graph.py --output src/muvluv_assist/data/ui_graph_map.json --max-steps 120 --merge` -> inspect discovered node count, edges, and verify the game is left cleanly on `Home`.

- [ ] **Step 5: Commit**

```powershell
git add scripts/discover_ui_graph.py src/muvluv_assist/data/ui_graph_map.json MuvLuvAssist.spec tests/test_discover_ui_graph.py
git commit -m "feat(nav): add safe live UI graph crawler and capture full-game ui_graph_map.json"
```

---

### Task 4: Fix `ui_graph.py` & `states.py` Result/FINISH/ReplayButton Classification & Node IDs

**Files:**
- Modify: `src/muvluv_assist/maze/ui_graph.py:24-466`
- Modify: `src/muvluv_assist/maze/states.py:60-187`, `src/muvluv_assist/maze/states.py:254-386`
- Test: `tests/test_bridge_first.py`, `tests/test_states.py`

**Interfaces:**
- Produces:
  - `UiNodeMatch` fields added (with defaults): `node_id: str | None = None`, `nav_stack: tuple[str, ...] = ()`, `window_stack: tuple[str, ...] = ()`, `in_transition: bool = False`, `battle_type: str | None = None`.
  - `UiNodeMatch.buttons` maps `"result_retry"` for `ReplayButton` (`result navigation/replay button`, `name == "replay button"`, or `txt == "retry"`).
  - `ScreenObservation` field added (with default): `node_id: str | None = None`.
  - `resolve_ui_graph(ui_payload, state_payload)` prioritizes: (1) `nav.in_transition` -> `ScreenState.TRANSITION`, (2) `has_result_nav` / `ResultNavigation` (`ScoreAttack` -> `ScreenState.VICTORY` + `node_id="ResultFinish"`; `result_retry` or `Defeat` -> `ScreenState.DEFEAT` + `node_id="ResultDefeat"`; `next` or `Victory` -> `ScreenState.VICTORY` + `node_id="ResultVictory"`), (3) `nav.active_window`, (4) `nav.active_node`, (5) legacy button-path ladder using highest `canvas_order` precedence.

- [ ] **Step 1: Write failing tests in `tests/test_bridge_first.py` and `tests/test_states.py`**

Add tests:
- `test_result_nav_takes_precedence_over_exercises_and_skip` (in `tests/test_bridge_first.py`):
  - Exercises `FINISH` payload containing BOTH background `SchoolTacticalExercise` `Ready` button (`canvas_order=10`) AND `Result Navigation/Next Button` + `Result Navigation/Home Button` (`canvas_order=20`, `last_battle_type="ScoreAttack"`) -> asserts `match.state == ScreenState.VICTORY` and `match.node_id == "ResultFinish"`.
  - Simulation `DEFEAT` payload containing BOTH background `Navigation HUD/Skip Button` AND `Result Navigation/Replay Button` + `Result Navigation/Home Button` (with `last_battle_outcome="Defeat"` and also with `last_battle_outcome=None`) -> asserts `match.state == ScreenState.DEFEAT`, `match.node_id == "ResultDefeat"`, and `"result_retry" in match.buttons`.
  - `nav.in_transition = True` -> asserts `match.state == ScreenState.TRANSITION` and `match.in_transition is True`.
  - `nav.active_window = "SystemSettingWindow"` on top of `QuestTop` -> asserts `match.node_id == "SystemSettingWindow"`.
- `test_classify_screen_recognizes_exercises_finish_banner_and_node_ids` (in `tests/test_states.py`):
  - Synthetic Exercises `FINISH` screenshot (`FINISH` + `Battle Report` + pink bottom-right `Next` button) -> asserts `obs.state == ScreenState.VICTORY` and `obs.node_id == "ResultFinish"`.
  - Synthetic Home, Quest Hub, Sim Hub, Sim Stage, Exercises, and Defeat frames -> asserts canonical `obs.node_id` values (`"Home"`, `"QuestTop"`, `"Simulate"`, `"SimulateStageSelection"`, `"SchoolTacticalExercise"`, `"ResultDefeat"`).

- [ ] **Step 2: Run new tests to verify they fail**

Run: `pytest tests/test_bridge_first.py::test_result_nav_takes_precedence_over_exercises_and_skip tests/test_states.py::test_classify_screen_recognizes_exercises_finish_banner_and_node_ids -v`
Expected: FAIL.

- [ ] **Step 3: Implement `ui_graph.py` and `states.py` updates**

- In `src/muvluv_assist/maze/ui_graph.py`:
  - Extend `UiNodeMatch` dataclass with `node_id`, `nav_stack`, `window_stack`, `in_transition`, `battle_type`.
  - Sort/prefer higher `canvas_order` buttons when resolving roles; map `result navigation/replay button` / `replay button` / `retry` -> `"result_retry"`.
  - Check `nav.in_transition` first, then `ResultNavigation` (`ctx.has_result_nav` or `ui_payload.get("has_result_nav")`) strictly **before** `has_exercises_ui`, `sim_tower_*`, `sim_ready`, and `skip`.
  - Map `nav.active_window` and `nav.active_node` (using exact live keys captured in Task 3's `ui_graph_map.json`) to canonical `node_id` and backward-compatible `ScreenState`.
- In `src/muvluv_assist/maze/states.py`:
  - Add `node_id: str | None = None` to `ScreenObservation`.
  - Add `_FINISH_RE = re.compile(r"\bFINISH\b")` in `_classify_victory_banner` returning `ScreenObservation(state=ScreenState.VICTORY, header_text="FINISH", node_id="ResultFinish")`.
  - Populate `node_id` for all classified screens (`Title`, `Home`, `QuestTop`, `Simulate`, `SimulateStageSelection`, `SchoolTacticalExercise`, `VolunteerWindow`, `IdleActivityWindow`, `MazeTopWindow`, `MazeTop`, `QuestPreparation`, `Combat`, `ResultVictory`, `ResultDefeat`, `ResultFinish`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_bridge_first.py tests/test_states.py -v`
Expected: All PASS.

- [ ] **Step 5: Commit**

```powershell
git add src/muvluv_assist/maze/ui_graph.py src/muvluv_assist/maze/states.py tests/test_bridge_first.py tests/test_states.py
git commit -m "fix(ui_graph,states): prioritize ResultNavigation/ReplayButton/FINISH and add node_id"
```

---

### Task 5: Build `NavigationGraph`, `EgoGraph`, & `ScreenNavigator` (`src/muvluv_assist/nav/`)

**Files:**
- Create: `src/muvluv_assist/nav/__init__.py`
- Create: `src/muvluv_assist/nav/graph.py`
- Create: `src/muvluv_assist/nav/navigator.py`
- Test: `tests/test_nav_graph.py`

**Interfaces:**
- Consumes: `src/muvluv_assist/data/ui_graph_map.json`, `muvluv_assist.paths.find_resource`, `muvluv_assist.maze.ui_graph.UiNodeMatch`, `resolve_ui_graph`, `muvluv_assist.maze.states.ScreenObservation`.
- Produces:
  - `NavNode`, `NavEdge`, `EgoGraph` (with `.focal_node`, `.radius`, `.nodes`, `.incoming`, `.outgoing`, `.edges`, `.distances_from_focal`, `.distances_to_focal`, `.to_mermaid() -> str`)
  - `ResolvedLocation(node_id: str | None, screen_state: ScreenState, in_transition: bool, window_stack: tuple[str, ...], ui_stack: tuple[str, ...], ui_match: UiNodeMatch | None)`
  - `NavigationGraph`:
    - `load_default() -> NavigationGraph`
    - `from_file(path: Path) -> NavigationGraph`
    - `shortest_path(src: str, dst: str | set[str], *, allowed_kinds: set[str] | None = None) -> list[NavEdge] | None`
    - `ego_graph(focal_node: str, *, radius: int = 1) -> EgoGraph`
    - `is_active_run_barrier(node_id: str | None) -> bool`
    - `resolve_location(ui_payload, state_payload, ocr_obs=None) -> ResolvedLocation`
  - `NavStatus` (`ARRIVED`, `STEPPED`, `WAIT`, `BLOCKED_IN_ACTIVE_RUN`, `UNREACHABLE`, `STUCK`)
  - `NavStepResult(status: NavStatus, action: str, edge: NavEdge | None = None, node_id: str | None = None)`
  - `ScreenNavigator(graph: NavigationGraph, input_ctrl: Any, logger: AssistLogger, *, max_same_edge_retries: int = 6)`:
    - `step_toward(target_nodes: str | set[str], location: ResolvedLocation, hwnd: int, client_size: tuple[int, int]) -> NavStepResult`
    - `reset() -> None`

- [ ] **Step 1: Write failing tests in `tests/test_nav_graph.py`**

Add tests:
- `test_load_default_graph_and_shortest_path_between_daily_hubs`: loads bundled `ui_graph_map.json`, verifies shortest paths `Home -> VolunteerWindow`, `VolunteerWindow -> IdleActivityWindow`, `IdleActivityWindow -> Simulate`, `SimulateStageSelection -> SchoolTacticalExercise`, `ResultDefeat -> SchoolTacticalExercise`, `SystemSettingWindow -> MazeTop`.
- `test_ego_graph_around_focal_nodes_and_mermaid_export`: checks `ego_graph("QuestTop", radius=1)` contains expected incoming/outgoing neighbors and `to_mermaid()` outputs valid `flowchart LR` edges.
- `test_resolve_location_falls_back_when_nav_is_null`: tests `ui_payload` with `"nav": None` still resolves via `resolve_ui_graph` / button signatures / `ocr_obs`.
- `test_screen_navigator_blocks_active_run_barriers_without_clicking`: invokes `step_toward({"Simulate"}, location(node_id="Combat"))` and `location(node_id="MazeRouteSelection")` -> asserts `NavStatus.BLOCKED_IN_ACTIVE_RUN` and zero clicks recorded.
- `test_screen_navigator_unwinds_unexpected_modal_and_follows_shortest_path`: unexpected `RewardModalWindow` on `window_stack` clicks `popup_close`, then routes `ResultDefeat -> Home -> QuestTop -> SchoolTacticalExercise`.
- `test_screen_navigator_reports_stuck_after_repeated_edge_failures`: repeating same edge `max_same_edge_retries` times without node changing triggers `NavStatus.STUCK`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_nav_graph.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'muvluv_assist.nav'`).

- [ ] **Step 3: Implement `src/muvluv_assist/nav/graph.py`, `navigator.py`, and `__init__.py`**

- Implement weighted Dijkstra in `NavigationGraph.shortest_path` (supporting `dst: str | set[str]`, blocking traversal out of `ACTIVE_RUN_BARRIER_NODES` unless `src` is already in `dst`).
- Implement `ego_graph(focal_node, radius=1)` with bidirectional BFS distance maps and `to_mermaid()`.
- Implement `ScreenNavigator.step_toward` with: arrived check -> transition wait -> active-run barrier refusal -> unexpected modal unwind -> shortest-path first-edge click via `click_button(btn_path, target_pt, client_size)` (or `click_client` fallback) -> repeated-edge stuck guard.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_nav_graph.py -v`
Expected: All PASS.

- [ ] **Step 5: Commit**

```powershell
git add src/muvluv_assist/nav tests/test_nav_graph.py
git commit -m "feat(nav): implement NavigationGraph, EgoGraph, and ScreenNavigator"
```

---

### Task 6: Fix Simulation & Exercises Defeat/Retry/Exit-Home & Combat SKIP Loop Bugs

**Files:**
- Modify: `src/muvluv_assist/simulation/runner.py:648-758`, `src/muvluv_assist/simulation/runner.py:944-975`
- Modify: `src/muvluv_assist/exercises/runner.py:583-691`, `src/muvluv_assist/exercises/runner.py:927-958`
- Test: `tests/test_simulation.py`, `tests/test_exercises.py`

**Interfaces:**
- Consumes: `UiNodeMatch.buttons["result_retry"]`, `UiNodeMatch.buttons["result_home"]`, `UiNodeMatch.node_id` from Task 4.
- Produces:
  - `SimulationRunner._handle_defeat`: retries via `"result_retry"` (fallback `_NEXT_CTA_PT`) when `self._defeat_count_on_stage < self.cfg.simulation.max_defeat_retries` (incrementing after successful click); once `>= max_defeat_retries`, advances tower if `daily_then_all` has another tower OR clicks `"result_home"` (fallback `(140, 935)`) and sets `self.stopped = True`.
  - Both `SimulationRunner._handle_combat` and `ExercisesRunner._handle_combat`: skip clicking `SKIP` if `last_battle_outcome` is already populated, and cap consecutive `Combat -> SKIP` actions (`_MAX_COMBAT_SKIP_CLICKS = 20`) before tripping stall/stop cleanly.

- [ ] **Step 1: Write failing tests in `tests/test_simulation.py` and `tests/test_exercises.py`**

Add tests:
- `test_simulation_defeat_retry_counts_and_exit_home` (parametrized for `max_defeat_retries` in `(0, 1, 2)` on `all_attributes`):
  - Verifies exact retry clicks use `"result_retry"` (`ReplayButton`) and the final defeat clicks `"result_home"` (`HomeButton`) BEFORE setting `stopped = True` (never sitting stranded on Defeat!).
- `test_simulation_combat_skip_loop_trips_guard_and_stops`:
  - Feeds repeated `COMBAT` frames with `skip` button -> asserts runner stops cleanly after 20 consecutive SKIP clicks instead of looping forever.
- `test_exercises_defeat_retry_counts` (parametrized for `0, 1, 2`) and `test_exercises_finish_screen_clicks_next_and_completes_run`:
  - Feeds `FINISH` UI payload (`ScoreAttack` + background `Ready` + `Result Navigation/Next Button`) -> asserts `ExercisesRunner` clicks `Next` (NOT `Ready`), increments `completed_runs == 1`, and stops cleanly when `attempts_left == 0`.

- [ ] **Step 2: Run new tests to verify they fail**

Run: `pytest tests/test_simulation.py::test_simulation_defeat_retry_counts_and_exit_home tests/test_simulation.py::test_simulation_combat_skip_loop_trips_guard_and_stops tests/test_exercises.py::test_exercises_finish_screen_clicks_next_and_completes_run -v`
Expected: FAIL.

- [ ] **Step 3: Implement the fixes in `simulation/runner.py` and `exercises/runner.py`**

- Update `SimulationRunner._handle_defeat` to use `>=` before incrementing, click `"result_retry"` on retry, and click `"result_home"` on final defeat limit before setting `self.stopped = True`.
- Update `_handle_combat` + stuck counter in `SimulationRunner` and `ExercisesRunner`: guard `last_battle_outcome` and track `_consecutive_skip_clicks` (reset whenever state != `COMBAT`), stopping with a stall frame at `_MAX_COMBAT_SKIP_CLICKS = 20`.

- [ ] **Step 4: Run simulation & exercises tests to verify they pass**

Run: `pytest tests/test_simulation.py tests/test_exercises.py -v`
Expected: All PASS.

- [ ] **Step 5: Commit**

```powershell
git add src/muvluv_assist/simulation/runner.py src/muvluv_assist/exercises/runner.py tests/test_simulation.py tests/test_exercises.py
git commit -m "fix(simulation,exercises): exit Defeat to Home, cap combat SKIP loops, and handle Exercises FINISH"
```

---

### Task 7: Wire `ScreenNavigator` into `DailyRoutineRunner` & All Four Sub-Runners + Full Verification

**Files:**
- Modify: `src/muvluv_assist/daily/runner.py:1-403`
- Modify: `src/muvluv_assist/activities/runner.py:48-115`, `src/muvluv_assist/activities/runner.py:310-383`, `src/muvluv_assist/activities/runner.py:680-715`
- Modify: `src/muvluv_assist/simulation/runner.py:79-145`, `src/muvluv_assist/simulation/runner.py:344-372`, `src/muvluv_assist/simulation/runner.py:916-945`
- Modify: `src/muvluv_assist/exercises/runner.py:73-130`, `src/muvluv_assist/exercises/runner.py:326-364`, `src/muvluv_assist/exercises/runner.py:894-927`
- Modify: `src/muvluv_assist/maze/runner.py:412-465`, `src/muvluv_assist/maze/runner.py:1665-1725`
- Test: `tests/test_daily.py`, `tests/test_activities.py`, `tests/test_simulation.py`, `tests/test_exercises.py`, `tests/test_runner.py`

**Interfaces:**
- Consumes: `NavigationGraph.load_default()`, `ScreenNavigator`, `NavStatus`, `ResolvedLocation` from Task 5.
- Produces:
  - `ENTRY_NODES: frozenset[str]` class attribute on `ExtracurricularRunner`, `SimulationRunner`, `ExercisesRunner`, `MazeRunner`.
  - `DailyRoutineRunner._navigate_between_phases(target_nodes: set[str], *, max_steps: int = 12) -> bool` replacing blind `_return_to_hub()` logic (retaining `_return_to_hub` alias if any existing test calls it directly).

- [ ] **Step 1: Write failing tests in `tests/test_daily.py`, `tests/test_simulation.py`, `tests/test_exercises.py`, `tests/test_runner.py`**

Add tests:
- `test_daily_routine_routes_from_sim_defeat_to_exercises_via_nav_graph` (in `tests/test_daily.py`): Phase 2 finishes leaving screen on `ResultDefeat` (or `SimulateStageSelection`); verifies `DailyRoutineRunner` routes cleanly along graph edges (`HomeButton` -> `QuestTop` -> `SchoolTacticalExercise`) into Phase 3!
- `test_daily_routine_aborts_on_blocked_active_run_and_preserves_headless_mocks` (in `tests/test_daily.py`): when between-phase screen is `Combat` (`BLOCKED_IN_ACTIVE_RUN`), `DailyRoutineRunner` aborts remaining phases cleanly (`cancelled=True`) without clicking; existing headless `FakeWindowController([])` orchestration test continues to pass.
- `test_simulation_runner_routes_from_maze_lobby_and_refuses_mid_maze` (in `tests/test_simulation.py`): starting `SimulationRunner` while on `MazeTop` navigates via graph toward `Simulate` instead of stalling, while starting mid-maze (`MazeRouteSelection`) stops immediately with `BLOCKED_IN_ACTIVE_RUN` and zero clicks.
- `test_exercises_runner_routes_from_sim_stage` (in `tests/test_exercises.py`): starting `ExercisesRunner` while on `SimulateStageSelection` clicks `Back` / routes via `ScreenNavigator` toward `SchoolTacticalExercise`.

- [ ] **Step 2: Run new tests to verify they fail**

Run: `pytest tests/test_daily.py::test_daily_routine_routes_from_sim_defeat_to_exercises_via_nav_graph tests/test_daily.py::test_daily_routine_aborts_on_blocked_active_run_and_preserves_headless_mocks tests/test_simulation.py::test_simulation_runner_routes_from_maze_lobby_and_refuses_mid_maze tests/test_exercises.py::test_exercises_runner_routes_from_sim_stage -v`
Expected: FAIL.

- [ ] **Step 3: Wire `ScreenNavigator` into `DailyRoutineRunner` and all four sub-runners**

- Instantiate `self._nav_graph = NavigationGraph.load_default()` and `self._navigator = ScreenNavigator(self._nav_graph, self.input_ctrl, self.logger)` in each runner.
- In `DailyRoutineRunner`:
  - Route between phases with `self._navigate_between_phases(target_nodes)` (using `resolve_location` + `self._navigator.step_toward`).
  - If `window_ctrl.find_window()` is `None` and no bridge state is available (headless mock tests), return cleanly without aborting; if `NavStatus.BLOCKED_IN_ACTIVE_RUN`, `NavStatus.STUCK`, or `NavStatus.UNREACHABLE` occurs on a live screen, log diagnostics and abort remaining daily phases cleanly.
- In `ExtracurricularRunner`, `SimulationRunner`, `ExercisesRunner`, and `MazeRunner`:
  - Define `ENTRY_NODES`.
  - When `obs.state == ScreenState.OUTSIDE_MAZE` or `handler is None` (another mode's recognized node), delegate to `self._navigator.step_toward(target_nodes, location, info.hwnd, client_size)`:
    - `NavStatus.BLOCKED_IN_ACTIVE_RUN` -> log clear message, set `self.stopped = True`, return `"STOP"`.
    - `NavStatus.STEPPED` -> return action string.
    - `NavStatus.WAIT` -> return `"WAIT"`.
    - `NavStatus.STUCK` -> save stall frame, set `self.stopped = True`, return `"STOP"`.

- [ ] **Step 4: Run full test suite & live sanity verification**

- Run: `pytest -v`
  Expected: 100% of unit tests across the entire `tests/` directory PASS (0 failures).
- Verify live bridge ego-graph query against the running game:
  Run: `python -c "from muvluv_assist.nav import NavigationGraph; g = NavigationGraph.load_default(); print(len(g.nodes), len(g.edges)); print(g.ego_graph('QuestTop', radius=1).to_mermaid())"`
  Expected: Prints discovered node/edge counts and valid Mermaid ego-graph around `QuestTop`.

- [ ] **Step 5: Commit**

```powershell
git add src/muvluv_assist/daily/runner.py src/muvluv_assist/activities/runner.py src/muvluv_assist/simulation/runner.py src/muvluv_assist/exercises/runner.py src/muvluv_assist/maze/runner.py tests/test_daily.py tests/test_activities.py tests/test_simulation.py tests/test_exercises.py tests/test_runner.py
git commit -m "feat(nav): unify DailyRoutineRunner and sub-runners onto ScreenNavigator"
```
