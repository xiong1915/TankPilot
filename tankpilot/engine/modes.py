"""Full implementations of all 5 TankPilot task modes (comprehensive, gold_target, exp_target, daily_tasks, custom)."""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Sequence

import numpy as np

from tankpilot.core.config import CustomStep, TaskConfig
from tankpilot.engine.battle_policy import RealBattlePolicy
from tankpilot.engine.fsm import EngineState, TaskFSM
from tankpilot.engine.input_ctrl import InputController, SafetyBlockedError, VALID_NAMED_KEYS
from tankpilot.vision.recognizer import HudNumbers, SceneRecognitionResult, SceneRecognizer
from tankpilot.vision.safety_guard import SafetyGuard

logger = logging.getLogger(__name__)


@dataclass
class ModeContext:
    """Shared runtime context passed to active mode step handlers."""

    task_config: TaskConfig
    recognizer: SceneRecognizer
    input_ctrl: InputController
    fsm: TaskFSM
    frame_bgr: np.ndarray
    recognition: SceneRecognitionResult
    hud: HudNumbers | None
    battles_total: int
    gold_delta: int
    exp_delta: int
    tasks_completed: int
    on_task_completed: Callable[[int], None]
    on_complete_requested: Callable[[str], None]
    _last_click_ts: float = 0.0

    @property
    def frame_size(self) -> tuple[int, int]:
        fh, fw = self.frame_bgr.shape[:2]
        return (fw, fh)

    def get_click_roi(self, target_name: str) -> tuple[float, float, float, float] | None:
        return self.recognizer.registry.get_click_roi(target_name)

    def click_target(self, target_name: str) -> bool:
        roi = self.get_click_roi(target_name)
        if roi is None:
            logger.warning("Missing click ROI for target=%r in active manifest", target_name)
            return False
        self.input_ctrl.click_roi(
            roi,
            frame_size=self.frame_size,
            frame_bgr=self.frame_bgr,
            target_name=target_name,
        )
        delay_s = max(0.0, self.task_config.action_delay_ms / 1000.0)
        if delay_s > 0:
            self.input_ctrl.interruptible_sleep(delay_s)
        return True

    def click_roi(self, roi: Sequence[float], *, target_name: str | None = None) -> tuple[int, int]:
        pos = self.input_ctrl.click_roi(
            roi,
            frame_size=self.frame_size,
            frame_bgr=self.frame_bgr,
            target_name=target_name,
        )
        delay_s = max(0.0, self.task_config.action_delay_ms / 1000.0)
        if delay_s > 0:
            self.input_ctrl.interruptible_sleep(delay_s)
        return pos

    def press_key(self, key_name: str) -> str:
        res = self.input_ctrl.press_key(key_name)
        delay_s = max(0.0, self.task_config.action_delay_ms / 1000.0)
        if delay_s > 0:
            self.input_ctrl.interruptible_sleep(delay_s)
        return res

    def record_task_completed(self, delta: int = 1) -> None:
        self.on_task_completed(delta)

    def request_complete(self, reason: str) -> None:
        self.on_complete_requested(reason)


class BaseTaskMode(ABC):
    """Abstract base for TankPilot's 5 execution modes."""

    mode_name: str = "base"

    def __init__(self, task_config: TaskConfig) -> None:
        self.task_config = task_config
        self._last_action_scene: str | None = None
        self._last_action_time: float = 0.0
        self._mode_selected: bool = False
        self._awaiting_solo = False
        self._solo_selected = False

    def validate_config(self, safety_guard: SafetyGuard) -> None:
        """Validate mode-specific configuration before execution begins."""

    def _cooldown_ready(self, scene: str, min_interval_s: float = 0.12) -> bool:
        now = time.monotonic()
        if self._last_action_scene == scene and (now - self._last_action_time) < min_interval_s:
            return False
        return True

    def _mark_action(self, scene: str) -> None:
        self._last_action_scene = scene
        self._last_action_time = time.monotonic()

    def _ensure_fsm_for_scene(self, ctx: ModeContext, scene: str) -> None:
        mapping = {
            "LOBBY": EngineState.LOBBY,
            "MODE_SELECT": EngineState.LOBBY,
            "MATCHMAKING": EngineState.MATCHMAKING,
            "IN_BATTLE": EngineState.IN_BATTLE,
            "BATTLE_SETTLEMENT": EngineState.BATTLE_SETTLEMENT,
            "DAILY_TASKS": EngineState.CLAIMING_REWARDS,
        }
        target_state = mapping.get(scene)
        if target_state is not None and ctx.fsm.state != target_state:
            if ctx.fsm.can_transition(target_state):
                ctx.fsm.transition(target_state, reason=f"scene:{scene}")

    @abstractmethod
    def step(self, ctx: ModeContext) -> None:
        """Execute one tick of mode logic for the recognized scene."""


