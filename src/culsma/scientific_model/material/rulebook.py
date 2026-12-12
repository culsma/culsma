"""Table 2 of the built-in material Rulebook and 1.x rule exports."""

from __future__ import annotations

from dataclasses import dataclass

from .classification import CalculationGroup
from .contracts import MAGNETIC_OPERATIONS, MaterialRelation
from .state_machine import (
    RelationshipTransitionMatch as RelationshipTransitionMatch,
    RulebookOutcome as RulebookOutcome,
    output_label as output_label,
    resolve_relationship_transition_rule as resolve_relationship_transition_rule,
    transition_output_label as transition_output_label,
)


@dataclass(frozen=True)
class SeparationFateMatch:
    rule_id: str
    ordered_fractions: tuple[float, float]


_CENTRIFUGE_OPERATIONS = frozenset({"centrifuge", "centrifuge_program"})
_FILTRATION_OPERATIONS = frozenset(
    {
        "filtration",
        "filtration_program",
        "centrifugal_filtration",
        "centrifugal_filtration_program",
    }
)
_PRECIPITATION_OPERATIONS = frozenset({"precipitation", "precipitation_program"})


def resolve_separation_fate_rule(
    *,
    program_kind: str,
    group: CalculationGroup,
    current_relation: str,
    filter_medium: bool = False,
    gel_bath: bool = False,
    free_phase_passes: bool = False,
    filter_retains: bool = False,
    is_magnetic_support: bool = False,
    surface_preserved: bool = False,
) -> SeparationFateMatch | None:
    """Resolve the first matching Table 2 row; `None` is UNRESOLVED."""

    if program_kind in _CENTRIFUGE_OPERATIONS:
        if current_relation == MaterialRelation.PELLET:
            return SeparationFateMatch("F_CEN_PRESERVE", (0.0, 1.0))
        if current_relation == MaterialRelation.PRECIPITATE:
            return SeparationFateMatch("F_CEN_PRESERVE_PRECIPITATE", (0.0, 1.0))
        if current_relation != MaterialRelation.FREE:
            return None
        if group is CalculationGroup.MOBILE_PHASE:
            return SeparationFateMatch("F_CEN_MOBILE", (1.0, 0.0))
        if group is CalculationGroup.SEDIMENTABLE_MATERIAL:
            return SeparationFateMatch("F_CEN_SEDIMENT", (0.0, 1.0))
        if group is CalculationGroup.CAPTURE_SUPPORT:
            return SeparationFateMatch("F_CEN_SUPPORT", (0.0, 1.0))
        if group is CalculationGroup.CONTEXT_DEPENDENT_TARGET:
            return SeparationFateMatch("F_CEN_TARGET", (1.0, 0.0))
        return None

    if program_kind in _FILTRATION_OPERATIONS:
        if (
            current_relation == MaterialRelation.CONTAINER_SURFACE
            and surface_preserved
        ):
            return SeparationFateMatch("F_FIL_SURFACE_PRESERVE", (0.0, 1.0))
        if filter_medium and current_relation == MaterialRelation.MEMBRANE_BOUND:
            return SeparationFateMatch("F_FIL_PRESERVE", (0.0, 1.0))
        if current_relation != MaterialRelation.FREE:
            return None
        if free_phase_passes:
            return SeparationFateMatch("F_FIL_FREE_PHASE", (1.0, 0.0))
        if (filter_medium or gel_bath) and group is CalculationGroup.MOBILE_PHASE:
            return SeparationFateMatch("F_FIL_MOBILE", (1.0, 0.0))
        if filter_medium and filter_retains and group in {
            CalculationGroup.SEDIMENTABLE_MATERIAL,
            CalculationGroup.CAPTURE_SUPPORT,
            CalculationGroup.CONTEXT_DEPENDENT_TARGET,
        }:
            return SeparationFateMatch("F_FIL_RETAIN", (0.0, 1.0))
        return None

    if program_kind in _PRECIPITATION_OPERATIONS:
        if current_relation == MaterialRelation.PRECIPITATE:
            return SeparationFateMatch("F_PRE_PRESERVE", (1.0, 0.0))
        if current_relation == MaterialRelation.FREE and group is CalculationGroup.MOBILE_PHASE:
            return SeparationFateMatch("F_PRE_MOBILE", (0.0, 1.0))
        return None

    if program_kind in MAGNETIC_OPERATIONS:
        if current_relation in {
            MaterialRelation.BEAD_BOUND,
            MaterialRelation.FIELD_RETAINED,
        }:
            return SeparationFateMatch("F_MAG_PRESERVE", (1.0, 0.0))
        if current_relation != MaterialRelation.FREE:
            return None
        if group in {
            CalculationGroup.MOBILE_PHASE,
            CalculationGroup.SEDIMENTABLE_MATERIAL,
        }:
            return SeparationFateMatch("F_MAG_MOBILE", (0.0, 1.0))
        if group is CalculationGroup.CAPTURE_SUPPORT and is_magnetic_support:
            return SeparationFateMatch("F_MAG_SUPPORT", (1.0, 0.0))
    return None
