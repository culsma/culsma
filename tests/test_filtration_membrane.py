"""The filtration medium selects valid drives and the scope of material fates."""
import pytest

from culsma.domains.separation import (
    FILTRATION_DRIVES, MEMBRANES, FiltrationDrive, FiltrationDriveBase, FiltrationPairRule, MembraneType,
)
from culsma.driver.stub import StubDriver
from culsma.pipeline.external_boundary import DEFAULT_EXTERNAL_PARAMETER_NORMALIZER as NORMALIZER, ExternalEnumCodec
from culsma.runtime.material.args import call_arg_value
from driver_doubles import StepRecorder, PreparedRecorder
from culsma.pipeline.plan import lower_ir_to_plan
from culsma.runtime.executor import run
from culsma.scientific_model.material.classification import CalculationGroup
from culsma.scientific_model.material.rulebook import resolve_separation_fate_rule
from test_remaining_external_enums import checked_plan, compile_source, replay


VALID_PAIRS = {
    ("CONTAINER_SURFACE", "ASPIRATION"), ("CONTAINER_SURFACE", "CELL_LIFTER"),
    ("FILTER_MEMBRANE", "PRESSURE"), ("FILTER_MEMBRANE", "ASPIRATION"),
    ("GEL_MATRIX", "ASPIRATION"),
}


@pytest.mark.parametrize("drive", ['"historical_label"', 'historical_label'])
def test_filter_pair_requires_a_registered_drive(drive):
    program = f'filtration_program(membrane=MembraneType.FILTER_MEMBRANE, drive={drive})'
    _, semantic, _ = compile_source(f'protocol T {{ let p={program}; }}')
    assert "SEM_INVALID_PROGRAM_ARG_VALUE" in {d.code for d in semantic.diagnostics}
    value = NORMALIZER.resolve_member("historical_label", FILTRATION_DRIVES).value
    assert not isinstance(value, FiltrationDriveBase)


@pytest.mark.parametrize("medium", MembraneType)
@pytest.mark.parametrize("drive", FiltrationDrive)
def test_medium_drive_matrix_at_source_and_domain(medium, drive):
    args = {"membrane": medium, "drive": drive}
    source = f'''protocol T {{
      let medium = MembraneType.{medium.name};
      let drive = FiltrationDrive.{drive.name};
      let p = filtration_program(membrane=medium, drive=drive);
    }}'''
    _, semantic, typed = compile_source(source)
    assert typed.ok
    if (medium.name, drive.name) in VALID_PAIRS:
        FiltrationPairRule().validate(args, args.keys())
        assert semantic.ok
    else:
        with pytest.raises(ValueError, match="Unsupported filtration pair"):
            FiltrationPairRule().validate(args, args.keys())
        assert "SEM_INVALID_PROGRAM_ARG_VALUE" in {d.code for d in semantic.diagnostics}


@pytest.mark.parametrize("medium,expected", [
    ('"0.2um"', "0.2um"), ('"pvdf"', "pvdf"),
    ('MembraneType.FILTER_MEMBRANE', {"kind": "ExternalEnum", "enum": "MembraneType", "member": "FILTER_MEMBRANE"}),
])
def test_physical_filter_descriptor_survives_plan_replay(medium, expected):
    source = f'''protocol T {{
      let source=tube();
      let split=sep(sample=source, program=filtration_program(membrane={medium}, drive=FiltrationDrive.PRESSURE));
    }}'''
    plan = replay(checked_plan(source))
    args = plan.plans[0].steps[-1].args["program"]["args"]
    assert next(arg["value"] for arg in args if arg["name"] == "membrane") == expected
    result = run(plan=plan, driver=StubDriver())
    assert result.ok, result.diagnostics


