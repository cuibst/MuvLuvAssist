# Main Quest Feature Design (Approach B)

**Date:** 2026-12-14
**Status:** Draft (pending user approval)
**Scope:** Direct Bridge (`MuvLuvBridge.dll`), UI Navigation Graph (`ui_graph_map.json`, `maze/ui_graph.py`), Config (`config.py`), Main Quest FSM Runner (`main_quest/runner.py`), Daily Routine integration (`daily/runner.py`), Desktop UI (`Main Quest` tab + reusable `(?)` hover tooltip badges in `ui/app.py` & `ui/theme.py`), and regression tests.

---

## 1. Intent & Why

Main Quest is the core campaign progression mode in *Muv-Luv Girls Garden X* (Normal and Hard difficulties). The desktop app already reserves a `"Main Quest"` tab in the sidebar, and the live UI graph already captured the `MainQuest` node, but:
1. The navigation graph is missing the `QuestTop -> MainQuest` forward edge and has a stale `MainQuest --back--> Home` edge instead of `MainQuest --back--> QuestTop`.
2. Main Quest stages alternate between **battle nodes** (`"Start Quest"` -> `GameUi/QuestPreparation`), **scenario nodes** (`"Play Scenario"` -> `GameUi/Scenario` with dialogue choices and post-scenario `RewardModalWindow`), and occasional **maze-gate / locked / cleared** frontier states.
3. Without MemoryDB visibility in `MuvLuvBridge.dll`, a runner has to infer stage identity, lock conditions, and completion status purely from UI absence heuristics.

Implementing **Approach B** delivers both a complete, live-verified Python runner + Ego-Graph + Desktop UI **and** first-class MemoryDB `main_quest` telemetry in `MuvLuvBridge.dll` for long-term reliability and status-panel visibility (while still degrading gracefully when an older DLL or OCR fallback is used).

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **MemoryDB `main_quest` state (`bridge_plugin/Plugin.cs`, `GET /state`):** Expose live Normal (`LocationTypes.Normal = 1`) and Hard (`LocationTypes.Hard = 2`) progression from `IMemoryDB` (`LocationsMaster`, `Locations`, `LocationNodesMaster`), including cleared sequence, next frontier node name/sequence/kind (`battle`, `scenario`, `maze_gate`, `none`), open/lock flags, and `playable` boolean.
- **Complete Ego-Graph & Scoped Button Roles (`ui_graph_map.json`, `maze/ui_graph.py`):**
  - Add `QuestTop -> MainQuest` (`quest_main`), fix `MainQuest -> QuestTop` (`back`), add `MainQuest -> Home` (`home_header`), add `Scenario` node (`GameUi/Scenario`), and update `MainQuest -> QuestPreparation` (`main_quest_start`).
  - Map `quest_main`, `main_quest_start`, `main_quest_difficulty`, `scenario_menu`, `scenario_skip`, and `scenario_choice` strictly scoped to their Ego-Graph neighborhoods.
  - Expose `metadata["main_quest_difficulty"]` (`"normal"` | `"hard"`) and `metadata["main_quest_action"]` (`"start_quest"` | `"play_scenario"`).
- **Main Quest FSM Runner (`src/muvluv_assist/main_quest/runner.py`):**
  - Support four progression modes: `"normal"`, `"hard"`, `"normal_then_hard"`, and `"hard_then_normal"`.
  - Automatically route from any non-active-run screen to `MainQuest` via `ScreenNavigator`, toggle difficulty cleanly, play battles (`QuestPreparation` with optional Auto Formation + `Combat` skip + `ResultVictory`/`ResultDefeat`), and play/skip Scenarios (`MenuButton` -> one-shot `SkipButton` toggle -> `ChoiceElement` clicks -> `RewardModalWindow` dismiss).
  - Switch cleanly to the next difficulty (in sequential modes) or stop cleanly when a difficulty reaches its defeat retry limit, all stages cleared, a Maze gate, or a prerequisite lock.
