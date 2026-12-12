"""Count-directed portions retain the source's modeled composition."""

from copy import deepcopy
from pathlib import Path

import pytest

from culsma.pipeline.plan_nodes import PlanStep
from culsma.runtime.replay import replay_events
from culsma.scientific_model.material import MaterialStateMachine
from culsma.runtime.material.suspension import (
    recorded_liquid_volume_uL,
    resolve_count_aliquot,
    supports_proportional_count_aliquot,
)
from culsma.runtime.steps import _step_with_material_resolution
from test_kernel_runtime import _build_plan_from_source, _container_by_label, run, StubDriver


@pytest.mark.parametrize(("relation", "expected"), [
    ("pellet", True), ("free", True), ("container_surface", False),
    ("precipitate", False), ("cell_bound", False),
])
def test_count_portion_eligibility_uses_live_cell_relationships(relation, expected):
    sample = {"component_entries": [{
        "entry_id": "cells", "content_ref": "PBMC", "relation": relation,
        "amount": 100000,
        "quantity": {"dimension": "count", "unit": "cells", "value": 100000},
    }]}
    assert supports_proportional_count_aliquot(sample) is expected
    sample["component_entries"][0]["amount"] = 0
    sample["component_entries"][0]["quantity"]["value"] = 0
    assert not supports_proportional_count_aliquot(sample)


@pytest.mark.parametrize("relation,dispersion,mixed,rule", [
    ("pellet", "pellet", False, "R_DISTURB"),
    ("pellet", "pellet", True, "R_DISTURB"),
    ("pellet", "declared", True, None),
    ("free", "unconfirmed", False, None),
    ("free", "unconfirmed", True, "R_CONFIRM_DISPERSION"),
    ("bead_bound", "pellet", True, None),
])
def test_dispersion_only_expires_derived_cell_states(relation, dispersion, mixed, rule):
    decision = MaterialStateMachine.resolve_dispersion(relation, dispersion, mixed=mixed)
    assert (decision.rule_id if decision else None) == rule
    if decision:
        assert decision.next_relation == "free"


def test_recorded_liquid_volume_excludes_cell_count_and_mass_proxy():
    sample = {"component_quantities": {
        "PBMC": {"dimension": "count", "unit": "cells", "value": 100000},
        "PBS": {"dimension": "volume", "unit": "mL", "value": 0.005},
        "ANTIBODY": {"dimension": "volume", "unit": "uL", "value": 0.13},
        "SALT": {"dimension": "mass", "unit": "mg", "value": 10},
    }}
    assert recorded_liquid_volume_uL(sample) == pytest.approx(5.13)


def test_homogeneous_count_resolution_includes_liquid_outside_carrier():
    sample = {
        "component_quantities": {
            "PBMC": {"dimension": "count", "unit": "cells", "value": 100000},
            "PBS": {"dimension": "volume", "unit": "uL", "value": 100},
            "AB": {"dimension": "volume", "unit": "uL", "value": 50},
        },
        "volume_uL": 150, "mass_mg": 150,
    }
    resolved = resolve_count_aliquot(
        step=PlanStep("take", "Mutation"), state={}, container=sample,
        source_id="source", requested_cells=20000.0,
        relationship={"transferability": "homogeneous_aliquot", "carrier_component_ids": ["PBS"]},
    )
    assert resolved.component_ratio == 0.2
    assert resolved.concentration_cells_per_uL == 1000
    assert resolved.resolved_transfer_volume_uL == 30
    assert resolved.moved_bulk_volume_uL == 30


