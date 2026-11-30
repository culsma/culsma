"""Regression cases for input-lot attribution across materials.replace (PM #165)."""

from pathlib import Path

import pytest

from culsma.driver.stub import StubDriver
from culsma.runtime.executor import run
from culsma.runtime.inventory import inventory_requirements, reconcile_external_inventory
from culsma.runtime.material.accounting import (
    BalanceKey, InputLot, MaterialAccounting, MaterialQuantity, allocate_withdrawal, quantities_by_lot,
)
from test_kernel_runtime import _build_plan_from_source


CASE = Path(__file__).resolve().parents[1] / "benchmarks/automation/whole-blood-lps-rbc/protocol.culs"


def test_whole_blood_lot_follows_the_separated_components_and_retained_product():
    result = run(_build_plan_from_source(CASE.read_text()), StubDriver())
    assert result.ok, result.diagnostics
    accounting = result.material_accounting
    material = result.state.artifacts["material_state"]
    expected = {
        "collected_supernatant": {"WHOLE_BLOOD_SAMPLE": 55, "LPS_2X_IN_HPLM_10PCT_FBS": 100},
        "lysis_waste": {"WHOLE_BLOOD_SAMPLE": 44, "EBIOSCIENCE_RBC_LYSIS_BUFFER_1X": 1000},
        "wash_waste": {"FACS_BUFFER": 1000},
        "processing_well": {"WHOLE_BLOOD_SAMPLE": 1},
    }
    for container, data in material["containers"].items():
        name = data["metadata"]["allocation_name"]
        allocations = accounting.container_allocation(container)
        actual = {accounting.input_lots[lot].content_id: q.volume_uL for lot, q in allocations.items()}
        assert actual == pytest.approx(expected.get(name, {}))
        assert data["volume_uL"] == pytest.approx(sum(actual.values()))

    report = result.user_result
    blood = next(r for r in report["materials"]["reagent_consumption"] if r["name"] == "WB001ProcessingWell")
    assert blood["consumed_uL"] == 99
    snapshot = {"items": [
        {"name": row["name"], "available": {"volume_uL": row["initial_uL"]}}
        for row in report["materials"]["input_inventory"]
    ]}
    assert reconcile_external_inventory(report=report, snapshot=snapshot)["external_inventory"]["sufficient"]
    next(r for r in snapshot["items"] if r["name"] == blood["name"])["available"]["volume_uL"] = 99.99
    inventory = reconcile_external_inventory(report=report, snapshot=snapshot)["external_inventory"]
    assert inventory["sufficient"] is False
    assert inventory["shortages"] == [
        {"name": blood["name"], "shortage": {"volume_uL": 0.01, "mass_mg": None, "count_cells": None}}
    ]


def test_replacement_provenance_survives_pooling_repeated_replacement_and_transfer():
    accounting = MaterialAccounting()
    for lot, content, volume in (("one", "parent", 20), ("two", "parent", 60), ("three", "child", 10)):
        accounting.register_input_lot(InputLot(lot, lot, lot, "load_content", MaterialQuantity(volume), content))
        if content == "parent":
            accounting.record_movement(step_id=lot, source=lot, destination="pool", quantity=MaterialQuantity(volume))
    accounting.replace_components("pool", {"parent": {"child": {"volume_uL": 40}, "other": {"volume_uL": 40}}})
    accounting.record_movement(step_id="move", source="pool", destination="three", quantity=MaterialQuantity(40),
                               component_quantities={"child": {"volume_uL": 40}})
    accounting.replace_components("three", {"child": {"new": {"volume_uL": 50}}})
    accounting.record_movement(step_id="mix", source="three", destination="three", quantity=MaterialQuantity(25))
    assert "three" not in accounting.consumption_by_input()
    moved = accounting.withdraw_balances("three", MaterialQuantity(25), {"new": {"volume_uL": 25}})
    assert quantities_by_lot(moved) == {lot: MaterialQuantity(q) for lot, q in (("one", 5), ("two", 15), ("three", 5))}
    assert accounting.container_allocations["pool"] == {"one": MaterialQuantity(10), "two": MaterialQuantity(30)}


def test_allocate_withdrawal_reserves_known_components_when_other_evidence_is_opaque():
    known = BalanceKey("source A", "A", "volume_uL")
    opaque = BalanceKey("source B", None, "volume_uL")
    balances = {known: 100, opaque: 100}
    assert allocate_withdrawal(balances, MaterialQuantity(80), {"A": {"volume_uL": 20}, "B": {"volume_uL": 60}}) == {
        known: 20, opaque: 60,
    }
    assert allocate_withdrawal(balances, MaterialQuantity(80), None) == {known: 40, opaque: 40}


def test_replace_components_preserves_unquantified_remainder_and_independent_axes():
    accounting = MaterialAccounting()
    accounting.register_input_lot(InputLot("lot", "s", "s", "load_content", MaterialQuantity(10, 2), "parent"))
    accounting.replace_components("s", {"parent": {"small": {"volume_uL": 3}, "cell": {"count_cells": 10}}})
    assert accounting.balances["s"] == {
        BalanceKey("lot", "small", "volume_uL"): 3, BalanceKey("lot", None, "volume_uL"): 7,
        BalanceKey("lot", None, "mass_mg"): 2,
    }
    assert not accounting.consumption_by_input()


def test_inventory_requirements_include_unused_inputs_and_preserve_small_quantities():
    source = '''let stock = tube(label="unused", capacity=1mL,
        load=[content(kind=ContentKind.FORMULATION, type=ContentType.BUFFER, code="TRACE"):0.4ug]); return stock;'''
    result = run(_build_plan_from_source(source), StubDriver())
    assert result.ok
    assert inventory_requirements(result.user_result) == [
        {"name": "unused", "volume_uL": None, "mass_mg": 0.0004, "count_cells": None},
    ]
    inventory = reconcile_external_inventory(report=result.user_result, snapshot={"items": []})["external_inventory"]
    assert inventory["shortages"][0]["shortage"]["mass_mg"] == 0.0004


def test_separated_collection_without_replace_charges_each_direct_input():
    source = """
    let plasma = well(label="Plasma", capacity=200uL, load=[
      content(kind=ContentKind.BIO_FLUID, type=ContentType.PLASMA, code="PLASMA"):55uL]);
    let cells = well(label="Cells", capacity=200uL, load=[
      content(kind=ContentKind.BIO_CELLULAR, type=ContentType.CELL_POPULATION, code="CELLS"):45uL]);
    let collected = well(label="Collected", capacity=200uL);
    cells << [plasma:55uL];
    sep(sample=cells, program=centrifuge_program(drive=2000g),
        component_fates={PLASMA:{supernatant:100%,pellet:0%}, CELLS:{supernatant:0%,pellet:100%}});
    collected << [cells.contents[0]];
    return collected;
    """
    result = run(_build_plan_from_source(source), StubDriver())
    assert result.ok, result.diagnostics
    accounting = result.material_accounting
    collected = accounting.movements[-1]
    assert {accounting.input_lots[k].name: v.volume_uL for k, v in collected.lot_allocations.items()} == {"Plasma": 55}
    assert {accounting.input_lots[k].name: v.volume_uL for k, v in accounting.consumption_by_input().items()} == {"Plasma": 55}
