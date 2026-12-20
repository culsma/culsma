"""Runtime executor for PlanProgram."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from culsma.common.diagnostics import Diagnostic
from culsma.driver.interface import Driver, PreparedStepDriver, DriverCapabilities, ProjectionBinding
from culsma.domains.constraints.execution import RuntimeConstraintValidator
from culsma.pipeline.plan_nodes import PlanProgram, PlanStep, ProtocolPlan, PlanStepTree
from culsma.scientific_model import (
    ScientificModelResolver,
    create_default_scientific_model_resolver,
)
from culsma.runtime.event_log import EventLog, RuntimeEvent
from culsma.runtime.context.control_flow import RepeatPosition, SuspendedExecution
from culsma.driver.interface import DriverResult, GroupDriverResult, PreparedExecutionGroup
from culsma.runtime.finalize import RuntimeFinalizer
from culsma.runtime.gates import GateEvaluator
from culsma.runtime.material.accounting import MaterialAccounting, MaterialAccountingRecorder
from culsma.runtime.material.compute import MaterialCompute
from culsma.runtime.observation import ObservationRecorder
from culsma.runtime.protocol_outputs import ProtocolOutputRecorder
from culsma.runtime.references import RefReuseDecider
from culsma.runtime.session import RuntimeSession
from culsma.runtime.state import RuntimeState, init_state
from culsma.runtime.user_result import build_unexecuted_report
from culsma.runtime.steps import RuntimeStepDispatcher
from culsma.runtime.values import RuntimeValueResolver


@dataclass(frozen=True)
class RunResult:
    state: RuntimeState
    events: list[RuntimeEvent] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    user_result: dict[str, Any] | None = None
    material_accounting: MaterialAccounting | None = None

    @property
    def awaiting_host(self) -> str | None:
        return self.state.awaiting_host

    @property
    def ok(self) -> bool:
        if any(d.severity == "error" for d in self.diagnostics):
            return False
        # A restored in-flight step has an unknown outcome. It must neither be
        # dispatched again automatically nor make an incomplete run look OK.
        if any(status not in {"completed", "skipped"} for status in self.state.step_status.values()):
            return False
        return True


def run(
    plan: PlanProgram,
    driver: Driver | PreparedStepDriver,
    state: RuntimeState | None = None,
    max_scheduler_rounds: int | None = None,
    on_error: str = "abort",
    scientific_model: ScientificModelResolver | None = None,
) -> RunResult:
    """Execute plan with deterministic scheduling."""
    runtime_state = state or init_state(plan)
    initial_material_state = None
    material_state = runtime_state.artifacts.get("material_state")
    if isinstance(material_state, dict):
        initial_material_state = deepcopy(material_state)
    diagnostics = list(plan.diagnostics)
    executor = RuntimeExecutor(
        max_scheduler_rounds=max_scheduler_rounds,
        on_error=on_error,
    )
    selected_scientific_model = (
        scientific_model
        if scientific_model is not None
        else create_default_scientific_model_resolver()
    )
    return executor.execute(
        plan=plan,
        driver=driver,
        runtime_state=runtime_state,
        diagnostics=diagnostics,
        initial_material_state=initial_material_state,
        scientific_model=selected_scientific_model,
    )


class RuntimeExecutor:
    def __init__(self, *, max_scheduler_rounds: int | None = None, on_error: str = "abort") -> None:
        self.max_scheduler_rounds = max_scheduler_rounds
        self.on_error = on_error

    def execute(
        self,
        *,
        plan: PlanProgram,
        driver: Driver | PreparedStepDriver,
        runtime_state: RuntimeState,
        diagnostics: list[Diagnostic],
        initial_material_state: dict[str, Any] | None,
        scientific_model: ScientificModelResolver,
    ) -> RunResult:
        capabilities = DriverCapabilities.resolve(driver)
        if capabilities.projection_only:
            runtime_state = deepcopy(runtime_state)
            runtime_state.artifacts["projection_only"] = True
            if isinstance(driver, ProjectionBinding):
                driver.bind_projection(runtime_state)
        elif runtime_state.artifacts.get("projection_only") and "completed" in runtime_state.step_status.values():
            # A preview can contain completed steps whose effects never took place.
            diagnostics = [*diagnostics, Diagnostic(
                "RT_PROJECTION_STATE", "Use the original execution state to run a projected plan.", plan.span,
            )]
            report = build_unexecuted_report(
                ok=False, diagnostics=diagnostics, state=runtime_state, plan=plan,
                initial_material_state=initial_material_state,
            )
            return RunResult(state=runtime_state, diagnostics=diagnostics, user_result=report)
        return self._execute(plan, driver, runtime_state, diagnostics, initial_material_state,
                             scientific_model, capabilities)

    @classmethod
    def resume(cls, state: RuntimeState, driver: Driver | PreparedStepDriver, *,
               step_id: str, receipt: DriverResult | GroupDriverResult,
               scientific_model: ScientificModelResolver | None = None) -> RunResult:
        """Apply one confirmed reply and run until the next handoff or completion."""
        capabilities = DriverCapabilities.resolve(driver)
        frame = state.continuation
        if frame is None or not step_id or state.awaiting_host != step_id:
            raise ValueError("RT_RESUME_STEP_MISMATCH")
        if state.artifacts.get("projection_only") and not capabilities.projection_only:
            raise ValueError("RT_PROJECTION_STATE")
        request = frame.request
        while isinstance(request, RepeatPosition):
            request = request.child.request
        if isinstance(request, PreparedExecutionGroup):
            if (not isinstance(receipt, GroupDriverResult) or not receipt.matches(request)
                    or receipt.handoff is not None):
                raise ValueError("RT_GROUP_RESULT_INVALID")
            replies = zip(request.member_ids, receipt.results, strict=True)
        else:
            if not isinstance(receipt, DriverResult):
                raise ValueError("RT_RESUME_RESULT_INVALID")
            replies = [(step_id, receipt)]
        for identity, response in replies:
            if response.for_step(identity, projection_only=capabilities.projection_only).status.unresolved:
                raise ValueError("RT_RESUME_RESULT_UNCONFIRMED")

        # A caller may still need the old snapshot for reconciliation or a preview.
        state = deepcopy(state)
        frame, state.continuation = state.continuation, None
        if capabilities.projection_only:
            state.artifacts["projection_only"] = True
            if isinstance(driver, ProjectionBinding):
                driver.bind_projection(state)
        while state.history and state.history[-1].get("status") == "waiting":
            state.history.pop()
        return cls(on_error=frame.on_error)._execute(
            frame.plan, driver, state, frame.diagnostics, frame.initial_material_state,
            scientific_model if scientific_model is not None else create_default_scientific_model_resolver(),
            capabilities, frame=frame, receipt=deepcopy(receipt),
        )

    @classmethod
    def execute_iteration(cls, plan: PlanProgram, parent: RuntimeSession, *, frame=None, receipt=None) -> RunResult:
        """Repeat bodies share their parent's state and execution contract."""
        initial = parent.state.artifacts.get("material_state")
        return cls(on_error=parent.on_error)._execute(
            plan, parent.driver, parent.state, list(plan.diagnostics),
            frame.initial_material_state if frame else deepcopy(initial) if isinstance(initial, dict) else None,
            parent.material_compute.scientific_model, parent.capabilities, frame=frame, receipt=receipt,
        )

    def _execute(
        self, plan: PlanProgram, driver: Driver | PreparedStepDriver, runtime_state: RuntimeState,
        diagnostics: list[Diagnostic], initial_material_state: dict[str, Any] | None,
        scientific_model: ScientificModelResolver, capabilities: DriverCapabilities,
        *, frame: SuspendedExecution | None = None, receipt=None,
    ) -> RunResult:
        log = EventLog(frame.events if frame else None)
        steps = [step for protocol in plan.plans for step in protocol.steps]
        all_steps = PlanStepTree.walk(steps)
        for step in all_steps:
            runtime_state.step_status.setdefault(step.step_id, "pending")
        step_by_id = {step.step_id: step for step in all_steps}
        step_layers = _compute_step_layers(steps)
        ordered_steps = sorted(steps, key=lambda s: (step_layers.get(s.step_id, 0), s.step_id))
        # Scheduler owns envelopes; handlers own member traversal.
        session_steps = PlanStepTree.walk(ordered_steps)
        step_index_by_id = {step.step_id: idx for idx, step in enumerate(session_steps)}
        protocol_plan_by_last_step_id = {
            protocol.steps[-1].step_id: protocol
            for protocol in plan.plans
            if protocol.steps
        }

        gate_evaluator = GateEvaluator()
        ref_reuse_decider = RefReuseDecider()
        value_resolver = RuntimeValueResolver()
        observation_recorder = ObservationRecorder()
        protocol_output_recorder = ProtocolOutputRecorder()
        material_accounting_recorder = MaterialAccountingRecorder()
        material_accounting = frame.accounting if frame else material_accounting_recorder.initialize(initial_material_state)
        finalizer = RuntimeFinalizer()
        ref_groups = ref_reuse_decider.build_groups(PlanStepTree.leaves(steps))
        ref_groups_by_first = {group.first_step_id: group for group in ref_groups.values()}
        ref_cache = ref_reuse_decider.ensure_cache(runtime_state)
        material_compute = MaterialCompute(scientific_model=scientific_model)

        session = RuntimeSession(
            plan=plan,
            driver=driver,
            capabilities=capabilities,
            state=runtime_state,
            diagnostics=diagnostics,
            event_log=log,
            step_by_id=step_by_id,
            ordered_steps=session_steps,
            step_index_by_id=step_index_by_id,
            protocol_plan_by_last_step_id=protocol_plan_by_last_step_id,
            ref_groups=ref_groups,
            ref_groups_by_first=ref_groups_by_first,
            ref_cache=ref_cache,
            ref_pending_updates=frame.reference_updates if frame else {},
            material_compute=material_compute,
            initial_material_state=initial_material_state,
            on_error=self.on_error,
            fail_fast=self.on_error != "continue",
            gate_evaluator=gate_evaluator,
            ref_reuse_decider=ref_reuse_decider,
            value_resolver=value_resolver,
            observation_recorder=observation_recorder,
            protocol_output_recorder=protocol_output_recorder,
            material_accounting_recorder=material_accounting_recorder,
            material_accounting=material_accounting,
            finalizer=finalizer,
            constraint_checker=RuntimeConstraintValidator(),
        )
        dispatcher = RuntimeStepDispatcher()
        max_rounds = self.max_scheduler_rounds if self.max_scheduler_rounds is not None else max(1, len(steps) * 2 + 4)
        scheduler_round = 0
        aborted_due_to_error = False
        start = 0
        if frame is not None:
            position = frame.position
            if (not 0 <= position < len(ordered_steps) or ordered_steps[position].step_id != frame.step_id
                    or runtime_state.step_status.get(frame.step_id) != "waiting"):
                raise ValueError("RT_RESUME_POSITION_INVALID")
            aborted_due_to_error = dispatcher.resume(ordered_steps[position], session, frame.request, receipt)
            start = position + 1
        else:
            session.waiting = any(runtime_state.step_status[s.step_id] == "waiting" for s in steps)
        made_progress = not session.waiting

        while made_progress and not aborted_due_to_error:
            scheduler_round += 1
            if scheduler_round > max_rounds:
                session.emit_diagnostic(
                    Diagnostic(
                        code="RT_SCHEDULER_GUARD_LIMIT",
                        message=f"Scheduler stopped after exceeding max rounds ({max_rounds})",
                        span=plan.span,
                        node_id=None,
                    )
                )
                break

            made_progress = start > 0
            remaining = range(start, len(ordered_steps))
            start = 0
            for position in remaining:
                step = ordered_steps[position]
                status = runtime_state.step_status.get(step.step_id)
                if status != "pending":
                    continue
                if not _deps_satisfied(step, runtime_state):
                    continue
                aborted_step = dispatcher.dispatch(step, session)
                if session.waiting:
                    made_progress = False
                    break
                made_progress = True
                if aborted_step:
                    aborted_due_to_error = True
                    break

        if session.pending_request is not None:
            # The transient waiting events belong to the suspended view only.
            end = len(log.events)
            while end and log.events[end - 1].kind == "STEP_WAITING":
                end -= 1
            runtime_state.continuation = SuspendedExecution(
                deepcopy(plan), ordered_steps[position].step_id, position, session.pending_request,
                log.events[:end], list(session.diagnostics), initial_material_state,
                material_accounting, session.ref_pending_updates, self.on_error)
        finalizer.finalize(session, aborted_due_to_error=aborted_due_to_error)
        events = list(log.events)
        result = RunResult(state=runtime_state, events=events, diagnostics=session.diagnostics)
        user_result = finalizer.build_report(session, ok=result.ok).to_dict()
        return RunResult(
            state=runtime_state,
            events=events,
            diagnostics=session.diagnostics,
            user_result=user_result,
            material_accounting=session.material_accounting,
        )


def _deps_satisfied(step: PlanStep, state: RuntimeState) -> bool:
    return all(_step_satisfies_dependency(dep, state) for dep in step.deps)


def _step_satisfies_dependency(step_id: str, state: RuntimeState) -> bool:
    status = state.step_status.get(step_id)
    if status == "completed":
        return True
    if status != "skipped":
        return False
    skip_reasons = state.artifacts.get("skip_reasons", {})
    if not isinstance(skip_reasons, dict):
        return False
    return skip_reasons.get(step_id) in {"runtime_condition_false", "runtime_continue", "runtime_break"}


def _compute_step_layers(steps: list[PlanStep]) -> dict[str, int]:
    step_by_id = {step.step_id: step for step in steps}
    memo: dict[str, int] = {}
    visiting: set[str] = set()

    def dfs(step_id: str) -> int:
        if step_id in memo:
            return memo[step_id]
        if step_id in visiting:
            return 0
        visiting.add(step_id)
        step = step_by_id.get(step_id)
        if step is None or not step.deps:
            layer = 0
        else:
            layer = 1 + max((dfs(dep) for dep in step.deps), default=0)
        visiting.remove(step_id)
        memo[step_id] = layer
        return layer

    for step in steps:
        dfs(step.step_id)
    return memo
