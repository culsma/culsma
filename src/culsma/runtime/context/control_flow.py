"""Data needed to return to a suspended semantic operation, without a live call stack."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TYPE_CHECKING

from culsma.driver.interface import PreparedDriverStep, PreparedExecutionGroup
from culsma.common.diagnostics import Diagnostic
from culsma.pipeline.plan_nodes import PlanProgram
from culsma.runtime.event_log import RuntimeEvent
if TYPE_CHECKING:
    from culsma.runtime.material.accounting import MaterialAccounting


@dataclass
class RepeatPosition:
    items: list[Any]
    index: int
    child: SuspendedExecution


@dataclass
class SuspendedExecution:
    plan: PlanProgram
    step_id: str
    position: int
    request: PreparedDriverStep | PreparedExecutionGroup | RepeatPosition
    events: list[RuntimeEvent]
    diagnostics: list[Diagnostic]
    initial_material_state: dict[str, Any] | None
    accounting: MaterialAccounting
    reference_updates: dict[str, dict[str, Any]]
    on_error: str

    @property
    def request_id(self) -> str:
        request = self.request
        if isinstance(request, RepeatPosition):
            return request.child.request_id
        if isinstance(request, PreparedExecutionGroup):
            return request.step_id
        return request.driver_step.step_id

    @property
    def waiting_step_ids(self) -> set[str]:
        """One external request may also suspend its enclosing group and loops."""
        if isinstance(self.request, RepeatPosition):
            return {self.step_id} | self.request.child.waiting_step_ids
        return {self.step_id, self.request_id}
