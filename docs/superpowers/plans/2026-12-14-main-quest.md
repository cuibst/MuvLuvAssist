# Main Quest & Automated Bridge Installer Implementation Plan

> **For agentic workers:** Implement task-by-task using TDD, verifying each task's tests and committing cleanly inside the isolated git worktree `.worktrees/main-quest` (`feat/main-quest`).

**Goal:** Deliver Approach B for Main Quest (`bridge_plugin/Plugin.cs` MemoryDB telemetry, Ego-Graph navigation & Scenario handling, `MainQuestConfig`, `MainQuestRunner`, opt-in `DailyRoutineRunner` integration, activated `Main Quest` desktop UI tab with reusable `(?)` hover tooltip badges, and automated close/verify/relaunch in `bridge_installer.py`).

**Architecture:** `MuvLuvBridge.dll` exposes `main_quest` (`normal`/`hard`) progression from `IMemoryDB` (`LocationsMaster`, `Locations`, `LocationNodesMaster`) on `GET /state`. Python resolves `MainQuest` and `Scenario` screens via Ego-Graph-scoped rules in `maze/ui_graph.py` + `data/ui_graph_map.json`, drives progression via `MainQuestRunner` (gracefully falling back to `/ui` markers when MemoryDB `main_quest` is absent), wires the `Main Quest` tab + `HelpBadge` tooltips in `ui/theme.py` & `ui/app.py`, and upgrades `bridge_installer.py` with Win32 process close, SHA-256 verification, and detached relaunch.

**Tech Stack:** C# (.NET 6, BepInEx 6 IL2CPP), Python >=3.14, PySide6, pytest.

**Spec:** `docs/superpowers/specs/2026-12-14-main-quest-design.md`

## Global Constraints
- Never violate Ego-Graph invariants (`GEMINI.md`): `Menu/MenuButtons/Container/SkipButton` maps ONLY to `scenario_skip`, never battle `skip`; keep `ScreenState` enum members backward-compatible (`MainQuest` and `Scenario` emit `ScreenState.OUTSIDE_MAZE` with canonical `node_id`).
- Never mutate `D:\Games and Apps\MuvLuvGGX` directly during implementation; build `bridge_plugin/MuvLuvBridge.csproj` in `Release` mode so `bridge_plugin/bin/Release/net6.0/MuvLuvBridge.dll` is ready for the user's Settings installer button.
- Always invoke pytest as: `python -m pytest -o addopts="" --basetemp=D:/DevCaches/pytest-tmp -q` (never bare `pytest`, never backslash `--basetemp`).
- Never commit `config.yaml`, `HANDOFF.md`, `re_dump/`, `roster.yaml`, `account_snapshot.json`, or `tuneup_state.json`.

## Review Focus
1. **Mid-swap difficulty flicker (`MainQuest`):** Immediately after clicking `Change Difficulty`, neither `NormalMapComponent` nor `HardMapComponent` is present for ~1s while `in_transition == False`; runner must `WAIT` instead of double-toggling. (Tested in Task 3.)
2. **Scenario Skip toggle trap:** Clicking `Menu/MenuButtons/Container/SkipButton` while `UI/Choce/Container/ChoiceElement*` is visible toggles Skip OFF; runner must click `scenario_choice` without touching `scenario_skip`, and toggle `scenario_skip` only once per Scenario entry. (Tested in Task 3.)
3. **Scenario Skip isolation:** `Menu/MenuButtons/Container/SkipButton` must never populate `buttons["skip"]` or classify as `ScreenState.COMBAT`. (Tested in Task 2.)
4. **Hard locked / Maze gate / All cleared:** Both MemoryDB (`playable=False` with `maze_gate` / `is_locked_by_previous` / `is_cleared_all`) and UI-only fallback (missing `main_quest_start` for 3 ticks or failed difficulty toggle) must advance sequential queue or stop cleanly without stalling. (Tested in Task 3.)
5. **Safe bridge install lifecycle:** `install_bridge_plugin(..., restart_if_running=True)` must NEVER kill the game if `game_dir` or `source_dll` is invalid, and must NEVER relaunch if SHA-256 verification fails or the game wasn't running beforehand. (Tested in Task 5.)