- **Daily Routine Optional Integration (`config.py`, `daily/runner.py`, `ui/app.py`):**
  - Add `DailyRoutineConfig.run_main_quest: bool = False` (opt-in, off by default so existing daily routines are unchanged) and display live Main Quest Normal/Hard progress in the `Main` tab's MemoryDB Status card.
- **Desktop UI Activation & Reusable `(?)` Hover Tooltips (`ui/app.py`, `ui/theme.py`):**
  - Promote `"Main Quest"` from placeholder to an active tab (`Start Main Quest`, worker mode `"main_quest"`).
  - Add a reusable `(?)` hover tooltip badge (`make_help_badge`) that immediately shows a styled temporary popup on cursor hover explaining the adjacent button/control, placed next to the `Main Quest` controls, next to the main `Start` button (with dynamic per-tab explanation), and next to the **Install / Update Bridge Plugin...** button in Settings.
- **Automated Bridge Plugin Install & Game Restart (`bridge_installer.py`, `ui/app.py`):**
  - When the user triggers **Install / Update Bridge Plugin...** in Settings:
    1. If `muv_luv_girlsgardenx_cl.exe` is currently running, terminate it and wait for exit / DLL handle release.
    2. Install BepInEx 6 automatically if missing (existing download/extract flow) and copy `MuvLuvBridge.dll` into `<game_dir>/BepInEx/plugins/`.
    3. Confirm replacement via SHA-256 byte-for-byte verification against the source DLL.
    4. If the game was running before install and replacement is confirmed, automatically relaunch the game executable detached.

### Non-Goals
- Do **not** refactor `SimulationRunner` or `ExercisesRunner` into a shared combat base class in this task (preserve their verified behavior and avoid unnecessary regression risk).
- Do **not** automate manual chapter map scrolling (`LeftArrow`/`RightArrow`) or re-farming already-cleared Main Quest stages; `MainQuestStandby` always targets the frontier progression node.
- Do **not** automate `ClearReward` bulk claiming inside `MainQuestRunner` (button remains mapped for future work).
- Do **not** directly mutate `D:\Games and Apps\MuvLuvGGX\BepInEx\plugins\MuvLuvBridge.dll`; build the updated DLL in `bridge_plugin/bin/Release/net6.0/MuvLuvBridge.dll` so the user deploys it via the existing **Install / Update Bridge Plugin...** button (or explicitly requests deployment).
- Do **not** overwrite or commit the user's personal `config.yaml` tuning.

### Anti-Goals
- **Never double-toggle Difficulty:** During the ~1.0–1.5s map swap after clicking `Change Difficulty`, `in_transition` is `false` while neither `NormalMapComponent` nor `HardMapComponent` is mounted. The runner must wait when `main_quest_difficulty` is indeterminate rather than clicking `Change Difficulty` again.
- **Never toggle Scenario Skip off on choices:** `Menu/MenuButtons/Container/SkipButton` is a persistent toggle that pauses on `UI/Choce/Container/ChoiceElement*` and resumes automatically after a choice is picked. Clicking `SkipButton` while choices are visible disables skip.
- **Never leak Scenario Skip into Battle Skip:** `Menu/MenuButtons/Container/SkipButton` must map exclusively to `scenario_skip` (never `skip`), preserving the Ego-Graph scoping invariant.
- **Never break `ScreenState` backward compatibility:** Keep existing `ScreenState` enum members intact; represent `MainQuest` and `Scenario` via canonical `node_id` (`"MainQuest"`, `"Scenario"`) with `ScreenState.OUTSIDE_MAZE`.

---

## 3. Approaches Considered

