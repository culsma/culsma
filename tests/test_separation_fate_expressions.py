"""Authored separation ratios retain parameter binding and quantity validation."""
import pytest

from culsma.driver.stub import StubDriver
from culsma.pipeline.ir_nodes import IRBinary, IRIdentifier, IRQuantity, IRString
from culsma.pipeline.quantity_evaluation import evaluate_quantity, DeferredQuantity
from culsma.pipeline.validate.separation import static_allocation_ratio
from culsma.runtime.executor import run
from culsma.runtime.material.separation_fate import parse_explicit_content_fates
from test_remaining_external_enums import checked_plan, compile_source, replay


def fate_source(x="0.6", first="1-x", second="x"):
    return f'''protocol TestFate(sample, x) {{
      let split = sep(sample=sample,
        program=filtration_program(membrane=MembraneType.CONTAINER_SURFACE,
          drive=FiltrationDrive.ASPIRATION),
        component_fates={{TEST_ANTIBODY:{{filtrate:{first},retentate:{second}}}}});
      return split;
    }}
    let input=tube(load=[content(kind=ContentKind.BIO_MOLECULE_OR_VIRUS,
      type=ContentType.PROTEIN,code="TEST_ANTIBODY"):10ug]);
    let result=TestFate(sample=input,x={x});
    return result;'''


@pytest.mark.parametrize("x,first,second,expected", [
    ("0.6", "1-x", "x", (0.004, 0.006)),
    ("0", "1-x", "x", (0.01, 0)),
    ("1", "1-x", "x", (0, 0.01)),
    ("60%", "100%-x", "x", (0.004, 0.006)),
    ("60%", "40%", "x", (0.004, 0.006)),
    ("0.6", "1-(x*2)/2", "-(-x)", (0.004, 0.006)),
    ("{fraction:0.6}", "1-x.fraction", "x.fraction", (0.004, 0.006)),
])
def test_parameterized_fates_execute_and_replay(x, first, second, expected):
    result = run(plan=replay(checked_plan(fate_source(x, first, second))), driver=StubDriver())
    assert result.ok, result.diagnostics
    deltas = [event.payload["material_delta"]["partition"] for event in result.events
              if event.kind == "STEP_COMPLETED" and "partition" in event.payload.get("material_delta", {})]
    assert len(deltas) == 1
    state = result.state.artifacts["material_state"]
    outputs = state["indexed_bindings"]["result"]
    amounts = [state["containers"][outputs[slot]]["components"]["TEST_ANTIBODY"]
               for slot in ("0", "1")]
    assert amounts == pytest.approx(expected)
    assert sum(container["components"].get("TEST_ANTIBODY", 0)
               for container in state["containers"].values()) == pytest.approx(0.01)
    assert all(fate["source"] == "author_explicit_fate"
               for fate in deltas[0]["fates_by_component"].values())


@pytest.mark.parametrize("x,first,second,code", [
    ("1.1", "1-x", "x", "VALUE_INVALID"),
    ("-0.1", "1-x", "x", "VALUE_INVALID"),
    ("0.6", "x", "x", "TOTAL_INVALID"),
    ("0.6", "1/0", "x", "VALUE_INVALID"),
    ("60uL", "x", "x", "VALUE_INVALID"),
    ('"0.6"', "1-x", "x", "VALUE_INVALID"),
    ("true", "1-x", "x", "VALUE_INVALID"),
    ("60%", "1-x", "x", "VALUE_INVALID"),
])
def test_resolved_invalid_fates_fail_validation(x, first, second, code):
    _, semantic, _ = compile_source(fate_source(x, first, second))
    assert f"SEM_SEPARATION_FATE_RULE_{code}" in {d.code for d in semantic.diagnostics}


def test_deferred_fates_still_require_both_slots_and_reject_alias_duplicates():
    source = fate_source()
    for replacement, code in [("filtrate:x", "SHAPE_INVALID"),
                              ('filtrate:x,"0":x,retentate:1-x', "SLOT_INVALID")]:
        _, semantic, _ = compile_source(source.replace("filtrate:1-x,retentate:x", replacement))
        assert f"SEM_SEPARATION_FATE_RULE_{code}" in {d.code for d in semantic.diagnostics}


@pytest.mark.parametrize("first,reason", [
    ("x/0", "Division by zero"),
    ("missing.contents.volume / 1uL", "undefined names: missing"),
])
def test_invalid_formula_reports_its_cause_with_both_slots_present(first, reason):
    _, semantic, _ = compile_source(fate_source(first=first))
    assert [d.code for d in semantic.diagnostics] == ["SEM_SEPARATION_FATE_RULE_VALUE_INVALID"]
    assert reason in semantic.diagnostics[0].message