---

### Task 1: Bridge MemoryDB `main_quest` Telemetry (`bridge_plugin/Plugin.cs`)

**Files:**
- Modify: `bridge_plugin/Plugin.cs` (`ReadStateJson`)

**Interfaces:**
- Produces: top-level `main_quest` JSON key in `GET /state` with `"normal"` and `"hard"` sub-objects (`location_master_id`, `name`, `cleared_sequence`, `max_sequence`, `total_nodes`, `next_sequence`, `next_node_id`, `next_node_name`, `next_route_name`, `next_node_kind`, `is_open`, `is_locked_by_previous`, `is_cleared_all`, `playable`, `sequence_updated_at`).

- [ ] **Step 1:** Inspect `ReadStateJson()` in `bridge_plugin/Plugin.cs` around `locByMasterId` and `exercises` to follow exact IL2CPP null-safety helpers (`TryGetNullableInt` / `SafeIsoDate` / try-catch isolation).
- [ ] **Step 2:** Implement `main_quest` extraction in `ReadStateJson()`:
  - Index `db.LocationNodesMaster.Items` by `LocationMasterId` and by `Id` (for `PreviousNodeId` lock checks).
  - Group `db.LocationsMaster.Items` where `lm.Type == LocationTypes.Normal` (`"normal"`) and `lm.Type == LocationTypes.Hard` (`"hard"`), ordered by `lm.Order`.
  - Select the active frontier location per difficulty (first location with `clearedSeq < maxSeq`, or last ordered location if all cleared).
  - Compute `next_node_kind` (`"battle"` if `QuestMasterId.HasValue`, `"scenario"` if `EpisodeMasterId.HasValue`, `"maze_gate"` if `MazeMasterId.HasValue`, `"none"` if `nextNode == null`, else `"unknown"`), `is_open` (check `OpenDate`, `UnlockDate`, `CloseDate` vs `DateTimeOffset.UtcNow`), `is_locked_by_previous`, `is_cleared_all`, and `playable`.
  - Include `main_quest = mainQuestState` in the serialized response object.
- [ ] **Step 3:** Build Release DLL:
  Run: `dotnet build bridge_plugin/MuvLuvBridge.csproj -c Release -p:GameDir="D:\Games and Apps\MuvLuvGGX"`
  Expected: `Build succeeded.` with `0 Error(s)`, producing `bridge_plugin/bin/Release/net6.0/MuvLuvBridge.dll`.
- [ ] **Step 4:** Commit `bridge_plugin/Plugin.cs`.

---

### Task 2: Navigation Graph & Ego-Graph Resolver (`ui_graph_map.json`, `maze/ui_graph.py`)

**Files:**
- Modify: `src/muvluv_assist/data/ui_graph_map.json`
- Modify: `src/muvluv_assist/maze/ui_graph.py`
- Test: `tests/test_nav_graph.py`, `tests/test_bridge_first.py`

**Interfaces:**
- Produces:
  - Graph edges: `QuestTop --quest_main--> MainQuest`, `MainQuest --back--> QuestTop`, `MainQuest --home_header--> Home`, `MainQuest --main_quest_start--> QuestPreparation`, `MainQuest --main_quest_start--> Scenario`.
  - Graph node: `Scenario` (`nav_key="GameUi/Scenario"`, `screen_state="OUTSIDE_MAZE"`).
  - `resolve_ui_graph` roles: `quest_main`, `main_quest_start`, `main_quest_difficulty`, `home_header`, `scenario_menu`, `scenario_skip`, `scenario_choice`.
  - `UiNodeMatch.metadata`: `"main_quest_difficulty"` (`"normal"` | `"hard"`), `"main_quest_action"` (`"start_quest"` | `"play_scenario"`).