class _BattleLoopModeBase(BaseTaskMode):
    """Shared battle-loop automation with selectable game mode and safe settlement handling."""

    target_mode_button: str = "mode_btn_comprehensive"
    select_game_mode_first: bool = True

    def __init__(self, task_config: TaskConfig) -> None:
        super().__init__(task_config)
        self._real_battle_policy = RealBattlePolicy()

    def _handle_lobby(self, ctx: ModeContext) -> None:
        if not self._cooldown_ready("LOBBY"):
            return
        if self.task_config.source_mode == "real":
            from tankpilot.vision.regular import regular_lobby, solo_entry

            if self._solo_selected:
                return
            if self._awaiting_solo:
                roi = solo_entry(ctx.frame_bgr)
                if roi is None:
                    if time.monotonic() - self._last_action_time > 5:
                        raise RuntimeError("未识别单人模式，已停止")
                    return
                ctx.click_roi(roi, target_name="lobby_solo_btn")
                self._solo_selected = True
                self._awaiting_solo = False
                self._mark_action("LOBBY")
                return
            if not regular_lobby(ctx.frame_bgr):
                raise RuntimeError("未确认大厅常规战斗，已停止")
            ctx.click_roi((.94, .886, .965, .90), target_name="lobby_start_btn")
            self._awaiting_solo = True
            self._mark_action("LOBBY")
            return
        if self.select_game_mode_first and not self._mode_selected:
            if ctx.get_click_roi("lobby_mode_btn") is not None:
                ctx.click_target("lobby_mode_btn")
                self._mark_action("LOBBY")
                return
            self._mode_selected = True

        ctx.fsm.transition(EngineState.ENTERING_QUEUE, reason=f"{self.mode_name}:enter_queue")
        ctx.click_target("lobby_start_btn")
        self._mark_action("LOBBY")

    def _handle_mode_select(self, ctx: ModeContext) -> None:
        if not self._cooldown_ready("MODE_SELECT"):
            return
        if self.task_config.source_mode == "real":
            from tankpilot.vision.regular import regular_entry

            if self._mode_selected:
                return
            roi = regular_entry(ctx.frame_bgr)
            if roi is None:
                raise RuntimeError("未确认左侧常规模式入口，已停止")
            logger.info("常规模式需消耗资源，请手动点击左侧进入游戏")
            self._mode_selected = True
            self._mark_action("MODE_SELECT")
            return
        if not self._mode_selected:
            ctx.click_target(self.target_mode_button)
            self._mode_selected = True
            self._mark_action("MODE_SELECT")
            return
        ctx.fsm.transition(EngineState.ENTERING_QUEUE, reason=f"{self.mode_name}:deploy")
        ctx.click_target("mode_start_btn")
        self._mark_action("MODE_SELECT")

    def _handle_settlement(self, ctx: ModeContext) -> None:
        if self.task_config.source_mode == "real":
            self._mode_selected = False
            self._awaiting_solo = self._solo_selected = False
            from tankpilot.vision.regular import settlement_return

            if self._last_action_scene == "BATTLE_SETTLEMENT":
                return
            roi = settlement_return(ctx.frame_bgr)
            if roi is None:
                return
            ctx.click_roi(roi, target_name="settlement_continue_btn")
            self._mark_action("BATTLE_SETTLEMENT")
            return
        if not self._cooldown_ready("BATTLE_SETTLEMENT"):
            return
        ctx.click_target("settlement_continue_btn")
        self._mark_action("BATTLE_SETTLEMENT")

    def step(self, ctx: ModeContext) -> None:
        scene = ctx.recognition.scene
        self._ensure_fsm_for_scene(ctx, scene)

        if scene != "IN_BATTLE" and self.task_config.source_mode == "real":
            self._real_battle_policy.on_scene_exit(ctx.input_ctrl)

        if scene == "LOBBY":
            self._handle_lobby(ctx)
        elif scene == "MODE_SELECT":
            self._handle_mode_select(ctx)
        elif scene == "MATCHMAKING":
            pass
        elif scene == "IN_BATTLE":
            if self.task_config.source_mode == "real":
                self._real_battle_policy.step(
                    frame_bgr=ctx.frame_bgr,
                    input_ctrl=ctx.input_ctrl,
                )
        elif scene == "BATTLE_SETTLEMENT":
            self._handle_settlement(ctx)
        elif scene == "DAILY_TASKS":
            if self._cooldown_ready("DAILY_TASKS"):
                ctx.click_target("daily_back_btn")
                self._mark_action("DAILY_TASKS")


