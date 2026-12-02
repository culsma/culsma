"""A movement read model replaces the second full ledger copy, not isolation."""

from copy import deepcopy

import pytest

from culsma.pipeline.plan_nodes import PlanStep
from culsma.runtime.material.compute import MaterialCompute, prepare_material_working_state
from culsma.runtime.material.movements import (
    capture_material_movement_baseline, derive_material_movements, material_quantities_changed,
)


def quantity_state():
    return {"containers": {"A": {
        "volume_uL": 40.0, "mass_mg": 2.0,
        "component_quantities": {
            "water": {"dimension": "volume", "unit": "uL", "value": 40.0},
            "protein": {"dimension": "mass", "unit": "mg", "value": 2.0},
            "cells": {"dimension": "count", "unit": "cells", "value": 8.0},
            "unknown": {"dimension": "mass", "unit": "mg", "value": None,
                        "status": "unknown", "shares": {"origin": 1.0}},
        },
        "metadata": {"history": ["not required by movement comparison"]},
    }}, "content_registry": {"water": {"content_type": "buffer"}}}


def transfer_step():
    return PlanStep("transfer", "Mutation", {
        "target": {"kind": "IRIdentifier", "name": "B"},
        "sources": [{"kind": "IRIdentifier", "name": "A"}],
    }, [])


def transfer_state():
    return {"containers": {
        "A": {"volume_uL": 100.0, "mass_mg": 100.0, "components": {"DNA": 10.0},
              "metadata": {"history": ["loaded"]}},
        "B": {"volume_uL": 0.0, "mass_mg": 0.0, "components": {}, "metadata": {}},
    }}


@pytest.mark.parametrize("axis", ["volume_uL", "mass_mg", "count_cells"])
def test_baseline_detects_quantity_changes_without_aliasing(axis):
    state = quantity_state()
    original = deepcopy(state)
    baseline = capture_material_movement_baseline(state)
    assert not material_quantities_changed(before_state=baseline, after_state=state)
    if axis == "count_cells":
        state["containers"]["A"]["component_quantities"]["cells"]["value"] += 1
    else:
        state["containers"]["A"][axis] += 1
    assert material_quantities_changed(before_state=baseline, after_state=state)
    assert not material_quantities_changed(before_state=baseline, after_state=original)
    assert "metadata" not in baseline["containers"]["A"]
    assert "content_registry" not in baseline
    assert "shares" not in baseline["containers"]["A"]["component_quantities"]["unknown"]


@pytest.mark.parametrize("op", ["sep", "frac"])
@pytest.mark.parametrize("existing_destination", [False, True])
def test_partition_movements_match_full_before_ledger(op, existing_destination):
    before = quantity_state()
    if existing_destination:
        before["containers"]["B"] = deepcopy(before["containers"]["A"])
    baseline = capture_material_movement_baseline(before)
    after = deepcopy(before)
    after["containers"]["B"] = deepcopy(before["containers"]["A"])
    after["containers"]["B"]["volume_uL"] += 10
    after["containers"]["B"]["component_quantities"]["cells"]["value"] += 2
    delta = {"op": op, "source": "A", "slots": {"bound": "B"}}
    expected = derive_material_movements(delta=delta, before_state=before, after_state=after)
    assert expected
    assert derive_material_movements(delta=delta, before_state=baseline, after_state=after) == expected


def test_baseline_detects_container_creation_and_removal():
    state = quantity_state()
    baseline = capture_material_movement_baseline(state)
    assert material_quantities_changed(before_state=baseline, after_state={"containers": {}})
    assert material_quantities_changed(before_state={"containers": {}}, after_state=baseline)
    assert capture_material_movement_baseline({"containers": {"invalid": None}}) == {"containers": {}}


def test_working_state_normalizes_legacy_input_without_mutating_it():
    original = transfer_state()
    untouched = deepcopy(original)
    working, error = prepare_material_working_state(transfer_step(), original)
    assert error is None
    assert working["containers"]["A"]["component_entries"]
    working["containers"]["A"]["metadata"]["history"].append("changed")
    assert original == untouched


def test_working_state_reports_invalid_ledger_without_mutating_input():
    original = transfer_state()
    original["containers"]["A"]["component_quantities"] = {"DNA": {"dimension": "invalid"}}
    untouched = deepcopy(original)
    working, error = prepare_material_working_state(transfer_step(), original)
    assert error.code == "MAT_INVALID_COMPONENT_QUANTITY"
    working["containers"]["A"]["metadata"]["history"].clear()
    assert original == untouched


def test_following_transfer_preserves_input_and_previous_result():
    original = transfer_state()
    untouched = deepcopy(original)
    first = MaterialCompute().apply_step(transfer_step(), original)
    assert first.ok
    previous = deepcopy(first.material_state)
    reverse = PlanStep("reverse", "Mutation", {
        "target": {"kind": "IRIdentifier", "name": "A"},
        "sources": [{"kind": "IRIdentifier", "name": "B"}],
    }, [])
    second = MaterialCompute().apply_step(reverse, first.material_state)
    assert second.ok
    assert second.material_state["containers"]["A"]["volume_uL"] == 100
    assert first.material_state == previous
    assert original == untouched


def test_solution_rejection_reconstructs_full_normalized_previous_state(monkeypatch):
    # Exercise the late-rejection path after a real mutation has changed both
    # containers. The returned state must not be the compact accounting model.
    import culsma.runtime.material.compute as compute
    original = transfer_state()
    expected, error = prepare_material_working_state(transfer_step(), original)
    assert error is None
    monkeypatch.setattr(compute, "solution_state_error", lambda state: "unsupported mixture")
    result = MaterialCompute().apply_step(transfer_step(), original)
    assert not result.ok
    assert result.material_state == expected
    assert result.material_state["containers"]["A"]["metadata"]["history"] == ["loaded"]
    assert result.material_state["containers"]["A"]["component_entries"]
