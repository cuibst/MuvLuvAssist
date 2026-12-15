"""Persistent area-aware Tune-up progress tracker (`tuneup_state.json`)."""

from __future__ import annotations

from collections.abc import Sequence
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

_LV_RATIO_RE = re.compile(r"Lv\s*(\d+)\s*/\s*(\d+)", re.IGNORECASE)

_TAB_ALIASES: dict[str, str] = {
    "daily": "Daily",
    "type gear": "Type Gear",
    "type_gear": "Type Gear",
    "typegear": "Type Gear",
    "typeequipment": "Type Gear",
    "mining": "Mining",
    "artifacts": "Artifacts",
    "artifact": "Artifacts",
}

_KIND_TO_TAB: dict[str, str] = {
    "daily": "Daily",
    "type_gear": "Type Gear",
    "mining": "Mining",
    "artifact": "Artifacts",
}

_SUBTAB_ALIASES: dict[str, str] = {
    "energy": "en",
    "agility": "agile",
    "phys": "physical",
    "phys.": "physical",
}

_CANONICAL_SUBTAB_DISPLAY: dict[str, str] = {
    "physical": "Physical",
    "en": "EN",
    "agile": "Agile",
    "skill report i": "Skill Report I",
    "skill report ii": "Skill Report II",
    "disk": "Disk",
    "unit": "Unit",
}

_DAILY_ITEM_ALIASES: dict[str, tuple[str, ...]] = {
    "disk": ("disk", "disc", "update disc"),
    "disc": ("disk", "disc", "update disc"),
    "update disc": ("disk", "disc", "update disc"),
    "unit": ("unit", "update unit"),
    "update unit": ("unit", "update unit"),
}


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _normalize_match_name(text: str) -> str:
    return re.sub(r"[.\s]+", " ", (text or "").strip().lower()).strip()


def _norm_sub_alias(text: str) -> str:
    collapsed = _normalize_text(text)
    collapsed = re.sub(r"(?<=\s)(?:il|li|ll|11)$", "ii", collapsed)
    collapsed = re.sub(r"(?<=\s)[l1]$", "i", collapsed)
    return _SUBTAB_ALIASES.get(collapsed, collapsed)


def _resolve_option_tab(opt: dict[str, Any]) -> str | None:
    kind = str(opt.get("kind") or "").strip().lower()
    if kind in _KIND_TO_TAB:
        return _KIND_TO_TAB[kind]
    cat = _normalize_text(str(opt.get("category") or ""))
    return _TAB_ALIASES.get(cat)


def _match_live_option_for_target(
    tab: str,
    sub_tab: str | None,
    item: str,
    live_options: Sequence[dict[str, Any]],
) -> dict[str, Any] | None:
    canon_tab = _TAB_ALIASES.get(_normalize_text(tab))
    want_item = _normalize_match_name(item)
    if not canon_tab or not want_item:
        return None
    want_sub = _norm_sub_alias(sub_tab) if sub_tab else ""
    want_aliases = _DAILY_ITEM_ALIASES.get(want_item, (want_item,))

    best: dict[str, Any] | None = None
    for opt in live_options:
        if not isinstance(opt, dict):
            continue
        opt_tab = _resolve_option_tab(opt)
        if opt_tab and opt_tab != canon_tab:
            continue
        opt_name = _normalize_match_name(str(opt.get("name") or ""))
        if not opt_name:
            continue
        is_exact = opt_name == want_item or opt_name in want_aliases
        if want_sub:
            opt_sub = _norm_sub_alias(str(opt.get("sub_tab") or ""))
            if opt_sub:
                if opt_sub != want_sub:
                    continue
            elif opt.get("kind") == "daily":
                if not is_exact:
                    continue
            else:
                continue
        if is_exact:
            return opt
        if any(alias in opt_name or opt_name in alias for alias in want_aliases):
            best = opt
    return best


def parse_level_ratio(level_text: str) -> tuple[int | None, int | None]:
    """Parse `(current_lv, max_lv)` from OCR text like `'Lv20/50'`."""
    m = _LV_RATIO_RE.search(level_text or "")
    if m is None:
        return None, None
    return int(m.group(1)), int(m.group(2))


def _item_key(tab: str, sub_tab: str | None, item: str) -> str:
    return f"{tab}|{sub_tab or ''}|{item}"


