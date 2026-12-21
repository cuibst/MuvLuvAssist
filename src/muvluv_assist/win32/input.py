"""Background-safe input controllers (fg_flash SendInput and dry-run logger)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Protocol

from muvluv_assist.logging_setup import AssistLogger
from muvluv_assist.win32.window import INPUT, CtypesWin32Api, InputApi

DEFAULT_CANONICAL_SIZE: tuple[int, int] = (1920, 1013)
MIN_TIME_SCALE: float = 1.0
MAX_TIME_SCALE: float = 10.0


def scale_client_point(
    canonical_xy: tuple[int, int],
    client_size: tuple[int, int],
    canonical_size: tuple[int, int] = DEFAULT_CANONICAL_SIZE,
) -> tuple[int, int]:
    """Scale canonical coordinates proportionally to `client_size` and clamp in-bounds."""
    client_w, client_h = int(client_size[0]), int(client_size[1])
    canon_w, canon_h = int(canonical_size[0]), int(canonical_size[1])
    if client_w <= 0 or client_h <= 0:
        raise ValueError(f"client_size dimensions must be positive, got {client_size!r}")
    if canon_w <= 0 or canon_h <= 0:
        raise ValueError(f"canonical_size dimensions must be positive, got {canonical_size!r}")

    scaled_x = int(canonical_xy[0] * client_w / canon_w)
    scaled_y = int(canonical_xy[1] * client_h / canon_h)
    clamped_x = max(0, min(scaled_x, client_w - 1))
    clamped_y = max(0, min(scaled_y, client_h - 1))
    return (clamped_x, clamped_y)


def _is_cooldown_active(
    last_click_time: float | None,
    cooldown_sec: float,
    now: float,
) -> bool:
    """Return True when a previous click occurred within `cooldown_sec`."""
    return (
        last_click_time is not None
        and cooldown_sec > 0.0
        and (now - last_click_time) < cooldown_sec
    )


class InputController(Protocol):
    """Protocol for client-coordinate click delivery backends."""

    def click_client(
        self,
        hwnd: int,
        canonical_xy: tuple[int, int],
        client_size: tuple[int, int],
    ) -> bool: ...


class FgFlashInputController:
    """Delivers Unity-compatible clicks via brief foreground flash + SendInput."""

    def __init__(
        self,
        cooldown_sec: float,
        mouse_down_ms: int,
        api: InputApi | None = None,
        canonical_size: tuple[int, int] = DEFAULT_CANONICAL_SIZE,
        pre_click_settle_ms: int = 35,
        post_click_settle_ms: int = 35,
        cloak: bool = True,
        idle_defer_ms: int = 350,
        idle_max_wait_ms: int = 1500,
    ) -> None:
        if cooldown_sec < 0:
            raise ValueError("cooldown_sec must be non-negative")
        if mouse_down_ms < 0:
            raise ValueError("mouse_down_ms must be non-negative")
        if pre_click_settle_ms < 0:
            raise ValueError("pre_click_settle_ms must be non-negative")
        if post_click_settle_ms < 0:
            raise ValueError("post_click_settle_ms must be non-negative")

        self.cooldown_sec = float(cooldown_sec)
        self.mouse_down_ms = int(mouse_down_ms)
        self.canonical_size = canonical_size
        self.pre_click_settle_ms = int(pre_click_settle_ms)
        self.post_click_settle_ms = int(post_click_settle_ms)
        self.cloak = bool(cloak)
        self.idle_defer_ms = int(idle_defer_ms)
        self.idle_max_wait_ms = int(idle_max_wait_ms)
        self._api: InputApi = api if api is not None else CtypesWin32Api()
        self._last_click_time: float | None = None

    def _wait_for_user_idle(
        self, max_wait_sec: float = 1.5, idle_threshold_ms: int = 350
    ) -> None:
        is_active = getattr(self._api, "is_user_active", None)
        if is_active is None:
            return
        deadline = time.monotonic() + max_wait_sec
        while time.monotonic() < deadline and is_active(idle_threshold_ms):
            time.sleep(0.05)

    def click_client(
        self,
        hwnd: int,
        canonical_xy: tuple[int, int],
        client_size: tuple[int, int],
    ) -> bool:
        """Click scaled canonical point on `hwnd`, enforcing cooldown and restoring focus/cursor."""
        now = time.monotonic()
        if _is_cooldown_active(self._last_click_time, self.cooldown_sec, now):
            return False

        client_xy = scale_client_point(canonical_xy, client_size, self.canonical_size)
        screen_xy = self._api.client_to_screen(hwnd, client_xy)

        prev_fg = self._api.get_foreground()
        already_fg = prev_fg == hwnd
        if not already_fg and self.cloak:
            self._wait_for_user_idle(
                max_wait_sec=self.idle_max_wait_ms / 1000.0,
                idle_threshold_ms=self.idle_defer_ms,
            )

        prev_cursor: tuple[int, int] | None = None
        prev_exstyle: int | None = None
        cloaked = False
        cloak_fn = getattr(self._api, "cloak_window", None) if self.cloak else None
        uncloak_fn = getattr(self._api, "uncloak_window", None) if self.cloak else None
        try:
            prev_cursor = self._api.get_cursor_pos()
            if not already_fg:
                if cloak_fn is not None:
                    prev_exstyle = cloak_fn(hwnd)
                    cloaked = True
                self._api.attach_set_foreground(hwnd)
            self._api.set_cursor_pos(screen_xy)
            if self.pre_click_settle_ms > 0:
                time.sleep(self.pre_click_settle_ms / 1000.0)
            self._api.send_left_click(self.mouse_down_ms)
            if self.post_click_settle_ms > 0:
                time.sleep(self.post_click_settle_ms / 1000.0)
            self._last_click_time = time.monotonic()
            return True
        finally:
            try:
                if prev_fg and not already_fg:
                    self._api.restore_foreground(prev_fg)
            finally:
                if cloaked and uncloak_fn is not None:
                    uncloak_fn(hwnd, prev_exstyle)
                if prev_cursor is not None:
                    self._api.set_cursor_pos(prev_cursor)


class DryRunInputController:
    """Logs planned scaled client clicks without injecting Win32 input."""

    def __init__(
        self,
        logger: AssistLogger,
        cooldown_sec: float = 0.0,
        canonical_size: tuple[int, int] = DEFAULT_CANONICAL_SIZE,
    ) -> None:
        if cooldown_sec < 0:
            raise ValueError("cooldown_sec must be non-negative")

        self._logger = logger
        self.cooldown_sec = float(cooldown_sec)
        self.canonical_size = canonical_size
        self._last_click_time: float | None = None

    def click_client(
        self,
        hwnd: int,
        canonical_xy: tuple[int, int],
        client_size: tuple[int, int],
    ) -> bool:
        """Record scaled client coordinates for `canonical_xy` without moving cursor/focus."""
        now = time.monotonic()
        if _is_cooldown_active(self._last_click_time, self.cooldown_sec, now):
            return False

        client_xy = scale_client_point(canonical_xy, client_size, self.canonical_size)
        self._logger.status(
            f"[DRY-RUN] Planned click hwnd={hwnd} canonical={canonical_xy} "
            f"client={client_xy} size={client_size}"
        )
        self._last_click_time = now
        return True


class StealthFollowInputController:
    """Delivers zero-cursor-jump clicks by cloaking and moving the game window under the cursor."""

    def __init__(
        self,
        cooldown_sec: float,
        mouse_down_ms: int,
        api: InputApi | None = None,
        canonical_size: tuple[int, int] = DEFAULT_CANONICAL_SIZE,
        pre_click_settle_ms: int = 15,
        post_click_settle_ms: int = 15,
        force_client_size: tuple[int, int] | None = None,
        idle_defer_ms: int = 350,
        idle_max_wait_ms: int = 1500,
    ) -> None:
        self.cooldown_sec = float(cooldown_sec)
        self.mouse_down_ms = int(mouse_down_ms)
        self.canonical_size = canonical_size
        self.pre_click_settle_ms = int(pre_click_settle_ms)
        self.post_click_settle_ms = int(post_click_settle_ms)
        self.force_client_size = force_client_size
        self.idle_defer_ms = int(idle_defer_ms)
        self.idle_max_wait_ms = int(idle_max_wait_ms)
        self._api: InputApi = api if api is not None else CtypesWin32Api()
        self._last_click_time: float | None = None
        self._prepared_hwnd: int | None = None

    def _wait_for_user_idle(self) -> bool:
        is_active = getattr(self._api, "is_user_active", None)
        if is_active is None:
            return True
        deadline = time.monotonic() + (self.idle_max_wait_ms / 1000.0)
        while is_active(self.idle_defer_ms):
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        return True

    def _fallback_fg_flash(
        self,
        hwnd: int,
        canonical_xy: tuple[int, int],
        client_size: tuple[int, int],
    ) -> bool:
        fallback = FgFlashInputController(
            cooldown_sec=0.0,
            mouse_down_ms=self.mouse_down_ms,
            api=self._api,
            canonical_size=self.canonical_size,
            pre_click_settle_ms=self.pre_click_settle_ms,
            post_click_settle_ms=self.post_click_settle_ms,
            cloak=True,
            idle_defer_ms=self.idle_defer_ms,
            idle_max_wait_ms=self.idle_max_wait_ms,
        )
        ok = fallback.click_client(hwnd, canonical_xy, client_size)
        if ok:
            self._last_click_time = time.monotonic()
        return ok

    def click_client(
        self,
        hwnd: int,
        canonical_xy: tuple[int, int],
        client_size: tuple[int, int],
    ) -> bool:
        """Move cloaked `hwnd` so `canonical_xy` lands under the stationary cursor, verify, and click."""
        now = time.monotonic()
        if _is_cooldown_active(self._last_click_time, self.cooldown_sec, now):
            return False

        if self._prepared_hwnd != hwnd:
            ensure_unmax = getattr(self._api, "ensure_unmaximized", None)
            if ensure_unmax is not None:
                ensure_unmax(hwnd, self.force_client_size)
            self._prepared_hwnd = hwnd

        client_xy = scale_client_point(canonical_xy, client_size, self.canonical_size)
        prev_fg = self._api.get_foreground()
        already_fg = prev_fg == hwnd
        if not already_fg and not self._wait_for_user_idle():
            return False

        get_rect = getattr(self._api, "get_window_rect", None)
        move_win = getattr(self._api, "move_window", None)
        cloak_fn = getattr(self._api, "cloak_window", None)
        uncloak_fn = getattr(self._api, "uncloak_window", None)
        nudge_fn = getattr(self._api, "send_mouse_nudge", None)
        root_at_pt = getattr(self._api, "get_root_window_at_point", None)

        rest_pos: tuple[int, int] | None = None
        prev_exstyle: int | None = None
        cloaked = False
        need_fallback = False
        result = False
        try:
            if not already_fg and cloak_fn is not None:
                prev_exstyle = cloak_fn(hwnd)
                cloaked = True

            cx, cy = self._api.get_cursor_pos()
            if not already_fg and get_rect is not None and move_win is not None:
                w_left, w_top, _, _ = get_rect(hwnd)
                rest_pos = (w_left, w_top)
                c_origin_x, c_origin_y = self._api.client_to_screen(hwnd, (0, 0))
                ox = c_origin_x - w_left
                oy = c_origin_y - w_top
                move_win(hwnd, cx - client_xy[0] - ox, cy - client_xy[1] - oy)

                landed_x, landed_y = self._api.client_to_screen(hwnd, client_xy)
                if abs(landed_x - cx) > 2 or abs(landed_y - cy) > 2:
                    need_fallback = True
            if not need_fallback:
                if not already_fg:
                    self._api.attach_set_foreground(hwnd)
                if self.pre_click_settle_ms > 0:
                    time.sleep(self.pre_click_settle_ms / 1000.0)

                cur_x, cur_y = self._api.get_cursor_pos()
                if abs(cur_x - cx) <= 2 and abs(cur_y - cy) <= 2:
                    if root_at_pt is not None and root_at_pt(cur_x, cur_y) != hwnd:
                        need_fallback = True
                    else:
                        if nudge_fn is not None:
                            nudge_fn(1, 0)
                            time.sleep(0.018)
                        self._api.send_left_click(self.mouse_down_ms)
                        if self.post_click_settle_ms > 0:
                            time.sleep(self.post_click_settle_ms / 1000.0)
                        self._last_click_time = time.monotonic()
                        result = True
        finally:
            try:
                if prev_fg and not already_fg:
                    self._api.restore_foreground(prev_fg)
            finally:
                if rest_pos is not None and move_win is not None:
                    move_win(hwnd, rest_pos[0], rest_pos[1])
                if cloaked and uncloak_fn is not None:
                    uncloak_fn(hwnd, prev_exstyle)
        if need_fallback:
            return self._fallback_fg_flash(hwnd, canonical_xy, client_size)
        return result


class DirectBridgeInputController:
    """Delivers zero-flash, zero-focus clicks via a local HTTP UI bridge."""

    def __init__(
        self,
        cooldown_sec: float,
        mouse_down_ms: int = 20,
        canonical_size: tuple[int, int] = DEFAULT_CANONICAL_SIZE,
        bridge_url: str = "http://127.0.0.1:8766",
        timeout_sec: float = 1.5,
    ) -> None:
        self.cooldown_sec = float(cooldown_sec)
        self.mouse_down_ms = int(mouse_down_ms)
        self.canonical_size = canonical_size
        self.bridge_url = bridge_url.rstrip("/")
        self.timeout_sec = float(timeout_sec)
        self._last_click_time: float | None = None

    def click_client(
        self,
        hwnd: int,
        canonical_xy: tuple[int, int],
        client_size: tuple[int, int],
    ) -> bool:
        """Scale `canonical_xy` and POST `/click` to the local bridge without touching focus."""
        now = time.monotonic()
        if _is_cooldown_active(self._last_click_time, self.cooldown_sec, now):
            return False

        cx, cy = scale_client_point(canonical_xy, client_size, self.canonical_size)
        payload = json.dumps({"x": cx, "y": cy, "hold_ms": self.mouse_down_ms}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.bridge_url}/click",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise RuntimeError(
                f"Direct Bridge unreachable at {self.bridge_url}/click: {exc}. "
                "Ensure the game is running with the bridge plugin loaded."
            ) from exc

        self._last_click_time = time.monotonic()
        return bool(body.get("clicked", False))

    def click_button(
        self,
        path: str,
        fallback_canonical_xy: tuple[int, int] | None = None,
        client_size: tuple[int, int] | None = None,
        text: str = "",
    ) -> bool:
        """Click a live Unity Button by hierarchy `path` via `POST /click_button`."""
        now = time.monotonic()
        if _is_cooldown_active(self._last_click_time, self.cooldown_sec, now):
            return False

        body_data: dict[str, Any] = {"path": str(path)}
        if text and str(text).strip():
            body_data["text"] = str(text)
        if (
            fallback_canonical_xy is not None
            and client_size is not None
            and client_size[0] > 0
            and client_size[1] > 0
        ):
            cx, cy = scale_client_point(fallback_canonical_xy, client_size, self.canonical_size)
            body_data["x"] = cx
            body_data["y"] = cy

        payload = json.dumps(body_data).encode("utf-8")
        req = urllib.request.Request(
            f"{self.bridge_url}/click_button",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise RuntimeError(
                f"Direct Bridge unreachable at {self.bridge_url}/click_button: {exc}. "
                "Ensure the game is running with the bridge plugin loaded."
            ) from exc

        self._last_click_time = time.monotonic()
        return bool(body.get("clicked", False))

    def _post_json(self, path: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = json.dumps(data or {}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.bridge_url}{path}",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise RuntimeError(f"Direct Bridge unreachable at {self.bridge_url}{path}: {exc}") from exc

    def apply_battle_config(self, bypass_skip_lock: bool, menu_time_scale: float) -> dict[str, Any]:
        """Send `POST /battle/config` with `menu_time_scale` clamped to `[1.0, 10.0]`."""
        clamped = max(MIN_TIME_SCALE, min(MAX_TIME_SCALE, float(menu_time_scale)))
        return self._post_json(
            "/battle/config",
            {"bypass_skip_lock": bool(bypass_skip_lock), "menu_time_scale": clamped},
        )

    def toggle_noa_debugger(self) -> dict[str, Any]:
        """Send `POST /debug/toggle` to show/hide the NoaDebugger overlay."""
        return self._post_json("/debug/toggle")

    def trigger_battle_skip(self) -> dict[str, Any]:
        """Send `POST /battle/skip` on the main thread and return the JSON payload."""
        return self._post_json("/battle/skip")

    def _get_json(self, path: str) -> dict[str, Any] | None:
        req = urllib.request.Request(f"{self.bridge_url}{path}", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return None

    def get_state(self) -> dict[str, Any] | None:
        """Fetch live game state via `GET /state`, returning `None` if unreachable."""
        return self._get_json("/state")

    def get_ui(self) -> dict[str, Any] | None:
        """Fetch live active Unity UI buttons/canvases via `GET /ui`, returning `None` if unreachable."""
        return self._get_json("/ui")

    def get_roster_info(self) -> dict[str, Any] | None:
        """Fetch full `GET /roster` JSON payload including `memory_db_ready` and `debug`."""
        return self._get_json("/roster")

    def get_roster(self) -> list[dict[str, Any]] | None:
        """Fetch live owned characters via `GET /roster`, returning `None` if unreachable."""
        data = self.get_roster_info()
        if not data or not isinstance(data.get("characters"), list):
            return None
        return data["characters"]

    def get_account_snapshot(self) -> dict[str, Any] | None:
        """Fetch full live account snapshot via `GET /account`, returning `None` if unreachable."""
        return self._get_json("/account")

    def get_gacha_history(self) -> dict[str, Any] | None:
        """Fetch live gacha pull history via `GET /gacha/history`, returning `None` if unreachable."""
        return self._get_json("/gacha/history")


__all__ = [
    "DEFAULT_CANONICAL_SIZE",
    "DirectBridgeInputController",
    "DryRunInputController",
    "FgFlashInputController",
    "INPUT",
    "InputController",
    "StealthFollowInputController",
    "scale_client_point",
]