- [ ] **Step 1:** Write failing tests in `tests/test_nav_graph.py` and `tests/test_bridge_first.py`:
  - `shortest_path("Home", "MainQuest")` routes `Home -> QuestTop -> MainQuest` via `quest_tab` then `quest_main`.
  - `shortest_path("MainQuest", "QuestTop")` routes via `back`.
  - `resolve_ui_graph` detects Normal (`NormalMapComponent`), Hard (`HardRankingButton` / `HardMapComponent`), and indeterminate mid-swap (neither present -> no `main_quest_difficulty` key).
  - `resolve_ui_graph` emits `main_quest_action="play_scenario"` vs `"start_quest"` from `MainQuestStandby` text.
  - `resolve_ui_graph` on `GameUi/Scenario` maps `scenario_menu`, `scenario_skip`, `scenario_choice` (preferring first choice), resolves `node_id="Scenario"`, `state=ScreenState.OUTSIDE_MAZE`, and NEVER populates `buttons["skip"]` or `ScreenState.COMBAT`.
- [ ] **Step 2:** Run tests and verify they fail.
- [ ] **Step 3:** Update `src/muvluv_assist/data/ui_graph_map.json` and `src/muvluv_assist/maze/ui_graph.py` per Spec Sections 4.2 & 4.3.
- [ ] **Step 4:** Run: `python -m pytest -o addopts="" --basetemp=D:/DevCaches/pytest-tmp tests/test_nav_graph.py tests/test_bridge_first.py -q`
  Expected: PASS.
- [ ] **Step 5:** Commit.

---

### Task 3: Config Schema & `MainQuestRunner` (`config.py`, `main_quest/runner.py`)

**Files:**
- Modify: `src/muvluv_assist/config.py`
- Create: `src/muvluv_assist/main_quest/__init__.py`
- Create: `src/muvluv_assist/main_quest/runner.py`
- Test: `tests/test_main_quest.py`, `tests/test_config_and_logging.py`

**Interfaces:**
- Consumes: Task 1 (`state["main_quest"]`), Task 2 (`resolve_ui_graph`, `NavigationGraph`, `ScreenNavigator`).
- Produces:
  - `VALID_MAIN_QUEST_MODES = ("normal", "hard", "normal_then_hard", "hard_then_normal")`
  - `MainQuestConfig(mode="normal", auto_skip_combat=True, auto_skip_scenario=True, max_defeat_retries=1, auto_formation="none", equip_memory=True)`
  - `AppConfig.main_quest: MainQuestConfig`, `DailyRoutineConfig.run_main_quest: bool = False`
  - `MainQuestRunner(cfg, window_ctrl, input_ctrl, ocr, logger, *, hotkey_checker=None, sleep_fn=..., monotonic_fn=...)` with `ENTRY_NODES = frozenset({"MainQuest"})`, `run(max_steps=None) -> int`.

- [ ] **Step 1:** Write failing config tests in `tests/test_config_and_logging.py` (defaults, YAML round-trip, invalid `main_quest.mode` / `auto_formation` / negative `max_defeat_retries` rejection, `daily.run_main_quest` default `False`).
- [ ] **Step 2:** Write failing runner tests in `tests/test_main_quest.py` covering:
  - Routing `Home -> QuestTop -> MainQuest` via `ScreenNavigator`.
  - Normal / Hard / `normal_then_hard` / `hard_then_normal` difficulty queue & switching.
  - Mid-swap `main_quest_difficulty=None` -> `WAIT` (no double-toggle).
  - MemoryDB `playable=False` (`is_cleared_all`, `maze_gate`, `is_locked_by_previous`) -> advances sequential queue or stops cleanly.
  - UI-only fallback: missing `main_quest_start` for 3 ticks -> advances queue or stops cleanly; locked difficulty toggle after 3 clicks -> advances/stops cleanly.
  - Scenario flow: `MainQuestStandby("Play Scenario")` -> `GameUi/Scenario` -> `scenario_menu` -> one-shot `scenario_skip` -> `scenario_choice` (WITHOUT clicking `scenario_skip` again) -> `RewardModalWindow` dismiss -> next `"Start Quest"`.
  - `auto_skip_scenario=False` -> passively waits on `Scenario`.
  - `QuestPreparation` (auto-formation, equip memory, empty-team fallback, deploy), `Combat` (`auto_skip_combat`, bridge skip bypass, skip cap), `ResultVictory` (`next` + `max_runs`), `ResultDefeat` (retry up to `max_defeat_retries`, then `result_home` + sequential switch or clean stop).
  - `BLOCKED_IN_ACTIVE_RUN` -> zero-click clean stop.
