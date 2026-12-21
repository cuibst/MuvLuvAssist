"""Persistent Gacha pull history archive, summary stats, and CSV exporter (Issue #7)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

CSV_COLUMNS: tuple[str, ...] = (
    "roll_id",
    "rolled_at",
    "banner_name",
    "banner_type",
    "slot",
    "character_master_id",
    "character_name",
    "rarity",
    "is_style_card",
    "is_free",
    "is_paid_only",
)


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _as_optional_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        s = value.strip()
        if s.lstrip("-").isdigit():
            return int(s)
    return None


@dataclass(frozen=True)
class GachaPullEntry:
    """Single pull result inside a gacha roll."""

    slot: int
    character_master_id: int
    character_name: str
    rarity: int
    is_style_card: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "character_master_id": self.character_master_id,
            "character_name": self.character_name,
            "rarity": self.rarity,
            "is_style_card": self.is_style_card,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> GachaPullEntry:
        return cls(
            slot=_as_int(raw.get("slot"), 0),
            character_master_id=_as_int(raw.get("character_master_id"), 0),
            character_name=str(raw.get("character_name") or "").strip(),
            rarity=_as_int(raw.get("rarity"), 0),
            is_style_card=bool(raw.get("is_style_card", False)),
        )


@dataclass(frozen=True)
class GachaRollRecord:
    """One persisted gacha roll containing 1..N pull results."""

    id: int
    rolled_at: str
    gacha_detail_master_id: int
    gacha_master_id: int
    banner_name: str
    banner_type: str
    is_free: bool = False
    is_paid_only: bool = False
    results: list[GachaPullEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "rolled_at": self.rolled_at,
            "gacha_detail_master_id": self.gacha_detail_master_id,
            "gacha_master_id": self.gacha_master_id,
            "banner_name": self.banner_name,
            "banner_type": self.banner_type,
            "is_free": self.is_free,
            "is_paid_only": self.is_paid_only,
            "results": [entry.to_dict() for entry in self.results],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> GachaRollRecord | None:
        roll_id = _as_optional_int(raw.get("id"))
        if roll_id is None:
            return None
        raw_results = raw.get("results")
        entries: list[GachaPullEntry] = []
        if isinstance(raw_results, list):
            for item in raw_results:
                if isinstance(item, dict):
                    entries.append(GachaPullEntry.from_dict(item))
        entries.sort(key=lambda e: e.slot)
        gacha_master_id = _as_int(raw.get("gacha_master_id"), 0)
        banner_name = str(raw.get("banner_name") or "").strip()
        if not banner_name and gacha_master_id > 0:
            banner_name = f"Banner #{gacha_master_id}"
        return cls(
            id=roll_id,
            rolled_at=str(raw.get("rolled_at") or "").strip(),
            gacha_detail_master_id=_as_int(raw.get("gacha_detail_master_id"), 0),
            gacha_master_id=gacha_master_id,
            banner_name=banner_name,
            banner_type=str(raw.get("banner_type") or "").strip(),
            is_free=bool(raw.get("is_free", False)),
            is_paid_only=bool(raw.get("is_paid_only", False)),
            results=entries,
        )


@dataclass(frozen=True)
class BannerPullSummary:
    """Aggregated pull statistics and pity counter for a banner (or all banners)."""

    banner_name: str
    total_rolls: int
    total_pulls: int
    ssr_count: int
    sr_count: int
    r_count: int
    style_card_count: int
    ssr_rate_pct: float
    pulls_since_last_ssr: int
    latest_rolled_at: str


class GachaHistoryStore:
    """Deduplicated persistent archive of gacha rolls sorted newest-first by roll id."""

    def __init__(self, rolls: list[GachaRollRecord] | None = None) -> None:
        self._rolls_by_id: dict[int, GachaRollRecord] = {}
        if rolls:
            for rec in rolls:
                self._rolls_by_id[rec.id] = rec

    @property
    def rolls(self) -> list[GachaRollRecord]:
        return sorted(self._rolls_by_id.values(), key=lambda r: r.id, reverse=True)

    def banner_names(self) -> list[str]:
        names = {r.banner_name for r in self._rolls_by_id.values() if r.banner_name}
        return sorted(names)

    def filtered_rolls(self, banner_name: str | None = None) -> list[GachaRollRecord]:
        ordered = self.rolls
        if banner_name is None or not banner_name.strip() or banner_name == "All Banners":
            return ordered
        target = banner_name.strip()
        return [r for r in ordered if r.banner_name == target]

    def merge_rolls(self, raw_rolls: list[dict[str, Any]]) -> tuple[int, int]:
        """Merge raw roll dicts deduplicated by `id`, preserving older archived rolls.

        Returns `(added_count, total_count)`.
        """
        added = 0
        for raw in raw_rolls:
            if not isinstance(raw, dict):
                continue
            record = GachaRollRecord.from_dict(raw)
            if record is None:
                continue
            if record.id not in self._rolls_by_id:
                self._rolls_by_id[record.id] = record
                added += 1
        return added, len(self._rolls_by_id)

    def to_dict(self) -> dict[str, Any]:
        return {"rolls": [r.to_dict() for r in self.rolls]}


def load_gacha_history(path: Path) -> GachaHistoryStore:
    """Load `GachaHistoryStore` from JSON; return an empty store if missing or invalid."""
    store = GachaHistoryStore()
    if not path.is_file():
        return store
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return store
    if isinstance(payload, dict) and isinstance(payload.get("rolls"), list):
        store.merge_rolls(payload["rolls"])
    elif isinstance(payload, list):
        store.merge_rolls(payload)
    return store


def save_gacha_history(store: GachaHistoryStore, path: Path) -> None:
    """Persist `GachaHistoryStore` as UTF-8 JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(store.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def compute_summary(
    rolls: list[GachaRollRecord],
    banner_name: str = "All Banners",
) -> BannerPullSummary:
    """Compute pull counts, SSR rate, and pity counter (`pulls_since_last_ssr`) for `rolls`."""
    ordered = sorted(rolls, key=lambda r: r.id, reverse=True)
    total_rolls = len(ordered)
    total_pulls = 0
    ssr_count = 0
    sr_count = 0
    r_count = 0
    style_card_count = 0
    pulls_since_last_ssr = 0
    found_ssr = False

    for roll in ordered:
        for entry in sorted(roll.results, key=lambda e: e.slot, reverse=True):
            total_pulls += 1
            if entry.is_style_card:
                style_card_count += 1
            if entry.rarity >= 5:
                ssr_count += 1
                found_ssr = True
            elif entry.rarity in (3, 4):
                sr_count += 1
            else:
                r_count += 1
            if not found_ssr:
                pulls_since_last_ssr += 1

    ssr_rate_pct = round((ssr_count / total_pulls) * 100.0, 2) if total_pulls > 0 else 0.0
    latest_rolled_at = ordered[0].rolled_at if ordered else ""
    return BannerPullSummary(
        banner_name=banner_name,
        total_rolls=total_rolls,
        total_pulls=total_pulls,
        ssr_count=ssr_count,
        sr_count=sr_count,
        r_count=r_count,
        style_card_count=style_card_count,
        ssr_rate_pct=ssr_rate_pct,
        pulls_since_last_ssr=pulls_since_last_ssr,
        latest_rolled_at=latest_rolled_at,
    )


def summarize_by_banner(
    store: GachaHistoryStore,
    banner_name: str | None = None,
) -> list[BannerPullSummary]:
    """Return `BannerPullSummary` entries per banner (or a single filtered summary)."""
    if banner_name is not None and banner_name.strip() and banner_name != "All Banners":
        filtered = store.filtered_rolls(banner_name)
        return [compute_summary(filtered, banner_name.strip())]

    grouped: dict[str, list[GachaRollRecord]] = {}
    for roll in store.rolls:
        key = roll.banner_name or f"Banner #{roll.gacha_master_id}"
        grouped.setdefault(key, []).append(roll)

    summaries = [compute_summary(group, name) for name, group in grouped.items()]
    summaries.sort(key=lambda s: (s.latest_rolled_at, s.banner_name), reverse=True)
    return summaries


def export_gacha_history_csv(
    store: GachaHistoryStore,
    path: Path,
    banner_name: str | None = None,
) -> int:
    """Export gacha pull history rows to UTF-8 CSV and return the number of rows written."""
    rolls = store.filtered_rolls(banner_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    row_count = 0
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        for roll in rolls:
            for entry in sorted(roll.results, key=lambda e: e.slot):
                writer.writerow(
                    [
                        roll.id,
                        roll.rolled_at,
                        roll.banner_name,
                        roll.banner_type,
                        entry.slot,
                        entry.character_master_id,
                        entry.character_name,
                        entry.rarity,
                        entry.is_style_card,
                        roll.is_free,
                        roll.is_paid_only,
                    ]
                )
                row_count += 1
    return row_count


__all__ = [
    "BannerPullSummary",
    "CSV_COLUMNS",
    "GachaHistoryStore",
    "GachaPullEntry",
    "GachaRollRecord",
    "compute_summary",
    "export_gacha_history_csv",
    "load_gacha_history",
    "save_gacha_history",
    "summarize_by_banner",
]