def test_invalid_formula_does_not_hide_a_duplicate_slot():
    source = fate_source().replace("filtrate:1-x", 'filtrate:1/0,"0":1-x')
    _, semantic, _ = compile_source(source)
    assert {d.code for d in semantic.diagnostics} == {
        "SEM_SEPARATION_FATE_RULE_VALUE_INVALID", "SEM_SEPARATION_FATE_RULE_SLOT_INVALID",
    }


def test_runtime_invalid_ratio_counts_as_a_declared_slot():
    fates, issues = parse_explicit_content_fates(
        {"A": {"filtrate": -1, "0": 1, "retentate": 0}},
        slot_contract={"0": "filtrate", "1": "retentate"},
    )
    assert not fates
    assert [issue.code for issue in issues] == [
        "MAT_SEPARATION_FATE_RULE_VALUE_INVALID", "MAT_SEPARATION_FATE_RULE_SLOT_INVALID",
    ]


@pytest.mark.parametrize("lookup,missing", [
    ('sample.materials.get("TEST_ANTIBODY")', None),
    ('missing_sample.materials.get("TEST_ANTIBODY")', "missing_sample"),
    ("sample.materials.get(missing_key)", "missing_key"),
])
def test_fate_concentration_read_checks_lookup_bindings(lookup, missing):
    source = fate_source(first="entry.concentration / 1mg_per_uL")
    _, semantic, _ = compile_source(source.replace("let split =", f"let entry={lookup}; let split ="))
    if missing is None:
        assert semantic.ok, semantic.diagnostics
    else:
        assert [d.code for d in semantic.diagnostics] == ["SEM_UNBOUND_NAME_REFERENCE"]
        assert missing in semantic.diagnostics[0].message


def test_allocation_expression_resolution_and_cycles():
    expression = IRBinary(op="-", left=IRQuantity(value=1, unit=None), right=IRIdentifier(name="x"))
    with pytest.raises(DeferredQuantity) as pending:
        evaluate_quantity(expression, {})
    assert pending.value.names == {"x"}
    assert static_allocation_ratio(expression, {"x": IRQuantity(value=0.6, unit=None)}) == pytest.approx(0.4)
    assert evaluate_quantity(expression, {"x": IRString(value="bad")}) is None
    assert evaluate_quantity(IRIdentifier(name="x"), {"x": expression}) is None
    assert static_allocation_ratio(IRQuantity(value=60, unit="%"), {}) == pytest.approx(0.6)


@pytest.mark.parametrize("value", [1.1, -0.1, 0.7, float("nan"), float("inf"), True])
def test_runtime_rejects_invalid_replayed_fate_without_committing_material(value):
    plan = replay(checked_plan(fate_source()))
    step = plan.plans[0].steps[-1]
    fates = step.args["component_fates"]["TEST_ANTIBODY"]
    fates["retentate"] = {"kind": "IRQuantity", "value": value, "unit": None}
    result = run(plan=plan, driver=StubDriver())
    assert not result.ok
    state = result.state.artifacts["material_state"]
    assert "result" not in state["indexed_bindings"]
    source = state["containers"][state["bindings"]["input"]]
    assert source["components"]["TEST_ANTIBODY"] == pytest.approx(0.01)


@pytest.mark.parametrize("x,ok", [(0.6, True), (1.2, False)])
def test_entry_argument_and_local_alias_are_checked_at_execution(x, ok):
    source = '''protocol T(x=0.6) {
      let input=tube(load=[content(kind=ContentKind.BIO_MOLECULE_OR_VIRUS,
        type=ContentType.PROTEIN,code="TEST_ANTIBODY"):10ug]);
      let fraction=x;
      let output=sep(sample=input,
        program=filtration_program(membrane=MembraneType.CONTAINER_SURFACE,
          drive=FiltrationDrive.ASPIRATION),
        component_fates={TEST_ANTIBODY:{filtrate:1-fraction,retentate:fraction}});
    }'''
    result = run(plan=checked_plan(source, entry_args_by_protocol={"T": {"x": x}}), driver=StubDriver())
    assert result.ok is ok, result.diagnostics
    state = result.state.artifacts["material_state"]
    if ok:
        outputs = state["indexed_bindings"]["output"]
        assert state["containers"][outputs["0"]]["components"]["TEST_ANTIBODY"] == pytest.approx(0.004)
        assert state["containers"][outputs["1"]]["components"]["TEST_ANTIBODY"] == pytest.approx(0.006)
    else:
        assert "output" not in state["indexed_bindings"]
        assert state["containers"][state["bindings"]["input"]]["components"]["TEST_ANTIBODY"] == pytest.approx(0.01)
