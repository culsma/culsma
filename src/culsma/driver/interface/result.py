"""Language-owned execution outcomes shared by scalar and grouped drivers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ExecutionStatus(StrEnum):
    COMPLETED = "completed"
    PROJECTED = "projected"
    AWAITING_HOST = "awaiting_host"
    QUEUED = "queued"
    ACCEPTED = "accepted"
    RUNNING = "running"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"
    REJECTED = "rejected"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ABORTED = "aborted"

    @property
    def successful(self) -> bool:
        return self in (self.COMPLETED, self.PROJECTED)

    @property
    def unresolved(self) -> bool:
        return self in (self.AWAITING_HOST, self.QUEUED, self.ACCEPTED, self.RUNNING, self.TIMED_OUT, self.UNKNOWN)

    @classmethod
    def from_feedback(cls, payload: dict[str, Any], *, projection: bool = False) -> ExecutionStatus | None:
        """Read the two legacy status locations. No claim means a synchronous result."""
        status = None
        if "execution_status" in payload:
            try:
                status = cls(payload["execution_status"])
            except (TypeError, ValueError):
                return cls.UNKNOWN
        if status is cls.AWAITING_HOST:
            return cls.UNKNOWN
        if "receipt" not in payload:
            return status
        receipt = payload["receipt"]
        if not isinstance(receipt, dict):
            return cls.UNKNOWN
        claim = receipt.get("status")
        try:
            nested = cls(claim)
        except (TypeError, ValueError):
            # Third-party instruction projections can carry private labels.
            if projection and status is None and isinstance(claim, str) and claim:
                return cls.PROJECTED
            return cls.UNKNOWN
        if nested is cls.AWAITING_HOST:
            return cls.UNKNOWN
        if status is not None and status != nested:
            return cls.UNKNOWN
        if nested.successful and receipt.get("error"):
            return cls.UNKNOWN
        return nested


@dataclass(frozen=True)
class DriverError:
    code: str
    phase: str = "execute"
    severity: str = "fatal"
    retryable: bool | None = None

    def __post_init__(self):
        if not isinstance(self.code, str) or not self.code or not isinstance(self.phase, str) or not self.phase:
            raise ValueError("Driver errors require a code and phase")
        if self.severity not in ("fatal", "non_fatal"):
            raise ValueError("Invalid driver error severity")
        if self.retryable is not None and type(self.retryable) is not bool:
            raise TypeError("retryable must be a boolean or None")


@dataclass(frozen=True)
class DriverResult:
    """Keep the original three positional arguments. Normalize once at construction."""

    ok: bool
    code: str
    payload: dict[str, Any] = field(default_factory=dict)
    status: ExecutionStatus | None = field(default=None, kw_only=True)
    error: DriverError | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if type(self.ok) is not bool or not isinstance(self.payload, dict):
            raise TypeError("Expected a boolean ok and a dictionary payload")
        if self.status is not None and not isinstance(self.status, ExecutionStatus):
            raise TypeError("Expected ExecutionStatus")
        if self.error is not None and not isinstance(self.error, DriverError):
            raise TypeError("Expected DriverError")
        reported = ExecutionStatus.from_feedback(self.payload, projection=self.status is ExecutionStatus.PROJECTED)
        status = self.status or reported or (ExecutionStatus.COMPLETED if self.ok else ExecutionStatus.FAILED)
        # Only a typed pre-dispatch handoff can ask a host to dispatch.
        if status is ExecutionStatus.AWAITING_HOST and self.error is not None:
            status = ExecutionStatus.UNKNOWN
        if reported is not None and reported != status:
            status = ExecutionStatus.UNKNOWN
        if status.successful and (not self.ok or self.error is not None):
            status = ExecutionStatus.UNKNOWN
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "ok", status.successful)
        if self.error is None and not status.successful and not status.unresolved:
            severity = str(self.payload.get("error_severity", "fatal")).lower()
            retry = self.payload.get("retry_safe")
            object.__setattr__(self, "error", DriverError(
                self.code, severity="non_fatal" if severity == "non_fatal" else "fatal",
                retryable=retry if type(retry) is bool else None,
            ))

    @classmethod
    def from_status(cls, status: ExecutionStatus, code: str, payload: dict[str, Any] | None = None,
                    *, error: DriverError | None = None) -> DriverResult:
        if not isinstance(status, ExecutionStatus):
            raise TypeError("Expected ExecutionStatus")
        return cls(status.successful, code, payload if payload is not None else {}, status=status, error=error)

    def for_step(self, step_id: str, *, projection_only: bool) -> DriverResult:
        """Check claims against the actual invocation, including native group members."""
        receipt = self.payload.get("receipt")
        if isinstance(receipt, dict) and receipt.get("step_id", step_id) != step_id:
            reason = "DRV_RECEIPT_STEP_MISMATCH"
        elif self.status is ExecutionStatus.PROJECTED and not projection_only:
            reason = "DRV_UNEXPECTED_PROJECTION"
        else:
            return self
        return DriverResult.from_status(
            ExecutionStatus.UNKNOWN, reason, self.payload, error=DriverError(reason, phase="verify")
        )
