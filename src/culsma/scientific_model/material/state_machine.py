"""Table 3. Ordered material relationship transitions for a single output."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from enum import StrEnum

from .classification import CalculationGroup, classify_component
from .contracts import (
    COMPONENT_BOUND_MATERIAL_RELATIONS, MAGNETIC_OPERATIONS,
    AssociationTarget, AssociationTargetKind, ComponentSnapshot, MaterialModelPayload,
    MaterialRelation, RelationshipTransition, SeparationAllocation,
)


class RulebookOutcome(StrEnum):
    RESOLVED = "RESOLVED"
    UNRESOLVED = "UNRESOLVED"
    KEEP_SEPARATE = "KEEP_SEPARATE"
    REJECT = "REJECT"


@dataclass(frozen=True)
class RelationshipTransitionMatch:
    rule_id: str
    next_relation: MaterialRelation
    next_label: str | None
    retire_quantity: bool = False
    outcome: RulebookOutcome = RulebookOutcome.RESOLVED


def output_label(output_role: str) -> str:
    return output_role if output_role.endswith("_output") else f"{output_role}_output"


def transition_output_label(effect_kind: str, output_role: str) -> str | None:
    return None if effect_kind == "move" else output_label(output_role)


def context_predicate(
    context: Mapping[str, object],
    name: str,
    component_entry_id: str,
    *,
    default: bool = False,
) -> bool:
    value = context.get(name, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, Mapping):
        component_value = value.get(component_entry_id, default)
        return component_value if isinstance(component_value, bool) else default
    return default


def context_association_target(
    context: Mapping[str, object],
    component_entry_id: str,
) -> AssociationTarget | None:
    value = context.get("association_target")
    if (
        isinstance(value, Mapping)
        and not {"kind", "id"}.issubset(value)
    ):
        value = value.get(component_entry_id)
    if isinstance(value, AssociationTarget):
        return value
    if not isinstance(value, Mapping):
        return None
    raw_kind = value.get("kind")
    raw_id = value.get("id")
    try:
        kind = AssociationTargetKind(str(raw_kind))
    except ValueError:
        return None
    if not isinstance(raw_id, str) or not raw_id:
        return None
    return AssociationTarget(kind=kind, id=raw_id)


@dataclass(frozen=True)
class TransitionConditions:
    """Closed set of per-entry flags supported by the 1.x model port."""

    declared: bool = False
    cross_container: bool = False
    release_declared: bool = False
    disruption_target: bool = False
    target_remains_identifiable: bool = False
    precipitation_established: bool = False
    binding_established: bool = False
    field_retention_established: bool = False
    binding_preserved: bool = False
    membrane_preserved: bool = False
    cell_integrity_preserved: bool = False
    field_preserved: bool = False
    surface_preserved: bool = False
    label_has_persistent_relation: bool = True

    @classmethod
    def from_context(cls, context: Mapping[str, object], entry_id: str) -> TransitionConditions:
        return cls(**{
            field.name: context_predicate(context, field.name, entry_id, default=field.default)
            for field in fields(cls)
        })


@dataclass(frozen=True)
class TransitionEvent:
    group: CalculationGroup
    current_relation: MaterialRelation
    effect_kind: str
    output_role: str
    program_kind: str
    conditions: TransitionConditions
    quantity_is_intact_cell_count: bool = False
    allocation: SeparationAllocation | None = None
    original_support: SeparationAllocation | None = None

    def matches_magnetic_release(self) -> bool:
        support = self.original_support
        return (
            self.program_kind in MAGNETIC_OPERATIONS
            and self.allocation is not None
            and self.allocation.declared is True
            and self.allocation.presence_by_role.get(self.output_role) is True
            and support is not None
            and support.declared is True
            and support.magnetic_support is True
            and support.presence_by_role.get("bound") is True
            and support.presence_by_role.get(self.output_role) is False
        )

    def matches_binding_preservation(self) -> bool:
        if self.effect_kind == "move":
            return self.conditions.binding_preserved
        return (
            self.original_support is not None
            and self.original_support.presence_by_role.get(self.output_role) is True
        )


@dataclass(frozen=True)
class TransitionRule:
    rule_id: str
    sources: tuple[MaterialRelation, ...]
    effects: tuple[str, ...]
    output: str | None
    target: MaterialRelation | None
    guard: Callable[[TransitionEvent], bool] | None = None
    label_output: bool = False
    label: str | None = None
    retire_cell_count: bool = False

    def matches(self, event: TransitionEvent) -> bool:
        return (
            event.current_relation in self.sources
            and event.effect_kind in self.effects
            and (self.output is None or self.output == event.output_role)
            and (self.guard is None or self.guard(event))
        )


# Table order is precedence. Specific creation rules precede the free-output default.
R = MaterialRelation
G = CalculationGroup
MOVE_OR_SEPARATE = ("move", "separate")
RULES = (
    TransitionRule("T_RESUSPEND", (R.PELLET,), ("resuspend",), "destination", R.FREE,
                   lambda e: e.conditions.declared),
    TransitionRule("T_DISSOLVE", (R.PRECIPITATE,), ("dissolve",), "destination", R.FREE,
                   lambda e: e.conditions.declared),
    TransitionRule("T_ELUTE", (R.BEAD_BOUND,), ("elute",), "destination", R.FREE,
                   lambda e: e.conditions.declared),
    TransitionRule("T_DISRUPT_TARGET", (R.FREE, R.CONTAINER_SURFACE, R.CELL_BOUND),
                   ("disrupt",), "result_material", R.DISRUPTED,
                   lambda e: e.group is G.SEDIMENTABLE_MATERIAL and e.conditions.disruption_target,
                   label="lysate_material", retire_cell_count=True),
    TransitionRule("T_DISRUPT_MOBILE", (R.FREE,), ("disrupt",), "result_material", R.FREE,
                   lambda e: e.group is G.MOBILE_PHASE and e.conditions.declared, label="lysate_material"),
    TransitionRule("T_DISRUPT_FREE_TARGET", (R.FREE,), ("disrupt",), "result_material", R.FREE,
                   lambda e: e.group is G.CONTEXT_DEPENDENT_TARGET and e.conditions.target_remains_identifiable,
                   label="lysate_material"),
    TransitionRule("T_SURFACE_STAY", (R.CONTAINER_SURFACE,), ("add_only",), "same_container",
                   R.CONTAINER_SURFACE, lambda e: not e.conditions.cross_container),
    TransitionRule("T_FREE_MOVE", (R.FREE,), ("move",), "destination", R.FREE,
                   lambda e: e.conditions.cross_container),
    TransitionRule("T_SURFACE_RELEASE", (R.CONTAINER_SURFACE,), ("move", "release_move"),
                   "destination", R.FREE, lambda e: e.group is G.SEDIMENTABLE_MATERIAL
                   and e.conditions.cross_container and e.conditions.release_declared),
    TransitionRule("T_PRESERVE_CONTAINER_SURFACE", (R.CONTAINER_SURFACE,), ("separate",),
                   "retentate", R.CONTAINER_SURFACE, lambda e: e.conditions.surface_preserved, label_output=True),
    TransitionRule("T_CREATE_PELLET", (R.FREE,), ("separate",), "pellet", R.PELLET,
                   lambda e: e.group in {G.SEDIMENTABLE_MATERIAL, G.CAPTURE_SUPPORT}, label_output=True),
    TransitionRule("T_CREATE_PRECIPITATE", (R.FREE,), ("separate",), "precipitate", R.PRECIPITATE,
                   lambda e: e.group in {G.SEDIMENTABLE_MATERIAL, G.CONTEXT_DEPENDENT_TARGET}
                   and e.conditions.precipitation_established, label_output=True),
    TransitionRule("T_CREATE_BEAD_BINDING", (R.FREE,), ("separate",), "bound", R.BEAD_BOUND,
                   lambda e: e.group is G.CONTEXT_DEPENDENT_TARGET and e.conditions.binding_established,
                   label_output=True),
    TransitionRule("T_CREATE_FIELD_RETENTION", (R.FREE,), ("separate",), "bound", R.FIELD_RETAINED,
                   lambda e: e.group is G.CAPTURE_SUPPORT and e.conditions.field_retention_established,
                   label_output=True),
    TransitionRule("T_MAGNETIC_RELEASE", (R.BEAD_BOUND,), ("separate",), "flowthrough", R.FREE,
                   TransitionEvent.matches_magnetic_release),
    TransitionRule("T_FREE_OUTPUT", (R.FREE,), ("separate",), None, R.FREE, label_output=True),
    TransitionRule("T_PRESERVE_PELLET", (R.PELLET,), MOVE_OR_SEPARATE, None, R.PELLET,
                   lambda e: not e.conditions.release_declared, label_output=True),
    TransitionRule("T_PRESERVE_PRECIPITATE", (R.PRECIPITATE,), MOVE_OR_SEPARATE, None, R.PRECIPITATE,
                   lambda e: not e.conditions.release_declared, label_output=True),
    TransitionRule("T_PRESERVE_DISRUPTED", (R.DISRUPTED,), ("move",), "destination", R.DISRUPTED),
    TransitionRule("T_PRESERVE_BEAD_BOUND", (R.BEAD_BOUND,), MOVE_OR_SEPARATE, None, R.BEAD_BOUND,
                   TransitionEvent.matches_binding_preservation, label_output=True),
    TransitionRule("T_PRESERVE_MEMBRANE_BOUND", (R.MEMBRANE_BOUND,), MOVE_OR_SEPARATE, None, R.MEMBRANE_BOUND,
                   lambda e: e.conditions.membrane_preserved, label_output=True),
    TransitionRule("T_PRESERVE_CELL_BOUND", (R.CELL_BOUND,), MOVE_OR_SEPARATE, None, R.CELL_BOUND,
                   lambda e: e.conditions.cell_integrity_preserved, label_output=True),
    TransitionRule("T_PRESERVE_FIELD", (R.FIELD_RETAINED,), MOVE_OR_SEPARATE, "bound", R.FIELD_RETAINED,
                   lambda e: e.conditions.field_preserved, label="bound_output"),
    TransitionRule("T_FIELD_RELEASE", (R.FIELD_RETAINED,), ("move",), "destination", R.FREE,
                   lambda e: not e.conditions.field_preserved),
    TransitionRule("T_EXPIRE_LABEL", tuple(r for r in R if r != R.UNRESOLVED),
                   ("mix", "cross_container_move", "new_separation"), None, None,
                   lambda e: not e.conditions.label_has_persistent_relation),
)


class MaterialStateMachine:
    """Resolve a single component portion. Never mutate the runtime material ledger."""

    @staticmethod
    def resolve_dispersion(
        relation: str | None, dispersion: str | None, *, mixed: bool,
    ) -> RelationshipTransitionMatch | None:
        """Local invalidation events for live, affected cell entries (no provider request)."""
        if relation == MaterialRelation.PELLET and dispersion == "pellet":
            return RelationshipTransitionMatch("R_DISTURB", MaterialRelation.FREE, None)
        if mixed and relation == MaterialRelation.FREE and dispersion == "unconfirmed":
            return RelationshipTransitionMatch("R_CONFIRM_DISPERSION", MaterialRelation.FREE, None)
        return None

    @staticmethod
    def match_rule(event: TransitionEvent) -> RelationshipTransitionMatch | None:
        for rule in RULES:
            if rule.matches(event):
                return RelationshipTransitionMatch(
                    rule.rule_id,
                    rule.target or event.current_relation,
                    transition_output_label(event.effect_kind, event.output_role)
                    if rule.label_output else rule.label,
                    retire_quantity=rule.retire_cell_count and event.quantity_is_intact_cell_count,
                )
        return None

    @classmethod
    def resolve_transition(
        cls, component: ComponentSnapshot, payload: MaterialModelPayload,
    ) -> RelationshipTransition | None:
        operation = payload.operation
        if len(operation.output_roles) != 1:
            return None
        output = operation.output_roles[0]
        try:
            current = MaterialRelation(component.relationship.relation)
        except ValueError:
            return None
        allocation = payload.context.get("allocation")
        support = payload.context.get("original_support")
        original = component.relationship.association_target
        if (
            not isinstance(support, SeparationAllocation) or original is None
            or original.kind != AssociationTargetKind.COMPONENT_ENTRY or support.entry_id != original.id
        ):
            support = None
        event = TransitionEvent(
            group=classify_component(component).group,
            current_relation=current,
            effect_kind=operation.effect_kind,
            output_role=output.semantic_role,
            program_kind=operation.program_kind,
            conditions=TransitionConditions.from_context(payload.context, component.entry_id),
            quantity_is_intact_cell_count=component.quantity.unit == "cells",
            allocation=allocation if isinstance(allocation, SeparationAllocation) else None,
            original_support=support,
        )
        match = cls.match_rule(event)
        if match is None:
            return None
        target = cls.resolve_association_target(
            payload.context, component, match.next_relation, output_part_id=output.part_id,
        )
        if match.next_relation != R.FREE and target is None:
            return None
        return RelationshipTransition(
            component_entry_id=component.entry_id,
            next_relation=match.next_relation,
            next_label=match.next_label,
            next_association_target=target,
            retire_quantity=match.retire_quantity,
        )

    @staticmethod
    def resolve_association_target(
        context: Mapping[str, object],
        component: ComponentSnapshot,
        next_relation: str,
        *,
        output_part_id: str | None = None,
    ) -> AssociationTarget | None:
        if next_relation == "free":
            return None
        contextual = context_association_target(context, component.entry_id)
        if contextual is not None:
            return contextual
        current = component.relationship.association_target
        if current is not None and component.relationship.relation == next_relation:
            return current
        associated_with = component.relationship.associated_with
        if not isinstance(associated_with, str) or not associated_with:
            if (
                next_relation not in COMPONENT_BOUND_MATERIAL_RELATIONS
                and isinstance(output_part_id, str)
                and output_part_id
            ):
                return AssociationTarget(
                    kind=AssociationTargetKind.CONTAINER,
                    id=output_part_id,
                )
            return None
        target_kind = (
            AssociationTargetKind.COMPONENT_ENTRY
            if next_relation in COMPONENT_BOUND_MATERIAL_RELATIONS
            else AssociationTargetKind.CONTAINER
        )
        return AssociationTarget(kind=target_kind, id=associated_with)


def resolve_relationship_transition_rule(
    *, group: CalculationGroup, current_relation: str, effect_kind: str, output_role: str,
    quantity_is_intact_cell_count: bool = False, program_kind: str = "",
    allocation: SeparationAllocation | None = None, original_support: SeparationAllocation | None = None,
    **context: bool,
) -> RelationshipTransitionMatch | None:
    """Keep the 1.x keyword interface for callers evaluating an individual rule."""
    try:
        relation = MaterialRelation(current_relation)
    except ValueError:
        return None
    return MaterialStateMachine.match_rule(TransitionEvent(
        group, relation, effect_kind, output_role, program_kind, TransitionConditions(**context),
        quantity_is_intact_cell_count, allocation, original_support,
    ))
