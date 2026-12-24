"""Composite stop-condition AST evaluator supporting ANY/ALL and all 6 condition types."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from tankpilot.core.config import StopCondition, StopConditionsConfig


@dataclass(frozen=True, slots=True)
class RunMetricsSnapshot:
    """Current session progress metrics evaluated against stop conditions."""

    duration_seconds: float = 0.0
    battles_total: int = 0
    gold_delta: int = 0
    exp_delta: int = 0
    tasks_completed: int = 0
    now_local: datetime | None = None


@dataclass(frozen=True, slots=True)
class StopConditionEvaluation:
    """Result of evaluating a StopConditionsConfig AST."""

    should_stop: bool
    operator: str
    matched_conditions: list[str] = field(default_factory=list)
    reason: str = ""
    details: dict[str, bool] = field(default_factory=dict)


class StopConditionEvaluator:
    """Evaluates ANY/ALL combinations of the 6 TankPilot stop condition types."""

    def __init__(
        self,
        config: StopConditionsConfig,
        *,
        started_at_local: datetime | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config.validate()
        self.started_at_local = started_at_local
        self._now_fn: Callable[[], datetime] = now_fn or datetime.now

    def _eval_single(self, cond: StopCondition, metrics: RunMetricsSnapshot) -> tuple[bool, str]:
        ctype = cond.type
        if ctype == "duration_seconds":
            target = float(cond.value)
            hit = float(metrics.duration_seconds) >= target
            return hit, f"duration_seconds>={target:.0f}"

        if ctype == "max_battles":
            target_i = int(cond.value)
            hit = int(metrics.battles_total) >= target_i
            return hit, f"max_battles>={target_i}"

        if ctype == "gold_delta":
            target_i = int(cond.value)
            hit = int(metrics.gold_delta) >= target_i
            return hit, f"gold_delta>={target_i}"

        if ctype == "exp_delta":
            target_i = int(cond.value)
            hit = int(metrics.exp_delta) >= target_i
            return hit, f"exp_delta>={target_i}"

        if ctype == "tasks_completed":
            target_i = int(cond.value)
            hit = int(metrics.tasks_completed) >= target_i
            return hit, f"tasks_completed>={target_i}"

        if ctype == "end_time_hhmm":
            hhmm = str(cond.value)
            hour_s, min_s = hhmm.split(":")
            now_dt = metrics.now_local or self._now_fn()
            if self.started_at_local is not None:
                target_dt = self.started_at_local.replace(
                    hour=int(hour_s),
                    minute=int(min_s),
                    second=0,
                    microsecond=0,
                )
                # Handle overnight sessions (e.g. started 23:50, end_time 00:15)
                if target_dt < self.started_at_local.replace(second=0, microsecond=0):
                    target_dt += timedelta(days=1)
            else:
                target_dt = now_dt.replace(
                    hour=int(hour_s),
                    minute=int(min_s),
                    second=0,
                    microsecond=0,
                )
            hit = now_dt >= target_dt
            return hit, f"end_time_hhmm>={hhmm}"

        raise ValueError(f"Unsupported stop condition type: {ctype!r}")

    def evaluate(self, metrics: RunMetricsSnapshot) -> StopConditionEvaluation:
        conditions = self.config.conditions
        if not conditions:
            return StopConditionEvaluation(
                should_stop=False,
                operator=self.config.operator,
                matched_conditions=[],
                reason="",
                details={},
            )

        results: list[bool] = []
        matched: list[str] = []
        details: dict[str, bool] = {}

        for idx, cond in enumerate(conditions):
            hit, label = self._eval_single(cond, metrics)
            results.append(hit)
            key = f"{idx}:{label}"
            details[key] = hit
            if hit:
                matched.append(label)

        if self.config.operator == "ALL":
            should_stop = all(results)
        else:
            should_stop = any(results)

        reason = ""
        if should_stop:
            reason = f"stop_condition({self.config.operator}): {', '.join(matched)}"

        return StopConditionEvaluation(
            should_stop=should_stop,
            operator=self.config.operator,
            matched_conditions=matched,
            reason=reason,
            details=details,
        )


__all__ = [
    "RunMetricsSnapshot",
    "StopConditionEvaluation",
    "StopConditionEvaluator",
]
