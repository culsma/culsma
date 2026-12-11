"""Shared checks: native inputs and protocol forwarding must agree."""
import pytest

from culsma.pipeline.parameter_validation import DEFAULT_PARAMETER_VALIDATOR, ParameterValidationError
from culsma.pipeline import ir_nodes as ir
from culsma.common.quantity_arithmetic import QuantityDimension
from culsma.common.value_contracts import UNRESOLVED_VALUE
from culsma.pipeline.quantity_evaluation import DeferredNumeric
from culsma.runtime.executor import run
from culsma.driver.stub import StubDriver
from culsma.domains.separation import MembraneType
from test_kernel_runtime import _build_plan_from_source


def use(kind='numeric', owner='', argument=''):
    return dict(kind=kind, owner=owner, argument=argument)


@pytest.mark.parametrize('value', [None, 'abc', True, float('nan')])
def test_numeric_input_uses_quantity_arithmetic_rules(value):
    with pytest.raises(ValueError):
        DEFAULT_PARAMETER_VALIDATOR.validate(use(), value)



@pytest.mark.parametrize('value', [0, 3.5, (10, 'uL')])
def test_numeric_input_accepts_native_numeric_types(value):
    DEFAULT_PARAMETER_VALIDATOR.validate(use(), value)



def test_transfer_and_centrifuge_use_native_units():
    DEFAULT_PARAMETER_VALIDATOR.validate(use('mutation_amount'), (10, 'uL'))
    with pytest.raises(ValueError, match='time'):
        DEFAULT_PARAMETER_VALIDATOR.validate(use('mutation_amount'), (10, 'min'))
    DEFAULT_PARAMETER_VALIDATOR.validate(use('argument', 'centrifuge_program', 'drive'), (1000, 'g'))
    with pytest.raises(ValueError):
        DEFAULT_PARAMETER_VALIDATOR.validate(use('argument', 'centrifuge_program', 'drive'), (10, 'uL'))



def test_static_value_and_ir_adaptation_keep_units_and_references_distinct():
    from culsma.pipeline.ir_nodes import IRQuantity, IRBoolean, IRString, IRList, IRRecord, IRCall
    from culsma.common.value_contracts import UNRESOLVED_VALUE
    assert DEFAULT_PARAMETER_VALIDATOR.ir_value((10,'uL'))==IRQuantity(10,'uL')
    assert DEFAULT_PARAMETER_VALIDATOR.ir_value(True)==IRBoolean(True)
    assert DEFAULT_PARAMETER_VALIDATOR.ir_value('x')==IRString('x')
    assert isinstance(DEFAULT_PARAMETER_VALIDATOR.ir_value([1]),IRList)
    assert isinstance(DEFAULT_PARAMETER_VALIDATOR.ir_value({'field':1}),IRRecord)
    assert isinstance(DEFAULT_PARAMETER_VALIDATOR.ir_value({'kind':'IRCall','name':'centrifuge_program','args':[]}),IRCall)
    assert DEFAULT_PARAMETER_VALIDATOR.static_value({'kind':'IRIdentifier','name':'pending'}) is UNRESOLVED_VALUE
    assert DEFAULT_PARAMETER_VALIDATOR.static_value({'kind':'IRQuantity','value':10,'unit':'uL'})==(10,'uL')
    values = {'kind': 'IRList', 'elements': [
        {'kind': 'IRString', 'value': 'CD3'},
        {'kind': 'IRList', 'elements': [{'kind': 'IRQuantity', 'value': 2, 'unit': None}]},
    ]}
    assert DEFAULT_PARAMETER_VALIDATOR.static_value(values) == ['CD3', [2]]
    assert DEFAULT_PARAMETER_VALIDATOR.static_value({'kind': 'IRList', 'elements': []}) == []
    values['elements'].append({'kind': 'IRIdentifier', 'name': 'pending'})
    assert DEFAULT_PARAMETER_VALIDATOR.static_value(values) is UNRESOLVED_VALUE



def test_program_and_enum_checks_use_existing_contracts():
    from culsma.domains.separation import MembraneType
    membrane=use('argument','filtration_program','membrane')
    DEFAULT_PARAMETER_VALIDATOR.validate(membrane,MembraneType.FILTER_MEMBRANE)
    with pytest.raises(ValueError):
        DEFAULT_PARAMETER_VALIDATOR.validate(membrane,'unregistered_membrane')
    program=use('program','sep','program')
    DEFAULT_PARAMETER_VALIDATOR.validate(program,{'kind':'IRCall','name':'centrifuge_program','args':[
        {'name':'drive','value':(1000,'g')}]})
    with pytest.raises(ValueError):
        DEFAULT_PARAMETER_VALIDATOR.validate(program,{'kind':'IRCall','name':'centrifuge_program','args':[]})