| Approach | Summary | Tradeoffs | Decision |
|---|---|---|---|
| **A — Pure Python Graph + Runner** | Graph + Ego-Graph roles + `MainQuestRunner` + UI tab + `(?)` tooltips; zero C# changes | Fast, no game restart, but no MemoryDB stage name / lock / maze-gate telemetry in `/state` or status panel | Rejected — less resilient long-term |
| **B — Approach A + Bridge MemoryDB `main_quest` Telemetry** | Everything in A, plus `bridge_plugin/Plugin.cs` exposes `main_quest` (`normal`/`hard`) from `IMemoryDB` (`LocationsMaster`, `Locations`, `LocationNodesMaster`), with full `/ui` fallback if older DLL | Complete stage/kind/lock/maze-gate visibility in `/state` and UI status card; requires building & deploying updated `MuvLuvBridge.dll` + one game restart | **Picked by user** — healthiest long-term architecture |
| **C — Shared Generic Combat Runner Refactor** | Extract shared base class from `SimulationRunner` & `ExercisesRunner` first | Reduces duplication long-term, but widens blast radius onto verified daily runners | Rejected — avoidable regression risk |

---

## 4. Detailed Architecture & Component Design

### 4.1 Direct Bridge (`bridge_plugin/Plugin.cs`)
Extend `ReadStateJson()` to populate a top-level `main_quest` object alongside `maze`, `simulation`, `extracurricular`, `mining`, and `exercises`:

- Query `db.LocationsMaster.Items` for entries with `lm.Type == LocationTypes.Normal` (`"normal"`) and `lm.Type == LocationTypes.Hard` (`"hard"`).
  - If multiple `LocationMaster` entries exist for the same `LocationTypes` (ordered by `lm.Order`), aggregate or select the active progression location (the first location whose `clearedSeq < maxSeq`, or the highest `Order` location if all are cleared; also verify live whether Normal/Hard each use a single `LocationMaster` or one per chapter).
- Look up user progress in `locByMasterId` (already constructed for `simulation`):
  - `cleared_sequence = loc != null ? loc.ClearedSequence : 0`
  - `sequence_updated_at = loc != null ? SafeIsoDate(loc.SequenceUpdatedAt) : null`
- Scan `db.LocationNodesMaster.Items` where `node.LocationMasterId == lm.Id`:
  - Track `total_nodes`, `max_sequence`, and the frontier node with the smallest `Sequence > cleared_sequence` (typically `Sequence == cleared_sequence + 1`).
  - Also index all nodes by `Id` (or scan on demand) so if `nextNode.PreviousNodeId.HasValue`, we can look up the prerequisite `prevNode` and check whether `locByMasterId[prevNode.LocationMasterId].ClearedSequence >= prevNode.Sequence` to compute `is_locked_by_previous`.
  - Compute `next_node_kind`:
    - `nextNode == null` -> `"none"`
    - `nextNode.QuestMasterId.HasValue` -> `"battle"`
    - `nextNode.EpisodeMasterId.HasValue` -> `"scenario"`
    - `nextNode.MazeMasterId.HasValue` -> `"maze_gate"`
    - otherwise -> `"unknown"`
  - Compute `is_open` against `DateTimeOffset.UtcNow`:
    - `(!OpenDate.HasValue || OpenDate.Value <= now)`
    - `&& (!UnlockDate.HasValue || UnlockDate.Value <= now)`
    - `&& (!CloseDate.HasValue || CloseDate.Value > now)`
  - Compute `is_cleared_all = (nextNode == null)` and `playable = (nextNode != null && is_open && !is_locked_by_previous && (next_node_kind == "battle" || next_node_kind == "scenario"))`.
- JSON shape under `GET /state`:
```json
"main_quest": {
  "normal": {
    "location_master_id": 1001,
    "name": "Normal",
    "cleared_sequence": 120,
    "max_sequence": 150,
    "total_nodes": 150,
    "next_sequence": 121,
    "next_node_id": 10121,
    "next_node_name": "Ch4-110-7",
    "next_route_name": "",
    "next_node_kind": "battle",
    "is_open": true,
    "is_locked_by_previous": false,
    "is_cleared_all": false,
    "playable": true,
    "sequence_updated_at": "..."
  },
  "hard": { ... }
}
```
- Wrap the entire `main_quest` block in its own `try/catch` (matching `simulation`/`exercises`) so a missing table never breaks `/state`.

