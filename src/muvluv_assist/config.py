"""Configuration schema, YAML deep-merge loader, and validation."""

from __future__ import annotations

from dataclasses import MISSING, asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, TypeVar

import yaml

T = TypeVar("T")

VALID_SPEND_MODES = ("single", "multiple", "maximal")
VALID_TARGET_MODES = ("max", "level", "skip")
VALID_START_AREA_MODES = ("current", "fixed", "progression")
VALID_DEFEAT_MODES = ("retry", "stop")
VALID_SIM_TOWERS = (
    "all_attributes",
    "aggressive",
    "smart",
    "shy",
    "cute",
    "daily_then_all",
)
VALID_SIM_FORMATIONS = ("none", "attack", "defense", "balance")
VALID_EXERCISE_DIFFICULTIES = ("highest", "normal", "hard", "expert", "legend", "endless")
VALID_MAIN_QUEST_MODES = ("normal", "hard", "normal_then_hard", "hard_then_normal")
VALID_NATIVE_DELIVERY_MODES = ("manual_map", "standard")
VALID_MAZE_ROUTE_TYPES = (
    "BATTLE",
    "RISKY_BATTLE",
    "DISASTER_BATTLE",
    "SHOP",
    "REST",
    "EVENT",
    "SUPPORT",
    "ITEM_SELECTION",
    "WORKSHOP",
    "RANDOM",
    "ESCAPE",
    "BOSS_BATTLE",
)


def _default_tune_up_queue() -> list[TuneUpRule]:
    return [
        TuneUpRule(
            tab="Daily",
            sub_tab="Skill Report I",
            item="Aggressive Skill Report I",
        ),
        TuneUpRule(tab="Mining", item="Mining Rate (Training Report)"),
        TuneUpRule(tab="Mining", item="Mining Rate (Technical Report)"),
        TuneUpRule(tab="Mining", item="Mining Rate (Funds)"),
        TuneUpRule(tab="Artifacts", sub_tab="Physical", item="Artifact - ATK"),
        TuneUpRule(tab="Type Gear", sub_tab="Physical", item="Phys. Type Sensor"),
    ]


@dataclass
class WindowConfig:
    """Target game window and capture/input timing settings."""

    process_name: str = "muv_luv_girlsgardenx_cl.exe"
    window_title: str = "MUV-LUV GIRLS GARDEN X"
    canonical_size: tuple[int, int] = (1920, 1013)
    screenshot_interval_sec: float = 0.7
    click_cooldown_sec: float = 0.6
    mouse_down_ms: int = 18
    pre_click_settle_ms: int = 15
    post_click_settle_ms: int = 15
    dry_run: bool = False
    execution_mode: str = "semi_background"
    force_client_size: tuple[int, int] | None = None
    idle_defer_ms: int = 350
    idle_max_wait_ms: int = 1500
    bridge_url: str = "http://127.0.0.1:8766"
    bridge_timeout_sec: float = 1.5
    native_attach: bool = True
    native_delivery_mode: str = "manual_map"
    native_loader_dir: str = ""
    bypass_skip_lock: bool = False
    battle_time_scale: float = 1.0
    min_battle_interval_sec: float = 3.0


@dataclass
class StartAreaConfig:
    """Start Area selection mode before entering Maze Dive."""

    mode: str = "current"
    target_area: int = 23


@dataclass
class CombatConfig:
    """Combat auto-skip and defeat handling policy."""

    auto_skip: bool = True
    skip_retry_sec: float = 1.5
    on_defeat: str = "retry"


@dataclass
class RouteConfig:
    """Node priority and emergency rest HP threshold for SELECT ROUTE."""

    priority: list[str] = field(
        default_factory=lambda: [
            "SHOP",
            "REST",
            "EVENT",
            "BATTLE",
            "RISKY_BATTLE",
            "SUPPORT",
            "BOSS_BATTLE",
        ]
    )
    rest_hp_threshold: int = 60
    smart_risk_routing: bool = False
    risky_battle_min_hp: int = 70
    auto_give_up_after_battles: int = 0


@dataclass
class ShopConfig:
    """Transmission shop purchasing rules and ore reserve."""

    enabled: bool = True
    min_ore_keep: int = 100
    priority_relics: list[str] = field(
        default_factory=lambda: ["Vital Core", "Life Core"]
    )
    buy_discounted: bool = True


