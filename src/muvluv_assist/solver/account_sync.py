"""Full live account snapshot parser, persistence, and summary helpers (Milestone 1)."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any


@dataclass
class AccountSnapshot:
    """Structured live snapshot of a player's account from MemoryDB (`GET /account`)."""

    characters: list[dict[str, Any]] = field(default_factory=list)
    character_skills: list[dict[str, Any]] = field(default_factory=list)
    memories: list[dict[str, Any]] = field(default_factory=list)
    modules: list[dict[str, Any]] = field(default_factory=list)
    actuators: list[dict[str, Any]] = field(default_factory=list)
    minings: list[dict[str, Any]] = field(default_factory=list)
    volunteers: list[dict[str, Any]] = field(default_factory=list)
    missions: list[dict[str, Any]] = field(default_factory=list)
    items: list[dict[str, Any]] = field(default_factory=list)
    currencies: list[dict[str, Any]] = field(default_factory=list)
    gacha_rolls: list[dict[str, Any]] = field(default_factory=list)

    @property
    def mining_level(self) -> int:
        if not self.minings:
            return 0
        return max(int(m.get("current_level", 0) or 0) for m in self.minings)

    @property
    def active_volunteers(self) -> int:
        return sum(1 for v in self.volunteers if v.get("started_at"))

    @property
    def claimable_missions(self) -> int:
        return sum(
            1
            for m in self.missions
            if bool(m.get("is_cleared")) and not bool(m.get("is_reward_received"))
        )

    @property
    def money(self) -> int:
        return sum(int(c.get("money", 0) or 0) for c in self.currencies)

    @property
    def free_gem(self) -> int:
        return sum(int(c.get("free_gem", 0) or 0) for c in self.currencies)

    def to_dict(self) -> dict[str, Any]:
        return {
            "characters": self.characters,
            "character_skills": self.character_skills,
            "memories": self.memories,
            "modules": self.modules,
            "actuators": self.actuators,
            "minings": self.minings,
            "volunteers": self.volunteers,
            "missions": self.missions,
            "items": self.items,
            "currencies": self.currencies,
            "gacha_rolls": self.gacha_rolls,
        }


def parse_account_snapshot(payload: dict[str, Any]) -> AccountSnapshot:
    """Parse a `/account` JSON payload into an ``AccountSnapshot``."""

    def _list(key: str) -> list[dict[str, Any]]:
        raw = payload.get(key)
        if not isinstance(raw, list):
            return []
        return [row for row in raw if isinstance(row, dict)]

    return AccountSnapshot(
        characters=_list("characters"),
        character_skills=_list("character_skills"),
        memories=_list("memories"),
        modules=_list("modules"),
        actuators=_list("actuators"),
        minings=_list("minings"),
        volunteers=_list("volunteers"),
        missions=_list("missions"),
        items=_list("items"),
        currencies=_list("currencies"),
        gacha_rolls=_list("gacha_rolls"),
    )


def save_account_snapshot(snapshot: AccountSnapshot, path: Path) -> None:
    """Persist ``AccountSnapshot`` to JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(snapshot.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_account_snapshot(path: Path) -> AccountSnapshot | None:
    """Load a previously saved ``AccountSnapshot`` from JSON, or return ``None``."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return parse_account_snapshot(data)


def format_account_summary(snapshot: AccountSnapshot) -> str:
    """Return a concise player-friendly one-line summary of the synced account."""
    parts = [
        f"{len(snapshot.characters)} units",
        f"{len(snapshot.character_skills)} skills",
        f"{len(snapshot.memories)} memories",
        f"{len(snapshot.modules)} modules",
        f"{len(snapshot.actuators)} actuators",
    ]
    if snapshot.mining_level > 0:
        parts.append(f"Mining Lv.{snapshot.mining_level}")
    if snapshot.volunteers:
        parts.append(f"{snapshot.active_volunteers}/{len(snapshot.volunteers)} volunteers active")
    if snapshot.claimable_missions > 0:
        parts.append(f"{snapshot.claimable_missions} claimable missions")
    return " | ".join(parts)
