"""Typed material snapshots and scientific decision proposals."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from types import MappingProxyType

from culsma.common.content_contracts import ContentClassification, parse_content_classification

from ..contracts import ProviderProvenance, freeze_mapping


MATERIAL_SEPARATION_FATE = "material.separation_fate"
MATERIAL_STATE_TRANSITION = "material.state_transition"
MATERIAL_CONTRACT_VERSION = "2.0"
MAGNETIC_OPERATIONS = frozenset({"magnetic", "magnetic_program"})


class MaterialRelation(StrEnum):
    FREE = "free"
    CONTAINER_SURFACE = "container_surface"
    PELLET = "pellet"
    PRECIPITATE = "precipitate"
    DISRUPTED = "disrupted"
    BEAD_BOUND = "bead_bound"
    MEMBRANE_BOUND = "membrane_bound"
    CELL_BOUND = "cell_bound"
    FIELD_RETAINED = "field_retained"
    UNRESOLVED = "unresolved"


AUTHOR_SETTABLE_MATERIAL_RELATIONS = frozenset(
    relation
    for relation in MaterialRelation
    if relation is not MaterialRelation.UNRESOLVED
)

COMPONENT_BOUND_MATERIAL_RELATIONS = frozenset(
    {
        MaterialRelation.BEAD_BOUND,
        MaterialRelation.MEMBRANE_BOUND,
        MaterialRelation.CELL_BOUND,
    }
)


class AssociationTargetKind(StrEnum):
    CONTAINER = "container"
    COMPONENT_ENTRY = "component_entry"


@dataclass(frozen=True)
class AssociationTarget:
    kind: AssociationTargetKind
    id: str


def empty_material_mapping() -> Mapping[str, object]:
    return MappingProxyType({})


@dataclass(frozen=True)
class OutputRoleSnapshot:
    part_id: str
    semantic_role: str


@dataclass(frozen=True)
class OperationSnapshot:
    program_kind: str
    effect_kind: str
    output_roles: tuple[OutputRoleSnapshot, ...]
    program_args: Mapping[str, object] = field(default_factory=empty_material_mapping)

    def __post_init__(self) -> None:
        object.__setattr__(self, "output_roles", tuple(self.output_roles))
        object.__setattr__(self, "program_args", freeze_mapping(self.program_args))


@dataclass(frozen=True)
class QuantitySnapshot:
    value: float | None
    unit: str
    shares: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        shares = dict(self.shares)
        if self.value is None:
            if self.unit != "mg" or not shares:
                raise ValueError("Unknown mass requires mg and nonempty origin shares")
            for origin, share in shares.items():
                if (
                    not isinstance(origin, str) or not origin
                    or isinstance(share, bool) or not isinstance(share, (int, float))
                    or not isfinite(share) or share <= 0
                ):
                    raise ValueError("Unknown mass shares must be positive finite fractions")
        elif shares:
            raise ValueError("Known quantities cannot carry unknown origin shares")
        object.__setattr__(self, "shares", MappingProxyType(shares))

    def scaled(self, fraction: float) -> QuantitySnapshot:
        """Project a quantity while preserving its known or symbolic basis."""
        if (
            isinstance(fraction, bool) or not isinstance(fraction, (int, float))
            or not isfinite(fraction) or not 0 <= fraction <= 1
        ):
            raise ValueError("Quantity fraction must be finite and between zero and one")
        if self.value is not None:
            return QuantitySnapshot(self.value * fraction, self.unit)
        if fraction == 0:
            return QuantitySnapshot(0.0, self.unit)
        return QuantitySnapshot(
            None, self.unit, {key: share * fraction for key, share in self.shares.items()}
        )


@dataclass(frozen=True)
class RelationshipSnapshot:
    relation: str
    associated_with: str | None = None
    association_target: AssociationTarget | None = None
    preservation: str | None = None
    label: str | None = None


@dataclass(frozen=True)
class ComponentSnapshot:
    entry_id: str
    content_ref: str
    canonical_kind: str
    canonical_type: str
    quantity: QuantitySnapshot
    relationship: RelationshipSnapshot

    @property
    def classification(self) -> ContentClassification | None:
        return parse_content_classification(self.canonical_kind, self.canonical_type)


@dataclass(frozen=True)
class SeparationAllocation:
    """One source entry's allocation, including actual presence after projection."""

    entry_id: str
    fractions: tuple[float, float]
    declared: bool
    magnetic_support: bool
    presence_by_role: Mapping[str, bool]

    def __post_init__(self) -> None:
        object.__setattr__(self, "fractions", tuple(self.fractions))
        object.__setattr__(self, "presence_by_role", MappingProxyType(dict(self.presence_by_role)))


@dataclass(frozen=True)
class MaterialModelPayload:
    operation: OperationSnapshot
    components: tuple[ComponentSnapshot, ...]
    context: Mapping[str, object] = field(default_factory=empty_material_mapping)

    def __post_init__(self) -> None:
        object.__setattr__(self, "components", tuple(self.components))
        object.__setattr__(self, "context", freeze_mapping(self.context))


@dataclass(frozen=True)
class ComponentFate:
    component_entry_id: str
    fractions: Mapping[str, float]

    def __post_init__(self) -> None:
        object.__setattr__(self, "fractions", MappingProxyType(dict(self.fractions)))


@dataclass(frozen=True)
class SeparationDecision:
    component_fates: tuple[ComponentFate, ...]
    decision_source: str
    provenance: ProviderProvenance | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "component_fates", tuple(self.component_fates))


@dataclass(frozen=True)
class RelationshipTransition:
    component_entry_id: str
    next_relation: MaterialRelation
    next_label: str | None = None
    next_association_target: AssociationTarget | None = None
    retire_quantity: bool = False
    replacement_quantity: QuantitySnapshot | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.next_relation, MaterialRelation):
            raise TypeError("next_relation must be a MaterialRelation")


@dataclass(frozen=True)
class StateTransitionDecision:
    transitions: tuple[RelationshipTransition, ...]
    decision_source: str
    provenance: ProviderProvenance | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "transitions", tuple(self.transitions))


MaterialDecision = SeparationDecision | StateTransitionDecision
