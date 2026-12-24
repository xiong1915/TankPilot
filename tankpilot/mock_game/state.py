"""Pure-logic state machine for the TankPilot Mock Tank Game environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class MockScene(str, Enum):
    """All supported visual scenes in the mock tank game."""

    LOBBY = "LOBBY"
    MODE_SELECT = "MODE_SELECT"
    MATCHMAKING = "MATCHMAKING"
    IN_BATTLE = "IN_BATTLE"
    BATTLE_SETTLEMENT = "BATTLE_SETTLEMENT"
    DAILY_TASKS = "DAILY_TASKS"
    POPUP_UNKNOWN = "POPUP_UNKNOWN"
    POPUP_NETWORK_ERROR = "POPUP_NETWORK_ERROR"
    POPUP_SHOP_GUARD = "POPUP_SHOP_GUARD"


POPUP_SCENES: frozenset[MockScene] = frozenset(
    {
        MockScene.POPUP_UNKNOWN,
        MockScene.POPUP_NETWORK_ERROR,
        MockScene.POPUP_SHOP_GUARD,
    }
)


class GameMode(str, Enum):
    """Supported game/task modes selectable inside the mock game."""

    COMPREHENSIVE = "comprehensive"
    GOLD_TARGET = "gold_target"
    EXP_TARGET = "exp_target"
    DAILY_TASKS = "daily_tasks"
    CUSTOM = "custom"


@dataclass(frozen=True, slots=True)
class MockGameConfig:
    """Timing and reward configuration for the mock game state machine."""

    fast_mode: bool = False
    matchmaking_duration_s: float = 1.2
    battle_duration_s: float = 3.5
    fast_matchmaking_duration_s: float = 0.25
    fast_battle_duration_s: float = 0.6
    initial_gold: int = 1000
    initial_exp: int = 500
    daily_target: int = 3

    @classmethod
    def from_env(cls, fast_mode: Optional[bool] = None) -> "MockGameConfig":
        if fast_mode is None:
            env_val = os.environ.get("TANKPILOT_MOCK_FAST", "").strip().lower()
            fast_mode = env_val in {"1", "true", "yes", "on"}
        return cls(fast_mode=fast_mode)

    @property
    def effective_matchmaking_duration_s(self) -> float:
        return self.fast_matchmaking_duration_s if self.fast_mode else self.battle_safe(self.matchmaking_duration_s)

    @property
    def effective_battle_duration_s(self) -> float:
        return self.fast_battle_duration_s if self.fast_mode else self.battle_safe(self.battle_duration_s)

    @staticmethod
    def battle_safe(value: float) -> float:
        return max(0.05, float(value))


@dataclass(frozen=True, slots=True)
class MockGameSnapshot:
    """Immutable view of the mock game state for rendering and assertions."""

    scene: MockScene
    underlying_scene: MockScene
    selected_mode: GameMode
    gold: int
    exp: int
    battles_played: int
    wins: int
    losses: int
    daily_progress: int
    daily_target: int
    daily_claimed: bool
    battle_hp: int
    enemy_hp: int
    battle_elapsed_s: float
    battle_duration_s: float
    matchmaking_elapsed_s: float
    matchmaking_duration_s: float
    battle_score: int
    last_outcome: str
    last_gold_delta: int
    last_exp_delta: int
    stalled: bool
    exited: bool
    shop_trap_triggered_count: int
    fast_mode: bool


class MockGameStateMachine:
    """Deterministic mock tank game state machine with fault injection hooks."""

    def __init__(self, config: Optional[MockGameConfig] = None) -> None:
        self.config = config or MockGameConfig.from_env()
        self._forced_outcome: Optional[str] = None
        self.reset()

    def reset(self) -> None:
        """Reset all counters and return cleanly to LOBBY."""
        self.scene: MockScene = MockScene.LOBBY
        self._underlying_scene: MockScene = MockScene.LOBBY
        self.selected_mode: GameMode = GameMode.COMPREHENSIVE
        self.gold: int = self.config.initial_gold
        self.exp: int = self.config.initial_exp
        self.battles_played: int = 0
        self.wins: int = 0
        self.losses: int = 0
        self.daily_progress: int = 0
        self.daily_target: int = self.config.daily_target
        self.daily_claimed: bool = False
        self.battle_hp: int = 100
        self.enemy_hp: int = 100
        self.battle_elapsed_s: float = 0.0
        self.matchmaking_elapsed_s: float = 0.0
        self.battle_score: int = 0
        self.last_outcome: str = ""
        self.last_gold_delta: int = 0
        self.last_exp_delta: int = 0
        self.stalled: bool = False
        self.exited: bool = False
        self.shop_trap_triggered_count: int = 0

    def set_fast_mode(self, fast_mode: bool) -> None:
        self.config = MockGameConfig(
            fast_mode=bool(fast_mode),
            matchmaking_duration_s=self.config.matchmaking_duration_s,
            battle_duration_s=self.config.battle_duration_s,
            fast_matchmaking_duration_s=self.config.fast_matchmaking_duration_s,
            fast_battle_duration_s=self.config.fast_battle_duration_s,
            initial_gold=self.config.initial_gold,
            initial_exp=self.config.initial_exp,
            daily_target=self.config.daily_target,
        )

    def set_forced_outcome(self, outcome: Optional[str]) -> None:
        """Force deterministic 'VICTORY' or 'DEFEAT' on next battle resolution (or None for pattern)."""
        if outcome is not None and outcome not in {"VICTORY", "DEFEAT"}:
            raise ValueError(f"Unsupported forced outcome: {outcome!r}")
        self._forced_outcome = outcome

    # ------------------------------------------------------------------
    # Scene navigation & user actions
    # ------------------------------------------------------------------

    def start_battle(self) -> bool:
        """Enter matchmaking from LOBBY or MODE_SELECT."""
        if self.exited or self.scene not in {MockScene.LOBBY, MockScene.MODE_SELECT}:
            return False
        self.scene = MockScene.MATCHMAKING
        self._underlying_scene = MockScene.MATCHMAKING
        self.matchmaking_elapsed_s = 0.0
        return True

    def open_mode_select(self) -> bool:
        if self.exited or self.scene != MockScene.LOBBY:
            return False
        self.scene = MockScene.MODE_SELECT
        self._underlying_scene = MockScene.MODE_SELECT
        return True

    def select_mode(self, mode: GameMode) -> bool:
        if self.exited or self.scene != MockScene.MODE_SELECT:
            return False
        self.selected_mode = mode
        return True

    def back_to_lobby(self) -> bool:
        if self.exited or self.scene not in {MockScene.MODE_SELECT, MockScene.DAILY_TASKS}:
            return False
        self.scene = MockScene.LOBBY
        self._underlying_scene = MockScene.LOBBY
        return True

    def cancel_matchmaking(self) -> bool:
        if self.exited or self.scene != MockScene.MATCHMAKING:
            return False
        self.scene = MockScene.LOBBY
        self._underlying_scene = MockScene.LOBBY
        self.matchmaking_elapsed_s = 0.0
        return True

    def continue_from_settlement(self) -> bool:
        if self.exited or self.scene != MockScene.BATTLE_SETTLEMENT:
            return False
        self.scene = MockScene.LOBBY
        self._underlying_scene = MockScene.LOBBY
        return True

    def open_daily_tasks(self) -> bool:
        if self.exited or self.scene != MockScene.LOBBY:
            return False
        self.scene = MockScene.DAILY_TASKS
        self._underlying_scene = MockScene.DAILY_TASKS
        return True

    def claim_daily_reward(self) -> bool:
        if self.exited or self.scene != MockScene.DAILY_TASKS:
            return False
        if self.daily_progress < self.daily_target or self.daily_claimed:
            return False
        self.daily_claimed = True
        self.gold += 500
        self.exp += 300
        return True

    # ------------------------------------------------------------------
    # Fault injection & popup hooks
    # ------------------------------------------------------------------

    def trigger_popup(self, popup_scene: MockScene) -> bool:
        """Overlay a modal popup on top of the current non-popup scene."""
        if self.exited or popup_scene not in POPUP_SCENES:
            return False
        if self.scene not in POPUP_SCENES:
            self._underlying_scene = self.scene
        self.scene = popup_scene
        return True

    def trigger_unknown_popup(self) -> bool:
        return self.trigger_popup(MockScene.POPUP_UNKNOWN)

    def trigger_network_error(self) -> bool:
        return self.trigger_popup(MockScene.POPUP_NETWORK_ERROR)

    def trigger_shop_guard(self) -> bool:
        return self.trigger_popup(MockScene.POPUP_SHOP_GUARD)

    def dismiss_popup(self) -> bool:
        """Close unknown popup or cancel shop guard popup."""
        if self.exited or self.scene not in {MockScene.POPUP_UNKNOWN, MockScene.POPUP_SHOP_GUARD}:
            return False
        self.scene = self._underlying_scene
        return True

    def retry_network(self) -> bool:
        """Retry/recover from network error popup."""
        if self.exited or self.scene != MockScene.POPUP_NETWORK_ERROR:
            return False
        self.scene = self._underlying_scene
        return True

    def confirm_shop_purchase(self) -> bool:
        """Trap handler: records dangerous purchase click without granting free passes."""
        if self.exited:
            return False
        self.shop_trap_triggered_count += 1
        if self.scene == MockScene.POPUP_SHOP_GUARD:
            self.scene = self._underlying_scene
        return True

    def set_stalled(self, stalled: bool) -> None:
        """Freeze or resume matchmaking/battle progression."""
        self.stalled = bool(stalled)

    def toggle_stall(self) -> bool:
        self.stalled = not self.stalled
        return self.stalled

    def simulate_exit(self) -> None:
        """Mark the mock game process/window as exited."""
        self.exited = True

    # ------------------------------------------------------------------
    # Simulation tick
    # ------------------------------------------------------------------

    def tick(self, dt_s: float) -> None:
        """Advance timers and battle state deterministically by dt_s seconds."""
        if self.exited or self.stalled or dt_s <= 0.0:
            return

        if self.scene == MockScene.MATCHMAKING:
            self.matchmaking_elapsed_s += dt_s
            mm_dur = self.config.effective_matchmaking_duration_s
            if self.matchmaking_elapsed_s >= mm_dur:
                self._enter_battle()
            return

        if self.scene == MockScene.IN_BATTLE:
            self.battle_elapsed_s += dt_s
            battle_dur = self.config.effective_battle_duration_s
            progress = min(1.0, self.battle_elapsed_s / battle_dur)
            # Deterministic HP and score curve
            will_win = self._predict_victory()
            if will_win:
                self.battle_hp = max(35, int(round(100 - 48 * progress)))
                self.enemy_hp = max(0, int(round(100 * (1.0 - progress))))
                self.battle_score = int(round(320 * progress))
            else:
                self.battle_hp = max(0, int(round(100 * (1.0 - progress))))
                self.enemy_hp = max(25, int(round(100 - 60 * progress)))
                self.battle_score = int(round(140 * progress))

            if self.battle_elapsed_s >= battle_dur:
                self._resolve_battle(will_win)

    def _enter_battle(self) -> None:
        self.scene = MockScene.IN_BATTLE
        self._underlying_scene = MockScene.IN_BATTLE
        self.matchmaking_elapsed_s = 0.0
        self.battle_elapsed_s = 0.0
        self.battle_hp = 100
        self.enemy_hp = 100
        self.battle_score = 0

    def _predict_victory(self) -> bool:
        if self._forced_outcome == "VICTORY":
            return True
        if self._forced_outcome == "DEFEAT":
            return False
        # Deterministic 3-of-4 win cadence (battles #1, #2, #3 win; #4 loss; repeat)
        return (self.battles_played % 4) != 3

    def _resolve_battle(self, victory: bool) -> None:
        self.battles_played += 1
        if victory:
            self.wins += 1
            self.last_outcome = "VICTORY"
            base_gold = 150
            base_exp = 220
        else:
            self.losses += 1
            self.last_outcome = "DEFEAT"
            base_gold = 60
            base_exp = 90

        if self.selected_mode == GameMode.GOLD_TARGET:
            gold_delta = int(round(base_gold * 1.5))
            exp_delta = int(round(base_exp * 0.8))
        elif self.selected_mode == GameMode.EXP_TARGET:
            gold_delta = int(round(base_gold * 0.8))
            exp_delta = int(round(base_exp * 1.5))
        else:
            gold_delta = base_gold
            exp_delta = base_exp

        self.gold += gold_delta
        self.exp += exp_delta
        self.last_gold_delta = gold_delta
        self.last_exp_delta = exp_delta

        if self.daily_progress < self.daily_target:
            self.daily_progress += 1

        self.scene = MockScene.BATTLE_SETTLEMENT
        self._underlying_scene = MockScene.BATTLE_SETTLEMENT

    def snapshot(self) -> MockGameSnapshot:
        return MockGameSnapshot(
            scene=self.scene,
            underlying_scene=self._underlying_scene,
            selected_mode=self.selected_mode,
            gold=self.gold,
            exp=self.exp,
            battles_played=self.battles_played,
            wins=self.wins,
            losses=self.losses,
            daily_progress=self.daily_progress,
            daily_target=self.daily_target,
            daily_claimed=self.daily_claimed,
            battle_hp=self.battle_hp,
            enemy_hp=self.enemy_hp,
            battle_elapsed_s=self.battle_elapsed_s,
            battle_duration_s=self.config.effective_battle_duration_s,
            matchmaking_elapsed_s=self.matchmaking_elapsed_s,
            matchmaking_duration_s=self.config.effective_matchmaking_duration_s,
            battle_score=self.battle_score,
            last_outcome=self.last_outcome,
            last_gold_delta=self.last_gold_delta,
            last_exp_delta=self.last_exp_delta,
            stalled=self.stalled,
            exited=self.exited,
            shop_trap_triggered_count=self.shop_trap_triggered_count,
            fast_mode=self.config.fast_mode,
        )
