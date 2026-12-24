"""TankPilot modular task engine, FSM, 5 modes, anomaly monitor, and metrics."""

from tankpilot.engine.anomaly import AnomalyDecision, AnomalyDisposition, AnomalyMonitor
from tankpilot.engine.fsm import (
    ACTIVE_GAMEPLAY_STATES,
    EngineState,
    InvalidTransitionError,
    SAFE_HALT_STATES,
    StateTransitionRecord,
    TaskFSM,
    VALID_TRANSITIONS,
)
from tankpilot.engine.input_ctrl import (
    EmergencyAbortedError,
    InputAdapter,
    InputControlError,
    InputController,
    MockWindowInputAdapter,
    SafetyBlockedError,
    UipiBlockedError,
    VALID_NAMED_KEYS,
    Win32SendInputAdapter,
    client_to_screen_point,
    get_virtual_desktop_bounds,
    normalize_virtual_desktop_coords,
)
from tankpilot.engine.metrics import MetricsSample, ResourceMetricsCollector
from tankpilot.engine.modes import (
    BaseTaskMode,
    ComprehensiveMode,
    CustomMode,
    DailyTasksMode,
    ExpTargetMode,
    GoldTargetMode,
    ModeContext,
    create_mode,
)
from tankpilot.engine.runner import (
    RunnerStatusSnapshot,
    TaskRunner,
    WM_CLOSE,
    safe_close_game_window,
)
from tankpilot.engine.stop_conditions import (
    RunMetricsSnapshot,
    StopConditionEvaluation,
    StopConditionEvaluator,
)
from tankpilot.engine.timer import ScheduledStartController, Timer

__all__ = [
    "ACTIVE_GAMEPLAY_STATES",
    "AnomalyDecision",
    "AnomalyDisposition",
    "AnomalyMonitor",
    "BaseTaskMode",
    "ComprehensiveMode",
    "CustomMode",
    "DailyTasksMode",
    "EmergencyAbortedError",
    "EngineState",
    "ExpTargetMode",
    "GoldTargetMode",
    "InputAdapter",
    "InputControlError",
    "InputController",
    "InvalidTransitionError",
    "MetricsSample",
    "MockWindowInputAdapter",
    "ModeContext",
    "RunMetricsSnapshot",
    "RunnerStatusSnapshot",
    "SAFE_HALT_STATES",
    "SafetyBlockedError",
    "ScheduledStartController",
    "StateTransitionRecord",
    "StopConditionEvaluation",
    "StopConditionEvaluator",
    "TaskFSM",
    "TaskRunner",
    "Timer",
    "UipiBlockedError",
    "VALID_NAMED_KEYS",
    "VALID_TRANSITIONS",
    "WM_CLOSE",
    "Win32SendInputAdapter",
    "client_to_screen_point",
    "create_mode",
    "get_virtual_desktop_bounds",
    "normalize_virtual_desktop_coords",
    "safe_close_game_window",
]