@pytest.mark.parametrize("medium", ["typo", MembraneType.GEL_MATRIX, FiltrationDrive.PRESSURE])
def test_bound_and_replayed_membrane_is_validated(medium):
    source = '''protocol T(m=MembraneType.FILTER_MEMBRANE) {
      let source=tube();
      let split=sep(sample=source, program=filtration_program(membrane=m, drive=FiltrationDrive.PRESSURE));
    }'''
    compiled, _, _ = compile_source(source)
    bad = medium if type(medium) is str else ExternalEnumCodec().encode(medium)
    override = {"T": {"m": medium}}
    assert "PLAN_EXTERNAL_ENUM_INVALID" in {d.code for d in lower_ir_to_plan(
        compiled.ir, entry_args_by_protocol=override).diagnostics}
    plan = replay(checked_plan(source))
    args = plan.plans[0].steps[-1].args["program"]["args"]
    next(arg for arg in args if arg["name"] == "membrane")["value"] = bad
    result = run(plan=plan, driver=StubDriver())
    assert not result.ok
    assert "RT_EXTERNAL_ENUM_INVALID" in {d.code for d in result.diagnostics}


def test_surface_release_uses_the_same_identity_for_typed_and_old_inputs():
    expected = (MembraneType.CONTAINER_SURFACE, FiltrationDrive.CELL_LIFTER)
    for medium, drive in (expected, ("well_surface", "cell_lifter")):
        assert NORMALIZER.resolve_member(medium, MEMBRANES).value is expected[0]
        assert NORMALIZER.resolve_member(drive, FILTRATION_DRIVES).value is expected[1]
    assert MEMBRANES.decode("adherent_cell_surface") is MembraneType.CONTAINER_SURFACE
    assert MEMBRANES.decode("gel_retention") is MembraneType.GEL_MATRIX


@pytest.mark.parametrize("medium,drive", [
    ("FILTER_MEMBRANE", "ASPIRATION"), ("FILTER_MEMBRANE", "PRESSURE"),
    ("GEL_MATRIX", "ASPIRATION"), ("CONTAINER_SURFACE", "CELL_LIFTER"),
    ("CONTAINER_SURFACE", "ASPIRATION"),
])
@pytest.mark.parametrize("relation,group,retained", [
    ("membrane_bound", CalculationGroup.CONTEXT_DEPENDENT_TARGET, False),
    ("free", CalculationGroup.MOBILE_PHASE, False),
    ("free", CalculationGroup.SEDIMENTABLE_MATERIAL, True),
    ("free", CalculationGroup.CAPTURE_SUPPORT, True),
    ("free", CalculationGroup.CONTEXT_DEPENDENT_TARGET, True),
    ("free", CalculationGroup.CONTEXT_DEPENDENT_TARGET, False),
])
def test_builtin_fate_scope_for_each_legal_operation(medium, drive, relation, group, retained):
    from culsma.pipeline.program_registry import get_program_outputs
    from culsma.runtime.material.separation_fate import resolve_separation_operation_contract

    program = {"name": "filtration_program", "args": [
        {"kind": "IRArg", "name": "membrane", "value": MembraneType[medium]},
        {"kind": "IRArg", "name": "drive", "value": FiltrationDrive[drive]},
    ]}
    operation = resolve_separation_operation_contract(program, outputs=get_program_outputs(program["name"]))
    match = resolve_separation_fate_rule(
        program_kind=program["name"], group=group, current_relation=relation,
        filter_medium="membrane" in operation.preserved_association_slots, gel_bath=operation.gel_bath,
        free_phase_passes=operation.free_phase_passes, filter_retains=retained,
    )
    expected = None
    if medium == "FILTER_MEMBRANE":
        if relation == "membrane_bound" or retained:
            expected = (0., 1.)
        elif group is CalculationGroup.MOBILE_PHASE:
            expected = (1., 0.)
    elif relation == "free" and drive == "ASPIRATION":
        if medium == "CONTAINER_SURFACE" or group is CalculationGroup.MOBILE_PHASE:
            expected = (1., 0.)
    assert (match.ordered_fractions if match else None) == expected


