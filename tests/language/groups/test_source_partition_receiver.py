import sys

import pytest

from culsma.cli import execute_pipeline, main
from culsma.pipeline.ir_nodes import IRCall, IRGroup, IRIdentifier, IRQuantity, IRSourcePartitionRef
from culsma.pipeline.validate.expression_contracts import validate_source_partition_contract


DIAGNOSTIC = "SEM_SOURCE_PARTITION_SINGLE_CONTAINER_REQUIRED"
FILTER = 'filtration_program(membrane = "well_surface", drive = "aspiration")'
PLATE_SETUP = """
let assay_plate = plate(label = "TestPlate", format = "96well", capacity = 500uL);
let assay_wells = assay_plate[A1:H2];
let liquid = container(label = "BufferStock", capacity = 2mL,
    load = [buffer(code = "BUFFER", type = "buffer"):1.6mL]);
let waste = container(label = "Waste", capacity = 2mL);
assay_wells << [liquid:100uL];
"""


@pytest.mark.parametrize("source", [IRGroup(elements=[]), IRCall(name="plate", args=[])])
def test_source_partition_contract_rejects_bound_group_and_plate(source):
    ref = IRSourcePartitionRef(
        source=IRIdentifier(name="sample"), program=IRCall(name="magnetic_program", args=[]),
        index=IRQuantity(value=0, unit=None),
    )
    diagnostics = validate_source_partition_contract(
        ref, literal_bindings={}, expr_bindings={"sample": source}, group_bindings={},
        node_id="transfer", content_whitelist_mode="strict", content_type_policy="required",
    )
    assert [(d.code, d.node_id) for d in diagnostics] == [(DIAGNOSTIC, "transfer")]


@pytest.mark.parametrize(("setup", "source", "amount"), [
    ("", "assay_wells", ""),
    ("", "assay_plate", ""),
    ("", "assay_plate[A1:H2]", ""),
    ("let tubes = group([liquid, waste]); let alias = tubes;", "alias", ":10uL"),
])
def test_partition_rejects_receiver_before_loading_wells(tmp_path, setup, source, amount):
    path = tmp_path / "assay.culs"
    path.write_text(PLATE_SETUP + setup + f"\nwaste << [{source}.partition({FILTER})[0]{amount}];\nreturn waste;")
    bundle = execute_pipeline([path])
    assert [d["code"] for d in bundle["validate"] if d["severity"] == "error"] == [DIAGNOSTIC]
    assert not bundle["summary"]["runtime_ok"]
    assert bundle["summary"]["completed_steps"] == 0
    assert not bundle["run"]["events"]


@pytest.mark.parametrize("argument", ["assay_plate", "assay_wells", "assay_wells[0]"])
def test_partition_checks_bound_protocol_argument(tmp_path, argument):
    path = tmp_path / "argument.culs"
    path.write_text(
        f"protocol Collect(sample, dst) {{ dst << [sample.partition({FILTER})[0]]; }}\n"
        + PLATE_SETUP + f"Collect(sample={argument}, dst=waste);"
    )
    bundle = execute_pipeline([path])
    if argument == "assay_wells[0]":
        assert bundle["summary"]["runtime_ok"]
    else:
        assert [d["code"] for d in bundle["validate"] if d["severity"] == "error"] == [DIAGNOSTIC]
        assert bundle["summary"]["completed_steps"] == 0


def test_partition_indexed_wells_transfer_every_portion(tmp_path):
    path = tmp_path / "indexed.culs"
    path.write_text(PLATE_SETUP + f"""
repeat i in schedule(start = 0, end = 15, step = 1) {{
    waste << [assay_wells[i].partition({FILTER})[0]];
}}
return waste;
""")
    bundle = execute_pipeline([path])
    assert bundle["summary"]["runtime_ok"]
    assert not bundle["run"]["diagnostics"]
    state = bundle["run"]["state"]["artifacts"]["material_state"]
    containers = state["containers"]
    assert containers[state["bindings"]["waste"]]["volume_uL"] == pytest.approx(1600)
    wells = [value for value in containers.values() if value["metadata"].get("kind") == "well"]
    assert len(wells) == 16
    assert all(well["volume_uL"] == 0 for well in wells)


def test_cli_reports_partition_receiver_at_its_source(tmp_path, monkeypatch, capsys):
    path = tmp_path / "invalid.culs"
    path.write_text(PLATE_SETUP + f"waste << [assay_wells.partition({FILTER})[0]];\nreturn waste;")
    monkeypatch.setattr(sys, "argv", ["culsma", "run", str(path)])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 1
    output = capsys.readouterr().out
    assert output.count(DIAGNOSTIC) == 1
    assert f"{DIAGNOSTIC} (line 8, column 11" in output
    assert "Select an individual well or group member" in output
