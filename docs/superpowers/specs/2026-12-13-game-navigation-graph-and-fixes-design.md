# Full-Game UI Navigation Graph, Ego-Graph Router & Daily/UI Bug Fixes — Design Document

**Date:** 2026-12-13  
**Target:** `bridge_plugin/`, `src/muvluv_assist/nav/` (new), `src/muvluv_assist/data/ui_graph_map.json` (new), `scripts/discover_ui_graph.py` (new), `src/muvluv_assist/maze/ui_graph.py`, `src/muvluv_assist/maze/states.py`, `src/muvluv_assist/daily/`, `src/muvluv_assist/simulation/`, `src/muvluv_assist/exercises/`, `src/muvluv_assist/activities/`, `src/muvluv_assist/maze/runner.py`, `src/muvluv_assist/ui/`, `tests/`  
**Status:** Design Specification (pre-implementation; awaiting user approval)

---

## 1. Intent & Why

User feedback from live Daily Routine, Battle Simulation, Exercises, and Desktop UI usage surfaced two coupled problems:

1. **Fragmented, screen-blind automation (`Daily Routine` & sub-runners):**
   - Despite its filename, `src/muvluv_assist/maze/ui_graph.py` is a flat 466-line `if/elif` classifier with **no edges and no pathfinder**.
   - Every outer screen (`Home`, `QuestTop`, `MazeTopWindow`, `Shop`, `Students`, `Episodes`, `Settings`, etc.) is collapsed into a single `ScreenState.OUTSIDE_MAZE` bucket.
   - Each runner (`ExtracurricularRunner`, `SimulationRunner`, `ExercisesRunner`, `MazeRunner`) hardcodes its own ad-hoc entry clicks and stalls for 60 seconds if invoked from another feature's screen. `DailyRoutineRunner._return_to_hub()` blindly clicks close/back buttons hoping to land on `OUTSIDE_MAZE`.
   - Incomplete migration between Direct Bridge (`/ui`, `/state`) and OCR causes background Unity canvases to leak into state classification whenever overlays (`ResultNavigation`, `FINISH`, `DEFEAT`, modals) sit on top.