### 4.2 Navigation Graph (`src/muvluv_assist/data/ui_graph_map.json`)
Verified live edges & nodes to add/fix:
1. **`QuestTop` node**: set button role `"quest_main"` on `GameUi/QuestTop/Container/MainQuest/MainQuest` (`[1298, 318]`).
2. **Add edge `QuestTop -> MainQuest`**: `role: "quest_main"`, `button_path: "GameUi/QuestTop/Container/MainQuest/MainQuest"`, `fallback_xy: [1298, 318]`, `cost: 1`, `kind: "forward"`.
3. **Fix `MainQuest` outgoing edges**:
   - Change `MainQuest --back--> Home` to `MainQuest --back--> QuestTop` (`HeaderUi/LeftTop/Title/BackButton`, `[83, 56]`, `kind: "back"`).
   - Remove nonexistent `MainQuest --quest_tab--> QuestTop` (no `FooterUi/QuestButton` exists on `MainQuest`).
   - Add `MainQuest --home_header--> Home` (`Layout/Menu/HomeButtonConatiner/Scale Button Variant Home`, `[1652, 51]`, `kind: "tab"`).
   - Update `MainQuest -> QuestPreparation` edge role to `"main_quest_start"` (`MiddleDown/ButtonContainer/ButtonContainer/Scale Button Variant MainQuestStandby`, `[1675, 944]`).
   - Add `MainQuest -> Scenario` edge (`role: "main_quest_start"`, same `button_path`, `cost: 2`, `kind: "forward"`).
4. **Add `Scenario` node**:
   - `node_id: "Scenario"`, `screen_state: "OUTSIDE_MAZE"`, `kind: "screen"`, `nav_key: "GameUi/Scenario"`, `scene: "Home"`.
   - `signature_paths`: `["SafeArea/GameUi/Scenario/UI/FrameSkipButton", "Foreground Canvas/SafeArea/GameUi/Scenario/ScreenButton", "RightTop/Menu/Container/MenuButton"]`.
   - Buttons: `scenario_menu` (`RightTop/Menu/Container/MenuButton`, `[1860, 60]`), `scenario_skip` (`Menu/MenuButtons/Container/SkipButton`, `[1297, 60]`), `scenario_choice` (`UI/Choce/Container/ChoiceElement`, `[1442, 448]`).
   - Note: `Scenario` is **not** in `ACTIVE_RUN_BARRIER_NODES` and has no arbitrary `back` button; `MainQuestRunner` owns `node_id == "Scenario"` handling directly.

### 4.3 Ego-Graph Resolver (`src/muvluv_assist/maze/ui_graph.py`)
- Add `"Scenario": ScreenState.OUTSIDE_MAZE` to `_NODE_TO_SCREEN_STATE` and `"Scenario"` to `_NON_BATTLE_SKIP_NODES`.
- Track `_UiContext` flags:
  - `has_main_quest_ui`: button path contains `scale button variant mainqueststandby` or `change difficulity button container` or `normalmapcomponent` or `hardmapcomponent` or `hardrankingbutton`.
  - `has_scenario_ui`: `norm_active_node == "Scenario"` or path contains `gameui/scenario/` or `menu/menubuttons/container/skipbutton` or `ui/choce/container/choiceelement`.
- Strictly scoped button role mappings:
  - `quest_main`: `name == "mainquest"` or `"questtop/container/mainquest" in path`
  - `main_quest_start`: `"scale button variant mainqueststandby" in name` or `"scale button variant mainqueststandby" in path`
  - `main_quest_difficulty`: `"scale button variant change difficulty" in name` or `"change difficulity button container" in path`
  - `home_header`: `"scale button variant home" in name` or `"homebuttonconatiner/scale button variant home" in path`
  - `scenario_menu`: `(norm_active_node == "Scenario" or ctx.has_scenario_ui)` and (`"righttop/menu/container/menubutton" in path`)
  - `scenario_skip`: `(norm_active_node == "Scenario" or ctx.has_scenario_ui)` and (`"menu/menubuttons/container/skipbutton" in path` or `name == "skipbutton"`)
  - `scenario_choice`: `"ui/choce/container/choiceelement" in path` — prefer the topmost/first choice (`ChoiceElement` before `ChoiceElement2`, or lowest `y` coordinate).