@dataclass
class EventConfig:
    """Event node decision preferences."""

    priority: list[str] = field(default_factory=lambda: ["Take Ore", "Escape"])
    escape_hp_threshold: int = 35


@dataclass
class SupportConfig:
    """Optional squad support recruitment preferences."""

    enabled: bool = False
    type_priority: list[str] = field(
        default_factory=lambda: ["Physical", "EN", "Agile"]
    )


@dataclass
class TuneUpRule:
    """Single priority item entry for post-run Tune-up spending."""

    tab: str
    item: str
    sub_tab: str | None = None
    spend_mode: str | None = None
    target_mode: str = "max"
    target_level: int = 0


@dataclass
class TuneUpConfig:
    """Mandatory post-Maze Tune-up spender configuration."""

    enabled: bool = True
    spend_mode: str = "maximal"
    multiple_label: str = "x10"
    maximal_label: str = "Max"
    step_down_to_x1: bool = True
    sweep_type_gear_fallback: bool = True
    use_tracker: bool = True
    tracker_path: str = "tuneup_state.json"
    max_clicks_per_item: int = 25
    priority_queue: list[TuneUpRule] = field(default_factory=_default_tune_up_queue)


@dataclass
class RunnerConfig:
    """Main FSM loop hotkeys, stall detection, and run limit."""

    pause_hotkey: str = "F8"
    stop_hotkey: str = "F9"
    stall_timeout_sec: float = 60.0
    max_runs: int = 0


@dataclass
class SimulationConfig:
    """Battle Simulation mode configuration."""

    tower: str = "all_attributes"
    auto_run: bool = True
    auto_skip: bool = True
    max_defeat_retries: int = 3
    auto_formation: str = "none"
    equip_memory: bool = True
    stop_on_zero_attempts: bool = True


@dataclass
class ExtracurricularConfig:
    """Extracurricular volunteer & idle mining activities configuration."""

    enabled: bool = True
    collect_all: bool = True
    do_all: bool = True
    allow_gem_refresh: bool = False
    idle_mining_collect: bool = True
    allow_gem_time_saving: bool = False


@dataclass
class ExercisesConfig:
    """SchoolTacticalExercise mode configuration."""

    difficulty: str = "highest"
    auto_skip: bool = True
    stop_on_zero_attempts: bool = True
    max_defeat_retries: int = 1
    auto_formation: str = "none"
    equip_memory: bool = True


@dataclass
class DailyRoutineConfig:
    """Daily Routine Sequencer stage toggles."""

    run_extracurricular: bool = True
    run_idle_mining: bool = True
    run_simulation: bool = True
    run_exercises: bool = True
    run_main_quest: bool = False
    run_maze_dive: bool = False


@dataclass
class MainQuestConfig:
    """Main Quest campaign progression mode configuration."""

    mode: str = "normal"
    auto_skip_combat: bool = True
    auto_skip_scenario: bool = True
    max_defeat_retries: int = 1
    auto_formation: str = "none"
    equip_memory: bool = True


@dataclass
class AppConfig:
    """Top-level Maze Dive & Simulation Assistant configuration."""

    window: WindowConfig = field(default_factory=WindowConfig)
    start_area: StartAreaConfig = field(default_factory=StartAreaConfig)
    combat: CombatConfig = field(default_factory=CombatConfig)
    route: RouteConfig = field(default_factory=RouteConfig)
    relic_priority: list[str] = field(
        default_factory=lambda: ["Double Strike", "Explosion", "Boost Gear", "Reflect"]
    )
    shop: ShopConfig = field(default_factory=ShopConfig)
    event: EventConfig = field(default_factory=EventConfig)
    support: SupportConfig = field(default_factory=SupportConfig)
    tune_up: TuneUpConfig = field(default_factory=TuneUpConfig)
    runner: RunnerConfig = field(default_factory=RunnerConfig)
    simulation: SimulationConfig = field(default_factory=SimulationConfig)
    extracurricular: ExtracurricularConfig = field(default_factory=ExtracurricularConfig)
    exercises: ExercisesConfig = field(default_factory=ExercisesConfig)
    main_quest: MainQuestConfig = field(default_factory=MainQuestConfig)
    daily: DailyRoutineConfig = field(default_factory=DailyRoutineConfig)


