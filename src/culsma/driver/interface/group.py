"""Vendor-neutral optional prepared group execution boundary."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .driver import PreparedDriverStep
from .result import DriverResult, ExecutionStatus


@dataclass(frozen=True)
class PreparedExecutionGroup:
    step_id: str
    members: tuple[PreparedDriverStep, ...]
    source_member_ids: tuple[str, ...]

    @property
    def member_ids(self) -> tuple[str, ...]:
        """Only prepared members participate in the driver exchange."""
        return tuple(member.driver_step.step_id for member in self.members)


@dataclass(frozen=True)
class GroupDriverResult:
    member_ids: tuple[str, ...]
    results: tuple[DriverResult, ...]
    handoff: DriverResult | None = None

    def matches(self, group: PreparedExecutionGroup) -> bool:
        """An envelope may be offered once, or carry one result per dispatched member."""
        if self.member_ids != group.member_ids:
            return False
        if self.handoff is not None:
            return (bool(group.members) and self.results == () and isinstance(self.handoff, DriverResult)
                    and self.handoff.for_step(group.step_id, projection_only=False).status
                    is ExecutionStatus.AWAITING_HOST)
        return (isinstance(self.results, tuple) and len(self.results) == len(group.members)
                and all(isinstance(item, DriverResult) and item.status is not ExecutionStatus.AWAITING_HOST
                        for item in self.results))


class GroupDriver(Protocol):
    """Opt in through DriverCapabilities.supports_group_execution."""

    def execute_group(self, group: PreparedExecutionGroup) -> GroupDriverResult: ...
