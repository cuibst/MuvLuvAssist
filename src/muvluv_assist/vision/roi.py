"""Canonical 1920x1013 ROIs, click coordinates, proportional scaling, and cropping."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

CANONICAL_SIZE: tuple[int, int] = (1920, 1013)


@dataclass(frozen=True)
class Box:
    """Axis-aligned integer bounding box `(x1, y1, x2, y2)` in pixel coordinates."""

    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def center(self) -> tuple[int, int]:
        """Return the integer midpoint `(cx, cy)` of the box."""
        return ((self.x1 + self.x2) // 2, (self.y1 + self.y2) // 2)

    @property
    def width(self) -> int:
        """Return non-negative box width in pixels."""
        return max(0, self.x2 - self.x1)

    @property
    def height(self) -> int:
        """Return non-negative box height in pixels."""
        return max(0, self.y2 - self.y1)


# --- Headers & status bars (1920x1013) ---
HEADER_TITLE_BOX = Box(640, 8, 1280, 115)
TOP_LEFT_BADGE_BOX = Box(130, 18, 460, 84)
PROGRESS_BOX = Box(70, 28, 420, 88)
ORE_PILL_BOX = Box(1650, 45, 1860, 108)
START_AREA_DIGITS_BOX = Box(1300, 265, 1735, 425)
BOTTOM_RIGHT_CTA_BOX = Box(1530, 800, 1845, 985)
COMBAT_SKIP_BOX = Box(1715, 65, 1890, 128)

# --- Popups & navigation ---
PROMO_CLOSE_X: tuple[int, int] = (1805, 65)
PROMO_OK_CENTER: tuple[int, int] = (960, 900)
BOTTOM_NAV_QUEST_PT: tuple[int, int] = (1158, 953)
QUEST_MAZE_DIVE_PT: tuple[int, int] = (1577, 400)
QUEST_SIMULATE_BATTLE_PT: tuple[int, int] = (1245, 590)

# --- Battle Simulation ---
SIM_BACK_PT: tuple[int, int] = (70, 50)
SIM_ALL_ATTRIBUTES_PT: tuple[int, int] = (960, 355)
SIM_AGGRESSIVE_PT: tuple[int, int] = (500, 590)
SIM_SMART_PT: tuple[int, int] = (1400, 590)
SIM_SHY_PT: tuple[int, int] = (500, 755)
SIM_CUTE_PT: tuple[int, int] = (1400, 755)
SIM_READY_CTA_PT: tuple[int, int] = (1740, 940)
SIM_READY_BTN_BOX = Box(1585, 895, 1895, 985)
SIM_STAGE_BOX = Box(1380, 900, 1580, 990)
SIM_ATTEMPTS_BOX = Box(1585, 855, 1895, 898)
SIM_PREP_AUTO_PT: tuple[int, int] = (1740, 835)
SIM_PREP_DEPLOY_PT: tuple[int, int] = (1740, 940)
SIM_AUTO_FORM_ATTACK_PT: tuple[int, int] = (750, 505)
SIM_AUTO_FORM_DEFENSE_PT: tuple[int, int] = (960, 505)
SIM_AUTO_FORM_BALANCE_PT: tuple[int, int] = (1170, 505)
SIM_AUTO_FORM_CANCEL_PT: tuple[int, int] = (960, 745)
SIM_AUTO_FORM_MEMORY_PT: tuple[int, int] = (710, 675)
SIM_AUTO_FORM_MEMORY_BOX = Box(695, 659, 725, 691)
SIM_AUTO_FORM_TITLE_BOX = Box(540, 320, 1380, 390)
SIM_FEATURE_UNLOCKED_TITLE_BOX = Box(640, 180, 1280, 265)
SIM_FEATURE_UNLOCKED_CLOSE_PT: tuple[int, int] = (960, 760)

# --- Lobby / Prep / Node actions ---
LOBBY_ARROW_LEFT_PT: tuple[int, int] = (990, 355)
LOBBY_ARROW_RIGHT_PT: tuple[int, int] = (1825, 355)
LOBBY_PREPARE_PT: tuple[int, int] = (1720, 830)
PREP_EXPLORE_PT: tuple[int, int] = (1728, 942)

RELIC_CARD_BOXES: tuple[Box, ...] = (
    Box(225, 185, 680, 775),
    Box(735, 185, 1185, 775),
    Box(1240, 185, 1695, 775),
)

ROUTE_BAND_Y: tuple[int, int] = (150, 760)
ROUTE_SELECT_BTN_PT: tuple[int, int] = (1697, 924)
MAZE_SUSPEND_BTN_PT: tuple[int, int] = (1440, 935)

EVENT_CHOICE_BOXES: tuple[Box, ...] = (
    Box(911, 595, 1821, 677),
    Box(911, 726, 1821, 808),
)

SHOP_CARD_BOXES: tuple[Box, ...] = (
    Box(578, 148, 1195, 342),
    Box(1205, 148, 1822, 342),
    Box(578, 348, 1195, 602),
    Box(1205, 348, 1822, 602),
    Box(578, 608, 1195, 862),
    Box(1205, 608, 1822, 862),
)

SUPPORT_LEAVE_PT: tuple[int, int] = (1760, 930)

# --- Tune-up ---
TUNEUP_TAB_PTS: dict[str, tuple[int, int]] = {
    "Daily": (105, 315),
    "Type Gear": (105, 435),
    "Mining": (105, 595),
    "Artifacts": (105, 720),
}
TUNEUP_SUBTAB_PTS: tuple[tuple[int, int], ...] = (
    (400, 175),
    (620, 175),
    (840, 175),
    (1055, 175),
)
TUNEUP_MULT_TEXT_BOX = Box(1640, 148, 1790, 198)
TUNEUP_MULT_CYCLE_PT: tuple[int, int] = (1805, 175)
TUNEUP_DAILY_LIMIT_BOX = Box(295, 815, 625, 870)
TUNEUP_CARD_SLOTS: tuple[Box, ...] = (
    Box(330, 220, 1060, 395),
    Box(1065, 220, 1795, 395),
    Box(330, 405, 1060, 581),
    Box(1065, 405, 1795, 581),
    Box(330, 590, 1060, 767),
    Box(1065, 590, 1795, 767),
)
TUNEUP_DONE_PT: tuple[int, int] = (1755, 931)
TUNEUP_EXIT_CONFIRM_BODY_BOX = Box(540, 410, 1380, 500)
TUNEUP_EXIT_CONFIRM_OK_PT: tuple[int, int] = (1125, 760)


def _validate_size(size: tuple[int, int]) -> tuple[int, int]:
    w, h = int(size[0]), int(size[1])
    if w <= 0 or h <= 0:
        raise ValueError(f"size dimensions must be positive, got {size!r}")
    return w, h


def scale_point(xy: tuple[int, int], size: tuple[int, int]) -> tuple[int, int]:
    """Scale a canonical `(1920, 1013)` point to `size` and clamp within `[0, size - 1]`."""
    w, h = _validate_size(size)
    canon_w, canon_h = CANONICAL_SIZE
    sx = int(xy[0] * w / canon_w)
    sy = int(xy[1] * h / canon_h)
    return (max(0, min(sx, w - 1)), max(0, min(sy, h - 1)))


def scale_box(box: Box, size: tuple[int, int]) -> Box:
    """Scale a canonical `Box` to `size`, guaranteeing `0 <= x1 < x2 <= w` and `0 <= y1 < y2 <= h`."""
    w, h = _validate_size(size)
    canon_w, canon_h = CANONICAL_SIZE
    x1 = max(0, min(int(box.x1 * w / canon_w), w - 1))
    y1 = max(0, min(int(box.y1 * h / canon_h), h - 1))
    x2 = max(x1 + 1, min(int(box.x2 * w / canon_w), w))
    y2 = max(y1 + 1, min(int(box.y2 * h / canon_h), h))
    return Box(x1, y1, x2, y2)


def crop_canonical(bgr: np.ndarray, box: Box) -> np.ndarray:
    """Crop `bgr` using `box` scaled from `CANONICAL_SIZE` to `bgr`'s actual dimensions."""
    if bgr.ndim < 2 or bgr.shape[0] <= 0 or bgr.shape[1] <= 0:
        raise ValueError(f"Expected non-empty 2D/3D image array, got shape {bgr.shape!r}")
    h, w = bgr.shape[:2]
    scaled = scale_box(box, (w, h))
    return bgr[scaled.y1:scaled.y2, scaled.x1:scaled.x2]


def pil_to_bgr(img: Image.Image) -> np.ndarray:
    """Convert a `PIL.Image.Image` to a contiguous OpenCV `uint8` BGR array."""
    rgb = img if img.mode == "RGB" else img.convert("RGB")
    return cv2.cvtColor(np.asarray(rgb, dtype=np.uint8), cv2.COLOR_RGB2BGR)
