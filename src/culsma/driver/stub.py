"""Deterministic stub driver for runtime verification."""

from __future__ import annotations

from dataclasses import dataclass, field

from culsma.domains.environment import EnvironmentValueError
from culsma.domains.medium import MediumPhase
from culsma.driver.interface import DriverCapabilityResult, DriverResult
from culsma.pipeline.medium_boundary import resolve_medium
from culsma.pipeline.plan_nodes import PlanStep


@dataclass
class StubDriver:
    fail_ops: set[str] = field(default_factory=set)
    non_fatal_fail_ops: set[str] = field(default_factory=set)
    op_payloads: dict[str, dict[str, object]] = field(default_factory=dict)
    step_payloads: dict[str, dict[str, object]] = field(default_factory=dict)
    supported_requirements: set[str] | None = None
    supported_constraint_option_keys: set[str] | None = None
    supported_medium_phases: frozenset[MediumPhase] = frozenset(MediumPhase)

    def __post_init__(self):
        if any(type(phase) is not MediumPhase for phase in self.supported_medium_phases):
            raise TypeError("supported_medium_phases requires MediumPhase members")
        self.supported_medium_phases = frozenset(self.supported_medium_phases)

    def check(self, step: PlanStep) -> DriverCapabilityResult:
        """Simulate only the limits specified by the caller, including custom options."""
        gate = step.gate or {}
        identity = {"step_id": step.step_id, "op": step.op}
        for layer in (gate, *gate.get("env_layers", ())):
            env = layer.get("env", {})
            if "medium" not in env:
                continue
            try:
                phase = resolve_medium(env).phase
            except EnvironmentValueError:
                return DriverCapabilityResult(False, "DRV_REQ_UNSUPPORTED", ("medium",))
            if phase not in self.supported_medium_phases:
                return DriverCapabilityResult(False, "DRV_REQ_UNSUPPORTED", ("medium",),
                                              payload={**identity, "medium": env["medium"]})

        constraint = gate.get("constraint")
        payload = {**identity, "constraint": constraint}
        if constraint and self.supported_requirements is not None:
            missing = tuple(name for name in constraint.get("requirements", ())
                            if name not in self.supported_requirements)
            if missing:
                return DriverCapabilityResult(False, "DRV_REQ_UNSUPPORTED", missing, payload=payload)
        if constraint and self.supported_constraint_option_keys is not None:
            missing = tuple(key for key in constraint.get("options", {})
                            if key not in self.supported_constraint_option_keys)
            if missing:
                return DriverCapabilityResult(False, "DRV_REQ_OPTION_UNSUPPORTED",
                                              unsupported_constraint_options=missing, payload=payload)
        return DriverCapabilityResult(True, "DRV_REQ_OK", payload=payload)

    def execute(self, step: PlanStep) -> DriverResult:
        if step.op in self.non_fatal_fail_ops:
            return DriverResult(
                ok=False,
                code="DRV_SIMULATED_NON_FATAL_FAILURE",
                payload={"step_id": step.step_id, "op": step.op, "error_severity": "non_fatal"},
            )
        if step.op in self.fail_ops:
            return DriverResult(
                ok=False,
                code="DRV_SIMULATED_FAILURE",
                payload={"step_id": step.step_id, "op": step.op, "error_severity": "fatal"},
            )
        payload = {"step_id": step.step_id, "op": step.op}
        op_payload = self.op_payloads.get(step.op)
        if isinstance(op_payload, dict):
            payload.update(op_payload)
        step_payload = self.step_payloads.get(step.step_id)
        if isinstance(step_payload, dict):
            payload.update(step_payload)
        return DriverResult(
            ok=True,
            code="DRV_OK",
            payload=payload,
        )
