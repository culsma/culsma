"""Step-level execution contract implemented by a host or standalone adapter."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, TypeVar, runtime_checkable

from culsma.domains.material_update import MaterialUpdateResult
from culsma.pipeline.plan_nodes import PlanStep

from .capability import DriverCapabilityResult
from .result import DriverResult


class Driver(Protocol):
    """Implement both methods. Optional features are declared with DriverCapabilities."""

    def check(self, step: PlanStep) -> DriverCapabilityResult:
        """Check whether driver can execute one plan step under its current constraints."""
        ...

    def execute(self, step: PlanStep) -> DriverResult:
        """Execute one plan step and return structured result."""
        ...


@dataclass(frozen=True)
class DriverStepProposal:
    """Language-resolved inputs and candidate effects, before capability checks."""

    runtime_step: PlanStep
    driver_step: PlanStep
    material_result: MaterialUpdateResult | None
    before_material_state: dict[str, Any]


@dataclass(frozen=True)
class PreparedDriverStep(DriverStepProposal):
    """Checked step shared by scalar execution and group members."""

    capability: DriverCapabilityResult


@runtime_checkable
class PreparedStepDriver(Protocol):
    """Hosts that consume prepared effects implement this pair instead of re-evaluating a PlanStep."""

    def check_prepared(self, proposal: DriverStepProposal) -> DriverCapabilityResult: ...

    def execute_prepared(self, prepared: PreparedDriverStep) -> DriverResult: ...


StateT = TypeVar("StateT", contravariant=True)


@runtime_checkable
class ProjectionBinding(Protocol[StateT]):
    """State-aware adapters read the same isolated preview as the runtime."""

    def bind_projection(self, state: StateT) -> None: ...
