"""Material compute orchestration."""

from __future__ import annotations

from typing import Any

from culsma.pipeline.plan_nodes import PlanStep
from culsma.scientific_model import (
    ScientificModelResolver,
    create_default_scientific_model_resolver,
)
from culsma.scientific_model.material import MaterialEffectCoordinator
from culsma.runtime.material.conservation import (
    CONSERVATION_OPS,
    declared_quantity_retirements,
    state_totals,
    totals_conserved_with_declared_retirements,
)
from culsma.runtime.material.diagnostics import diagnostic_result
from culsma.runtime.material.ledger import (
    MaterialLedgerValidationFailure,
    normalize_material_state_detail_ledger,
    refresh_material_state_aggregates,
)
from culsma.runtime.material.refs import initialize_bindings
from culsma.runtime.material.movements import (
    capture_material_movement_baseline, derive_material_movements, material_quantities_changed,
)
from culsma.runtime.material.result import MaterialUpdateResult
from culsma.runtime.material.scientific_model_adapter import (
    ScientificModelMaterialAdapter,
)
from culsma.runtime.material.state import MaterialStateManager
from culsma.runtime.material.snapshot import copy_material_snapshot
from culsma.runtime.material.solution import solution_state_error
from culsma.runtime.material.separation_scope import bind_result, expire, scopes


class MaterialCompute:
    def __init__(
        self,
        state_manager: MaterialStateManager | None = None,
        scientific_model: ScientificModelResolver | None = None,
    ) -> None:
        self.scientific_model = (
            scientific_model
            if scientific_model is not None
            else create_default_scientific_model_resolver()
        )
        self.material_effect_coordinator = MaterialEffectCoordinator(
            self.scientific_model
        )
        self.material_effect_adapter = ScientificModelMaterialAdapter(
            self.material_effect_coordinator
        )
        self.state_manager = state_manager or MaterialStateManager(
            material_effect_adapter=self.material_effect_adapter
        )

    def apply_step(self, step: PlanStep, material_state: dict[str, Any]) -> MaterialUpdateResult:
        """Apply deterministic material update for one runtime step."""
        state, detail_error = prepare_material_working_state(step, material_state)
        if detail_error is not None:
            return diagnostic_result(
                step=step,
                state=state,
                code=detail_error.code,
                message=detail_error.message,
            )
        before_totals = state_totals(state)
        movement_before_state = capture_material_movement_baseline(state)

        change_plan = self.state_manager.plan_material_state_change(step=step, state=state)
        if change_plan is not None:
            result = self.state_manager.apply_change(change_plan, state)
        else:
            result = MaterialUpdateResult(material_state=state, diagnostics=[], delta={})

        if result.ok:
            if step.op in {"sep", "frac"}:
                bind_result(step, result.material_state)
            expire(result.material_state, ended=set((step.gate or {}).get("separation_scope_ends", [])))
            solution_error = solution_state_error(result.material_state)
            if solution_error is not None:
                # The input is still unchanged. Recreate the normalized pre-step
                # state only on rejection, rather than copying it on every step.
                rejected_state, _ = prepare_material_working_state(step, material_state)
                return diagnostic_result(
                    step=step,
                    state=rejected_state,
                    code="MAT_SOLUTION_MIXTURE_UNSUPPORTED",
                    message=solution_error,
                )

        # Compare before aggregate refresh can overwrite the operation's quantities.
        quantities_changed = result.ok and material_quantities_changed(
            before_state=movement_before_state,
            after_state=result.material_state,
        )
        refresh_material_state_aggregates(result.material_state)

        if result.ok and step.op in CONSERVATION_OPS:
            after_totals = state_totals(result.material_state)
            if not totals_conserved_with_declared_retirements(
                before_totals,
                after_totals,
                result.delta,
            ):
                return diagnostic_result(
                    step=step,
                    state=result.material_state,
                    code="MAT_CONSERVATION_VIOLATION",
                    message=f"Conservation check failed for op '{step.op}'",
                )

        movement_specs = derive_material_movements(
            delta=result.delta,
            before_state=movement_before_state,
            after_state=result.material_state,
        )
        if (
            result.ok
            and result.delta.get("op") not in {"LoadContent", "FinalizeContainerContents"}
            and not movement_specs
            and not declared_quantity_retirements(result.delta)
            and quantities_changed
        ):
            return diagnostic_result(
                step=step,
                state=result.material_state,
                code="MAT_MOVEMENT_CONTRACT_MISSING",
                message=(
                    f"Material operation '{step.op}' changed container quantities "
                    "without declaring source-to-destination movements"
                ),
            )
        return MaterialUpdateResult(
            material_state=result.material_state,
            diagnostics=result.diagnostics,
            delta=result.delta,
            movements=movement_specs,
        )


def prepare_material_working_state(
    step: PlanStep, material_state: dict[str, Any],
) -> tuple[dict[str, Any], MaterialLedgerValidationFailure | None]:
    """Isolate caller state and normalize it before calculating a change."""
    state = copy_material_snapshot(material_state)
    state.setdefault("containers", {})
    expire(state, active={scope["scope_id"] for scope in scopes(step)})
    error = normalize_material_state_detail_ledger(state)
    if error is None:
        initialize_bindings(state)
    return state, error


def apply_step(
    step: PlanStep,
    material_state: dict[str, Any],
    scientific_model: ScientificModelResolver | None = None,
) -> MaterialUpdateResult:
    return MaterialCompute(scientific_model=scientific_model).apply_step(step, material_state)
