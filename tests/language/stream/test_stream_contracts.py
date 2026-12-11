"""Stream's complete call contract through the shared, injected boundary."""
import subprocess
import sys

import pytest

from culsma.language.stream.contracts import STREAM_CONTRACT, ObservationUnit, OBSERVATION_UNITS
from culsma.pipeline.parameter_validation import ParameterValidation, DEFAULT_PARAMETER_VALIDATOR, ParameterValidationError
from culsma.pipeline.validate.operations import call_contract_for_name
from culsma.runtime.executor import run
from culsma.driver.stub import StubDriver
from test_kernel_runtime import _build_plan_from_source
from test_protocol_inputs import replace_body_action


def test_all_stream_parameters_share_one_signature_and_boundary_registration():
    assert set(STREAM_CONTRACT.parameters) == {'sample', 'unit', 'panel'}
    assert STREAM_CONTRACT.fields == {'unit': OBSERVATION_UNITS}
    assert call_contract_for_name('stream', operations={}) == ({'sample', 'unit'}, {'sample', 'unit', 'panel'})
    checker = ParameterValidation(call_contracts={'renamed_stream': STREAM_CONTRACT})
    assert checker.validate_call('renamed_stream', {'sample': 'tube', 'unit': 'single_cell'}) == {
        'sample': 'tube', 'unit': ObservationUnit.SINGLE_CELL}
    assert [use['argument'] for use, _ in checker.argument_requirements('renamed_stream', {
        'sample': 'tube', 'unit': 'single_cell', 'panel': 'panel'})] == ['sample', 'unit', 'panel']
    with pytest.raises(ParameterValidationError, match='No complete'):
        checker.validate_call('not_registered', {})


@pytest.mark.parametrize('field,value', [
    ('sample', None), ('sample', 10), ('sample', {'kind': 'unit_stream_ref', 'id': 'events'}),
    ('unit', None), ('unit', 10), ('panel', None), ('panel', 10),
    ('panel', {'kind': 'container_ref', 'id': 'tube'}),
])
def test_every_stream_slot_is_checked_by_native_and_forwarded_calls(field, value):
    checker = DEFAULT_PARAMETER_VALIDATOR
    arguments = {'sample': 'tube', 'unit': ObservationUnit.SINGLE_CELL, field: value}
    with pytest.raises((TypeError, ValueError)):
        checker.normalize_runtime_arguments('stream', arguments)
    use, _ = next((use, v) for use, v in checker.argument_requirements('stream', arguments)
                  if use['argument'] == field)
    with pytest.raises((TypeError, ValueError)):
        checker.validate(use, value)


@pytest.mark.parametrize('slot', ['sample', 'unit', 'panel'])
@pytest.mark.parametrize('on_error', ['abort', 'continue'])
def test_invalid_stream_input_stops_protocol_before_earlier_transfer(slot, on_error):
    arguments = {'sample': 'source', 'unit': 'ObservationUnit.SINGLE_CELL', slot: 'x'}
    action = 'let events=stream(' + ','.join(f'{key}={value}' for key, value in arguments.items()) + ');'
    result = run(plan=_build_plan_from_source(replace_body_action(action)), driver=StubDriver(), on_error=on_error)
    assert not result.ok
    assert any(d.code == 'RT_PROTOCOL_INPUT_INVALID' for d in result.diagnostics)
    assert [c['volume_uL'] for c in result.state.artifacts['material_state']['containers'].values()] == [100]


@pytest.mark.parametrize('selection', ['a', 'samples[0]', 'Pick(sample=a)'])
def test_single_and_indexed_container_inputs_preserve_source_identity(selection):
    source = f'''
    protocol Pick(sample) {{ return sample; }}
    protocol Observe(sample) {{
      let panel=markers(["CD3"]);
      let events=stream(sample=sample,unit=ObservationUnit.SINGLE_CELL,panel=panel);
      return events;
    }}
    let a=tube(); let b=tube(); let samples=group([a,b]);
    let events=Observe(sample={selection});
    return events;
    '''
    result = run(plan=_build_plan_from_source(source), driver=StubDriver())
    assert result.ok, result.diagnostics
    stream = result.state.artifacts['local_bindings']['events']
    assert stream['source_ref'] == result.state.artifacts['material_state']['bindings']['a']
    assert stream['panel_ref']['items'] == ['CD3']


def test_group_input_is_rejected_instead_of_losing_provenance():
    source = 'let a=tube(); let b=tube(); let events=stream(sample=group([a,b]),unit=single_cell);'
    result = run(plan=_build_plan_from_source(source), driver=StubDriver())
    assert not result.ok
    assert any(d.code == 'RT_PARAMETER_INVALID' for d in result.diagnostics)
    assert 'events' not in result.state.artifacts.get('local_bindings', {})


def test_missing_runtime_sample_is_rejected_at_the_direct_call():
    source = '''
    let a=tube();
    let schema=data_schema(label="Input",fields=["value"]);
    let m=phy(sample=a,quantity=customized,schema_ref=schema);
    let events=stream(sample=m.result.value,unit=ObservationUnit.SINGLE_CELL);
    '''
    result = run(plan=_build_plan_from_source(source), driver=StubDriver())
    assert not result.ok
    assert any(d.code == 'RT_PARAMETER_INVALID' for d in result.diagnostics)
    assert 'events' not in result.state.artifacts.get('local_bindings', {})


def test_builder_requires_a_checked_reference():
    from culsma.runtime.stream_values import StreamValueBuilder
    from culsma.runtime.state import RuntimeState

    with pytest.raises(ValueError, match='checked container reference'):
        StreamValueBuilder.build({'sample': None}, RuntimeState())


def test_contract_imports_are_light_and_legacy_imports_keep_identity():
    code = '''
import sys
from culsma.language.stream import contracts
from culsma.domains import stream
assert stream.ObservationUnit is contracts.ObservationUnit
assert stream.CALL_PARAMETER_CONTRACTS is contracts.CALL_PARAMETER_CONTRACTS
assert not any(name.startswith(('culsma.pipeline', 'culsma.runtime', 'culsma.enum_services')) for name in sys.modules)
'''
    result = subprocess.run([sys.executable, '-c', code], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