@pytest.mark.parametrize("volume", [0.0, 0.13, 5.0])
def test_resolve_count_portion_retains_recorded_estimate(volume):
    sample = {
        "component_entries": [{
            "entry_id": "PBMC", "content_ref": "PBMC", "relation": "pellet", "amount": 100000,
            "quantity": {"dimension": "count", "unit": "cells", "value": 100000},
        }],
        "component_quantities": {
            "PBMC": {"dimension": "count", "unit": "cells", "value": 100000},
            "ANTIBODY": {"dimension": "volume", "unit": "uL", "value": volume},
        },
        "volume_uL": volume, "mass_mg": volume,
    }
    before = deepcopy(sample)
    resolved = resolve_count_aliquot(
        step=PlanStep("take", "Mutation"), state={}, container=sample,
        source_id="source", requested_cells=20000.0,
        relationship={"material_state": "pellet", "transferability": "non_homogeneous"},
    )
    assert resolved.component_ratio == 0.2
    assert resolved.resolved_transfer_volume_uL == pytest.approx(volume * 0.2)
    assert resolved.moved_bulk_volume_uL == pytest.approx(volume * 0.2)
    assert resolved.concentration_cells_per_uL is None
    assert resolved.policy_id == "proportional_cell_count"
    assert sample == before


@pytest.mark.parametrize("indexed", [True, False])
@pytest.mark.parametrize("requested", [10, 20000, 100000, 100001])
def test_count_portion_conservation_and_insufficient_cells(indexed, requested):
    bind = "" if indexed else "let parts = "
    selected = "cells.contents[1]" if indexed else "parts[1]"
    source = """
protocol T {
 let cells = tube(label = "Cells", capacity = 1mL, load = [
  content(kind = bio_cellular, type = cell_population, code = "PBMC"):100000cells,
  content(kind = formulation, type = ContentType.BUFFER, code = "PBS"):500uL
 ]);
 """ + bind + """sep(sample = cells, program = centrifuge_program(drive = 300g),
 component_fates = {PBMC: {supernatant: 0%, pellet: 100%}, PBS: {supernatant: 99%, pellet: 1%}});
 let target = tube(label = "Target", capacity = 1mL);
 """ + f"target << [{selected}:{requested}cells];" + "\n}"
    result = run(plan=_build_plan_from_source(source), driver=StubDriver())
    material = result.state.artifacts["material_state"]
    target = _container_by_label(material["containers"], "Target")
    if requested > 100000:
        assert not result.ok
        assert "MAT_INSUFFICIENT_COUNT" in [d.code for d in result.diagnostics]
        assert target["volume_uL"] == 0
    else:
        assert result.ok, [d.to_dict() for d in result.diagnostics]
        assert replay_events(result.events).artifacts["material_state"] == material
        assert target["component_quantities"]["PBMC"]["value"] == pytest.approx(requested)
        assert target["volume_uL"] == pytest.approx(5 * requested / 100000)
    assert sum(c.get("component_quantities", {}).get("PBMC", {}).get("value", 0)
               for c in material["containers"].values()) == pytest.approx(100000)
    assert sum(c["volume_uL"] for c in material["containers"].values()) == pytest.approx(500)


@pytest.mark.parametrize(("liquid", "unit", "value"), [(0.0, "cells", 10.0), (1.0, "uL", 1.0)])
def test_count_portion_driver_quantity_retains_nonzero_request(liquid, unit, value):
    quantity = {"kind": "IRQuantity", "unit": "cells", "value": 10.0}
    step = PlanStep("take", "Mutation", args={"sources": [{
        "kind": "IRPair", "left": {"kind": "IRIdentifier", "name": "cells"},
        "right": quantity,
    }]})
    delta = {"sources": [{"resolved_transfer_volume_uL": liquid, "requested_cells": 10.0}]}
    resolved = _step_with_material_resolution(step, delta)
    assert resolved.args["sources"][0]["right"]["unit"] == unit
    assert resolved.args["sources"][0]["right"]["value"] == value


