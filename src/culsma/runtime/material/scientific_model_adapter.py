"""Public Runtime adapter for scientific-model material decisions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from culsma.pipeline.program_registry import ProgramOutput
from culsma.scientific_model import ProviderProvenance
from culsma.scientific_model.material import (
    AssociationTarget, AssociationTargetKind, ComponentSnapshot, MaterialEffectCoordinator,
    OutputRoleSnapshot, QuantitySnapshot, RelationshipSnapshot,
)

from .author_transition import ExplicitMaterialTransition, resolve_explicit_material_transitions
from .result import MaterialEffectFailure
from .separation_fate import (
    ContentPhysicalState, ResolvedFate, RuntimePartitionComponent, SeparationFateResolver, SeparationOperationContract,
)
from .state_transition import MaterialTransitionResolver, ResolvedComponentTransition
from .unknown_quantity import is_unknown


@dataclass(frozen=True)
class ResolvedOutput:
    output: ProgramOutput

    @property
    def part_id(self) -> str:
        return self.output.part_id

    @property
    def semantic_role(self) -> str:
        return self.output.semantic_role


@dataclass(frozen=True)
class ResolvedComponentOutput:
    output: ProgramOutput
    fraction: float
    next_relation: str | None
    next_label: str | None
    retire_quantity: bool
    replacement_quantity: QuantitySnapshot | None
    decision_source: str
    fate_provenance: ProviderProvenance | None
    transition_provenance: ProviderProvenance | None
    transition_source: str = "provider"
    next_association_target: AssociationTarget | None = None

    @classmethod
    def from_transition(
        cls, output: ProgramOutput, fraction: float, fate: ResolvedFate,
        transition: ResolvedComponentTransition | None,
    ) -> ResolvedComponentOutput:
        if transition is None:
            return cls(
                output=output, fraction=fraction, next_relation=None, next_label=None,
                retire_quantity=False, replacement_quantity=None, decision_source=fate.source,
                fate_provenance=fate.provenance, transition_provenance=None, transition_source="none",
            )
        return cls(
            output=output, fraction=fraction, decision_source=fate.source, fate_provenance=fate.provenance,
            next_relation=transition.next_relation, next_label=transition.next_label,
            next_association_target=transition.next_association_target,
            retire_quantity=transition.retire_quantity, replacement_quantity=transition.replacement_quantity,
            transition_provenance=transition.provenance, transition_source=transition.source,
        )

    @property
    def part_id(self) -> str:
        return self.output.part_id

    @property
    def semantic_role(self) -> str:
        return self.output.semantic_role


@dataclass(frozen=True)
class ResolvedComponentEffect:
    source_component_id: str
    source_amount: float | None
    source_relation: str
    source_accessibility: str
    source_preservation: str
    outputs: tuple[ResolvedComponentOutput, ...]
    source_content_ref: str | None = None

    @property
    def source_entry_id(self) -> str:
        return self.source_component_id


@dataclass(frozen=True)
class ResolvedMaterialEffect:
    operation_id: str
    program_kind: str
    outputs: tuple[ResolvedOutput, ...]
    component_effects: tuple[ResolvedComponentEffect, ...]


@dataclass(frozen=True)
class ResolvedMaterialTransition:
    operation_id: str
    effect_kind: str
    component_transitions: tuple[ResolvedComponentTransition, ...]


class ScientificModelMaterialAdapter:
    """Translate Runtime material records to and from the public model port."""

    def __init__(self, coordinator: MaterialEffectCoordinator) -> None:
        self.separation = SeparationFateResolver(coordinator)
        self.transition = MaterialTransitionResolver(coordinator)

    def resolve_separation(
        self,
        *,
        state: dict[str, Any],
        source: dict[str, Any],
        source_quantities: dict[str, Any],
        components: dict[str, RuntimePartitionComponent],
        operation_contract: SeparationOperationContract,
        request_id: str,
        source_id: str | None,
        output_ids_by_part: dict[str, str] | None = None,
        source_entries: list[dict[str, Any]] | None = None,
        explicit_transitions: tuple[ExplicitMaterialTransition, ...] = (),
    ) -> ResolvedMaterialEffect | MaterialEffectFailure:
        output_roles = tuple(
            OutputRoleSnapshot(
                part_id=output.part_id,
                semantic_role=output.semantic_role,
            )
            for output in operation_contract.outputs
        )
        bound_outputs = self.bind_program_outputs(
            output_roles,
            operation_contract,
        )
        if isinstance(bound_outputs, MaterialEffectFailure):
            return bound_outputs
        resolved_outputs = tuple(
            ResolvedOutput(output=output)
            for output in bound_outputs
        )

        snapshots = {
            key: self.build_component_snapshot(
                state=state, source=source, source_quantities=source_quantities,
                component=component, source_id=source_id,
            )
            for key, component in components.items()
        }
        fates = self.separation.resolve_allocations(
            state=state, components=components, snapshots=snapshots,
            operation=operation_contract, request_id=request_id,
        )
        if isinstance(fates, MaterialEffectFailure):
            return fates

        author_transition_resolution = resolve_explicit_material_transitions(
            transitions=explicit_transitions,
            source_id=source_id or "",
            source_entries=source_entries or (),
            output_bindings=resolved_outputs,
            fractions_by_component={key: fate.allocation.fractions for key, fate in fates.items()},
        )
        if author_transition_resolution.issues:
            issue = author_transition_resolution.issues[0]
            return MaterialEffectFailure(issue.code, issue.message)

        resolved_component_effects: list[ResolvedComponentEffect] = []
        for key, component in components.items():
            base_snapshot = snapshots[key]
            fate = fates[key]
            resolved_component_outputs = []
            for output, fraction in zip(bound_outputs, fate.allocation.fractions, strict=True):
                transition = None
                if fate.allocation.presence_by_role[output.semantic_role]:
                    transition = self.transition.resolve_output_transition(
                        request_id=request_id, state=state, component=component,
                        snapshot=base_snapshot, operation=operation_contract, output=output,
                        output_id=(output_ids_by_part or {}).get(output.part_id, output.part_id),
                        fraction=fraction, fates=fates,
                        authored=author_transition_resolution.transitions_by_output.get((key, output.part_id)),
                    )
                    if isinstance(transition, MaterialEffectFailure):
                        return transition
                resolved_component_outputs.append(
                    ResolvedComponentOutput.from_transition(output, fraction, fate, transition)
                )
            resolved_component_effects.append(
                ResolvedComponentEffect(
                    source_component_id=component.entry_id,
                    source_amount=component.amount,
                    source_relation=base_snapshot.relationship.relation,
                    source_accessibility=(
                        "accessible"
                        if base_snapshot.relationship.relation == "free"
                        else "immobilized"
                    ),
                    source_preservation=(
                        base_snapshot.relationship.preservation or "unspecified"
                    ),
                    outputs=tuple(resolved_component_outputs),
                    source_content_ref=base_snapshot.content_ref,
                )
            )
        return ResolvedMaterialEffect(
            operation_id=request_id,
            program_kind=operation_contract.program_kind,
            outputs=resolved_outputs,
            component_effects=tuple(resolved_component_effects),
        )

    # Preserve the public 1.x partition adapter entry point.
    resolve = resolve_separation

    @staticmethod
    def bind_program_outputs(
        outputs: tuple[OutputRoleSnapshot, ...],
        operation_contract: SeparationOperationContract,
    ) -> tuple[ProgramOutput, ...] | MaterialEffectFailure:
        expected = tuple(
            OutputRoleSnapshot(
                part_id=output.part_id,
                semantic_role=output.semantic_role,
            )
            for output in operation_contract.outputs
        )
        if outputs != expected:
            return MaterialEffectFailure(
                "MAT_PROGRAM_OUTPUT_CONTRACT_MISMATCH",
                (
                    f"Program '{operation_contract.program_kind}' output roles do not "
                    "match its declared ordered output enum"
                ),
            )
        return operation_contract.outputs

    def resolve_movement(
        self,
        *,
        state: dict[str, Any],
        source: dict[str, Any],
        entries: tuple[dict[str, Any], ...],
        request_id: str,
        source_id: str,
        destination_id: str,
    ) -> ResolvedMaterialTransition | MaterialEffectFailure:
        """Resolve Table 3 once for every positive entry in a physical move."""

        resolved: list[ResolvedComponentTransition] = []
        source_quantities = source.get("component_quantities")
        source_quantities = (
            source_quantities if isinstance(source_quantities, dict) else {}
        )
        for entry in entries:
            entry_id = str(entry.get("entry_id", ""))
            content_ref = str(entry.get("content_ref", ""))
            quantity = entry.get("quantity")
            component = RuntimePartitionComponent(
                component_id=entry_id,
                content_ref=content_ref,
                amount=entry.get("amount", 0.0),
                explicit_fate=None,
                physical_state=ContentPhysicalState(
                    association=str(entry.get("relation", "free")),
                    accessibility=(
                        "accessible"
                        if entry.get("relation", "free") == "free"
                        else "immobilized"
                    ),
                    preservation_state=str(entry.get("preservation") or "derived"),
                    source="component_entry",
                ),
                quantity=dict(quantity) if isinstance(quantity, dict) else None,
                associated_with=(
                    str(entry["associated_with"])
                    if isinstance(entry.get("associated_with"), str)
                    else None
                ),
                association_target_kind=(
                    str(entry["association_target_kind"])
                    if isinstance(entry.get("association_target_kind"), str)
                    else None
                ),
                preservation=(
                    str(entry["preservation"])
                    if isinstance(entry.get("preservation"), str)
                    else None
                ),
                label=str(entry["label"]) if isinstance(entry.get("label"), str) else None,
            )
            snapshot = self.build_component_snapshot(
                state=state,
                source=source,
                source_quantities=source_quantities,
                component=component,
                source_id=source_id,
            )
            transition = self.transition.resolve_movement_transition(
                request_id=request_id, snapshot=snapshot, destination_id=destination_id,
                count_quantity=isinstance(quantity, dict) and quantity.get("dimension") == "count",
            )
            if isinstance(transition, MaterialEffectFailure):
                return transition
            resolved.append(transition)
        return ResolvedMaterialTransition(
            operation_id=request_id,
            effect_kind="move",
            component_transitions=tuple(resolved),
        )

    def transition_records(
        self,
        transition: ResolvedMaterialTransition,
    ) -> dict[str, dict[str, Any]]:
        return {
            component.source_entry_id: {
                "next_relation": component.next_relation,
                "next_label": component.next_label,
                "next_association_target": (
                    {
                        "kind": component.next_association_target.kind.value,
                        "id": component.next_association_target.id,
                    }
                    if component.next_association_target is not None
                    else None
                ),
                "provenance": provider_provenance_record(component.provenance),
                "scientific_decision": component.provenance is not None,
            }
            for component in transition.component_transitions
        }

    def build_component_snapshot(
        self,
        *,
        state: dict[str, Any],
        source: dict[str, Any],
        source_quantities: dict[str, Any],
        component: RuntimePartitionComponent,
        source_id: str | None,
    ) -> ComponentSnapshot:
        content_ref = component.content_ref or component.entry_id
        registry = state.get("content_registry")
        content = (
            registry.get(content_ref) if isinstance(registry, dict) else None
        )
        content = content if isinstance(content, dict) else {}
        quantity = component.quantity
        if not isinstance(quantity, dict):
            quantity = source_quantities.get(content_ref)
        quantity = quantity if isinstance(quantity, dict) else {}
        relation = self.canonical_relation(component.physical_state.association)
        if relation == "unspecified":
            source_metadata = source.get("metadata")
            legacy_classes = (
                source_metadata.get("component_partition_classes")
                if isinstance(source_metadata, dict)
                else None
            )
            legacy_class = (
                legacy_classes.get(content_ref)
                if isinstance(legacy_classes, dict)
                else None
            )
            relation = "pellet" if legacy_class == "retained_fraction" else "free"
        return ComponentSnapshot(
            entry_id=component.entry_id,
            content_ref=content_ref,
            canonical_kind=str(content.get("content_kind", "")),
            canonical_type=str(content.get("content_type", "")),
            quantity=QuantitySnapshot(
                value=None if is_unknown(quantity) else float(quantity.get("value", component.amount)),
                unit=str(quantity.get("unit", "component_amount")),
                shares=quantity.get("shares", {}),
            ),
            relationship=RelationshipSnapshot(
                relation=relation,
                associated_with=(
                    component.associated_with or source_id
                    if relation != "free"
                    else None
                ),
                association_target=self.component_association_target(
                    component=component,
                    relation=relation,
                    source_id=source_id,
                ),
                preservation=(
                    component.preservation
                    or component.physical_state.preservation_state
                ),
                label=component.label,
            ),
        )

    def component_association_target(
        self,
        *,
        component: RuntimePartitionComponent,
        relation: str,
        source_id: str | None,
    ) -> AssociationTarget | None:
        """Convert the 1.x association projection to its typed model form."""

        if relation == "free":
            return None
        target_id = component.associated_with or source_id
        if not isinstance(target_id, str) or not target_id:
            return None
        raw_kind = component.association_target_kind
        if raw_kind is None:
            raw_kind = (
                AssociationTargetKind.COMPONENT_ENTRY.value
                if relation in {"bead_bound", "membrane_bound", "cell_bound"}
                else AssociationTargetKind.CONTAINER.value
            )
        try:
            kind = AssociationTargetKind(raw_kind)
        except ValueError:
            return None
        return AssociationTarget(kind=kind, id=target_id)

    def canonical_relation(self, relation: str) -> str:
        return {
            "bead": "bead_bound",
            "membrane": "membrane_bound",
            "cell": "cell_bound",
        }.get(relation, relation)


# 1.x compatibility name. The adapter now covers separation and movement.
ScientificModelPartitionAdapter = ScientificModelMaterialAdapter


def provider_provenance_record(
    provenance: ProviderProvenance | None,
) -> dict[str, Any] | None:
    if provenance is None:
        return None
    return {
        "provider_id": provenance.provider_id,
        "provider_version": provenance.provider_version,
        "model_id": provenance.model_id,
        "model_version": provenance.model_version,
        "configuration": dict(provenance.configuration),
    }