- Ensure battle `skip` rule explicitly rejects `"menu/menubuttons/container/skipbutton" in path` and `ctx.has_scenario_ui` / `norm_active_node == "Scenario"`.
- Metadata emitted when on `MainQuest` (`norm_active_node == "MainQuest"` or `ctx.has_main_quest_ui`):
  - `metadata["main_quest_difficulty"]`:
    - `"hard"` if any button path contains `hardbattle/hardrankingbutton` or `mapcontainer/hardmapcomponent`
    - `"normal"` if any button path contains `mapcontainer/normalmapcomponent` or `iconbase variant next reward` (and no hard markers)
    - omitted / `None` during the ~1s mid-swap animation
  - `metadata["main_quest_action"]`:
    - `"play_scenario"` if `MainQuestStandby` button text contains `"scenario"`
    - `"start_quest"` if `MainQuestStandby` button exists with `"start quest"` (or non-scenario text)
- Fallback classification (when `nav.active_node` is absent):
  - `ctx.has_scenario_ui` -> `(ScreenState.OUTSIDE_MAZE, "Scenario")`
  - `ctx.has_main_quest_ui` -> `(ScreenState.OUTSIDE_MAZE, "MainQuest")`

### 4.4 Configuration (`src/muvluv_assist/config.py`)
Add:
```python
VALID_MAIN_QUEST_MODES = (
    "normal",
    "hard",
    "normal_then_hard",
    "hard_then_normal",
)

@dataclass
class MainQuestConfig:
    """Main Quest campaign progression mode configuration."""

    mode: str = "normal"
    auto_skip_combat: bool = True
    auto_skip_scenario: bool = True
    max_defeat_retries: int = 1
    auto_formation: str = "none"
    equip_memory: bool = True
```
- Add `main_quest: MainQuestConfig = field(default_factory=MainQuestConfig)` to `AppConfig`.
- Add `run_main_quest: bool = False` to `DailyRoutineConfig`.
- Validate `cfg.main_quest.mode in VALID_MAIN_QUEST_MODES`, `cfg.main_quest.auto_formation in VALID_SIM_FORMATIONS`, and `cfg.main_quest.max_defeat_retries >= 0`.

### 4.5 Main Quest Runner (`src/muvluv_assist/main_quest/runner.py`)
`MainQuestRunner` mirrors `SimulationRunner` / `ExercisesRunner`:
- `ENTRY_NODES = frozenset({"MainQuest"})`
- Difficulty queue built from `cfg.main_quest.mode`:
  - `"normal"` -> `["normal"]`
  - `"hard"` -> `["hard"]`
  - `"normal_then_hard"` -> `["normal", "hard"]`
  - `"hard_then_normal"` -> `["hard", "normal"]`