def test_typed_filter_membrane_computes_material_fates_without_authored_ratios():
    plan = checked_plan('''protocol T {
      let source = tube(label = "FilterSource", capacity = 300uL, load = [
        content(kind = bio_molecule_or_virus, type = dna, code = "DNA",
          attrs = { filter_retains: true }):10ug,
        content(kind = formulation, type = buffer, code = "BUFFER"):100uL
      ]);
      let output = sep(sample = source, program = filtration_program(
        membrane = MembraneType.FILTER_MEMBRANE,
        drive = FiltrationDrive.PRESSURE));
    }''')

    result = run(plan=plan, driver=StubDriver())

    assert result.ok, result.diagnostics
    state = result.state.artifacts["material_state"]
    output_ids = state["indexed_bindings"]["output"]
    filtrate = state["containers"][output_ids["0"]]
    retentate = state["containers"][output_ids["1"]]
    assert filtrate["components"] == {"DNA": 0.0, "BUFFER": 100.0}
    assert retentate["components"] == {"DNA": 0.01, "BUFFER": 0.0}


def test_typed_gel_matrix_removes_mobile_bath_without_authored_ratios():
    plan = checked_plan('''protocol T {
      let bath = chamber(label = "GelBath", capacity = 10mL, open = true, load = [
        content(kind = formulation, type = buffer, code = "BUFFER"):5mL
      ]);
      let output = sep(sample = bath, program = filtration_program(
        membrane = MembraneType.GEL_MATRIX,
        drive = FiltrationDrive.ASPIRATION));
    }''')

    result = run(plan=plan, driver=StubDriver())

    assert result.ok, result.diagnostics
    state = result.state.artifacts["material_state"]
    output_ids = state["indexed_bindings"]["output"]
    filtrate = state["containers"][output_ids["0"]]
    retentate = state["containers"][output_ids["1"]]
    assert filtrate["components"] == {"BUFFER": 5000.0}
    assert retentate["components"] == {"BUFFER": 0.0}


@pytest.mark.parametrize("driver_type", [StepRecorder, PreparedRecorder])
@pytest.mark.parametrize("medium,drive", sorted(VALID_PAIRS))
def test_driver_request_preserves_filtration_pair(driver_type, medium, drive):
    plan = checked_plan(f'''protocol T {{
      let input=tube();
      let split=sep(sample=input, program=filtration_program(
        membrane=MembraneType.{medium}, drive=FiltrationDrive.{drive}));
    }}''')
    result = run(plan, driver_type())
    assert result.ok, result.diagnostics
    request, = [e.payload["driver_payload"] for e in result.events
                if e.kind == "STEP_COMPLETED" and e.payload.get("driver_payload", {}).get("op") == "sep"]
    program = request["args"]["program"]
    assert NORMALIZER.resolve_member(call_arg_value(program, "membrane"), MEMBRANES).value is MembraneType[medium]
    assert NORMALIZER.resolve_member(call_arg_value(program, "drive"), FILTRATION_DRIVES).value is FiltrationDrive[drive]


@pytest.mark.parametrize("medium,accepted", [
    ("MembraneType.FILTER_MEMBRANE", True), ('"silica"', True),
    ("MembraneType.CONTAINER_SURFACE", False), ('"gel_retention"', False),
])
def test_centrifugal_drive_requires_physical_membrane(medium, accepted):
    source = f'protocol T {{ let p=centrifugal_filtration_program(membrane={medium},drive=8000g); }}'
    _, semantic, typed = compile_source(source)
    assert typed.ok
    assert semantic.ok is accepted


def test_descriptor_metadata_is_limited_to_resolved_legacy_filter_spellings():
    from culsma.pipeline.compat.external_enums import preserved_legacy_spelling

    assert preserved_legacy_spelling({"kind": "IRString", "value": "0.2um"}, MEMBRANES) == "0.2um"
    assert preserved_legacy_spelling({"kind": "IRIdentifier", "name": "silica"}, MEMBRANES) == "silica"
    assert preserved_legacy_spelling({"kind": "IRIdentifier", "name": "silica", "bound": True}, MEMBRANES) is None
    assert preserved_legacy_spelling({"kind": "ExternalEnum", "value": "pvdf"}, MEMBRANES) is None
    assert preserved_legacy_spelling("unknown_filter", MEMBRANES) is None