- [ ] **Step 3:** Implement `MainQuestConfig` + validation in `src/muvluv_assist/config.py` and `MainQuestRunner` in `src/muvluv_assist/main_quest/runner.py`.
- [ ] **Step 4:** Run: `python -m pytest -o addopts="" --basetemp=D:/DevCaches/pytest-tmp tests/test_config_and_logging.py tests/test_main_quest.py -q`
  Expected: PASS.
- [ ] **Step 5:** Commit.

---

### Task 4: Daily Routine Integration (`daily/runner.py`)

**Files:**
- Modify: `src/muvluv_assist/daily/runner.py`
- Test: `tests/test_daily.py`

**Interfaces:**
- Consumes: Task 3 (`MainQuestRunner`, `DailyRoutineConfig.run_main_quest`).

- [ ] **Step 1:** Write failing tests in `tests/test_daily.py`:
  - Default `run_main_quest=False` skips Main Quest phase (existing order unchanged).
  - `run_main_quest=True` executes `MainQuestRunner` after Exercises (and before Maze Dive) with `_return_to_hub()` transition and records `"main_quest"` in `completed_phases` + `results["main_quest"]`.
  - Cancellation during Main Quest halts remaining phases cleanly.
- [ ] **Step 2:** Wire `MainQuestRunner` into `DailyRoutineRunner.run()` in `src/muvluv_assist/daily/runner.py`.
- [ ] **Step 3:** Run: `python -m pytest -o addopts="" --basetemp=D:/DevCaches/pytest-tmp tests/test_daily.py -q`
  Expected: PASS.
- [ ] **Step 4:** Commit.

---

### Task 5: Automated Bridge Plugin Install & Game Restart (`bridge_installer.py`)

**Files:**
- Modify: `src/muvluv_assist/bridge_installer.py`
- Test: `tests/test_bridge_installer.py`

**Interfaces:**
- Produces:
  - `find_game_pids(process_name: str = GAME_EXE_NAME) -> list[int]`
  - `terminate_game_processes(process_name: str = GAME_EXE_NAME, timeout_sec: float = 8.0) -> tuple[bool, int, str]`
  - `launch_game_process(exe_path: Path) -> bool`
  - `install_bridge_plugin(game_dir, source_dll=None, *, auto_install_bepinex=False, bepinex_zip=None, restart_if_running=False) -> InstallResult`

- [ ] **Step 1:** Write failing tests in `tests/test_bridge_installer.py`:
  - `restart_if_running=True` when game is running -> terminates game -> installs BepInEx if missing -> copies DLL -> verifies SHA-256 -> relaunches `<game_dir>/muv_luv_girlsgardenx_cl.exe`.
  - `restart_if_running=True` when game is NOT running -> installs & verifies SHA-256 without killing or launching.
  - Invalid `game_dir` or missing `source_dll` -> returns `ok=False` WITHOUT calling `terminate_game_processes`.
  - Failed termination -> returns `ok=False` without copying or launching.
  - Failed SHA-256 verification -> returns `ok=False` without relaunching.
  - Default `restart_if_running=False` preserves existing behavior.