@pytest.mark.parametrize('value, expected', [
    ([1, 2], ir.IRList([ir.IRQuantity(1, None), ir.IRQuantity(2, None)])),
    ({'kind': 'IRString', 'value': 'ethanol'}, ir.IRString('ethanol')),
    ({'kind': 'IRBoolean', 'value': True}, ir.IRBoolean(True)),
    ({'kind': 'IRList', 'elements': [1, 2]}, ir.IRList([ir.IRQuantity(1, None), ir.IRQuantity(2, None)])),
    ({'kind': 'IRRecord', 'entries': {'flag': False}}, ir.IRRecord({'flag': ir.IRBoolean(False)})),
    ({'kind': 'IRIdentifier', 'name': 'x'}, ir.IRIdentifier('x')),
    ({'kind': 'IRMember', 'base': {'kind': 'IRIdentifier', 'name': 'm'}, 'member': 'value'},
     ir.IRMember(ir.IRIdentifier('m'), 'value')),
    ({'kind': 'IRBinary', 'op': '+', 'left': 1, 'right': 2}, ir.IRBinary('+', ir.IRQuantity(1, None), ir.IRQuantity(2, None))),
    ({'kind': 'IRUnary', 'op': '-', 'operand': 1}, ir.IRUnary('-', ir.IRQuantity(1, None))),
])
def test_ir_adaptation_preserves_each_value_shape(value, expected):
    assert DEFAULT_PARAMETER_VALIDATOR.ir_value(value) == expected


def test_quantity_check_defers_only_when_static_information_is_missing():
    checker = DEFAULT_PARAMETER_VALIDATOR
    kwargs = dict(expected=[QuantityDimension.TIME], non_quantity_code='kind',
                  mismatch_code='dimension', unknown_code='unit', label='duration', span=None, node_id='test')
    assert checker.validate_quantity_dimensions(ir.IRQuantity(2, 'min'), **kwargs) == []
    assert checker.validate_quantity_dimensions(ir.IRIdentifier('x'), **kwargs) == []
    assert checker.validate_quantity_dimensions(ir.IRQuantity(2, 'uL'), **kwargs)[0].code == 'dimension'
    assert checker.validate_quantity_dimensions(ir.IRBoolean(True), **kwargs)[0].code == 'kind'
    assert checker.coerce_quantity_like(ir.IRIdentifier('x')) is None
    assert checker.coerce_quantity_like(ir.IRQuantity(2, 'min')) == ir.IRQuantity(2, 'min')
    assert checker.resolve_bound_expr(ir.IRIdentifier('x'), {'x': ir.IRQuantity(2, 'min')}) == ir.IRQuantity(2, 'min')
    with pytest.raises(ValueError, match='resolved'):
        checker.check_numeric(use(), ir.IRIdentifier('x'))
    with pytest.raises(ParameterValidationError, match='resolved'):
        checker.normalize_runtime_arguments('AllocContainer', {'capacity': {'kind': 'IRIdentifier', 'name': 'x'}})


def test_program_field_checks_and_mutation_count_are_directly_callable():
    checker = DEFAULT_PARAMETER_VALIDATOR
    assert checker.typecheck_program_call(ir.IRCall('centrifuge_program', [ir.IRArg('drive', ir.IRQuantity(1000, 'g'))]),
                                         node_id='test', expr_bindings={}) == []
    assert checker.validate_program_quantity_field(ir.IRQuantity(1000, 'g'), field_name='drive',
        program_name='centrifuge_program', dimension='centrifuge_speed', span=None, node_id='test') == []
    assert checker.validate_centrifuge_speed_quantity(ir.IRQuantity(-1, 'rpm'), field_name='drive',
        program_name='centrifuge_program', span=None, node_id='test')[0].code == 'TYPE_PROGRAM_FIELD_VALUE_INVALID'
    assert checker.typecheck_thermal_program_call(ir.IRCall('thermal_program', [ir.IRArg('from', ir.IRQuantity(37, 'C'))]),
                                                 node_id='test') == []
    assert checker.validate_mutation_amount(ir.IRQuantity(1.5, 'cells'), expr_bindings={}, span=None,
                                           node_id='test')[0].code == 'TYPE_CELL_COUNT_VALUE_INVALID'
    assert checker.check_mutation_amount(use(), (10, 'uL')) == []