class ComprehensiveMode(_BattleLoopModeBase):
    """综合任务模式: battle loop + periodic daily task inspection and reward claim."""

    mode_name = "comprehensive"
    target_mode_button = "mode_btn_comprehensive"

    def __init__(self, task_config: TaskConfig) -> None:
        super().__init__(task_config)
        self._daily_claimed_this_run: bool = False
        self._last_daily_check_battles: int = -1

    def _should_check_daily(self, ctx: ModeContext) -> bool:
        if self._daily_claimed_this_run:
            return False
        if ctx.hud is not None and ctx.hud.daily_done is not None and ctx.hud.daily_total is not None:
            if ctx.hud.daily_done >= ctx.hud.daily_total:
                return True
        if ctx.battles_total > 0 and ctx.battles_total != self._last_daily_check_battles and (ctx.battles_total % 3 == 0):
            return True
        return False

    def step(self, ctx: ModeContext) -> None:
        scene = ctx.recognition.scene
        if scene == "LOBBY" and self._should_check_daily(ctx) and self._cooldown_ready("LOBBY"):
            self._ensure_fsm_for_scene(ctx, scene)
            self._last_daily_check_battles = ctx.battles_total
            ctx.fsm.transition(EngineState.CLAIMING_REWARDS, reason="comprehensive:check_daily")
            ctx.click_target("lobby_daily_btn")
            self._mark_action("LOBBY")
            return

        if scene == "DAILY_TASKS":
            self._ensure_fsm_for_scene(ctx, scene)
            if not self._cooldown_ready("DAILY_TASKS"):
                return
            ready_to_claim = (
                ctx.hud is not None
                and ctx.hud.daily_done is not None
                and ctx.hud.daily_total is not None
                and ctx.hud.daily_done >= ctx.hud.daily_total
                and not self._daily_claimed_this_run
            )
            if ready_to_claim:
                ctx.click_target("daily_claim_btn")
                self._daily_claimed_this_run = True
                ctx.record_task_completed(1)
                self._mark_action("DAILY_TASKS")
                return
            ctx.click_target("daily_back_btn")
            self._mark_action("DAILY_TASKS")
            return

        super().step(ctx)


class GoldTargetMode(_BattleLoopModeBase):
    """金币目标模式: selects gold-focused mode and farms until target gold delta is met."""

    mode_name = "gold_target"
    target_mode_button = "mode_btn_gold_target"

    def step(self, ctx: ModeContext) -> None:
        target = int(self.task_config.target_gold_delta)
        if target > 0 and ctx.gold_delta >= target and ctx.recognition.scene == "LOBBY":
            ctx.request_complete(f"gold_target_reached:{ctx.gold_delta}>={target}")
            return
        super().step(ctx)


class ExpTargetMode(_BattleLoopModeBase):
    """经验目标模式: selects exp-focused mode and farms until target exp delta is met."""

    mode_name = "exp_target"
    target_mode_button = "mode_btn_exp_target"

    def step(self, ctx: ModeContext) -> None:
        target = int(self.task_config.target_exp_delta)
        if target > 0 and ctx.exp_delta >= target and ctx.recognition.scene == "LOBBY":
            ctx.request_complete(f"exp_target_reached:{ctx.exp_delta}>={target}")
            return
        super().step(ctx)


class DailyTasksMode(_BattleLoopModeBase):
    """日常任务模式: completes daily battles, claims daily rewards safely, avoids shop traps."""

    mode_name = "daily_tasks"
    target_mode_button = "mode_btn_daily_tasks"

    def __init__(self, task_config: TaskConfig) -> None:
        super().__init__(task_config)
        self._daily_claimed: bool = False

    def _is_daily_ready_to_claim(self, ctx: ModeContext) -> bool:
        if self._daily_claimed:
            return False
        if ctx.hud is None or ctx.hud.daily_done is None or ctx.hud.daily_total is None:
            return False
        return ctx.hud.daily_total > 0 and ctx.hud.daily_done >= ctx.hud.daily_total

    def step(self, ctx: ModeContext) -> None:
        scene = ctx.recognition.scene
        if self._daily_claimed and scene == "LOBBY":
            # Daily reward claimed cleanly; complete unless stop conditions explicitly demand more
            if not self.task_config.stop_conditions.conditions:
                ctx.request_complete("daily_tasks_claimed")
                return

        if scene == "LOBBY":
            self._ensure_fsm_for_scene(ctx, scene)
            if not self._cooldown_ready("LOBBY"):
                return
            if self._is_daily_ready_to_claim(ctx):
                ctx.fsm.transition(EngineState.CLAIMING_REWARDS, reason="daily_tasks:open_daily")
                ctx.click_target("lobby_daily_btn")
                self._mark_action("LOBBY")
                return
            super()._handle_lobby(ctx)
            return

        if scene == "DAILY_TASKS":
            self._ensure_fsm_for_scene(ctx, scene)
            if not self._cooldown_ready("DAILY_TASKS"):
                return
            if not self._daily_claimed and self._is_daily_ready_to_claim(ctx):
                ctx.click_target("daily_claim_btn")
                self._daily_claimed = True
                ctx.record_task_completed(1)
                self._mark_action("DAILY_TASKS")
                return
            ctx.click_target("daily_back_btn")
            self._mark_action("DAILY_TASKS")
            return

        super().step(ctx)