2. **Four concrete bugs confirmed in logs and code:**
   - **Dark dropdown with dark text (`ui/theme.py`, `ui/app.py`):** Under Windows 11 Dark Mode, `QApplication` inherits Qt6's dark `windows11` palette and `MainWindow.setStyleSheet(...)` does not style top-level popup containers (`QComboBoxPrivateContainer`, `QCompleter` popup `QListView`) or set explicit item text color, rendering `#122638` dark text on a dark popup background.
   - **Simulation Defeat undetected → infinite `SKIP` loop (`ui_graph.py`, `simulation/runner.py`):** In `logs/status.log` (`2026-12-11 18:55:24–18:58:23`, Sim #21 Stage 125), `ResultNavigation` uses `ReplayButton` (not `NextButton`) on Defeat. `ui_graph.py` only checked `"next" in mapped`, fell through to `COMBAT` (`"skip" in mapped`), and looped `[UI] Combat -> clicking SKIP` endlessly because `COMBAT` is exempt from `_same_action_count` stuck detection.
   - **Simulation sits on Defeat screen after retry wall (`simulation/runner.py`):** When the final tower (`all_attributes`) exceeds `max_defeat_retries`, `_handle_defeat()` sets `self.stopped = True` without clicking `HomeButton` (`result_home`), stranding the game on the Defeat screen and breaking subsequent Daily Routine handoffs.
   - **Exercises `FINISH` screen stuck loop (`ui_graph.py`, `exercises/runner.py`, `states.py`):** In `logs/status.log` (`2026-12-07 05:58:59–05:59:22`) and stall frame `20261207_055922_200634_exercises_stuck_exercises.png`, Exercises (`BattleArguments.BattleTypes.ScoreAttack`) ends on a **`FINISH`** screen rather than `VICTORY`/`DEFEAT`. Because `ui_graph.py` checked `ctx.has_exercises_ui` *before* `ctx.has_result_nav`, it misclassified `FINISH` as `EXERCISES` and clicked `Ready` 25× until hitting the stuck limit.

**Goal:** Build an authoritative, full-game **UI Location Graph & Ego-Graph Navigator** backed by the game's own `GameNavigator` stack and a safety-guarded live discovery crawl over the live bridge (`http://127.0.0.1:8766`), unify Daily Routine and all runners onto it, and fix all four confirmed bugs cleanly so future screen/flow bugs become trivial to spot and resolve.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
1. **Authoritative Screen Identity from Unity `GameNavigator`:** Upgrade `MuvLuvBridge.dll` (`bridge_plugin/Plugin.cs`) to expose `GameNavigator.uiStack`, `GameNavigator.windowStack`, `GameNavigator.operationInProcess`, and `ResultBackground` `battle_type` + `ResultNavigation` button flags in `/state` and `/ui`.
2. **Full-Game Live Discovery Map (`ui_graph_map.json`):** Build, deploy (`D:\Games and Apps\MuvLuvGGX\BepInEx\plugins\MuvLuvBridge.dll`, with one quick game restart checkpoint to load the new DLL), and run a safety-guarded live crawler against `http://127.0.0.1:8766` (with user permission) to visit every reachable game location (`Start`, `Home`, `QuestTop`, `MainQuest`, `Simulate`, `SimulateStageSelection`, `SchoolTacticalExercise`, `VolunteerWindow`, `IdleActivityWindow`, `MazeTopWindow`, `MazeTop`, `Shop`, `Students`, `Episodes`, `Items`, `Recruit`, `Missions`, `PresentBox`, `Settings`/`Menu`, etc.), recording every node (`key`, `scene`, `window_stack`, canonical buttons) and every verified directed edge (`from_node --[button_role/path]--> to_node`) into `src/muvluv_assist/data/ui_graph_map.json`.
3. **True Directed Graph + Ego-Graph Queries + Shared BFS Navigator (`src/muvluv_assist/nav/`):**
   - Nodes represent distinct game locations and modal layers via fine-grained `node_id` strings (`Home`, `QuestTop`, `MazeTopWindow`, `ShopTop`, `SystemSettingWindow`, `ResultVictory`, `ResultDefeat`, `ResultFinish`, etc.), while `ScreenState` stays backward-compatible (`OUTSIDE_MAZE` for outer screens, `SHOP` strictly for in-maze Transmission Shop, `VICTORY` for Victory/Finish).
   - Directed edges map `(from_node, to_node)` via identified button selectors (Unity hierarchy path + semantic role + canonical coordinate fallback + edge cost/safety tag).
   - **Ego-Graph API:** Given any focal node (e.g., `QuestTop`, `Home`, `MazeTop`, `SystemSettingWindow`), return its 1-hop / k-hop neighborhood (incoming edges, outgoing edges, shortest paths to/from focal hub) for runtime routing, debugging, and inspection.
   - **Shared `ScreenNavigator`:** Given current live observation and a target node (e.g., `Simulate`, `SchoolTacticalExercise`, `MazeTop`, `Home`, `QuestTop`), compute the shortest safe path, unwind unexpected modals (`windowStack`) deterministically, respect `operationInProcess` transitions, and verify arrival.
4. **Unified Daily Routine & Runner Flow:** Replace `DailyRoutineRunner._return_to_hub()` and per-runner ad-hoc outer-menu navigation with `ScreenNavigator` so every phase transitions directly along shortest graph paths regardless of where the user starts the bot.
5. **Fix All Four Confirmed Bugs & Align OCR Fallback:**
   - Fix dropdown dark-on-dark rendering across all `QComboBox` and `QCompleter` popups under Windows 11 Dark Mode.
   - Fix Simulation Defeat detection (`ReplayButton` + `ResultNavigation` priority), cap repeated combat `SKIP` clicks, and exit Defeat to `HomeButton` cleanly when `max_defeat_retries` is hit (matching `ExercisesRunner` and normalizing retry-count semantics across both runners).
   - Fix Exercises `FINISH` (`ScoreAttack`) result classification in both Direct Bridge and OCR (`states.py`) so Exercises clicks `Next` / exits cleanly instead of looping `Ready`.
   - Ensure OCR fallback maps into the same screen-node taxonomy (`node_id`) when Bridge is unavailable.

### Non-Goals
- Automating gameplay inside newly mapped non-daily features (`Shop` purchasing, `Recruit`/gacha pulls, `Episodes` reading, `Students` upgrading, `PvP/Grandprix`). Those screens are **mapped as graph nodes & safe navigation edges**, not automated for spending or combat.
- Replacing in-battle or intra-maze decision logic (relic scoring, route solver, tune-up store logic) — only their outer navigation, result-screen handling, and shared screen-state layer change.
- Requiring users to run the live crawler at runtime; the shipped app loads the bundled `src/muvluv_assist/data/ui_graph_map.json` (and PyInstaller bundles it via `find_resource`).

### Anti-Goals
- Clicking any destructive or irreversible action during live discovery (spending gems/tickets/currency, pulling gacha, buying shop items, retiring/forfeiting runs, clearing cache, logging out, deleting account, changing language/server).
- Breaking `tests/` contracts or removing OCR fallback for users running without `MuvLuvBridge.dll`.
- Guessing screen identity from fragile lower-layer button substrings when `GameNavigator.uiStack` / `windowStack` already gives the exact top controller key.

---

## 3. Constraints

- **Live Game Environment:** Running game is at `D:\Games and Apps\MuvLuvGGX\muv_luv_girlsgardenx_cl.exe` (`1920x1013`), BepInEx interop includes `UiComponentSystem.dll` (`Assets.UiComponentSystem.Runtime.GameNavigator` & `NavigationDescription`), `Battle.dll`, `GameUi.dll`. Rebuilding `MuvLuvBridge.dll` requires a single game restart to load the updated DLL before running the live discovery crawl.
- **Safety Gate on Live Crawl:** Every button clicked by the discovery script must pass a strict denylist (no confirm/buy/purchase/exchange/pull/recruit/summon/draw/retire/give up/reset/delete/clear cache/logout/sign out/skip with gem/use item) and only explore read-only navigation transitions, backing out cleanly via `Back`/`Close`/`Home` after each screen snapshot.
- **PyInstaller & Path Resolution:** `ui_graph_map.json` must be discoverable in both source and frozen `.exe` builds via `muvluv_assist.paths.find_resource(...)` and included in `MuvLuvAssist.spec`.
- **Backward Compatibility & `ScreenState` Granularity *(Our Call)*:** Keep the existing `ScreenState` enum members **unchanged** (`OUTSIDE_MAZE` stays the coarse enum for outer screens, `SHOP` remains exclusively the in-maze Transmission Shop, and `VICTORY` covers both `ResultVictory` and Exercises `ResultFinish`) so all ~60 existing unit-test assertions remain intact. Carry fine-grained graph identity exclusively in a new `node_id: str | None` field on `UiNodeMatch`, `ScreenObservation`, and `ResolvedLocation` (alongside `nav_stack`, `window_stack`, `in_transition`, `battle_type`). All graph routing and ego-graph queries operate strictly on `node_id`.
- **Phased Live Execution Checkpoint:** Implementation runs in strict order so live discovery captures real runtime `GameNavigator` keys:
  1. Build & deploy upgraded `MuvLuvBridge.dll` to `D:\Games and Apps\MuvLuvGGX\BepInEx\plugins\`.
  2. Interactive checkpoint: restart the game once so BepInEx loads the updated DLL (and verify `/state` returns populated `nav.ui_stack` / `nav.window_stack`).
  3. Run `scripts/discover_ui_graph.py --dry-run` to inspect planned safe clicks, then run the live crawl to capture `src/muvluv_assist/data/ui_graph_map.json` and merge the verified combat/result/maze subgraph.
  4. Finalize `NavigationGraph` / `ScreenNavigator`, wire `DailyRoutineRunner` + all sub-runners, apply all 4 bug fixes, and run full test + live verification.
- **Windows PowerShell & Qt6:** Desktop UI runs on PySide6 (Qt 6) on Windows 10/11 (often with OS Dark Mode active).

---

## 4. Approaches Considered

| Approach | Summary | Trade-Offs | Outcome |
|---|---|---|---|
| **1 — Bridge `GameNavigator` + Live Discovery Graph + Shared Navigator** *(Chosen)* | Expose `GameNavigator.uiStack`, `windowStack`, `operationInProcess`, and `ResultBackground` `battle_type` in `Plugin.cs`; crawl the live game safely to build `ui_graph_map.json`; build `NavigationGraph` + Ego-Graph + `ScreenNavigator`; wire Daily Routine & all runners; fix all 4 bugs. | Requires one `MuvLuvBridge.dll` rebuild + game restart before live discovery. Delivers 100% deterministic top-screen & modal-stack identity immune to background-canvas bleed. | **Selected** by user. |
| **2 — Python-Only Button-Signature Graph** | Keep `MuvLuvBridge.dll` untouched; crawl live `/ui` and fingerprint screens from button hierarchy + canvas sorting order. | Zero C# rebuild or restart, but still infers top screen heuristically — vulnerable to background buttons leaking through overlays. | Rejected. |
| **3 — Static Seed from `dump.cs` + Targeted Live Verification** | Extract controller keys statically from `dump.cs`, only visit active daily screens live. | Minimal clicking, but leaves non-daily screens without verified live button paths/edges. | Rejected. |

---

## 5. Architecture & Detailed Design

### 5.1 Bridge Upgrade (`bridge_plugin/Plugin.cs` & `bridge_plugin/MuvLuvBridge.csproj`)

1. **`GameNavigator` Introspection (via `UiComponentSystem.dll` reflection / reference):**
   - Read static fields on `Assets.UiComponentSystem.Runtime.GameNavigator`:
     - `uiStack`: flatten to ordered list of `{ type, key, scene }` (bottom → top; top element is the active primary screen).
     - `windowStack`: flatten to ordered list of `{ type, key }` (bottom → top; top element is the active modal/overlay window if non-empty).
     - `operationInProcess`: boolean indicating whether a screen/window transition is actively running.
   - Expose these in **both** `GET /state` and `GET /ui` as:
     ```json
     "nav": {
       "in_transition": false,
       "active_node": "QuestTop",
       "active_window": null,
       "ui_stack": [{"type": "Scene", "key": "Home"}, {"type": "Component", "key": "QuestTop"}],
       "window_stack": []
     }
     ```
     Where `active_node` is top of `window_stack` if non-empty else top of `ui_stack` (or `active_screen` scene name on `Start`/`Battle`).
   - Fail-safe: wrap all `GameNavigator` reads in `try/catch` so if a game update renames a private field, `/state` and `/ui` still return `"nav": null` and degrade gracefully to button/canvas classification.

2. **Battle Result Enrichment (`BattlePatches`):**
   - Update `ResultBackgroundShowPostfix` to capture both `BattleOutcome __0` (`"Victory"` / `"Defeat"`) and `BattleArguments.BattleTypes __1` (`"Default"` / `"ScoreAttack"` / `"Maze"` / `"MazeWithoutResult"` / `"Versus"`).
   - Store `Plugin.LastBattleType` (cleared alongside `Plugin.LastBattleOutcome` in `BattleCapturePostfix` / `HudInitPostfix`) and expose `last_battle_type` in `GET /state`.
   - In `ReadUiJson()`, also flag whether an active `ResultNavigation` component exists on screen and include `canvas_order` (root `Canvas.sortingOrder`) per button so Python always knows which buttons belong to the topmost canvas layer!

### 5.2 Full-Game Live Discovery Crawler (`scripts/discover_ui_graph.py`) & Map Schema (`src/muvluv_assist/data/ui_graph_map.json`)

1. **Map Data Schema (`ui_graph_map.json`):**
   ```json
   {
     "schema_version": 1,
     "captured_at": "2026-12-13T...",
     "screen_size": [1920, 1013],
     "nodes": {
       "QuestTop": {
         "node_id": "QuestTop",
         "screen_state": "OUTSIDE_MAZE",
         "kind": "screen",
         "nav_key": "QuestTop",
         "scene": "Home",
         "signature_paths": ["QuestTop/Container/Simulate", "QuestTop/Container/Maze"],
         "buttons": [
           {"role": "simulate_battle", "name": "Simulate", "path": "QuestTop/Container/Simulate", "text": "", "x": 1477, "y": 420}
         ]
       }
     },
     "edges": [
       {
         "from": "QuestTop",
         "to": "Simulate",
         "role": "simulate_battle",
         "button_path": "QuestTop/Container/Simulate",
         "fallback_xy": [1477, 420],
         "cost": 1,
         "kind": "forward"
       }
     ]
   }
   ```
   - `kind` on nodes: `"screen"` | `"window"` (modal overlay) | `"battle"` | `"result"` | `"title"`.
   - `kind` on edges: `"tab"` (global footer/header jump), `"forward"`, `"back"`, `"close_modal"`, `"result_exit"`.
   - **Global/Persistent Navigation Edges:** Buttons on the persistent footer/header (`HomeButton`, `QuestButton`, `Students`, `Episodes`, `Items`, `Shop`, `Recruit`, `BackButton`, `MenuButton`) are recorded explicitly per node where they are active, plus a shared persistent-bar template so BFS knows one-hop tab jumps from any hub screen.

2. **Safety-Guarded Live Crawler (`scripts/discover_ui_graph.py`):**
   - Connects to `http://127.0.0.1:8766` (`/state`, `/ui`, `/click_button`).
   - Operates in **bounded BFS exploration** starting from `Start` → `Home` (dismissing login/announcement popups safely along the way):
     - At each new node (`nav.active_node`), waits for `nav.in_transition == false`, records all interactable buttons (with `path`, `name`, `text`, `x`, `y`, `canvas_order`), and saves the node.
     - Filters candidate buttons through a **strict safety gate**:
       - **Denylist (hard block, case-insensitive on `name`, `path`, `text`):** `buy`, `purchase`, `exchange`, `recruit`, `gacha`, `summon`, `draw`, `pull`, `pay`, `gem`, `crystal`, `diamond`, `spend`, `consume`, `use`, `retire`, `give up`, `forfeit`, `delete`, `clear`, `cache`, `logout`, `sign out`, `withdraw`, `deploy`, `explore`, `sortie`, `start battle`, `skip`, `collect`, `do all`, `receive`, `claim`, `upgrade`, `enhance`, `limit break`, `sell`, `dismantle`, `webview`, `erolabs`, `link`, `twitter`, `discord`, `support`, `contact`, `privacy`, `terms`.
       - **Safe navigation exploration:** Only clicks tabs, mode entry cards, sub-screen headers, info/menu/settings buttons, and back/close controls; immediately records `(before_node -> after_node)` edge; backs out (`BackButton` / `Close` / `DialogCloseButton` / `HomeButton`) to restore state before trying the next sibling button.
     - Supports `--dry-run` (logs planned clicks without sending `/click_button`), `--max-steps`, and `--merge` (updates `ui_graph_map.json` incrementally without losing manually verified combat/result/maze edges that require entering battle).
   - **Combat / Result / In-Maze Subgraph:** Nodes that occur inside combat or maze runs (`COMBAT`, `VICTORY`, `DEFEAT`, `FINISH`, `SELECT_RELIC`, `SELECT_ROUTE`, `EVENT`, `REST`, `SHOP`, `TUNE_UP`, `SEARCH_RESULTS`) are merged into the same `ui_graph_map.json` with their verified `ResultNavigation` (`NextButton`, `ReplayButton`, `HomeButton`) and maze button edges, so the graph covers 100% of both menus and gameplay loops.

### 5.3 Navigation Graph, Ego-Graph & Shared `ScreenNavigator` (`src/muvluv_assist/nav/`)

Create a dedicated, cleanly tested package `src/muvluv_assist/nav/`:

1. **`graph.py` — `NavigationGraph` & `EgoGraph`:**
   - Loads `ui_graph_map.json` via `find_resource("src/muvluv_assist/data/ui_graph_map.json")` (or packaged data path).
   - **Core Graph Queries:**
     - `shortest_path(src: str, dst: str, *, allowed_kinds: set[str] | None = None) -> list[NavEdge] | None` — weighted BFS/Dijkstra over directed edges (preferring lower-cost direct footer tab jumps and `close_modal` edges over multi-hop backtracks).
     - `ego_graph(focal_node: str, *, radius: int = 1) -> EgoGraph` — returns the focal node, incoming edges (`predecessors`), outgoing edges (`successors`), induced subgraph within `radius` hops, and shortest-path distance table to/from the focal point. Supports exporting Mermaid/text summaries for diagnostics and debugging.
     - `resolve_node(ui_payload, state_payload, ocr_obs=None) -> ResolvedLocation` — authoritative resolution priority:
       1. `nav.in_transition == True` → `TRANSITION`
       2. `ResultNavigation` active on top (from `ui_payload` buttons/flags + `last_battle_outcome` + `last_battle_type`):
          - `last_battle_type == "ScoreAttack"` (or `FINISH` OCR) → `RESULT_FINISH` (`ScreenState.VICTORY` / Exercises finish handler)
          - `ReplayButton` active or `last_battle_outcome == "Defeat"` → `RESULT_DEFEAT` (`ScreenState.DEFEAT`)
          - `NextButton` active or `last_battle_outcome == "Victory"` → `RESULT_VICTORY` (`ScreenState.VICTORY`)
       3. `nav.active_window` (top of `GameNavigator.windowStack`) mapped to its exact graph node (e.g., `VolunteerWindow`, `VolunteerBulkActivityWindow`, `IdleActivityWindow`, `AutoPartyWindow`, `MazeTopWindow`, `RewardModalWindow`, `SystemSettingWindow`, or generic `MODAL_UNKNOWN` with dismiss edge).
       4. `nav.active_node` (top of `GameNavigator.uiStack`) mapped to its exact graph node (e.g., `Home`, `QuestTop`, `Simulate`, `SimulateStageSelection`, `SchoolTacticalExercise`, `MazeTop`, `QuestPreparation`, `MainQuest`, etc.).
       5. Fallback (when Bridge `nav` is absent or Bridge is off): button-signature match against `ui_graph_map.json` filtered by highest `canvas_order`, then `classify_screen` OCR observation mapped to canonical node IDs.

2. **`navigator.py` — `ScreenNavigator`:**
   - Single reusable navigation stepper used by `DailyRoutineRunner` and all sub-runners:
     - `step_toward(target_nodes: str | set[str], obs_location, hwnd, client_size) -> NavAction`:
       - If already in `target_nodes`: returns `ARRIVED`.
       - If `in_transition`: returns `WAIT`.
       - **Active Mid-Run Safety Barrier *(Our Call)*:** If `current_node` is an active mid-run gameplay node (`Combat`, `MazeRelicSelection`, `MazeRouteSelection`, `MazeEvent`, `MazeRest`, `MazeShop`, `MazeTuneUp`, `MazeSearchResults`) and is NOT in `target_nodes`: refuse cross-mode routing and return `BLOCKED_IN_ACTIVE_RUN` (stopping cleanly with a clear status message rather than clicking `back`/`home_tab` or risking forfeiting an active combat/maze run). By contrast, post-battle result nodes (`ResultVictory`, `ResultDefeat`, `ResultFinish`) **do** have explicit `result_exit` edges (`HomeButton` / `NextButton`) and are cleanly routable.
       - If an unexpected blocking modal (`window_stack` top is not the target and not on the path to target, e.g., `RewardModalWindow`, login announcement, achievement popup): clicks the modal's `close_modal` edge (`popup_close` / `close_x` / `OK` / `Close`).
       - Otherwise queries `graph.shortest_path(current_node, nearest_target)` and clicks the first edge's live Unity button (`click_button(edge.button_path, live_xy, client_size)` with coordinate fallback `edge.fallback_xy`).
     - Built-in loop/stuck guard: tracks consecutive identical edge clicks; if an edge fails to advance the node after N attempts (e.g., blocked by an unmapped overlay), falls back to unwinding via `back`/`home_tab` (never from active-run barrier nodes) or stops cleanly with a diagnostic stall frame showing `{current_node, target_nodes, ui_stack, window_stack, attempted_edge}`.

3. **Unifying `DailyRoutineRunner` & Sub-Runners *(Our Call on Ownership & Failure Policy)*:**
   - **Ownership:** Keep `ExtracurricularRunner` as the single Phase 1 invocation inside `DailyRoutineRunner` (preserving existing 4-phase orchestration and `test_daily.py` contracts). Each sub-runner (`ExtracurricularRunner`, `SimulationRunner`, `ExercisesRunner`, `MazeRunner`) owns entry navigation into its `ENTRY_NODES` via `ScreenNavigator.step_toward(...)`:
     - `ExtracurricularRunner`: routes `-> VolunteerWindow` (when extracurricular enabled), then `-> IdleActivityWindow` (when idle mining enabled).
     - `SimulationRunner`: routes `-> Simulate` (`SIM_HUB`) or `SimulateStageSelection` (`SIM_STAGE`).
     - `ExercisesRunner`: routes `-> SchoolTacticalExercise` (`EXERCISES`).
     - `MazeRunner`: routes `-> MazeTop` (`LOBBY`).
   - **Between-Phase Handoff in `DailyRoutineRunner`:** Replace `_return_to_hub()`'s blind button clicking with `ScreenNavigator.navigate_to(next_phase_entry_nodes)` (bounded steps, starting from whatever screen the previous phase ended on — including `ResultDefeat`, `ResultVictory`, `ResultFinish`, `IdleActivityWindow`, `SimulateStageSelection`, or `SchoolTacticalExercise` — routing along the shortest graph path directly into the next phase).
   - **Failure Policy *(Our Call)*:**
     - Normal phase completion (including 0 attempts left, already completed activities, or Simulation hitting `max_defeat_retries` and exiting to Home) **continues** to the next enabled phase.
     - An unrecoverable **navigation failure** (`BLOCKED_IN_ACTIVE_RUN`, stall timeout, or max navigation steps exceeded between phases) **aborts** the remaining Daily Routine cleanly with a diagnostic log + stall frame rather than attempting subsequent phases from an unknown/blocked screen.
   - **Standalone Sub-Runners:** When any standalone runner observes a recognized game node outside its own active states (e.g., user starts Simulation while standing on `MazeTop`, `SchoolTacticalExercise`, `Home`, `ShopTop`, or `SystemSettingWindow`), instead of stalling for 60 seconds (`handler is None`), it delegates directly to `ScreenNavigator.step_toward(self.ENTRY_NODES, ...)` (respecting `BLOCKED_IN_ACTIVE_RUN` if currently mid-combat or mid-maze).

### 5.4 Fixes for All Four Confirmed Bugs

1. **Bug 1 — Dark Dropdown Menu + Dark Font (`src/muvluv_assist/ui/theme.py`, `src/muvluv_assist/ui/app.py`):**
   - In `launch_ui()` (and `apply_app_theme(app)` helper in `theme.py`), set `app.setStyle("Fusion")` (or force an explicit light `QPalette` with `#eef8fd` `Base`/`Window` and `#122638` `Text`/`WindowText`) so Windows 11 Dark Mode never overrides Qt popup surfaces.
   - Apply `build_app_qss(...)` at the `QApplication` level (or on both `app` and `MainWindow`, plus explicit popup styling) and add explicit QSS rules in `theme.py`:
     - `QComboBox QAbstractItemView` AND `QListView` (covers `QCompleter.popup()` on `relic_search_combo`): explicit `background-color: #eef8fd; color: #122638; border: 1px solid #7fc3e2; selection-background-color: #bce8f7; selection-color: #0e2438; outline: none;`
     - `QComboBox QAbstractItemView::item` / `::item:hover` / `::item:selected`: explicit light background and dark `#122638` text.
     - `QComboBoxPrivateContainer` / `QFrame` popup frame: `background-color: #eef8fd; border: 1px solid #7fc3e2;`.
   - Add a unit test in `tests/test_ui.py` verifying QSS contains explicit foreground `color` and light `background-color` on `QComboBox QAbstractItemView` and `QListView`, and that `apply_app_theme` sets a light palette with high-contrast text on `Base`/`Window`.

2. **Bug 2 — Simulation Defeat Detection, Infinite `SKIP` Loop & Sitting on Defeat Screen (`ui_graph.py`, `simulation/runner.py`, `exercises/runner.py`):**
   - **Map `ReplayButton` in `ui_graph.py`:** Recognize `result navigation/replay button` (and `name == "replay button"` / `txt == "retry"`) as button role `"result_retry"` (`button_paths["result_retry"]`).
   - **Prioritize Result Screen above `COMBAT` and above background screens:** Whenever `ctx.has_result_nav` is true (with `"next"`, `"result_retry"`, or `"result_home"` present) OR `last_battle_outcome` is set alongside `ResultNavigation`:
     - If `last_battle_type == "ScoreAttack"` → `RESULT_FINISH` (Exercises).
     - Else if `"result_retry" in mapped` or `last_battle_outcome == "Defeat"` → `ScreenState.DEFEAT`.
     - Else if `"next" in mapped` or `last_battle_outcome == "Victory"` → `ScreenState.VICTORY`.
     - Never let lower-layer `Skip Button` or `SchoolTacticalExercise` buttons hijack an active `ResultNavigation` overlay!
   - **Combat SKIP loop guard:** Add a bounded retry cap / timeout for repeated `[UI] Combat -> clicking SKIP` when `in_battle` is false or `last_battle_outcome` is already set, AND don't blindly zero `_same_action_count` when clicking `SKIP` repeatedly without battle progress (allow normal combat waiting, but trip stuck protection if `SKIP` is clicked e.g. 20× consecutively without leaving `COMBAT`).
   - **Simulation `_handle_defeat()` fixes:**
     - Click `"result_retry"` (fallback `_NEXT_CTA_PT`) when retrying, instead of `"next"`.
     - When `max_defeat_retries` is exhausted on the final tower (or single tower), **click `"result_home"`** (fallback `(140, 935)` / `_RESULT_HOME_PT`) to exit the Defeat screen cleanly before setting `self.stopped = True` (matching `ExercisesRunner._handle_defeat`).
     - Verify retry-count semantics across both `SimulationRunner` and `ExercisesRunner`: with `max_defeat_retries = 1`, 1st defeat retries once (`1/1`), 2nd defeat immediately exits Home and stops cleanly (no extra attempt!). Currently both do 1 retry on 1st defeat and stop on 2nd defeat, except `SimulationRunner` incremented before checking `>` while `ExercisesRunner` checked `>=` before incrementing — unify both to the exact same clean logic and test `max_defeat_retries = 0, 1, 2`.

3. **Bug 3 — Exercises `FINISH` Screen Loop (`ui_graph.py`, `states.py`, `exercises/runner.py`):**
   - In `resolve_ui_graph` & `NavigationGraph.resolve_node`: check `ResultNavigation` (`has_result_nav`) **before** `has_exercises_ui`, `sim_tower_*`, `sim_ready`, and `skip`.
   - In `states.py` (OCR fallback): recognize the `FINISH` banner (`_VICTORY_RE` / `_FINISH_RE` + `"battle report"` / `"total dmg"` + pink bottom-right `Next` CTA) as a finished battle result (`ScreenState.VICTORY` or `RESULT_FINISH`) so OCR fallback also clicks `Next` cleanly instead of misclassifying as `EXERCISES` or `UNKNOWN`.
   - In `ExercisesRunner`: handle `FINISH` (`VICTORY`) cleanly by clicking `Next` (counting the completed run), and when `attempts_left <= 0` after finishing, cleanly stop (and if invoked inside `DailyRoutineRunner`, `ScreenNavigator` routes cleanly from `EXERCISES` to `MAZE_LOBBY` or next phase).

4. **Bug 4 — OCR / Bridge Migration Alignment (`states.py`, `ui_graph.py`, runners):**
   - Whenever Bridge `/ui` + `/state` returns `nav` (with `ui_stack` / `window_stack`), Bridge is the **single source of truth** for screen identity — OCR is never run to override an authoritative `GameNavigator` node.
   - When Bridge is unavailable (`ocr` mode or disconnected), `classify_screen` maps its `ScreenObservation` to the exact same canonical node IDs (`Home`, `QuestTop`, `Simulate`, `SimulateStageSelection`, `SchoolTacticalExercise`, `MazeTop`, `ResultVictory`, `ResultDefeat`, `ResultFinish`, etc.) so `ScreenNavigator` works identically in both Bridge and OCR modes.

---

## 6. Decisions Left to the Builder

- Exact internal dataclass/type names inside `src/muvluv_assist/nav/` (`NavNode`, `NavEdge`, `EgoGraph`, `NavigationGraph`, `ScreenNavigator`).
- Exact reflection vs direct interop DLL reference implementation in `bridge_plugin/Plugin.cs` for reading `GameNavigator.uiStack`, `windowStack`, and `operationInProcess` (both work with `D:\Games and Apps\MuvLuvGGX\BepInEx\interop\UiComponentSystem.dll`; reflection with safe fallback is preferred if `GameDir` varies on CI).
- Exact `canvas_order` tie-breaking threshold and button-path matching regexes in `ui_graph_map.json`.
- Test fixture structure in `tests/test_nav_graph.py`, `tests/test_daily.py`, `tests/test_simulation.py`, `tests/test_exercises.py`, and `tests/test_ui.py`.
- Whether to bump `__version__` after all phases pass verification.