def test_shared_argument_requirements_come_from_existing_registries():
    checker = DEFAULT_PARAMETER_VALIDATOR
    assert checker.argument_requirements('tube', {'capacity': 'value'}) == [
        (use('argument', 'AllocContainer', 'capacity'), 'value')]
    assert checker.argument_requirements('sep', {'program': 'value'}) == [
        (use('program', 'sep', 'program'), 'value')]
    assert checker.argument_requirements('sep', {'sample': 'value'}) == [
        (use('reference', 'sep', 'sample'), 'value')]
    assert checker.argument_requirements('env', {'thermal': 'value'}) == [
        (use('environment', 'env', 'thermal'), 'value')]
    assert checker.argument_requirements('unregistered', {'x': 'value'}) == []
    assert checker.check_argument(use('argument', 'AllocContainer', 'capacity'), (10, 'uL')) == []
    assert checker.check_environment(use('environment', 'env', 'thermal'), (37, 'C')) == []
    assert checker.check_native_call(use('native_call', 'unregistered'), {}) == []
    assert checker.check_program(use('program', 'sep', 'program'), {
        'kind': 'IRCall', 'name': 'centrifuge_program',
        'args': [{'name': 'drive', 'value': (1000, 'g')}],
    }) == []
    with pytest.raises(ValueError, match='empty'):
        checker.validate(use(), None)
    with pytest.raises(ValueError, match='resolved'):
        checker.validate(use(), UNRESOLVED_VALUE)


@pytest.mark.parametrize('reference', [
    'existing_runtime_id',
    {'kind': 'IRIdentifier', 'name': 'created_later'},
    {'kind': 'container_ref', 'id': 'sample'},
    {'kind': 'unit_stream_ref', 'id': 'events'},
    {'kind': 'IRGroup', 'elements': [{'kind': 'IRIdentifier', 'name': 'sample'}]},
    {'kind': 'IRIndex', 'base': {'kind': 'IRIdentifier', 'name': 'group'}, 'index': 0},
    {'kind': 'IRMember', 'base': {'kind': 'IRIdentifier', 'name': 'tube'}, 'member': 'contents'},
    {'kind': 'IRSourcePartitionRef', 'source': {'kind': 'IRIdentifier', 'name': 'tube'}},
    {'kind': 'IRCall', 'name': 'plate', 'args': []},
    {'kind': 'IRCall', 'name': 'tube', 'runtime_ref': {'kind': 'IRIdentifier', 'name': 'tube'}},
    {'kind': 'container_group_ref', 'members': [{'kind': 'container_ref', 'id': 'tube'}]},
])
def test_reference_check_preserves_symbolic_and_runtime_reference_forms(reference):
    checker = DEFAULT_PARAMETER_VALIDATOR
    assert checker.check_reference(use('reference'), reference) == []
    assert checker.normalize_runtime_arguments('sep', {'sample': reference})['sample'] == reference


@pytest.mark.parametrize('reference', [None, 0, True, (10, 'uL'), {}, '', MembraneType.FILTER_MEMBRANE,
    {'kind': 'IRIdentifier', 'name': ''}, {'kind': 'container_ref'},
    {'kind': 'IRGroup', 'elements': [None]}, {'kind': 'IRCall', 'name': 'data_ref', 'args': []},
])
def test_native_and_forwarded_reference_checks_reject_nonreferences(reference):
    checker = DEFAULT_PARAMETER_VALIDATOR
    with pytest.raises(ValueError):
        checker.validate(use('reference'), reference)
    with pytest.raises(ParameterValidationError):
        checker.normalize_runtime_arguments('sep', {'sample': reference})
    with pytest.raises(ParameterValidationError):
        checker.normalize_runtime_arguments('Mutation', {'target': 'destination', 'sources': [
            {'kind': 'IRPair', 'left': reference, 'right': (10, 'uL')}]})


def test_mutation_requirements_share_ast_ir_and_runtime_slot_contracts():
    from culsma.parser.ast_nodes import PairExpr, Identifier, Quantity
    checker = DEFAULT_PARAMETER_VALIDATOR
    for pair in (PairExpr(Identifier('source'), Quantity(10, 'uL')),
                 ir.IRPair(ir.IRIdentifier('source'), ir.IRQuantity(10, 'uL')),
                 {'kind': 'IRPair', 'left': 'source', 'right': (10, 'uL')}):
        requirements = checker.mutation_requirements('target', [pair])
        assert [(u['kind'], u['argument']) for u, _ in requirements] == [
            ('reference', 'target'), ('mutation_amount', 'amount'), ('reference', 'source')]
    assert checker.mutation_requirements('target', ['source']) == [
        (use('reference', 'Mutation', 'target'), 'target'),
        (use('reference', 'Mutation', 'source'), 'source')]