def _deep_merge(
    base: dict[str, Any],
    override: dict[str, Any],
    *,
    _path: str = "",
) -> dict[str, Any]:
    """Recursively merge override mapping onto base mapping without mutating inputs."""
    merged = dict(base)
    for key, value in override.items():
        key_path = f"{_path}.{key}" if _path else str(key)
        if key not in merged:
            raise ValueError(f"Unknown configuration key: {key_path!r}")
        base_val = merged[key]
        if isinstance(base_val, dict):
            if value is None:
                continue
            if not isinstance(value, dict):
                raise ValueError(
                    f"Configuration section {key_path!r} must be a mapping, got {type(value).__name__}"
                )
            merged[key] = _deep_merge(base_val, value, _path=key_path)
        else:
            merged[key] = value
    return merged


def _construct_dataclass(cls: type[T], raw: Any, section_name: str) -> T:
    if isinstance(raw, cls):
        return raw
    if not isinstance(raw, dict):
        raise ValueError(
            f"Configuration section {section_name!r} must be a mapping, got {type(raw).__name__}"
        )
    allowed = {f.name for f in fields(cls)}
    unknown = sorted(str(k) for k in raw if k not in allowed)
    if unknown:
        joined = ", ".join(f"{section_name}.{k}" for k in unknown)
        raise ValueError(f"Unknown configuration key(s): {joined}")
    missing = [
        f.name
        for f in fields(cls)
        if f.default is MISSING and f.default_factory is MISSING and f.name not in raw
    ]
    if missing:
        joined = ", ".join(f"{section_name}.{k}" for k in missing)
        raise ValueError(f"Missing required configuration key(s): {joined}")
    return cls(**raw)