- State handling per tick:
  1. **Hotkeys & Pause/Stop**: identical to `SimulationRunner` (`pause_hotkey`, `stop_hotkey`).
  2. **Resolution**: fetch `/state` + `/ui` -> `resolve_ui_graph` -> `NavigationGraph.resolve_location` (with OCR fallback when bridge unavailable).
  3. **TRANSITION**: return `"WAIT"` without consuming stall timer.
  4. **TITLE_SCREEN / PROMO_POPUP / `RewardModalWindow`**: dismiss via `popup_close` (crucial for post-scenario `RewardModalWindow` and chapter/level-up popups!).
  5. **Node `"Scenario"`**:
     - If `not cfg.main_quest.auto_skip_scenario`: log once and return `"WAIT"`.
     - If `scenario_choice` button present -> click `scenario_choice` (never click `scenario_skip` here!).
     - Else if `scenario_skip` present and `not self._scenario_skip_toggled` -> click `scenario_skip`, set `self._scenario_skip_toggled = True`, record timestamp.
     - Else if `scenario_menu` present and `scenario_skip` not present -> click `scenario_menu`.
     - Else (skip already toggled on, fast-forwarding): return `"WAIT"`; if >8s elapses on `Scenario` with no choice and no screen change, reset `_scenario_skip_toggled = False` once so it can re-trigger safely.
  6. **Node `"MainQuest"`**:
     - Reset `_scenario_skip_toggled = False`.
     - **MemoryDB pre-check** (when `state["main_quest"][active_difficulty]` is present):
       - If `playable is False`: log exact cause (`is_cleared_all`, `next_node_kind == "maze_gate"`, `is_locked_by_previous`, or `!is_open`), call `_advance_difficulty_or_stop()`. If another difficulty remains in queue, continue loop to switch; else set `stopped = True` and return `"STOP"`.
       - Update `current_stage_label` from `next_node_name` / `next_sequence` for panel & logs.
     - **Live UI difficulty check**:
       - Read `live_diff = ui_match.metadata.get("main_quest_difficulty")`.
       - If `live_diff is None`: map swap animation in progress -> return `"WAIT"` (count toward stall only if stuck >10s).
       - If `live_diff != active_difficulty`:
         - Click `main_quest_difficulty` (`Change Difficulty`), reset `_missing_start_ticks = 0`, return `"MainQuest -> switch difficulty"`.
         - Guard: if difficulty fails to switch after 3 clicks (e.g., Hard mode locked behind Normal progression when MemoryDB is absent), log `"Difficulty toggle locked"` and call `_advance_difficulty_or_stop()`.
     - **Playable button check (UI fallback when MemoryDB absent)**:
       - If `main_quest_start` is absent on the settled target difficulty: increment `_missing_start_ticks`; once `>= 3`, treat difficulty as non-playable and call `_advance_difficulty_or_stop()`.
     - **Launch frontier node**:
       - Reset `_missing_start_ticks = 0`.
       - Click `main_quest_start` (`"Start Quest"` or `"Play Scenario"`).
  7. **`QuestPreparation` / `AutoPartyWindow`**:
     - Identical Auto Formation (`auto_formation`, `equip_memory`), empty-team fallback (`balance`), battle pacing (`min_battle_interval_sec`), and `sim_deploy` click as `SimulationRunner`/`ExercisesRunner`.
  8. **`Combat`**:
     - Identical `auto_skip_combat` + `bypass_skip_lock` (`trigger_battle_skip`) + battle `skip` click + `_MAX_COMBAT_SKIP_CLICKS` cap.
  9. **`ResultVictory`**:
     - Click `next` (`Safe Area/Center Anchor/Result Navigation/Next Button`).
     - Increment `completed_runs` and `run_num`, reset `_defeat_count = 0` and `_auto_form_done = False`.
     - Stop cleanly if `cfg.runner.max_runs > 0 and self.completed_runs >= self.cfg.runner.max_runs`.
  10. **`ResultDefeat`**:
      - If `_defeat_count < cfg.main_quest.max_defeat_retries`: click `result_retry` (`Replay Button`), increment `_defeat_count`.
      - Else: click `result_home` (`Home Button`). If `_advance_difficulty_or_stop()` succeeds (sequential mode), reset `_defeat_count = 0` and continue (ScreenNavigator will route `Home -> QuestTop -> MainQuest` for the next difficulty); otherwise set `stopped = True` and return `"STOP"`.
  11. **Any other node (`Home`, `QuestTop`, `Simulate`, etc.)**:
      - Delegate to `self._navigator.step_toward(self.ENTRY_NODES, location, hwnd, client_size)`.
      - Abort cleanly with zero clicks on `BLOCKED_IN_ACTIVE_RUN`.

### 4.6 Daily Routine Integration (`src/muvluv_assist/daily/runner.py`)
- Add optional phase between Exercises and Maze Dive when `cfg.daily.run_main_quest` is `True`:
  - `_return_to_hub()` if prior phases ran -> `_run_phase("main_quest", "Phase 4: Starting Main Quest", MainQuestRunner, ...)`.
  - Maze Dive becomes Phase 5 when enabled.
- Default `run_main_quest = False` preserves 100% backward compatibility with all existing Daily Routine configs and tests.