@pytest.mark.parametrize('owner, name, value', [
    ('AllocContainer', 'capacity', (10, 'min')),
    ('centrifuge_program', 'drive', (10, 'uL')),
    ('centrifuge_program', 'drive', (0, 'g')),
    ('filtration_program', 'membrane', 'not_a_membrane'),
])
def test_native_and_forwarded_slot_checks_reject_the_same_values(owner, name, value):
    checker = DEFAULT_PARAMETER_VALIDATOR
    with pytest.raises((TypeError, ValueError)):
        checker.normalize_runtime_arguments(owner, {name: value})
    with pytest.raises((TypeError, ValueError)):
        checker.validate(use('argument', owner, name), value)


BASE = '''
let sample=tube(capacity=1mL,load=[content(kind=formulation,type=buffer,code="PBS"):100uL]);
let schema=data_schema(label="Input",fields=["value"]);
let m=phy(sample=sample,quantity=customized,schema_ref=schema);
'''


def test_complete_contract_defaults_and_nullability_apply_to_both_boundaries():
    from culsma.common.parameter_contracts import CallParameterContract, ParameterSpec
    from culsma.common.enum_parameters import EnumParameter
    from culsma.domains.agitation import AgitationMode
    from culsma.pipeline.parameter_validation import ParameterValidation

    contract = CallParameterContract.from_parameters({
        'mode': ParameterSpec(EnumParameter(AgitationMode), nullable=True,
                              default=AgitationMode.ROTATION),
    })
    checker = ParameterValidation(call_contracts={'example': contract})
    assert checker.validate_call('example', {}) == {'mode': AgitationMode.ROTATION}
    assert checker.validate_call('example', {'mode': None}) == {'mode': None}
    requirement, value = checker.argument_requirements('example', {'mode': None})[0]
    checker.validate(requirement, value)


@pytest.mark.parametrize('action, value, valid', [
    ('agit(sample=source,mode=AgitationMode.ROTATION,duration=x,rate=20rpm);', (1, 'min'), True),
    ('agit(sample=source,mode=AgitationMode.ROTATION,duration=x,rate=20rpm);', (-1, 'min'), False),
    ('let dest=tube(capacity=x);', (50, 'uL'), True),
    ('let dest=tube(capacity=x);', (50, 'min'), False),
    ('let dest=tube(capacity=x);', None, False),
    ('let dest=tube(capacity=1mL); dest << [source:x];', (10, 'uL'), True),
    ('let dest=tube(capacity=1mL); dest << [source:x];', (10, 'min'), False),
    ('sep(sample=source,program=centrifuge_program(drive=x));', (1000, 'g'), True),
    ('sep(sample=source,program=centrifuge_program(drive=x));', (1000, 'uL'), False),
    ('sep(sample=source,program=centrifuge_program(drive=x));', None, False),
    ('with env(thermal=x,duration=1min) {hold(source);}', (37, 'C'), True),
    ('with env(thermal=x,duration=1min) {hold(source);}', (37, 'uL'), False),
    ('let dest=tube(capacity=1mL); dest << [x:10uL];', None, False),
    ('let dest=tube(capacity=1mL); dest << [x:10uL];', 10, False),
    ('sep(sample=x,program=centrifuge_program(drive=1000g));', None, False),
    ('sep(sample=x,program=centrifuge_program(drive=1000g));', 10, False),
])
def test_direct_and_protocol_forwarded_runtime_inputs_agree(action, value, valid):
    import re
    direct = BASE + re.sub(r'\bx\b', 'm.result.value', action.replace('source', 'sample'))
    forwarded = f'protocol Apply(source,x) {{{action}}}' + BASE + 'Apply(source=sample,x=m.result.value);'
    for source, expected_errors in (
        (direct, {'RT_PARAMETER_INVALID', 'RT_EXTERNAL_ENUM_INVALID', 'RT_ENV_ARGUMENT_INVALID'}),
        (forwarded, {'RT_PROTOCOL_INPUT_INVALID'}),
    ):
        result = run(plan=_build_plan_from_source(source), driver=StubDriver(op_payloads={'phy': {'result': {'value': value}}}))
        assert result.ok is valid, [(d.code, d.message) for d in result.diagnostics]
        if not valid:
            assert any(d.code in expected_errors for d in result.diagnostics), [(d.code, d.message) for d in result.diagnostics]