def _coerce_string_list(raw: Any, key_path: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError(f"Configuration key {key_path!r} must be a list of strings")
    return list(raw)


def _section_dict(merged: dict[str, Any], section_name: str) -> dict[str, Any]:
    raw = merged.get(section_name)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(
            f"Configuration section {section_name!r} must be a mapping, got {type(raw).__name__}"
        )
    return dict(raw)


def _build_config(merged: dict[str, Any]) -> AppConfig:
    """Construct typed AppConfig dataclasses from a merged configuration dictionary."""
    if not isinstance(merged, dict):
        raise ValueError(
            f"Configuration root must be a mapping, got {type(merged).__name__}"
        )
    top_allowed = {f.name for f in fields(AppConfig)}
    top_unknown = sorted(str(k) for k in merged if k not in top_allowed)
    if top_unknown:
        raise ValueError(f"Unknown configuration key(s): {', '.join(top_unknown)}")

    window_raw = _section_dict(merged, "window")
    if "canonical_size" in window_raw:
        canonical_size = window_raw["canonical_size"]
        if (
            not isinstance(canonical_size, (list, tuple))
            or len(canonical_size) != 2
            or any(not isinstance(dim, int) or isinstance(dim, bool) for dim in canonical_size)
        ):
            raise ValueError("window.canonical_size must be a 2-element [width, height] sequence")
        window_raw["canonical_size"] = (int(canonical_size[0]), int(canonical_size[1]))

    section_list_fields = (
        ("route", "priority"),
        ("shop", "priority_relics"),
        ("event", "priority"),
        ("support", "type_priority"),
    )
    sections = {name: _section_dict(merged, name) for name, _ in section_list_fields}
    for name, list_key in section_list_fields:
        if list_key in sections[name]:
            sections[name][list_key] = _coerce_string_list(
                sections[name][list_key], f"{name}.{list_key}"
            )

    tune_up_raw = _section_dict(merged, "tune_up")
    if "priority_queue" in tune_up_raw:
        queue_raw = tune_up_raw["priority_queue"]
        if queue_raw is None:
            queue_raw = []
        if not isinstance(queue_raw, list):
            raise ValueError("tune_up.priority_queue must be a list of rule mappings")
        tune_up_raw["priority_queue"] = [
            _construct_dataclass(TuneUpRule, entry, f"tune_up.priority_queue[{idx}]")
            for idx, entry in enumerate(queue_raw)
        ]

    return AppConfig(
        window=_construct_dataclass(WindowConfig, window_raw, "window"),
        start_area=_construct_dataclass(
            StartAreaConfig, _section_dict(merged, "start_area"), "start_area"
        ),
        combat=_construct_dataclass(
            CombatConfig, _section_dict(merged, "combat"), "combat"
        ),
        route=_construct_dataclass(RouteConfig, sections["route"], "route"),
        relic_priority=_coerce_string_list(merged.get("relic_priority"), "relic_priority"),
        shop=_construct_dataclass(ShopConfig, sections["shop"], "shop"),
        event=_construct_dataclass(EventConfig, sections["event"], "event"),
        support=_construct_dataclass(SupportConfig, sections["support"], "support"),
        tune_up=_construct_dataclass(TuneUpConfig, tune_up_raw, "tune_up"),
        runner=_construct_dataclass(
            RunnerConfig, _section_dict(merged, "runner"), "runner"
        ),
        simulation=_construct_dataclass(
            SimulationConfig, _section_dict(merged, "simulation"), "simulation"
        ),
        extracurricular=_construct_dataclass(
            ExtracurricularConfig,
            _section_dict(merged, "extracurricular"),
            "extracurricular",
        ),
        exercises=_construct_dataclass(
            ExercisesConfig, _section_dict(merged, "exercises"), "exercises"
        ),
        main_quest=_construct_dataclass(
            MainQuestConfig, _section_dict(merged, "main_quest"), "main_quest"
        ),
        daily=_construct_dataclass(
            DailyRoutineConfig, _section_dict(merged, "daily"), "daily"
        ),
    )


def validate_config(cfg: AppConfig) -> None:
    """Validate configuration invariants and raise ValueError on invalid values."""
    w, h = cfg.window.canonical_size
    if w <= 0 or h <= 0:
        raise ValueError("window.canonical_size dimensions must be positive")
    if cfg.window.screenshot_interval_sec <= 0:
        raise ValueError("window.screenshot_interval_sec must be positive")
    if cfg.window.click_cooldown_sec < 0.5:
        raise ValueError("window.click_cooldown_sec must be >= 0.5")
    if cfg.window.mouse_down_ms <= 0:
        raise ValueError("window.mouse_down_ms must be positive")
    if cfg.window.pre_click_settle_ms < 0 or cfg.window.post_click_settle_ms < 0:
        raise ValueError("window pre/post_click_settle_ms must be non-negative")
    if cfg.window.native_delivery_mode not in VALID_NATIVE_DELIVERY_MODES:
        raise ValueError(
            f"Invalid window.native_delivery_mode {cfg.window.native_delivery_mode!r}; "
            f"expected one of {VALID_NATIVE_DELIVERY_MODES}"
        )

    if cfg.start_area.mode not in VALID_START_AREA_MODES:
        raise ValueError(
            f"Invalid start_area.mode {cfg.start_area.mode!r}; expected one of {VALID_START_AREA_MODES}"
        )
    if cfg.start_area.mode == "fixed" and cfg.start_area.target_area < 1:
        raise ValueError("start_area.target_area must be >= 1 in fixed mode")
    if cfg.start_area.target_area < 0:
        raise ValueError("start_area.target_area must be >= 0")

    if cfg.combat.on_defeat not in VALID_DEFEAT_MODES:
        raise ValueError(
            f"Invalid combat.on_defeat {cfg.combat.on_defeat!r}; expected one of {VALID_DEFEAT_MODES}"
        )

    if cfg.route.auto_give_up_after_battles < 0:
        raise ValueError("route.auto_give_up_after_battles must be >= 0")

    if cfg.tune_up.spend_mode not in VALID_SPEND_MODES:
        raise ValueError(
            f"Invalid tune_up.spend_mode {cfg.tune_up.spend_mode!r}; expected one of {VALID_SPEND_MODES}"
        )
    for rule in cfg.tune_up.priority_queue:
        if rule.spend_mode is not None and rule.spend_mode not in VALID_SPEND_MODES:
            raise ValueError(
                f"Invalid rule.spend_mode {rule.spend_mode!r} for {rule.item!r}; "
                f"expected one of {VALID_SPEND_MODES}"
            )
        if rule.target_mode not in VALID_TARGET_MODES:
            raise ValueError(
                f"Invalid rule.target_mode {rule.target_mode!r} for {rule.item!r}; "
                f"expected one of {VALID_TARGET_MODES}"
            )
        if rule.target_level < 0:
            raise ValueError(f"rule.target_level must be >= 0 for {rule.item!r}")
    if cfg.tune_up.max_clicks_per_item < 1:
        raise ValueError("tune_up.max_clicks_per_item must be >= 1")

    if cfg.runner.stall_timeout_sec <= 0:
        raise ValueError("runner.stall_timeout_sec must be positive")
    if cfg.runner.max_runs < 0:
        raise ValueError("runner.max_runs must be >= 0")

    if cfg.simulation.tower not in VALID_SIM_TOWERS:
        raise ValueError(
            f"Invalid simulation.tower {cfg.simulation.tower!r}; expected one of {VALID_SIM_TOWERS}"
        )
    if cfg.simulation.auto_formation not in VALID_SIM_FORMATIONS:
        raise ValueError(
            f"Invalid simulation.auto_formation {cfg.simulation.auto_formation!r}; "
            f"expected one of {VALID_SIM_FORMATIONS}"
        )
    if cfg.simulation.max_defeat_retries < 0:
        raise ValueError("simulation.max_defeat_retries must be >= 0")

    if cfg.exercises.difficulty not in VALID_EXERCISE_DIFFICULTIES:
        raise ValueError(
            f"Invalid exercises.difficulty {cfg.exercises.difficulty!r}; "
            f"expected one of {VALID_EXERCISE_DIFFICULTIES}"
        )
    if cfg.exercises.auto_formation not in VALID_SIM_FORMATIONS:
        raise ValueError(
            f"Invalid exercises.auto_formation {cfg.exercises.auto_formation!r}; "
            f"expected one of {VALID_SIM_FORMATIONS}"
        )
    if cfg.exercises.max_defeat_retries < 0:
        raise ValueError("exercises.max_defeat_retries must be >= 0")

    if cfg.main_quest.mode not in VALID_MAIN_QUEST_MODES:
        raise ValueError(
            f"Invalid main_quest.mode {cfg.main_quest.mode!r}; "
            f"expected one of {VALID_MAIN_QUEST_MODES}"
        )
    if cfg.main_quest.auto_formation not in VALID_SIM_FORMATIONS:
        raise ValueError(
            f"Invalid main_quest.auto_formation {cfg.main_quest.auto_formation!r}; "
            f"expected one of {VALID_SIM_FORMATIONS}"
        )
    if cfg.main_quest.max_defeat_retries < 0:
        raise ValueError("main_quest.max_defeat_retries must be >= 0")


def load_config(path: Path) -> AppConfig:
    """Load YAML configuration from `path`, deep-merge over defaults, and validate."""
    raw_text = Path(path).read_text(encoding="utf-8")
    loaded = yaml.safe_load(raw_text)
    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise ValueError(f"Configuration root in {path} must be a mapping")

    override = dict(loaded)
    if "relic" in override:
        relic_section = override.pop("relic")
        if relic_section is not None:
            if not isinstance(relic_section, dict):
                raise ValueError(
                    f"Configuration section 'relic' must be a mapping, got {type(relic_section).__name__}"
                )
            unknown_relic = sorted(str(k) for k in relic_section if k != "priority")
            if unknown_relic:
                joined = ", ".join(f"relic.{k}" for k in unknown_relic)
                raise ValueError(f"Unknown configuration key(s): {joined}")
            if "priority" in relic_section:
                if "relic_priority" in override:
                    raise ValueError(
                        "Cannot specify both 'relic.priority' and 'relic_priority'"
                    )
                override["relic_priority"] = relic_section["priority"]

    defaults = asdict(AppConfig())
    merged = _deep_merge(defaults, override)
    cfg = _build_config(merged)
    validate_config(cfg)
    return cfg


def _to_yaml_safe(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_to_yaml_safe(item) for item in value]
    if isinstance(value, list):
        return [_to_yaml_safe(item) for item in value]
    if isinstance(value, dict):
        return {k: _to_yaml_safe(v) for k, v in value.items()}
    return value


def save_config(cfg: AppConfig, path: Path) -> None:
    """Validate and serialize `cfg` to a UTF-8 YAML file readable by `load_config`."""
    validate_config(cfg)
    payload = _to_yaml_safe(asdict(cfg))
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