@dataclass
class ItemProgress:
    """Saved level, max status, and last known x1 Ore cost for a single Tune-up item."""

    current_lv: int | None = None
    max_lv: int | None = None
    is_maxed: bool = False
    last_cost: int | None = None


@dataclass
class TuneUpTracker:
    """Persists Tune-up item levels/maxed state across restarts with area-cap invalidation."""

    path: Path
    last_area: int = 0
    daily_date: str = ""
    daily_exhausted: dict[str, bool] = field(default_factory=dict)
    items: dict[str, ItemProgress] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> TuneUpTracker:
        tracker = cls(path=Path(path))
        if tracker.path.is_file():
            try:
                raw = json.loads(tracker.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    tracker.last_area = int(raw.get("last_area", 0) or 0)
                    tracker.daily_date = str(raw.get("daily_date", "") or "")
                    de = raw.get("daily_exhausted", {})
                    if isinstance(de, dict):
                        tracker.daily_exhausted = {str(k): bool(v) for k, v in de.items()}
                    raw_items = raw.get("items", {})
                    if isinstance(raw_items, dict):
                        for k, v in raw_items.items():
                            if isinstance(v, dict):
                                tracker.items[str(k)] = ItemProgress(
                                    current_lv=v.get("current_lv"),
                                    max_lv=v.get("max_lv"),
                                    is_maxed=bool(v.get("is_maxed", False)),
                                    last_cost=v.get("last_cost"),
                                )
            except (OSError, ValueError, TypeError):
                pass
        tracker.rollover_daily_if_needed()
        return tracker

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "last_area": self.last_area,
            "daily_date": self.daily_date,
            "daily_exhausted": self.daily_exhausted,
            "items": {k: asdict(v) for k, v in self.items.items()},
        }
        self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def rollover_daily_if_needed(self, today_iso: str | None = None) -> bool:
        today = today_iso or date.today().isoformat()
        if self.daily_date != today:
            self.daily_date = today
            self.daily_exhausted.clear()
            return True
        return False

    def on_area_seen(self, area: int) -> bool:
        """Invalidate `is_maxed` flags when Maze Dive progresses to a higher Area."""
        if area <= self.last_area:
            return False
        self.last_area = area
        for prog in self.items.values():
            prog.is_maxed = False
        self.save()
        return True

    def reset(self) -> None:
        self.last_area = 0
        self.daily_date = date.today().isoformat()
        self.daily_exhausted.clear()
        self.items.clear()
        self.save()

    def mark_daily_exhausted(self, sub_tab: str | None) -> None:
        self.rollover_daily_if_needed()
        self.daily_exhausted[sub_tab or ""] = True
        self.save()

    def record_item(
        self,
        tab: str,
        sub_tab: str | None,
        item: str,
        *,
        current_lv: int | None = None,
        max_lv: int | None = None,
        is_maxed: bool = False,
        last_cost: int | None = None,
    ) -> None:
        key = _item_key(tab, sub_tab, item)
        prev = self.items.get(key) or ItemProgress()
        self.items[key] = ItemProgress(
            current_lv=current_lv if current_lv is not None else prev.current_lv,
            max_lv=max_lv if max_lv is not None else prev.max_lv,
            is_maxed=is_maxed,
            last_cost=last_cost if last_cost is not None else prev.last_cost,
        )
        self.save()

    def sync_from_live_options(
        self,
        live_options: Sequence[dict[str, Any]],
        rules: Sequence[Any] = (),
        *,
        limit_was_increased: bool = False,
    ) -> bool:
        """Synchronize tracked item levels, cap status, and x1 costs from live MemoryDB options."""
        changed = False
        if limit_was_increased:
            for prog in self.items.values():
                if prog.is_maxed:
                    prog.is_maxed = False
                    changed = True

        def _apply_opt_to_key(key: str, opt: dict[str, Any]) -> None:
            nonlocal changed
            cur_lv = opt.get("current_level")
            max_lv = opt.get("max_level")
            cost_x1 = opt.get("cost_x1")
            valid_cur = cur_lv if isinstance(cur_lv, int) and not isinstance(cur_lv, bool) else None
            valid_max = (
                max_lv
                if isinstance(max_lv, int) and not isinstance(max_lv, bool) and max_lv > 0
                else None
            )
            valid_cost = (
                cost_x1
                if isinstance(cost_x1, int) and not isinstance(cost_x1, bool) and cost_x1 > 0
                else None
            )
            has_levels = valid_cur is not None and valid_max is not None

            prev = self.items.get(key)
            new_cur = valid_cur if valid_cur is not None else (prev.current_lv if prev else None)
            new_max = valid_max if valid_max is not None else (prev.max_lv if prev else None)
            new_maxed = (
                (valid_cur >= valid_max)
                if has_levels
                else (prev.is_maxed if prev else False)
            )
            new_cost = valid_cost if valid_cost is not None else (prev.last_cost if prev else None)

            updated = ItemProgress(
                current_lv=new_cur,
                max_lv=new_max,
                is_maxed=new_maxed,
                last_cost=new_cost,
            )
            if prev != updated:
                self.items[key] = updated
                changed = True

        def _clear_daily_if_available(sub_tab: str | None, opt: dict[str, Any]) -> None:
            nonlocal changed
            rem_lim = opt.get("remaining_limit")
            if isinstance(rem_lim, int) and not isinstance(rem_lim, bool) and rem_lim > 0:
                self.rollover_daily_if_needed()
                for candidate in (sub_tab or "", _CANONICAL_SUBTAB_DISPLAY.get(_norm_sub_alias(sub_tab or ""), sub_tab or ""), ""):
                    if self.daily_exhausted.pop(candidate, None):
                        changed = True

        for opt in live_options:
            if not isinstance(opt, dict):
                continue
            opt_tab = _resolve_option_tab(opt)
            opt_name = str(opt.get("name") or "").strip()
            if not opt_tab or not opt_name:
                continue
            raw_sub = str(opt.get("sub_tab") or "").strip()
            canon_sub = (
                _CANONICAL_SUBTAB_DISPLAY.get(_norm_sub_alias(raw_sub), raw_sub)
                if raw_sub
                else None
            )
            _apply_opt_to_key(_item_key(opt_tab, canon_sub, opt_name), opt)
            if opt_tab == "Daily":
                _clear_daily_if_available(raw_sub or None, opt)

        for rule in rules:
            raw_tab = str(getattr(rule, "tab", "") or "")
            canon_tab = _TAB_ALIASES.get(_normalize_text(raw_tab))
            rule_sub = getattr(rule, "sub_tab", None)
            rule_item = str(getattr(rule, "item", "") or "")
            if not canon_tab or not rule_item:
                continue
            matched = _match_live_option_for_target(canon_tab, rule_sub, rule_item, live_options)
            if matched is not None:
                _apply_opt_to_key(_item_key(canon_tab, rule_sub, rule_item), matched)
                if canon_tab == "Daily":
                    _clear_daily_if_available(rule_sub, matched)

        for existing_key in list(self.items.keys()):
            parts = existing_key.split("|", 2)
            if len(parts) != 3:
                continue
            ex_tab, ex_sub, ex_item = parts
            matched = _match_live_option_for_target(
                ex_tab, ex_sub or None, ex_item, live_options
            )
            if matched is not None:
                _apply_opt_to_key(existing_key, matched)

        if changed:
            self.save()
        return changed

    def get_known_cost(self, tab: str, sub_tab: str | None, item: str) -> int | None:
        """Return the last recorded single-upgrade Ore cost for an item, if known."""
        prog = self.items.get(_item_key(tab, sub_tab, item))
        if prog is None or prog.last_cost is None or prog.last_cost <= 0:
            return None
        return int(prog.last_cost)

    def is_item_done(
        self,
        tab: str,
        sub_tab: str | None,
        item: str,
        *,
        target_mode: str = "max",
        target_level: int = 0,
    ) -> bool:
        if target_mode == "skip":
            return True
        if tab == "Daily":
            self.rollover_daily_if_needed()
            return bool(self.daily_exhausted.get(sub_tab or "", False))
        prog = self.items.get(_item_key(tab, sub_tab, item))
        if prog is None:
            return False
        if prog.is_maxed:
            return True
        if (
            target_mode == "level"
            and target_level > 0
            and prog.current_lv is not None
            and prog.current_lv >= target_level
        ):
            return True
        return False