def test_pm166_retained_reagents_follow_repeated_count_portions():
    source = (Path(__file__).parents[1] / "benchmarks/modules/11-pbmc-hia-staining-flow/protocol.culs").read_text()
    # Probe the actual retained pellet immediately before the final buffer addition.
    start = source.index("  // Source step S20:")
    end = source.index("protocol PrepareStainingBuffer")
    probe = """
  let first = tube(label = "First portion", capacity = 1mL);
  first << [cells:200000cells];
  let second = tube(label = "Second portion", capacity = 1mL);
  second << [first:100000cells];
  return acquisition_readout = second;
}
"""
    result = run(plan=_build_plan_from_source(source[:start] + probe + source[end:]), driver=StubDriver())
    assert result.ok, [d.to_dict() for d in result.diagnostics]
    containers = result.state.artifacts["material_state"]["containers"]
    for label, count, volume in [
        ("PBMC culture", 800000, 0.104),
        ("First portion", 100000, 0.013),
        ("Second portion", 100000, 0.013),
    ]:
        sample = _container_by_label(containers, label)
        assert sample["component_quantities"]["PBMC"]["value"] == pytest.approx(count)
        assert sample["volume_uL"] == pytest.approx(volume)
        antibody = next(e for e in sample["component_entries"] if e["content_ref"] == "ANTI_CD45")
        assert antibody["relation"] == "cell_bound"
        assert antibody["quantity"]["value"] == pytest.approx(0.02 * count / 1000000)


def test_count_portion_capacity_failure_preserves_source_and_target():
    result = run(plan=_build_plan_from_source("""
protocol T {
 let cells = tube(label = "Cells", capacity = 1mL, load = [
  content(kind = bio_cellular, type = cell_population, code = "PBMC"):100000cells,
  content(kind = formulation, type = ContentType.BUFFER, code = "PBS"):500uL
 ]);
 sep(sample = cells, program = centrifuge_program(drive = 300g),
 component_fates = {PBMC: {supernatant: 0%, pellet: 100%}, PBS: {supernatant: 99%, pellet: 1%}});
 let target = tube(label = "Target", capacity = 0.5uL);
 target << [cells.contents[1]:20000cells];
}
"""), driver=StubDriver())
    assert not result.ok
    assert "MAT_CONTAINER_OVERFLOW" in [d.code for d in result.diagnostics]
    material = result.state.artifacts["material_state"]
    source = _container_by_label(material["containers"], "Cells")
    target = _container_by_label(material["containers"], "Target")
    assert source["component_quantities"]["PBMC"]["value"] == 100000
    assert source["volume_uL"] == 500
    assert target["volume_uL"] == 0


def test_source_partition_count_portion_and_subsequent_dilution():
    result = run(plan=_build_plan_from_source("""
protocol T {
 let cells = tube(label = "Cells", capacity = 1mL, load = [
  content(kind = bio_cellular, type = cell_population, code = "PBMC"):100000cells,
  content(kind = formulation, type = ContentType.BUFFER, code = "PBS"):500uL
 ]);
 let target = tube(label = "Target", capacity = 1mL);
 target << [cells.partition(centrifuge_program(drive = 300g))[1]:20000cells];
 let buffer_stock = tube(label = "Buffer", capacity = 1mL, load = [
   content(kind = formulation, type = ContentType.BUFFER, code = "PBS"):100uL
 ]);
 target << [buffer_stock:100uL];
 let second = tube(label = "Second", capacity = 1mL);
 second << [target:10000cells];
}
"""), driver=StubDriver())
    assert result.ok, [d.to_dict() for d in result.diagnostics]
    containers = result.state.artifacts["material_state"]["containers"]
    for label in ("Target", "Second"):
        sample = _container_by_label(containers, label)
        assert sample["component_quantities"]["PBMC"]["value"] == 10000
        assert sample["volume_uL"] == 50
    assert _container_by_label(containers, "Cells")["component_quantities"]["PBMC"]["value"] == 80000


