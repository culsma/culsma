"""Resolve a projected portion or a movement through the same transition capability."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from culsma.pipeline.program_registry import ProgramOutput
from culsma.scientific_model import ModelRequest, ProviderProvenance
from culsma.scientific_model.material import (
    COMPONENT_BOUND_MATERIAL_RELATIONS, MATERIAL_CONTRACT_VERSION, MATERIAL_STATE_TRANSITION,
    AssociationTarget, AssociationTargetKind, ComponentSnapshot, MaterialEffectCoordinator,
    MaterialModelPayload, OperationSnapshot, OutputRoleSnapshot, QuantitySnapshot,
    StateTransitionDecision, validate_state_transition_decision,
)
from .author_transition import ResolvedExplicitMaterialTransition, build_author_state_transition_decision
from .result import MaterialEffectFailure
from .separation_fate import ResolvedFate, RuntimePartitionComponent, SeparationOperationContract


@dataclass(frozen=True)
class ResolvedComponentTransition:
    source_entry_id: str
    next_relation: str
    next_label: str | None
    provenance: ProviderProvenance | None
    next_association_target: AssociationTarget | None = None
    source: str = "provider"
    retire_quantity: bool = False
    replacement_quantity: QuantitySnapshot | None = None


@dataclass(frozen=True)
class MaterialTransitionResolver:
    coordinator: MaterialEffectCoordinator

    def resolve_component_transition(
        self, *, request_id: str, source_entry_id: str, snapshot: ComponentSnapshot,
        operation: OperationSnapshot, context: dict[str, object], target: AssociationTarget | None,
        author_decision: StateTransitionDecision | None = None,
    ) -> ResolvedComponentTransition | MaterialEffectFailure:
        payload = MaterialModelPayload(
            operation=operation, components=(snapshot,),
            context={**context, "association_target": {snapshot.entry_id: target}},
        )
        if author_decision is not None:
            validation = validate_state_transition_decision(payload, author_decision)
            if not validation.valid:
                issue = validation.issues[0]
                return MaterialEffectFailure(issue.code, issue.message)
        request = ModelRequest(
            request_id=request_id, capability=MATERIAL_STATE_TRANSITION,
            contract_version=MATERIAL_CONTRACT_VERSION, payload=payload,
        )
        result = self.coordinator.resolve(request, validated_author_decision=author_decision)
        failure = MaterialEffectFailure.from_coordination(result, capability=request.capability)
        if failure is not None:
            return failure
        if not isinstance(result.decision, StateTransitionDecision):
            return MaterialEffectFailure(
                "MAT_SCIENTIFIC_MODEL_REJECTED", "State-transition capability did not return StateTransitionDecision",
            )
        transition = result.decision.transitions[0]
        # 1.x providers can leave the destination target implicit.
        next_target = None if transition.next_relation == "free" else transition.next_association_target or target
        return ResolvedComponentTransition(
            source_entry_id=source_entry_id, next_relation=transition.next_relation.value,
            next_label=transition.next_label, provenance=result.provenance,
            next_association_target=next_target, source=result.source,
            retire_quantity=transition.retire_quantity, replacement_quantity=transition.replacement_quantity,
        )

    def resolve_movement_transition(
        self, *, request_id: str, snapshot: ComponentSnapshot, destination_id: str, count_quantity: bool,
    ) -> ResolvedComponentTransition | MaterialEffectFailure:
        relation = snapshot.relationship.relation
        target = snapshot.relationship.association_target if relation in COMPONENT_BOUND_MATERIAL_RELATIONS else None
        return self.resolve_component_transition(
            request_id=f"{request_id}:state_transition:{snapshot.entry_id}",
            source_entry_id=snapshot.entry_id, snapshot=snapshot,
            operation=OperationSnapshot(
                program_kind="material_move", effect_kind="move",
                output_roles=(OutputRoleSnapshot(destination_id, "destination"),),
            ),
            target=target or AssociationTarget(AssociationTargetKind.CONTAINER, destination_id),
            context={
                "cross_container": True,
                "release_declared": relation == "container_surface" and count_quantity,
                "binding_preserved": relation == "bead_bound",
                "membrane_preserved": relation == "membrane_bound",
                "cell_integrity_preserved": relation == "cell_bound",
                "field_preserved": False,
                "label_has_persistent_relation": False,
            },
        )

    def resolve_output_transition(
        self, *, request_id: str, state: dict[str, Any], component: RuntimePartitionComponent,
        snapshot: ComponentSnapshot, operation: SeparationOperationContract,
        output: ProgramOutput, output_id: str, fraction: float, fates: dict[str, ResolvedFate],
        authored: ResolvedExplicitMaterialTransition | None,
    ) -> ResolvedComponentTransition | MaterialEffectFailure:
        portion = replace(
            snapshot, entry_id=f"{snapshot.entry_id}@{output.part_id}",
            quantity=snapshot.quantity.scaled(fraction),
        )
        effect = (
            operation.effect_kind if operation.effect_kind != "separation_fate"
            and output == operation.outputs[0] else "separate"
        )
        role = "result_material" if effect == "disrupt" else output.semantic_role
        target = self.resolve_output_target(snapshot, output, output_id, fates)
        return self.resolve_component_transition(
            request_id=f"{request_id}:state_transition:{snapshot.entry_id}:{output.part_id}",
            source_entry_id=snapshot.entry_id, snapshot=portion, target=target,
            operation=OperationSnapshot(
                program_kind=operation.program_kind, effect_kind=effect,
                output_roles=(OutputRoleSnapshot(output.part_id, role),), program_args=operation.program_args,
            ),
            context=self.build_transition_context(
                state=state, component=component, snapshot=snapshot,
                operation=operation, output=output, fates=fates,
            ),
            author_decision=build_author_state_transition_decision(
                projected_entry_id=portion.entry_id, transition=authored, output_id=output_id,
            ) if authored is not None else None,
        )

    @staticmethod
    def build_transition_context(
        *, state: dict[str, Any], component: RuntimePartitionComponent, snapshot: ComponentSnapshot,
        operation: SeparationOperationContract, output: ProgramOutput, fates: dict[str, ResolvedFate],
    ) -> dict[str, object]:
        allocation = fates[component.entry_id].allocation
        role = output.semantic_role
        relation = snapshot.relationship.relation
        target = snapshot.relationship.association_target
        original = (
            fates.get(target.id)
            if target is not None and target.kind == AssociationTargetKind.COMPONENT_ENTRY else None
        )
        return {
            "allocation": allocation,
            "original_support": original.allocation if original is not None else None,
            "declared": operation.effect_kind == "disrupt",
            "release_declared": False,
            "disruption_target": operation.effect_kind == "disrupt",
            "target_remains_identifiable": component.attributes(state).get("target_remains_identifiable") is True,
            "precipitation_established": allocation.declared and role == "precipitate",
            "binding_established": allocation.declared and role == "bound",
            "field_retention_established": (
                operation.program_kind == "magnetic_program" and role == "bound" and allocation.magnetic_support
            ),
            "membrane_preserved": relation == "membrane_bound" and role == "retentate",
            "cell_integrity_preserved": relation == "cell_bound",
            "field_preserved": relation == "field_retained" and role == "bound",
            "surface_preserved": relation == "container_surface" and operation.preserves_surface(output.part_id),
        }

    @staticmethod
    def resolve_output_target(
        snapshot: ComponentSnapshot, output: ProgramOutput, output_id: str, fates: dict[str, ResolvedFate],
    ) -> AssociationTarget | None:
        if snapshot.relationship.relation in COMPONENT_BOUND_MATERIAL_RELATIONS:
            return snapshot.relationship.association_target
        allocation = fates[snapshot.entry_id].allocation
        if allocation.declared and output.semantic_role == "bound" and not allocation.magnetic_support:
            supports = [
                fate.allocation.entry_id for fate in fates.values()
                if fate.allocation.magnetic_support and fate.allocation.presence_by_role.get("bound") is True
            ]
            if len(supports) != 1:
                return None
            return AssociationTarget(AssociationTargetKind.COMPONENT_ENTRY, supports[0])
        return AssociationTarget(AssociationTargetKind.CONTAINER, output_id)