- [ ] **Step 2:** Implement Win32 `Toolhelp32` process discovery/termination, SHA-256 verification, detached `subprocess.Popen` relaunch, and `restart_if_running` flow in `src/muvluv_assist/bridge_installer.py`.
- [ ] **Step 3:** Run: `python -m pytest -o addopts="" --basetemp=D:/DevCaches/pytest-tmp tests/test_bridge_installer.py -q`
  Expected: PASS.
- [ ] **Step 4:** Commit.

---

### Task 6: Desktop UI (`Main Quest` Tab, `HelpBadge` `(?)` Tooltips, Status Card, Auto-Install Wiring)

**Files:**
- Modify: `src/muvluv_assist/ui/theme.py`
- Modify: `src/muvluv_assist/ui/app.py`
- Test: `tests/test_ui.py`

**Interfaces:**
- Consumes: Task 3 (`MainQuestConfig`, `MainQuestRunner`, `VALID_MAIN_QUEST_MODES`), Task 4 (`DailyRoutineConfig.run_main_quest`), Task 5 (`install_bridge_plugin(..., restart_if_running=True)`).
- Produces:
  - `HelpBadge(QLabel)` and `make_help_badge(help_text: str, parent: QWidget | None = None) -> HelpBadge` in `ui/theme.py` with styled `QLabel#HelpBadge` + `QToolTip` QSS rules.
  - Activated `"Main Quest"` tab in `MainWindow`, `MazeWorker` `"main_quest"` mode, `(?)` badges on Main Quest controls, primary Start button (dynamic per-tab copy), and Settings `Install / Update Bridge Plugin...` button.
  - `Main` tab checkbox for `run_main_quest` and `_format_main_status` rendering of `main_quest.normal` / `main_quest.hard`.

- [ ] **Step 1:** Write failing tests in `tests/test_ui.py`:
  - `"Main Quest"` tab is active (not placeholder), displays `"Start Main Quest"`, sets worker mode `"main_quest"`, and round-trips `MainQuestConfig` fields (`mode`, `auto_skip_combat`, `auto_skip_scenario`, `max_defeat_retries`, `auto_formation`, `equip_memory`) via `load_from_config` / `sync_to_config`.
  - `Main` tab `run_main_quest` checkbox round-trips `cfg.daily.run_main_quest`.
  - `HelpBadge` exists next to Main Quest controls, primary Start button (and updates tooltip text on tab switch), and Settings Install Bridge Plugin button; hover `enterEvent` triggers `QToolTip.showText` and `leaveEvent` calls `QToolTip.hideText`.
  - `_install_bridge_plugin_clicked` passes `restart_if_running=True` to `install_bridge_plugin`.
  - `_format_main_status` displays `Main Quest` Normal & Hard progress when `main_quest` is present in `/state`.
- [ ] **Step 2:** Implement `HelpBadge` / `make_help_badge` + QSS in `src/muvluv_assist/ui/theme.py` and UI tab / worker / status / installer wiring in `src/muvluv_assist/ui/app.py`.
- [ ] **Step 3:** Run: `python -m pytest -o addopts="" --basetemp=D:/DevCaches/pytest-tmp tests/test_ui.py -q`
  Expected: PASS.
- [ ] **Step 4:** Commit.

---

### Final Verification Gate (Inside Worktree)
Run full non-OCR regression suite + `dotnet build -c Release` and verify `git status` is clean:
- `dotnet build bridge_plugin/MuvLuvBridge.csproj -c Release -p:GameDir="D:\Games and Apps\MuvLuvGGX"`
- `python -m pytest -o addopts="" --basetemp=D:/DevCaches/pytest-tmp --ignore=tests/test_vision_roi.py -k "not ocr" -q`
- Plus run all modified/new test files explicitly:
  `python -m pytest -o addopts="" --basetemp=D:/DevCaches/pytest-tmp tests/test_nav_graph.py tests/test_bridge_first.py tests/test_config_and_logging.py tests/test_main_quest.py tests/test_daily.py tests/test_bridge_installer.py tests/test_ui.py -q`