@pytest.mark.parametrize(("probe", "expected_cells", "expected_volume"), [
    ("baseline", 1000000.0, 500.13),
    ("vortex", 1000000.0, 500.13),
    ("volume", 1000000 * 100 / 500.13, 100.0),
    ("count", 200000.0, 100.026),
])
def test_pm166_original_return_and_independent_downstream_probes(probe, expected_cells, expected_volume):
    from unittest.mock import Mock

    source = (Path(__file__).parents[1] / "benchmarks/modules/11-pbmc-hia-staining-flow/protocol.culs").read_text()
    # The issue returns the final suspension before the benchmark's flow readout.
    workflow = source[:source.index("  // Source step S21:")]
    workflow = workflow.replace("returns (acquisition_readout)", "returns (fixed_pbmc_suspension)")
    workflow += "  return fixed_pbmc_suspension = cells;\n}\n"
    entry = source[source.index("protocol PrepareStainingBuffer"):]
    entry = entry.replace("let final_readout = PBMCHIA", "let final_sample = PBMCHIA")
    workflow += entry[:entry.index("return acquisition_readout = final_readout;")]
    probes = {
        "baseline": "return fixed_pbmc_suspension = final_sample;",
        "vortex": '''
agit(sample = final_sample, mode = "vortex", duration = 5s);
return fixed_pbmc_suspension = final_sample;''',
        "volume": '''
let aliquot = tube(label = "Test aliquot", capacity = 1mL);
aliquot << [final_sample:100uL];
return aliquot_result = aliquot;''',
        "count": '''
let aliquot = tube(label = "Test aliquot", capacity = 1mL);
aliquot << [final_sample:200000cells];
return aliquot_result = aliquot;''',
    }
    driver = StubDriver()
    driver.execute = Mock(wraps=driver.execute)
    result = run(plan=_build_plan_from_source(workflow + probes[probe]), driver=driver)
    assert result.ok
    assert result.diagnostics == []
    assert set(result.state.step_status.values()) == {"completed"}
    assert result.user_result["execution"]["ok"]
    assert result.user_result["execution"]["failed_steps"] == 0
    containers = result.state.artifacts["material_state"]["containers"]
    label = "Test aliquot" if probe in {"volume", "count"} else "PBMC culture"
    returned = _container_by_label(containers, label)
    assert returned["component_quantities"]["PBMC"]["value"] == pytest.approx(expected_cells)
    assert returned["volume_uL"] == pytest.approx(expected_volume)
    relationship = next(r for r in returned["material_relationships"] if r["subtype"] == "cell_suspension")
    assert relationship["material_state"] == "suspension"
    assert relationship["transferability"] == "homogeneous_aliquot"
    if label == "Test aliquot":
        mutation = next(call.args[0] for call in reversed(driver.execute.call_args_list) if call.args[0].op == "Mutation")
        resolved = mutation.args["sources"][0]["right"]
        assert resolved["unit"] == "uL"
        assert resolved["value"] == pytest.approx(expected_volume)
        residual = _container_by_label(containers, "PBMC culture")
        assert residual["component_quantities"]["PBMC"]["value"] + expected_cells == pytest.approx(1000000)
        assert residual["volume_uL"] + expected_volume == pytest.approx(500.13)
    for code, initial in {"FC_BLOCK": 5, "ANTI_CD45": 2, "ANTI_CD4": 2, "ANTI_CD8": 2, "ANTI_CD19": 2}.items():
        entry = next(e for e in returned["component_entries"] if e["content_ref"] == code)
        assert entry["relation"] == "cell_bound"
        assert entry["quantity"]["value"] == pytest.approx(initial * 0.01 * expected_cells / 1000000)


