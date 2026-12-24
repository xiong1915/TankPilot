"""Finite State Machine (FSM) with validated transitions and fail-closed license gate."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from enum import Enum

from tankpilot.core.license_gate import LicenseCheckResult, get_license_gate


class EngineState(str, Enum):
    """All TaskRunner finite states defined by SPEC §4.5.3."""

    IDLE = "IDLE"
    CHECKING_LICENSE = "CHECKING_LICENSE"
    FINDING_WINDOW = "FINDING_WINDOW"
    LOBBY = "LOBBY"
    ENTERING_QUEUE = "ENTERING_QUEUE"
    MATCHMAKING = "MATCHMAKING"
    IN_BATTLE = "IN_BATTLE"
    BATTLE_SETTLEMENT = "BATTLE_SETTLEMENT"
    CLAIMING_REWARDS = "CLAIMING_REWARDS"
    HANDLING_POPUP = "HANDLING_POPUP"
    RECOVERING = "RECOVERING"
    PAUSED = "PAUSED"
    STOPPING = "STOPPING"
    EMERGENCY_STOPPED = "EMERGENCY_STOPPED"
    FAULTED = "FAULTED"


SAFE_HALT_STATES: frozenset[EngineState] = frozenset(
    {
        EngineState.IDLE,
        EngineState.PAUSED,
        EngineState.STOPPING,
        EngineState.EMERGENCY_STOPPED,
        EngineState.FAULTED,
    }
)

ACTIVE_GAMEPLAY_STATES: frozenset[EngineState] = frozenset(
    {
        EngineState.ENTERING_QUEUE,
        EngineState.MATCHMAKING,
        EngineState.IN_BATTLE,
        EngineState.BATTLE_SETTLEMENT,
        EngineState.CLAIMING_REWARDS,
    }
)

VALID_TRANSITIONS: dict[EngineState, frozenset[EngineState]] = {
    EngineState.IDLE: frozenset(
        {
            EngineState.CHECKING_LICENSE,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.CHECKING_LICENSE: frozenset(
        {
            EngineState.FINDING_WINDOW,
            EngineState.LOBBY,
            EngineState.PAUSED,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
            EngineState.IDLE,
        }
    ),
    EngineState.FINDING_WINDOW: frozenset(
        {
            EngineState.LOBBY,
            EngineState.ENTERING_QUEUE,
            EngineState.MATCHMAKING,
            EngineState.IN_BATTLE,
            EngineState.BATTLE_SETTLEMENT,
            EngineState.CLAIMING_REWARDS,
            EngineState.HANDLING_POPUP,
            EngineState.RECOVERING,
            EngineState.PAUSED,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.LOBBY: frozenset(
        {
            EngineState.ENTERING_QUEUE,
            EngineState.MATCHMAKING,
            EngineState.IN_BATTLE,
            EngineState.CLAIMING_REWARDS,
            EngineState.HANDLING_POPUP,
            EngineState.RECOVERING,
            EngineState.PAUSED,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.ENTERING_QUEUE: frozenset(
        {
            EngineState.MATCHMAKING,
            EngineState.LOBBY,
            EngineState.IN_BATTLE,
            EngineState.HANDLING_POPUP,
            EngineState.RECOVERING,
            EngineState.PAUSED,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.MATCHMAKING: frozenset(
        {
            EngineState.IN_BATTLE,
            EngineState.LOBBY,
            EngineState.HANDLING_POPUP,
            EngineState.RECOVERING,
            EngineState.PAUSED,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.IN_BATTLE: frozenset(
        {
            EngineState.BATTLE_SETTLEMENT,
            EngineState.LOBBY,
            EngineState.HANDLING_POPUP,
            EngineState.RECOVERING,
            EngineState.PAUSED,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.BATTLE_SETTLEMENT: frozenset(
        {
            EngineState.LOBBY,
            EngineState.CLAIMING_REWARDS,
            EngineState.ENTERING_QUEUE,
            EngineState.HANDLING_POPUP,
            EngineState.RECOVERING,
            EngineState.PAUSED,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.CLAIMING_REWARDS: frozenset(
        {
            EngineState.LOBBY,
            EngineState.ENTERING_QUEUE,
            EngineState.HANDLING_POPUP,
            EngineState.RECOVERING,
            EngineState.PAUSED,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.HANDLING_POPUP: frozenset(
        {
            EngineState.LOBBY,
            EngineState.ENTERING_QUEUE,
            EngineState.MATCHMAKING,
            EngineState.IN_BATTLE,
            EngineState.BATTLE_SETTLEMENT,
            EngineState.CLAIMING_REWARDS,
            EngineState.RECOVERING,
            EngineState.PAUSED,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.RECOVERING: frozenset(
        {
            EngineState.FINDING_WINDOW,
            EngineState.LOBBY,
            EngineState.ENTERING_QUEUE,
            EngineState.MATCHMAKING,
            EngineState.IN_BATTLE,
            EngineState.BATTLE_SETTLEMENT,
            EngineState.CLAIMING_REWARDS,
            EngineState.HANDLING_POPUP,
            EngineState.PAUSED,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.PAUSED: frozenset(
        {
            EngineState.CHECKING_LICENSE,
            EngineState.FINDING_WINDOW,
            EngineState.LOBBY,
            EngineState.ENTERING_QUEUE,
            EngineState.MATCHMAKING,
            EngineState.IN_BATTLE,
            EngineState.BATTLE_SETTLEMENT,
            EngineState.CLAIMING_REWARDS,
            EngineState.HANDLING_POPUP,
            EngineState.RECOVERING,
            EngineState.STOPPING,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.STOPPING: frozenset(
        {
            EngineState.IDLE,
            EngineState.EMERGENCY_STOPPED,
            EngineState.FAULTED,
        }
    ),
    EngineState.EMERGENCY_STOPPED: frozenset(
        {
            EngineState.IDLE,
            EngineState.CHECKING_LICENSE,
        }
    ),
    EngineState.FAULTED: frozenset(
        {
            EngineState.IDLE,
            EngineState.CHECKING_LICENSE,
        }
    ),
}


class InvalidTransitionError(RuntimeError):
    """Raised when attempting an illegal FSM state transition."""

    def __init__(self, current: EngineState, target: EngineState, reason: str = "") -> None:
        detail = f" ({reason})" if reason else ""
        super().__init__(f"Illegal FSM transition: {current.value} -> {target.value}{detail}")
        self.current = current
        self.target = target


@dataclass(frozen=True, slots=True)
class StateTransitionRecord:
    """Audit trail entry for a single FSM state transition."""

    timestamp: float
    from_state: EngineState
    to_state: EngineState
    reason: str


class TaskFSM:
    """Thread-safe FSM enforcing valid state transitions and fail-closed license checks."""

    def __init__(
        self,
        initial_state: EngineState = EngineState.IDLE,
        *,
        history_limit: int = 200,
    ) -> None:
        self._lock = threading.RLock()
        self._state: EngineState = initial_state
        self._previous_state: EngineState | None = None
        self._entered_at: float = time.monotonic()
        self._last_reason: str = "init"
        self._last_license_result: LicenseCheckResult | None = None
        self._history: deque[StateTransitionRecord] = deque(maxlen=max(10, int(history_limit)))

    @property
    def state(self) -> EngineState:
        with self._lock:
            return self._state

    @property
    def previous_state(self) -> EngineState | None:
        with self._lock:
            return self._previous_state

    @property
    def entered_at(self) -> float:
        with self._lock:
            return self._entered_at

    @property
    def time_in_state(self) -> float:
        with self._lock:
            return max(0.0, time.monotonic() - self._entered_at)

    @property
    def last_reason(self) -> str:
        with self._lock:
            return self._last_reason

    @property
    def last_license_result(self) -> LicenseCheckResult | None:
        with self._lock:
            return self._last_license_result

    def can_transition(self, target: EngineState) -> bool:
        with self._lock:
            if target == self._state:
                return True
            allowed = VALID_TRANSITIONS.get(self._state, frozenset())
            return target in allowed

    def transition(self, target: EngineState, *, reason: str = "") -> EngineState:
        """Transition to `target`, validating transition table and LicenseGate."""
        if not isinstance(target, EngineState):
            target = EngineState(target)

        with self._lock:
            if target not in SAFE_HALT_STATES:
                self._last_license_result = get_license_gate().require_valid()

            if target == self._state:
                if reason:
                    self._last_reason = reason
                return self._state

            allowed = VALID_TRANSITIONS.get(self._state, frozenset())
            if target not in allowed:
                raise InvalidTransitionError(self._state, target, reason=reason)

            now = time.monotonic()
            prev = self._state
            self._previous_state = prev
            self._state = target
            self._entered_at = now
            self._last_reason = reason or f"{prev.value}->{target.value}"
            self._history.append(
                StateTransitionRecord(
                    timestamp=now,
                    from_state=prev,
                    to_state=target,
                    reason=self._last_reason,
                )
            )
            return self._state

    def force_halt(self, target: EngineState, *, reason: str = "") -> EngineState:
        """Transition directly to a safe halt state (`PAUSED`, `STOPPING`, `EMERGENCY_STOPPED`, `FAULTED`, `IDLE`)."""
        if target not in SAFE_HALT_STATES:
            raise ValueError(f"force_halt only accepts safe halt states, got {target!r}")
        with self._lock:
            if target == self._state:
                if reason:
                    self._last_reason = reason
                return self._state
            now = time.monotonic()
            prev = self._state
            self._previous_state = prev
            self._state = target
            self._entered_at = now
            self._last_reason = reason or f"halt:{target.value}"
            self._history.append(
                StateTransitionRecord(
                    timestamp=now,
                    from_state=prev,
                    to_state=target,
                    reason=self._last_reason,
                )
            )
            return self._state

    def history(self, limit: int | None = None) -> list[StateTransitionRecord]:
        with self._lock:
            items = list(self._history)
        if limit is not None and limit >= 0:
            return items[-limit:] if limit > 0 else []
        return items


__all__ = [
    "ACTIVE_GAMEPLAY_STATES",
    "EngineState",
    "InvalidTransitionError",
    "SAFE_HALT_STATES",
    "StateTransitionRecord",
    "TaskFSM",
    "VALID_TRANSITIONS",
]
