"""Cell-suspension material relationships and count-to-volume resolution."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any

from culsma.common.diagnostics import Diagnostic
from culsma.pipeline.plan_nodes import PlanStep
from culsma.scientific_model.material import MaterialStateMachine
from culsma.runtime.material.args import arg_string
from culsma.runtime.material.diagnostics import diagnostic_result
from culsma.runtime.material.component_entries import (
    append_free_component_quantity,
    component_entry_has_quantity,
    container_component_entries,
    project_component_entries,
    transition_entry_for_move,
)
from culsma.runtime.material.ledger import check_capacity_guard, ensure_container, refresh_container_aggregates
from culsma.runtime.material.refs import resolve_or_create_container_ref
from culsma.runtime.material.result import MaterialUpdateResult
from culsma.runtime.material.units import VOLUME_TO_UL


DEFAULT_CELL_SUSPENSION_CONCENTRATION_CELLS_PER_UL = 1000.0
IMPLICIT_CELL_CARRIER_PREFIX = "__implicit_cell_carrier__::"

_CELL_MATERIAL_STATE_ALIASES = {
    "suspended": "suspension",
    "adherent_monolayer": "adherent",
    "container_surface": "adherent",
    "surface_bound": "adherent",
    "surface_associated": "adherent",
    "immobilized": "adherent",
    "pelleted": "pellet",
    "washed_pellet": "pellet",
    "precipitated": "precipitate",
}

_ENTRY_RELATION_CELL_MATERIAL_STATE = {
    "free": "suspension",
    "container_surface": "adherent",
    "pellet": "pellet",
    "precipitate": "precipitate",
    "disrupted": "lysate",
    "field_retained": "retained",
}


@dataclass(frozen=True)
class CellSuspensionPolicy:
    """Runtime assumptions used only when a cell count has no explicit carrier."""

    default_concentration_cells_per_uL: float = DEFAULT_CELL_SUSPENSION_CONCENTRATION_CELLS_PER_UL
    allow_implicit_carrier: bool = True
    unspecified_state: str = "suspension"


@dataclass(frozen=True)
class CountAliquotResolution:
    requested_cells: float
    available_cells: float
    component_ratio: float
    carrier_volume_uL: float
    resolved_transfer_volume_uL: float
    moved_bulk_volume_uL: float
    moved_bulk_mass_mg: float
    concentration_cells_per_uL: float | None
    concentration_source: str
    policy_id: str


def cell_suspension_policy(state: dict[str, Any]) -> CellSuspensionPolicy:
    raw_policy = state.get("material_policy")
    raw = raw_policy.get("cell_suspension") if isinstance(raw_policy, dict) else None
    if not isinstance(raw, dict):
        return CellSuspensionPolicy()
    concentration = raw.get(
        "default_concentration_cells_per_uL",
        DEFAULT_CELL_SUSPENSION_CONCENTRATION_CELLS_PER_UL,
    )
    try:
        parsed_concentration = float(concentration)
    except (TypeError, ValueError):
        parsed_concentration = float("nan")
    allow_implicit = raw.get("allow_implicit_carrier", True)
    unspecified_state = raw.get("unspecified_state", "suspension")
    return CellSuspensionPolicy(
        default_concentration_cells_per_uL=parsed_concentration,
        allow_implicit_carrier=bool(allow_implicit),
        unspecified_state=str(unspecified_state),
    )


def apply_finalize_container_contents(step: PlanStep, state: dict[str, Any]) -> MaterialUpdateResult:
    container_name = arg_string(step.args.get("container"))
    if container_name is None:
        return diagnostic_result(
            step,
            state,
            "MAT_CONTAINER_NOT_FOUND",
            "FinalizeContainerContents requires a container",
        )
    container_id = resolve_or_create_container_ref(state, container_name)
    container = ensure_container(state, container_id)
    policy = cell_suspension_policy(state)
    count_ids = _count_component_ids(container)
    if not count_ids:
        refresh_cell_suspension_relationship(state, container_id)
        return MaterialUpdateResult(
            material_state=state,
            diagnostics=[],
            delta={"op": "FinalizeContainerContents", "container": container_id, "relationships": []},
        )

    material_state, material_state_source = _inferred_cell_state_details(
        state, count_ids, policy.unspecified_state
    )
    carrier_ids = _carrier_component_ids(state, container)
    implicit_volume_uL = 0.0
    diagnostics: list[Diagnostic] = []
    if material_state == "suspension" and not carrier_ids:
        if policy.allow_implicit_carrier and (
            not isfinite(policy.default_concentration_cells_per_uL)
            or policy.default_concentration_cells_per_uL <= 0
        ):
            return diagnostic_result(
                step,
                state,
                "MAT_INVALID_CELL_SUSPENSION_CONCENTRATION",
                "Default cell-suspension concentration must be greater than zero",
            )
        if policy.allow_implicit_carrier:
            implicit_volume_uL = _total_count_cells(container) / policy.default_concentration_cells_per_uL
            cap_diag = check_capacity_guard(
                step=step,
                state=state,
                container_id=container_id,
                added_uL=implicit_volume_uL,
            )
            if cap_diag is not None:
                return diagnostic_result(
                    step,
                    state,
                    "MAT_IMPLICIT_CARRIER_OVERFLOW",
                    f"Implicit cell carrier would exceed capacity of container '{container_id}'",
                )
            carrier_id = _add_implicit_carrier(state, container_id, container, implicit_volume_uL)
            carrier_ids = [carrier_id]
            diagnostics.append(
                Diagnostic(
                    code="ASSUMED_CELL_SUSPENSION_CONCENTRATION",
                    message=(
                        f"Assumed {policy.default_concentration_cells_per_uL:g} cells/uL for "
                        f"count-only cellular content in '{container_id}'"
                    ),
                    span=step.span,
                    severity="warning",
                    node_id=step.step_id,
                )
            )

    relationship = refresh_cell_suspension_relationship(
        state,
        container_id,
        forced_state=material_state,
        concentration_source="default" if implicit_volume_uL > 0 else "derived",
        material_state_source=material_state_source,
    )
    return MaterialUpdateResult(
        material_state=state,
        diagnostics=diagnostics,
        delta={
            "op": "FinalizeContainerContents",
            "container": container_id,
            "implicit_carrier_volume_uL": implicit_volume_uL,
            "relationships": [relationship] if relationship is not None else [],
        },
    )


def refresh_cell_suspension_relationship(
    state: dict[str, Any],
    container_id: str,
    *,
    forced_state: str | None = None,
    concentration_source: str | None = None,
    material_state_source: str | None = None,
) -> dict[str, Any] | None:
    """Rebuild the derived relationship without inventing any new material."""

    containers = state.get("containers")
    container = containers.get(container_id) if isinstance(containers, dict) else None
    if not isinstance(container, dict):
        return None
    return refresh_cell_suspension_relationship_record(
        state,
        container,
        forced_state=forced_state,
        concentration_source=concentration_source,
        material_state_source=material_state_source,
    )


def refresh_cell_suspension_relationship_record(
    state: dict[str, Any],
    container: dict[str, Any],
    *,
    forced_state: str | None = None,
    concentration_source: str | None = None,
    material_state_source: str | None = None,
) -> dict[str, Any] | None:
    """Rebuild the derived relationship on a container or tracked contents part."""

    existing = cell_suspension_relationship(container)
    count_ids = _count_component_ids(container)
    relationships = container.setdefault("material_relationships", [])
    if not isinstance(relationships, list):
        container["material_relationships"] = []
        relationships = container["material_relationships"]
    relationships[:] = [
        relationship
        for relationship in relationships
        if not (isinstance(relationship, dict) and relationship.get("subtype") == "cell_suspension")
    ]
    if not count_ids or _total_count_cells(container) <= 0:
        return None

    carrier_ids = _carrier_component_ids(state, container)
    policy = cell_suspension_policy(state)
    material_state = normalize_cell_material_state(forced_state)
    state_source = material_state_source
    if material_state is not None and state_source is None:
        state_source = "runtime_transition"
    if material_state is None and isinstance(existing, dict):
        previous_state = existing.get("material_state")
        if isinstance(previous_state, str):
            material_state = previous_state
            previous_state_source = existing.get("material_state_source")
            if isinstance(previous_state_source, str):
                state_source = previous_state_source
    if material_state is None:
        material_state, state_source = _inferred_cell_state_details(
            state, count_ids, policy.unspecified_state
        )
    entry_material_state = component_entry_cell_material_state(container, count_ids)
    if entry_material_state is not None and entry_material_state != material_state:
        material_state = entry_material_state
        state_source = "component_entries"
    elif entry_material_state is not None and state_source is None:
        material_state = entry_material_state
        state_source = "component_entries"
    relationships = container.setdefault("material_relationships", [])
    if not isinstance(relationships, list):
        container["material_relationships"] = []
        relationships = container["material_relationships"]
    carrier_volume_uL = _carrier_volume_from_ids(container, carrier_ids)
    transferable = material_state == "suspension" and carrier_volume_uL > 0
    concentration = _total_count_cells(container) / carrier_volume_uL if transferable else None
    source = concentration_source
    if source is None and isinstance(existing, dict):
        previous_concentration = existing.get("concentration")
        previous_source = (
            previous_concentration.get("source") if isinstance(previous_concentration, dict) else None
        )
        previous_value = (
            previous_concentration.get("value") if isinstance(previous_concentration, dict) else None
        )
        if (
            isinstance(previous_source, str)
            and isinstance(previous_value, (int, float))
            and isinstance(concentration, (int, float))
            and abs(float(previous_value) - float(concentration)) <= 1e-12
        ):
            source = previous_source
    if source is None:
        source = "derived"
    assumption_policy_ids = (
        ["default_cell_suspension_concentration"]
        if any(carrier_id.startswith(IMPLICIT_CELL_CARRIER_PREFIX) for carrier_id in carrier_ids)
        else []
    )
    transferability = "non_homogeneous"
    if transferable:
        transferability = "homogeneous_aliquot"
    elif supports_proportional_count_aliquot(container):
        transferability = "proportional_aliquot"
    relationship = {
        "kind": "dispersion",
        "subtype": "cell_suspension",
        "dispersed_component_ids": count_ids,
        "carrier_component_ids": carrier_ids,
        "carrier_volume_uL": carrier_volume_uL,
        "material_state": material_state,
        "material_state_source": state_source or "runtime_transition",
        "transferability": transferability,
        "assumption_policy_ids": assumption_policy_ids,
        "concentration": {
            "value": concentration,
            "unit": "cells_per_uL",
            "source": source,
            "policy_id": (
                "default_cell_suspension_concentration" if source == "default" else "explicit_carrier_volume"
            ),
        },
    }
    # project_scientific_relationships places model associations after the other
    # relationships. Keep the same order when the dispersion view refreshes last.
    position = next((
        i for i, item in enumerate(relationships)
        if isinstance(item, dict) and item.get("subtype") == "scientific_model_relation"
    ), len(relationships))
    relationships.insert(position, relationship)
    return relationship


def supports_proportional_count_aliquot(container: dict[str, Any]) -> bool:
    """Allow modeled cell portions whose live cells are free or pelleted."""
    entries = [
        entry for entry in container_component_entries(container)
        if isinstance(entry.get("quantity"), dict)
        and entry["quantity"].get("unit") == "cells"
        and component_entry_has_quantity(entry)
    ]
    return bool(entries) and all(entry.get("relation") in {"free", "pellet"} for entry in entries)


def recorded_liquid_volume_uL(container: dict[str, Any]) -> float:
    """Sum recorded volume quantities, including retained liquid reagent stocks."""
    return sum(
        float(quantity["value"]) * VOLUME_TO_UL[quantity["unit"]]
        for quantity in container.get("component_quantities", {}).values()
        if isinstance(quantity, dict) and quantity.get("dimension") == "volume"
        and quantity.get("unit") in VOLUME_TO_UL
    )


def resolve_count_aliquot(
    *,
    step: PlanStep,
    state: dict[str, Any],
    container: dict[str, Any],
    source_id: str,
    requested_cells: float,
    relationship: dict[str, Any] | None,
) -> CountAliquotResolution | MaterialUpdateResult:
    """Resolve a cell-count request into component ratio and transferred liquid volume."""

    if requested_cells < 0 or not requested_cells.is_integer():
        return diagnostic_result(
            step,
            state,
            "MAT_CELL_COUNT_VALUE_INVALID",
            "Transferred cell count must be a non-negative integer",
        )
    if requested_cells == 0:
        concentration_record = relationship.get("concentration") if isinstance(relationship, dict) else None
        return CountAliquotResolution(
            requested_cells=0.0,
            available_cells=_total_count_cells(container),
            component_ratio=0.0,
            carrier_volume_uL=0.0,
            resolved_transfer_volume_uL=0.0,
            moved_bulk_volume_uL=0.0,
            moved_bulk_mass_mg=0.0,
            concentration_cells_per_uL=float(
                concentration_record.get("value", 0.0)
                if isinstance(concentration_record, dict)
                and isinstance(concentration_record.get("value"), (int, float))
                else 0.0
            ),
            concentration_source=str(
                concentration_record.get("source", "derived")
                if isinstance(concentration_record, dict)
                else "derived"
            ),
            policy_id=str(
                concentration_record.get("policy_id", "explicit_carrier_volume")
                if isinstance(concentration_record, dict)
                else "explicit_carrier_volume"
            ),
        )
    count_ids = _count_component_ids(container)
    if len(count_ids) != 1:
        return diagnostic_result(
            step,
            state,
            "MAT_COUNT_TRANSFER_AMBIGUOUS",
            f"Count transfer from '{source_id}' requires exactly one cellular count component",
        )
    available_cells = _total_count_cells(container)
    if available_cells + 1e-12 < requested_cells:
        return diagnostic_result(
            step,
            state,
            "MAT_INSUFFICIENT_COUNT",
            f"Insufficient source cell count in '{source_id}'",
        )
    homogeneous = isinstance(relationship, dict) and relationship.get("transferability") == "homogeneous_aliquot"
    if not homogeneous and not supports_proportional_count_aliquot(container):
        return diagnostic_result(
            step,
            state,
            "MAT_COUNT_TRANSFER_SOURCE_NOT_SUSPENSION",
            f"Cell relationships in '{source_id}' do not support proportional count aliquoting",
        )
    relationship = relationship or {}
    raw_carrier_ids = relationship.get("carrier_component_ids")
    carrier_ids = [item for item in raw_carrier_ids if isinstance(item, str)] if isinstance(raw_carrier_ids, list) else []
    carrier_volume_uL = _carrier_volume_from_ids(container, carrier_ids)
    if homogeneous and carrier_volume_uL <= 0:
        return diagnostic_result(
            step,
            state,
            "MAT_COUNT_TRANSFER_SOURCE_NOT_SUSPENSION",
            f"Cell suspension in '{source_id}' has no transferable carrier volume",
        )
    ratio = 0.0 if available_cells == 0 else requested_cells / available_cells
    concentration = available_cells / carrier_volume_uL if homogeneous else None
    concentration_record = relationship.get("concentration")
    concentration_source = (
        concentration_record.get("source") if isinstance(concentration_record, dict) else "derived"
    )
    policy_id = (
        concentration_record.get("policy_id")
        if isinstance(concentration_record, dict)
        else "explicit_carrier_volume"
    )
    resolved_volume_uL = recorded_liquid_volume_uL(container) * ratio
    if not homogeneous:
        concentration_source = "modeled"
        policy_id = "proportional_cell_count"
    return CountAliquotResolution(
        requested_cells=requested_cells,
        available_cells=available_cells,
        component_ratio=ratio,
        carrier_volume_uL=carrier_volume_uL,
        resolved_transfer_volume_uL=resolved_volume_uL,
        moved_bulk_volume_uL=float(container.get("volume_uL", 0.0)) * ratio,
        moved_bulk_mass_mg=float(container.get("mass_mg", 0.0)) * ratio,
        concentration_cells_per_uL=concentration,
        concentration_source=str(concentration_source),
        policy_id=str(policy_id),
    )


def cell_suspension_relationship(container: Any) -> dict[str, Any] | None:
    if not isinstance(container, dict):
        return None
    relationships = container.get("material_relationships")
    if not isinstance(relationships, list):
        return None
    for relationship in relationships:
        if isinstance(relationship, dict) and relationship.get("subtype") == "cell_suspension":
            return relationship
    return None


def count_component_ids(container: Any) -> list[str]:
    return _count_component_ids(container) if isinstance(container, dict) else []


def total_count_cells(container: Any) -> float:
    return _total_count_cells(container) if isinstance(container, dict) else 0.0


def _count_component_ids(container: dict[str, Any]) -> list[str]:
    quantities = container.get("component_quantities")
    if not isinstance(quantities, dict):
        return []
    return sorted(
        content_id
        for content_id, quantity in quantities.items()
        if isinstance(content_id, str)
        and isinstance(quantity, dict)
        and quantity.get("dimension") == "count"
        and quantity.get("unit") == "cells"
        and float(quantity.get("value", 0.0)) > 0
    )


def _total_count_cells(container: dict[str, Any]) -> float:
    quantities = container.get("component_quantities")
    if not isinstance(quantities, dict):
        return 0.0
    return sum(
        float(quantity.get("value", 0.0))
        for quantity in quantities.values()
        if isinstance(quantity, dict)
        and quantity.get("dimension") == "count"
        and quantity.get("unit") == "cells"
    )


def _carrier_component_ids(state: dict[str, Any], container: dict[str, Any]) -> list[str]:
    quantities = container.get("component_quantities")
    registry = state.get("content_registry")
    if not isinstance(quantities, dict):
        return []
    carrier_ids: list[str] = []
    for content_id, quantity in quantities.items():
        if not isinstance(content_id, str) or not isinstance(quantity, dict):
            continue
        if quantity.get("dimension") != "volume" or float(quantity.get("value", 0.0)) <= 0:
            continue
        record = registry.get(content_id) if isinstance(registry, dict) else None
        if content_id.startswith(IMPLICIT_CELL_CARRIER_PREFIX) or (
            isinstance(record, dict)
            and record.get("content_kind") == "formulation"
            and record.get("content_type") in {"medium", "buffer"}
        ):
            carrier_ids.append(content_id)
    return sorted(carrier_ids)


def _carrier_volume_from_ids(container: dict[str, Any], carrier_ids: list[str]) -> float:
    quantities = container.get("component_quantities")
    if not isinstance(quantities, dict):
        return 0.0
    return sum(
        float(quantity.get("value", 0.0))
        for content_id in carrier_ids
        for quantity in [quantities.get(content_id)]
        if isinstance(quantity, dict)
        and quantity.get("dimension") == "volume"
        and quantity.get("unit") == "uL"
    )


def _inferred_cell_state(state: dict[str, Any], count_ids: list[str], default: str) -> str:
    return _inferred_cell_state_details(state, count_ids, default)[0]


def _inferred_cell_state_details(
    state: dict[str, Any], count_ids: list[str], default: str
) -> tuple[str, str]:
    registry = state.get("content_registry")
    states: set[str] = set()
    for content_id in count_ids:
        record = registry.get(content_id) if isinstance(registry, dict) else None
        attrs = record.get("content_attrs") if isinstance(record, dict) else None
        raw = attrs.get("state") or attrs.get("culture_state") if isinstance(attrs, dict) else None
        if isinstance(raw, str) and raw.strip():
            normalized = normalize_cell_material_state(raw)
            if normalized is None:
                continue
            states.add(normalized)
    if not states:
        return default, "policy_default"
    if len(states) == 1:
        return next(iter(states)), "content_metadata"
    return "mixed", "content_metadata"


def normalize_cell_material_state(value: Any) -> str | None:
    """Return the canonical runtime token for a declared cell material state."""

    if not isinstance(value, str) or not value.strip():
        return None
    token = value.strip().lower()
    return _CELL_MATERIAL_STATE_ALIASES.get(token, token)


def update_separation_dispersion(
    state: dict[str, Any], container: dict[str, Any], *, mixed: bool,
    affected_ids: set[str] | None = None,
) -> bool:
    """Expire the separation-derived cell association, retaining quantities and entry identity."""
    entries = container_component_entries(container, state=state)
    if mixed and not _carrier_component_ids(state, container):
        return False
    changed = False
    for index, entry in enumerate(entries):
        if affected_ids is not None and entry.get("entry_id") not in affected_ids:
            continue
        quantity = entry.get("quantity")
        if not isinstance(quantity, dict) or quantity.get("unit") != "cells" or not component_entry_has_quantity(entry):
            continue
        dispersion = entry.get("separation_dispersion")
        # Older separation outputs have the provider label but no dispersion field.
        if (dispersion is None and entry.get("relationship_source") == "scientific_model"
                and entry.get("label") == "pellet_output"):
            dispersion = "pellet"
        decision = MaterialStateMachine.resolve_dispersion(entry.get("relation"), dispersion, mixed=mixed)
        if decision is None:
            continue
        if entry.get("relation") != decision.next_relation:
            entry = transition_entry_for_move(
                entry, destination_id=None, next_relation=decision.next_relation.value, next_label=decision.next_label,
                next_association_target=None, provenance=None, scientific_decision=False,
            )
            entries[index] = entry
        if mixed:
            entry.pop("separation_dispersion", None)
        else:
            entry["separation_dispersion"] = "unconfirmed"
        entry["material_state_source"] = "mixing" if mixed else "separation_invalidated"
        changed = True
    if changed:
        project_component_entries(container)
        refresh_cell_suspension_relationship_record(state, container)
    return changed


def component_entry_cell_material_state(
    container: dict[str, Any],
    count_ids: list[str],
) -> str | None:
    """Return the aggregate cell state without overwriting distinct entries."""

    states: set[str] = set()
    for entry in container_component_entries(container):
        if entry.get("content_ref") not in count_ids or not component_entry_has_quantity(entry):
            continue
        relation = str(entry.get("relation", "free"))
        if relation == "free" and entry.get("separation_dispersion") == "unconfirmed":
            states.add("unconfirmed")
        else:
            states.add(_ENTRY_RELATION_CELL_MATERIAL_STATE.get(relation, relation))
    if not states:
        return None
    if len(states) == 1:
        return next(iter(states))
    return "mixed"


def cell_material_state(container: Any) -> str | None:
    relationship = cell_suspension_relationship(container)
    material_state = relationship.get("material_state") if isinstance(relationship, dict) else None
    return normalize_cell_material_state(material_state)


def transferred_cell_material_state(container: Any, *, moved_cells: float) -> str | None:
    """Release only container-local surface association when counted cells move."""

    material_state = cell_material_state(container)
    if moved_cells > 1e-12 and material_state == "adherent":
        return "suspension"
    return material_state


def merged_cell_material_state(target: Any, incoming_state: str | None) -> str | None:
    incoming_state = normalize_cell_material_state(incoming_state)
    if incoming_state is None:
        return cell_material_state(target)
    existing_state = cell_material_state(target)
    if existing_state is None or existing_state == incoming_state:
        return incoming_state
    return "mixed"


def _add_implicit_carrier(
    state: dict[str, Any],
    container_id: str,
    container: dict[str, Any],
    volume_uL: float,
) -> str:
    carrier_id = f"{IMPLICIT_CELL_CARRIER_PREFIX}{container_id}"
    registry = state.setdefault("content_registry", {})
    if isinstance(registry, dict):
        registry[carrier_id] = {
            "content_kind": "formulation",
            "content_type": "medium",
            "content_code": carrier_id,
            "content_name": "implicit cell carrier",
            "content_attrs": {
                "role": "implicit_cell_carrier",
                "provenance": "default_cell_suspension_concentration",
            },
        }
    append_free_component_quantity(
        container,
        content_ref=carrier_id,
        amount=volume_uL,
        quantity={"dimension": "volume", "unit": "uL", "value": volume_uL},
    )
    refresh_container_aggregates(container)
    index = state.setdefault("container_content_index", {})
    if isinstance(index, dict):
        contents = index.setdefault(container_id, {})
        if isinstance(contents, dict):
            contents[carrier_id] = {
                "volume_uL": volume_uL,
                "mass_mg": volume_uL,
                "count_cells": 0.0,
                "axis": "volume",
                "unit": "uL",
            }
    return carrier_id