### 4.7 Desktop UI (`src/muvluv_assist/ui/app.py`, `src/muvluv_assist/ui/theme.py`)
1. **Reusable `(?)` Hover Tooltip Badge (`make_help_badge` in `ui/theme.py`)**:
   - Subclass `QLabel` as `HelpBadge(QLabel)` (text `"?"`, `objectName="HelpBadge"`, fixed size `16x16`, centered bold font, circular border, `Qt.CursorShape.WhatsThisCursor`).
   - On `enterEvent`: immediately call `QToolTip.showText(self.mapToGlobal(QPoint(self.width() + 4, 0)), self._help_text, self)` so hovering produces an instant temporary popup with no Qt delay; on `leaveEvent`: call `QToolTip.hideText()`. Also calls `setToolTip(help_text)` for keyboard/screen-reader accessibility.
   - Add explicit `QLabel#HelpBadge` and `QToolTip` styling in `build_app_qss()` using the Crisp Tactical Glass light surface/border/ink tokens so popups remain crisp and legible under Windows 11 Dark Mode.
2. **`Main Quest` Tab Activation (`ui/app.py`)**:
   - Move `"Main Quest"` from `placeholder_tabs` to `active_tabs` (`("Main", "Main Quest", "Maze Dive", "Simulation", "Exercises", "Team Solver")`).
   - Add `"Main Quest": "Start Main Quest"` to `_TAB_START_LABELS` and `"Main Quest": "main_quest"` to `_TAB_WORKER_MODES`.
   - Wire `MazeWorker.run()` for `self.mode == "main_quest"` -> `MainQuestRunner`.
   - Replace placeholder page at `_NAV_TABS.index("Main Quest")` with `self._build_main_quest_page()`:
     - **Difficulty & Progression** card: `Mode:` combo (`Normal`, `Hard`, `Normal -> Hard`, `Hard -> Normal`) + `(?)` badge explaining single vs sequential push & automatic switching.
     - **Combat, Scenario & Defeat Policy** card:
       - `Auto-skip Combat` checkbox + `(?)` badge
       - `Auto-skip Scenario & Choices` checkbox + `(?)` badge
       - `Max Defeat Retries` spinbox (`0..10`) + `(?)` badge
     - **Auto Formation** card: reuse `_make_auto_formation_card()` + `(?)` badge next to `Before Deploy:`.
   - Add a `(?)` `HelpBadge` right beside the bottom-right primary **Start** button (`start_btn`), dynamically updating its help text in `_update_start_button_for_tab()` so hovering `(?)` next to Start explains what clicking Start does for the active tab (Main / Main Quest / Maze Dive / Simulation / Exercises).
   - Wire `load_from_config` and `sync_to_config` for all `cfg.main_quest.*` fields and `cfg.daily.run_main_quest` checkbox on the `Main` tab.
   - Extend `_format_main_status` in `ui/app.py` to render `Main Quest` Normal & Hard live stage progress from `GET /state` (`main_quest.normal` / `main_quest.hard`).

