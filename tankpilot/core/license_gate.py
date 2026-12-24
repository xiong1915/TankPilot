"""Fail-closed license gate protocol and thread-safe registry."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class LicenseCheckError(PermissionError):
    """Raised whenever core execution is blocked by license verification."""

    def __init__(self, message: str, *, code: str = "LICENSE_INVALID") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LicenseCheckResult:
    allowed: bool
    code: str
    message: str
    license_id: str | None = None
    license_type: str | None = None
    expires_at: str | None = None
    offline_grace_until: str | None = None
    offline_mode: bool = False
    checked_at: str = field(default_factory=_utc_now_iso)


@runtime_checkable
class LicenseGate(Protocol):
    def require_valid(self) -> LicenseCheckResult:
        ...

    def is_valid(self) -> bool:
        ...

    def status_summary(self) -> dict[str, Any]:
        ...


class UnlicensedGate:
    """Default fail-closed license gate that denies all execution."""

    def __init__(
        self,
        reason: str = "软件未激活或授权状态无效，核心功能已锁定",
        code: str = "UNLICENSED",
    ) -> None:
        self._reason = reason
        self._code = code

    def require_valid(self) -> LicenseCheckResult:
        raise LicenseCheckError(self._reason, code=self._code)

    def is_valid(self) -> bool:
        return False

    def status_summary(self) -> dict[str, Any]:
        return {
            "valid": False,
            "code": self._code,
            "message": self._reason,
            "offline_mode": False,
            "checked_at": _utc_now_iso(),
        }


class TestBypassGate:
    """Unit-test-only gate, strictly rejected unless TANKPILOT_ALLOW_TEST_BYPASS=1."""

    __test__ = False

    def __init__(self, label: str = "test-bypass") -> None:
        self._ensure_env_allowed()
        self._label = label

    @staticmethod
    def _ensure_env_allowed() -> None:
        if os.environ.get("TANKPILOT_ALLOW_TEST_BYPASS") != "1":
            raise LicenseCheckError(
                "TestBypassGate is disabled unless TANKPILOT_ALLOW_TEST_BYPASS=1",
                code="TEST_BYPASS_FORBIDDEN",
            )

    def require_valid(self) -> LicenseCheckResult:
        self._ensure_env_allowed()
        return LicenseCheckResult(
            allowed=True,
            code="TEST_BYPASS",
            message="Unit test bypass gate active",
            license_id=self._label,
            license_type="test",
            offline_mode=True,
        )

    def is_valid(self) -> bool:
        try:
            self._ensure_env_allowed()
            return True
        except LicenseCheckError:
            return False

    def status_summary(self) -> dict[str, Any]:
        allowed = self.is_valid()
        return {
            "valid": allowed,
            "code": "TEST_BYPASS" if allowed else "TEST_BYPASS_FORBIDDEN",
            "message": "Unit test bypass gate active" if allowed else "Bypass disabled",
            "license_id": self._label,
            "license_type": "test",
            "offline_mode": True,
            "checked_at": _utc_now_iso(),
        }


_GATE_LOCK = threading.RLock()
_CURRENT_GATE: LicenseGate = UnlicensedGate()


def get_license_gate() -> LicenseGate:
    with _GATE_LOCK:
        return _CURRENT_GATE


def set_license_gate(gate: LicenseGate | None) -> LicenseGate:
    global _CURRENT_GATE
    with _GATE_LOCK:
        if gate is None:
            _CURRENT_GATE = UnlicensedGate()
        else:
            if not isinstance(gate, LicenseGate):
                raise TypeError("gate must implement LicenseGate protocol")
            _CURRENT_GATE = gate
        return _CURRENT_GATE


def reset_license_gate() -> LicenseGate:
    return set_license_gate(None)


__all__ = [
    "LicenseCheckError",
    "LicenseCheckResult",
    "LicenseGate",
    "TestBypassGate",
    "UnlicensedGate",
    "get_license_gate",
    "reset_license_gate",
    "set_license_gate",
]
