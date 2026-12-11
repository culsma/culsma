"""Complete data/marker contracts share the stream call boundary."""
import subprocess
import sys

import pytest

from culsma.enum_services import CALL_PARAMETER_CONTRACTS
from culsma.language.data.contracts import DataKind
from culsma.language.stream.contracts import ObservationUnit
from culsma.pipeline.parameter_validation import DEFAULT_PARAMETER_VALIDATOR
from culsma.pipeline.validate.operations import call_contract_for_name
from culsma.runtime.executor import run
from culsma.driver.stub import StubDriver
from test_kernel_runtime import _build_plan_from_source
from test_parameter_validation import BASE
from test_protocol_inputs import replace_body_action


@pytest.mark.parametrize('owner,arguments', [
    ('markers', {'items': ['CD3', 'CD19']}),
    ('data_schema', {'label': 'Observation', 'fields': ['signal', {'open': 'metadata'}]}),
    ('data_group_ref', {'kind': DataKind.OBSERVATION}),
])
def test_signature_and_checks_come_from_one_contract(owner, arguments):
    contract = CALL_PARAMETER_CONTRACTS[owner]
    assert call_contract_for_name(owner, operations={}) == (set(arguments), set(arguments))
    assert DEFAULT_PARAMETER_VALIDATOR.validate_call(owner, arguments) == arguments
    uses = DEFAULT_PARAMETER_VALIDATOR.argument_requirements(owner, arguments)
    assert {use['argument'] for use, _ in uses} == set(arguments)
    for use, value in uses:
        DEFAULT_PARAMETER_VALIDATOR.validate(use, value)
    for name in arguments:
        with pytest.raises(ValueError, match='Missing required'):
            contract.bind_arguments({k: v for k, v in arguments.items() if k != name})
    with pytest.raises(ValueError, match='Unknown'):
        contract.bind_arguments({**arguments, 'typo': 1})
    with pytest.raises(ValueError, match='Duplicate'):
        contract.bind_arguments([*arguments.items(), *arguments.items()])


@pytest.mark.parametrize('action,value', [
    ('let p=markers([x]);', None),
    ('let p=markers([x]);', 42),
    ('let p=markers([x]);', ['CD3', 42]),
    ('let output_schema=data_schema(label=x,fields=["count"]);', None),
    ('let output_schema=data_schema(label=x,fields=["count"]);', 42),
    ('let output_schema=data_schema(label="Observation",fields=x);', None),
    ('let output_schema=data_schema(label="Observation",fields=x);', 'count'),
    ('let records=data_group_ref(kind=x);', None),
    ('let records=data_group_ref(kind=x);', ObservationUnit.SINGLE_CELL),
])
def test_invalid_inputs_fail_directly_and_at_protocol_entry_before_transfer(action, value):
    driver = StubDriver(op_payloads={'phy': {'result': {'value': value}}})
    direct = BASE + action.replace('x', 'm.result.value')
    result = run(plan=_build_plan_from_source(direct), driver=driver)
    assert not result.ok
    assert any(d.code in {'RT_PARAMETER_INVALID', 'RT_EXTERNAL_ENUM_INVALID'} for d in result.diagnostics)
    for on_error in ('abort', 'continue'):
        forwarded = run(plan=_build_plan_from_source(replace_body_action(action)), driver=driver, on_error=on_error)
        assert not forwarded.ok
        assert any(d.code == 'RT_PROTOCOL_INPUT_INVALID' for d in forwarded.diagnostics)
        containers = forwarded.state.artifacts['material_state']['containers']
        assert [c['volume_uL'] for c in containers.values()] == [100]


def test_migrated_calls_and_legacy_data_reference_coexist_in_one_protocol():
    source = '''
    protocol Observe(sample,names,title,fields,kind) {
      let panel=markers([names]);
      let schema=data_schema(label=title,fields=fields);
      let records=data_group_ref(kind=kind);
      let observation=data_ref(kind=kind,subject_ref=sample,schema_ref=schema);
      let events=stream(sample=sample,unit=ObservationUnit.SINGLE_CELL,panel=panel);
      return events;
    }
    let source=tube();
    let events=Observe(sample=source,names="CD3",title="Observation",
                       fields=["count"],kind=DataKind.OBSERVATION);
    '''
    result = run(plan=_build_plan_from_source(source), driver=StubDriver())
    assert result.ok, result.diagnostics
    bindings = result.state.artifacts['local_bindings']
    assert bindings['events']['panel_ref']['items'] == ['CD3']
    assert bindings['events']['source_ref'] == result.state.artifacts['material_state']['bindings']['source']
    observation = next(v for v in bindings.values() if isinstance(v, dict) and v.get('kind') == 'data_ref')
    assert observation['result'] == {'count': None}
    group = next(v for v in bindings.values() if isinstance(v, dict) and v.get('kind') == 'data_group_ref')
    assert group['data_kind'] == 'observation'
    assert group['items'] == []


def test_data_contract_import_is_light_and_old_registry_identity_is_preserved():
    code = '''
import sys
from culsma.language.data import contracts
from culsma.domains import data
assert data.DataKind is contracts.DataKind
assert data.DATA_KINDS is contracts.DATA_KINDS
assert not any(name.startswith(('culsma.pipeline', 'culsma.runtime', 'culsma.enum_services')) for name in sys.modules)
'''
    result = subprocess.run([sys.executable, '-c', code], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