### 4.8 Automated Bridge Plugin Install & Game Restart (`src/muvluv_assist/bridge_installer.py`, `ui/app.py`)
Extend `bridge_installer.py` with clean, testable process lifecycle helpers (using Win32 `Toolhelp32` + `OpenProcess`/`TerminateProcess`/`WaitForSingleObject` via `ctypes` — no console flash — plus injectable hooks for unit tests):
- `find_game_pids(process_name: str = GAME_EXE_NAME) -> list[int]`
- `terminate_game_processes(process_name: str = GAME_EXE_NAME, timeout_sec: float = 8.0) -> tuple[bool, int, str]` — terminates all matching game processes and waits until none remain (plus brief handle-release settle).
- `launch_game_process(exe_path: Path) -> bool` — launches `<game_dir>/muv_luv_girlsgardenx_cl.exe` detached (`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`, `cwd=exe_path.parent`, `close_fds=True`).
- `_files_match_sha256(src: Path, dst: Path) -> bool` — confirms `dst` exists and matches `src` byte-for-byte.
- Extend `install_bridge_plugin(...)` with `restart_if_running: bool = False` (default `False` to preserve backward compatibility for existing callers/tests; `_install_bridge_plugin_clicked` in `ui/app.py` passes `restart_if_running=True`):
  1. Validate `game_dir` and `resolved_dll` first (never kill the game if the source DLL is missing or game folder is invalid!).
  2. Check if game is running (`was_running = bool(find_game_pids())`). If `restart_if_running and was_running`, kill the game process and wait for exit; if termination fails, return `InstallResult(ok=False, ...)` cleanly.
  3. If BepInEx 6 is not installed and `auto_install_bepinex=True`, run the existing automatic download & extraction (`install_bepinex`).
  4. Copy `resolved_dll` to `<game_dir>/BepInEx/plugins/MuvLuvBridge.dll` (with brief retry on transient `PermissionError` right after process exit).
  5. Confirm replacement via `_files_match_sha256(resolved_dll, dest_path)`. If verification fails, return `InstallResult(ok=False, ...)` without relaunching.
  6. If `restart_if_running and was_running` and `<game_dir>/muv_luv_girlsgardenx_cl.exe` exists, relaunch the game process and report `"Closed game, verified MuvLuvBridge.dll replacement, and relaunched Muv-Luv Girls Garden X."` in `InstallResult.message`.
- In `ui/app.py`: pass `restart_if_running=True` in `_install_bridge_plugin_clicked` and place a `(?)` `HelpBadge` next to **Install / Update Bridge Plugin...** explaining the automated close -> install/update -> verify -> relaunch sequence.

---

## 5. Verification Plan (What Done Looks Like)
- **Bridge build**: `dotnet build bridge_plugin/MuvLuvBridge.csproj -c Release -p:GameDir="D:\Games and Apps\MuvLuvGGX"` compiles with 0 errors.
- **Automated tests** (`python -m pytest -o addopts="" --basetemp=D:/DevCaches/pytest-tmp -q`):
  - `tests/test_main_quest.py`: unit tests covering Normal/Hard/Sequential modes, MemoryDB `playable=False` (`is_cleared_all`, `maze_gate`, `is_locked_by_previous`), UI mid-swap `WAIT` guard (no double-toggle), missing `MainQuestStandby` fallback, `Scenario` one-shot `SkipButton` + `ChoiceElement` handling + `RewardModalWindow` dismiss, `QuestPreparation` auto-formation/deploy, `Combat` skip, `ResultVictory`/`ResultDefeat` retry & sequential switch, `BLOCKED_IN_ACTIVE_RUN` abort.
  - `tests/test_ui_graph.py` / `tests/test_nav_graph.py`: verify `QuestTop -> MainQuest` shortest path from `Home`, `MainQuest --back--> QuestTop`, `Scenario` skip isolation (never collides with battle `skip`), `main_quest_difficulty` & `main_quest_action` metadata.
  - `tests/test_config.py`, `tests/test_daily.py`, `tests/test_ui_app.py`: verify `MainQuestConfig` round-trip/validation, `DailyRoutineConfig.run_main_quest`, `Main Quest` tab activation, `HelpBadge` tooltip hover behavior, and `_format_main_status` rendering of `main_quest`.
  - `tests/test_bridge_installer.py`: verify `restart_if_running=True` kills running game -> installs BepInEx if absent -> copies DLL -> verifies SHA-256 -> relaunches game; also verify it never kills the game if source DLL is missing, does not relaunch if game wasn't running or if verification fails, and reports termination errors cleanly.
- **Live smoke check**: after user updates `MuvLuvBridge.dll` via Setting tab + game restart (or immediately for Python/UI fallback), verify `GET /state` returns populated `main_quest.normal` and `main_quest.hard` objects and `ScreenNavigator` routes `Home -> QuestTop -> MainQuest`.

---

## 6. Left to the Builder
- Exact wording of `(?)` tooltip copy (keep concise, 1–2 sentences per control).
- Internal helper decomposition inside `MainQuestRunner` and `ReadStateJson` (`bridge_plugin/Plugin.cs`).
- Exact test fixture construction and mock payload helpers.