@dataclass
class CustomMode(BaseTaskMode):
    """自定义任务模式: executes user-defined custom steps with per-step SafetyGuard enforcement."""

    task_config: TaskConfig
    mode_name: str = field(default="custom", init=False)
    _step_index: int = field(default=0, init=False)
    _wait_started_at: float | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        super().__init__(self.task_config)

    def validate_config(self, safety_guard: SafetyGuard) -> None:
        if not self.task_config.steps:
            raise ValueError("自定义模式必须配置至少一个执行步骤 (custom_steps)")
        for idx, step in enumerate(self.task_config.steps):
            step.validate()
            if step.action == "click_roi":
                roi = [float(x) for x in step.target]
                check = safety_guard.check_click_target(None, roi=roi, target_name=f"custom_step_{idx}")
                if not check.allowed:
                    raise SafetyBlockedError(check)
            elif step.action == "press_key":
                key_name = str(step.target).strip().lower()
                if key_name not in VALID_NAMED_KEYS:
                    raise ValueError(f"自定义步骤 #{idx} 按键不在安全白名单中: {step.target!r}")
                check = safety_guard.check_text_input(key_name, field_name=f"custom_step_{idx}")
                if not check.allowed:
                    raise SafetyBlockedError(check)

    def step(self, ctx: ModeContext) -> None:
        steps = self.task_config.steps
        if not steps:
            raise ValueError("自定义模式未配置任何执行步骤")

        if self._step_index >= len(steps):
            ctx.record_task_completed(1)
            if not self.task_config.stop_conditions.conditions:
                ctx.request_complete("custom_steps_completed")
                return
            self._step_index = 0
            self._wait_started_at = None

        cur: CustomStep = steps[self._step_index]
        scene = ctx.recognition.scene
        self._ensure_fsm_for_scene(ctx, scene)

        if cur.action == "wait_scene":
            target_scene = str(cur.target).strip()
            if scene == target_scene:
                self._wait_started_at = None
                self._step_index += 1
                if self._step_index >= len(steps):
                    ctx.record_task_completed(1)
                    if not self.task_config.stop_conditions.conditions:
                        ctx.request_complete("custom_steps_completed")
                return
            now = time.monotonic()
            if self._wait_started_at is None:
                self._wait_started_at = now
            elif (now - self._wait_started_at) * 1000.0 > float(cur.timeout_ms):
                raise TimeoutError(
                    f"自定义步骤 wait_scene('{target_scene}') 超时 ({cur.timeout_ms}ms), 当前界面={scene}"
                )
            return

        if cur.action == "click_roi":
            roi = [float(x) for x in cur.target]
            # Per-step live OCR + ROI SafetyGuard validation inside InputController
            ctx.click_roi(roi, target_name=f"custom_step_{self._step_index}")
            self._wait_started_at = None
            self._step_index += 1
        elif cur.action == "press_key":
            ctx.press_key(str(cur.target))
            self._wait_started_at = None
            self._step_index += 1
        elif cur.action == "sleep_ms":
            ms = int(cur.target)
            ctx.input_ctrl.interruptible_sleep(ms / 1000.0)
            self._wait_started_at = None
            self._step_index += 1

        if self._step_index >= len(steps):
            ctx.record_task_completed(1)
            if not self.task_config.stop_conditions.conditions:
                ctx.request_complete("custom_steps_completed")


def create_mode(task_config: TaskConfig) -> BaseTaskMode:
    """Factory returning the concrete mode implementation for TaskConfig.mode."""
    mode = task_config.mode
    if mode == "comprehensive":
        return ComprehensiveMode(task_config)
    if mode == "gold_target":
        return GoldTargetMode(task_config)
    if mode == "exp_target":
        return ExpTargetMode(task_config)
    if mode == "daily_tasks":
        return DailyTasksMode(task_config)
    if mode == "custom":
        return CustomMode(task_config)
    raise ValueError(f"Unsupported task mode: {mode!r}")


__all__ = [
    "BaseTaskMode",
    "ComprehensiveMode",
    "CustomMode",
    "DailyTasksMode",
    "ExpTargetMode",
    "GoldTargetMode",
    "ModeContext",
    "create_mode",
]