@pytest.mark.parametrize(("volume", "error"), [
    (-1.0, "MAT_UNSUPPORTED_UNIT"),
    (0.0, None),
    (100.0, None),
    (101.0, "MAT_INSUFFICIENT_VOLUME"),
])
def test_self_volume_transfer_validates_before_changing_state(volume, error):
    from culsma.runtime.material.mutation import MutationSourceContext, QuantifiedContainerSourceHandler

    state = {
        "containers": {"source": {
            "metadata": {}, "volume_uL": 100.0, "mass_mg": 100.0,
            "components": {"PBS": 100.0},
            "component_quantities": {"PBS": {"dimension": "volume", "unit": "uL", "value": 100.0}},
        }},
        "contents_states": {"source": {"valid": True, "kind": "partitioned"}},
    }
    before = deepcopy(state)
    context = MutationSourceContext(
        step=PlanStep("self", "Mutation"), state=state, target_id="source",
        source_expr={}, source_ordinal=0, material_effect_adapter=None,
    )
    result = QuantifiedContainerSourceHandler().apply_self_volume_transfer(
        context, "source", {"value": volume, "unit": "uL"},
    )
    assert result.ok == (error is None)
    if error is not None:
        assert [d.code for d in result.diagnostics] == [error]
        assert state == before
    elif volume == 0:
        assert state == before
    else:
        assert not state["contents_states"]["source"]["valid"]
        assert state["containers"]["source"]["component_quantities"] == before["containers"]["source"]["component_quantities"]


@pytest.mark.parametrize(("volume", "error"), [
    ("101uL", "MAT_INSUFFICIENT_VOLUME"), ("-1uL", "MAT_UNSUPPORTED_UNIT"),
])
def test_invalid_self_transfer_never_reaches_driver(volume, error):
    from unittest.mock import Mock

    source = """
protocol T {
 let cells = tube(label = "Cells", capacity = 1mL, load = [
  content(kind = bio_cellular, type = cell_population, code = "PBMC"):100000cells,
  content(kind = formulation, type = ContentType.BUFFER, code = "PBS"):100uL
 ]);
 cells << [cells:AMOUNT];
}""".replace("AMOUNT", volume)
    driver = StubDriver()
    driver.execute = Mock(wraps=driver.execute)
    result = run(plan=_build_plan_from_source(source), driver=driver)
    assert not result.ok
    assert error in [d.code for d in result.diagnostics]
    assert all(call.args[0].op != "Mutation" for call in driver.execute.call_args_list)
    cells = _container_by_label(result.state.artifacts["material_state"]["containers"], "Cells")
    assert cells["volume_uL"] == 100
    assert cells["component_quantities"]["PBMC"]["value"] == 100000


@pytest.mark.parametrize(("capacity", "allowed"), [("1mL", True), ("25uL", False)])
def test_count_aliquot_driver_and_capacity_include_all_liquid_components(capacity, allowed):
    from unittest.mock import Mock

    source = """
protocol T {
 let cells = tube(label = "Cells", capacity = 1mL, load = [
  content(kind = bio_cellular, type = cell_population, code = "PBMC"):100000cells,
  content(kind = formulation, type = ContentType.BUFFER, code = "PBS"):100uL,
  content(kind = bio_molecule_or_virus, type = protein, code = "AB"):50uL
 ]);
 let target = tube(label = "Target", capacity = CAPACITY);
 target << [cells:20000cells];
}""".replace("CAPACITY", capacity)
    driver = StubDriver()
    driver.execute = Mock(wraps=driver.execute)
    result = run(plan=_build_plan_from_source(source), driver=driver)
    assert result.ok == allowed
    mutations = [call.args[0] for call in driver.execute.call_args_list if call.args[0].op == "Mutation"]
    containers = result.state.artifacts["material_state"]["containers"]
    cells = _container_by_label(containers, "Cells")
    target = _container_by_label(containers, "Target")
    if allowed:
        assert len(mutations) == 1
        resolved = mutations[0].args["sources"][0]["right"]
        assert resolved["unit"] == "uL"
        assert resolved["value"] == pytest.approx(30)
        assert target["volume_uL"] == pytest.approx(30)
        assert target["component_quantities"]["PBMC"]["value"] == 20000
        assert target["component_quantities"]["AB"]["value"] == 10
    else:
        assert "MAT_CONTAINER_OVERFLOW" in [d.code for d in result.diagnostics]
        assert mutations == []
        assert cells["volume_uL"] == 150
        assert cells["component_quantities"]["PBMC"]["value"] == 100000
        assert target["volume_uL"] == 0
