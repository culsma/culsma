"""Runtime state models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from culsma.driver.interface import ExecutionStatus
from .control_flow import SuspendedExecution
from culsma.pipeline.plan_nodes import PlanProgram, PlanStepTree


@dataclass
class RuntimeState:
    step_status: dict[str, str] = field(default_factory=dict)
    artifacts: dict[str, Any] = field(default_factory=dict)
    locks: dict[str, str] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)

    continuation: SuspendedExecution | None = field(default=None, repr=False, kw_only=True)

    @property
    def awaiting_host(self) -> str | None:
        """Identity offered for dispatch, distinct from an in-flight receipt."""
        if self.continuation is not None:
            waiting = {key for key, status in self.step_status.items() if status == "waiting"}
            if waiting != self.continuation.waiting_step_ids:
                return None
            return self.continuation.request_id
        # Event-only reports from older versions lack a resumable frame.
        for entry in reversed(self.history):
            if entry.get("status") != "waiting":
                break
            if (entry.get("driver_status") == ExecutionStatus.AWAITING_HOST
                    and self.step_status.get(entry["step_id"]) == "waiting"):
                return entry["step_id"]
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_status": dict(self.step_status),
            "artifacts": dict(self.artifacts),
            "locks": dict(self.locks),
            "history": list(self.history),
        }


def init_state(plan: PlanProgram) -> RuntimeState:
    state = RuntimeState()
    for protocol_plan in plan.plans:
        for step in PlanStepTree.walk(protocol_plan.steps):
            state.step_status[step.step_id] = "pending"
    data_objects: dict[str, Any] = {}
    data_bindings: dict[str, Any] = {}
    data_groups: dict[str, Any] = {}
    data_group_bindings: dict[str, Any] = {}
    data_group_indexed_bindings: dict[str, Any] = {}
    raw_data: dict[str, Any] = {}
    data_exports: dict[str, Any] = {}
    state.artifacts.setdefault("data_objects", data_objects)
    state.artifacts.setdefault("data_bindings", data_bindings)
    state.artifacts.setdefault("data_groups", data_groups)
    state.artifacts.setdefault("data_group_bindings", data_group_bindings)
    state.artifacts.setdefault("data_group_indexed_bindings", data_group_indexed_bindings)
    state.artifacts.setdefault("raw_data", raw_data)
    state.artifacts.setdefault("data_exports", data_exports)
    state.artifacts.setdefault("protocol_outputs", {})
    state.artifacts.setdefault("local_bindings", {})
    state.artifacts.setdefault("skip_reasons", {})
    return state
