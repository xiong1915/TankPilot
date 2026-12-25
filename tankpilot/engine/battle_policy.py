"""Guarded real-game in-battle anti-AFK decision & input protection policy."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from tankpilot.capture.window_finder import WindowInfo, inspect_window, is_assistant_window
from tankpilot.engine.input_ctrl import InputController, UipiBlockedError
from tankpilot.vision import regular
from tankpilot.vision.scaler import ResolutionScaler

logger = logging.getLogger(__name__)

# Strict real-battle movement key whitelist (never clicks unknown UI, never types text, never hits ESC/shop keys)
REAL_BATTLE_ALLOWED_KEYS: frozenset[str] = frozenset({"w", "a", "s", "d"})

MIN_PULSE_SECONDS = 0.05
MAX_PULSE_SECONDS = 0.35
DEFAULT_COOLDOWN_SECONDS = 1.8
STALL_SPEED_KMH_THRESHOLD = 3.0


@dataclass(frozen=True, slots=True)
class BattleActionDecision:
    """Auditable outcome of a single RealBattlePolicy evaluation."""

    executed: bool
    key: str | None = None
    hold_seconds: float = 0.0
    reason: str = "noop"
    speed_kmh: float | None = None
    hp: int | None = None
    hp_max: int | None = None


@dataclass
class RealBattlePolicy:
    """Conservative, strictly guarded in-battle movement policy for real-game mode.

    Safety invariants:
    1. Only acts when ``scene == "IN_BATTLE"`` AND live ``regular.match_phase(frame) == "IN_BATTLE"``
       AND frame resolution passes ``ResolutionScaler(..., source_mode="real")``.
    2. When bound to a real Win32 HWND (``hwnd > 0``), requires window to exist, be visible,
       not minimized, be the active foreground window, pass UIPI accessibility, and never be
       a TankPilot assistant/capture window. If focus is lost or resolution changes, releases
       held inputs immediately and refuses to emit keys.
    3. Only emits whitelisted movement keys (``w``, ``a``, ``s``, ``d``) with bounded short pulses
       (``0.05s..0.35s``) and cooldown throttling; all keys pass through ``InputController.press_key``
       (enforcing ``LicenseGate``, ``SafetyGuard``, and ``emergency_abort``).
    4. Never clicks arbitrary screen points during battle and never touches purchase/cost controls.
    """

    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS
    pulse_seconds: float = 0.18
    enabled: bool = True
    window_inspector: Callable[[int], WindowInfo | None] = inspect_window

    _last_action_ts: float = field(default=0.0, init=False, repr=False)
    _last_frame_size: tuple[int, int] | None = field(default=None, init=False, repr=False)
    _consecutive_stalls: int = field(default=0, init=False, repr=False)
    _steer_toggle: int = field(default=0, init=False, repr=False)
    _scaler: ResolutionScaler = field(
        default_factory=lambda: ResolutionScaler(allow_mock_scaled=False),
        init=False,
        repr=False,
    )

    def reset(self) -> None:
        self._last_action_ts = 0.0
        self._last_frame_size = None
        self._consecutive_stalls = 0
        self._steer_toggle = 0

    def on_scene_exit(self, input_ctrl: InputController) -> None:
        """Called whenever leaving IN_BATTLE or pausing/stopping to guarantee zero stuck keys."""
        self.reset()
        try:
            input_ctrl.release_held_inputs()
        except Exception as exc:
            logger.debug("release_held_inputs on battle exit failed: %s", exc)

    def _validate_target_window(self, input_ctrl: InputController) -> tuple[bool, str]:
        hwnd = input_ctrl.hwnd
        if hwnd <= 0:
            # Offline/mock adapter without bound Win32 HWND
            return True, "no_hwnd_adapter"
        info = self.window_inspector(hwnd)
        if info is None or not info.exists:
            input_ctrl.release_held_inputs()
            return False, "window_missing"
        if is_assistant_window(info.title):
            input_ctrl.release_held_inputs()
            return False, "assistant_window_blocked"
        if not info.uipi_accessible:
            input_ctrl.release_held_inputs()
            raise UipiBlockedError(info.uipi_error)
        if not info.visible or info.minimized:
            input_ctrl.release_held_inputs()
            return False, "window_not_visible"
        if not info.is_foreground:
            input_ctrl.release_held_inputs()
            return False, "window_not_foreground"
        return True, "ok"

    def step(
        self,
        *,
        frame_bgr: np.ndarray,
        input_ctrl: InputController,
        now: float | None = None,
    ) -> BattleActionDecision:
        """Evaluate one confirmed IN_BATTLE frame and emit at most one bounded movement pulse."""
        if not self.enabled:
            return BattleActionDecision(executed=False, reason="policy_disabled")

        if frame_bgr is None or frame_bgr.size == 0:
            self.on_scene_exit(input_ctrl)
            return BattleActionDecision(executed=False, reason="empty_frame")

        fh, fw = frame_bgr.shape[:2]
        res_chk = self._scaler.check_resolution(fw, fh, source_mode="real")
        if not res_chk.supported:
            self.on_scene_exit(input_ctrl)
            return BattleActionDecision(executed=False, reason=f"unsupported_resolution:{res_chk.reason}")

        # Guard against resolution transition frame (e.g. 2625x1470 <-> 3840x2160)
        cur_size = (fw, fh)
        if self._last_frame_size is not None and cur_size != self._last_frame_size:
            self._last_frame_size = cur_size
            input_ctrl.release_held_inputs()
            return BattleActionDecision(executed=False, reason="resolution_changed_guard")
        self._last_frame_size = cur_size

        # Guard 1: Verify target Win32 window focus & UIPI before any OCR/input
        win_ok, win_reason = self._validate_target_window(input_ctrl)
        if not win_ok:
            return BattleActionDecision(executed=False, reason=win_reason)

        # Guard 2: Cooldown throttling before running OCR/input
        ts = time.monotonic() if now is None else float(now)
        if self._last_action_ts > 0.0 and (ts - self._last_action_ts) < max(0.2, float(self.cooldown_seconds)):
            return BattleActionDecision(executed=False, reason="cooldown")

        # Guard 3: Independent live HUD confirmation that frame is genuinely IN_BATTLE
        if regular.match_phase(frame_bgr) != "IN_BATTLE":
            self.on_scene_exit(input_ctrl)
            return BattleActionDecision(executed=False, reason="not_confirmed_in_battle")

        hud = regular.read_battle_hud(frame_bgr)
        speed_kmh = hud.get("speed_kmh")
        hp_val = hud.get("hp")
        hp_max = hud.get("hp_max")

        # Choose safe bounded movement key:
        # - If stationary/low speed repeatedly, alternate gentle left/right steering ('a'/'d')
        #   to avoid pushing into obstacles forever; otherwise emit gentle forward ('w').
        if speed_kmh is not None and float(speed_kmh) < STALL_SPEED_KMH_THRESHOLD:
            self._consecutive_stalls += 1
        else:
            self._consecutive_stalls = 0

        if self._consecutive_stalls >= 2:
            key = "a" if (self._steer_toggle % 2 == 0) else "d"
            self._steer_toggle += 1
            reason = "anti_stuck_steer"
        else:
            key = "w"
            reason = "anti_afk_forward"

        if key not in REAL_BATTLE_ALLOWED_KEYS:
            raise ValueError(f"Key {key!r} is outside REAL_BATTLE_ALLOWED_KEYS")

        hold = max(MIN_PULSE_SECONDS, min(MAX_PULSE_SECONDS, float(self.pulse_seconds)))
        input_ctrl.press_key(key, hold_seconds=hold)
        self._last_action_ts = ts
        return BattleActionDecision(
            executed=True,
            key=key,
            hold_seconds=hold,
            reason=reason,
            speed_kmh=float(speed_kmh) if speed_kmh is not None else None,
            hp=int(hp_val) if hp_val is not None else None,
            hp_max=int(hp_max) if hp_max is not None else None,
        )


__all__ = [
    "BattleActionDecision",
    "DEFAULT_COOLDOWN_SECONDS",
    "MAX_PULSE_SECONDS",
    "MIN_PULSE_SECONDS",
    "REAL_BATTLE_ALLOWED_KEYS",
    "RealBattlePolicy",
    "STALL_SPEED_KMH_THRESHOLD",
]
