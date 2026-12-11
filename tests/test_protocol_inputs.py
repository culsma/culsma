"""Protocol input inference and shared native-slot validation."""
from dataclasses import dataclass, field
from copy import deepcopy

import pytest

from culsma.parser.parser import parse
from culsma.pipeline import ir_nodes as ir
from culsma.pipeline.protocol_inputs import ProtocolInputInference, map_protocol_inputs
from culsma.pipeline.parameter_validation import DEFAULT_PARAMETER_VALIDATOR
from culsma.runtime.protocol_inputs import ProtocolInputChecker
from culsma.runtime.values import RuntimeValueResolver
from culsma.runtime.state import RuntimeState
from culsma.pipeline.plan_nodes import PlanStep
from culsma.driver.stub import StubDriver
from culsma.runtime.executor import run
from test_kernel_runtime import _build_plan_from_source


@dataclass
class RecordingDriver(StubDriver):
    calls: list = field(default_factory=list)

    def execute(self, step):
        self.calls.append(step.op)
        return super().execute(step)


def infer(body, params='x'):
    protocol = parse(f'protocol P({params}) {{ {body} }}').protocols[0]
    return ProtocolInputInference([p.name for p in protocol.params]).infer(protocol)


def use(kind='numeric', owner='', argument=''):
    return dict(kind=kind, owner=owner, argument=argument)


@pytest.mark.parametrize('body, kinds', [
    ('let y=x*10;', ['numeric']),
    ('let z=x; let y=z+2;', ['numeric']),
    ('return x;', []),
    ('if false {let y=x*10;}', []),
    ('repeat 0 {let y=x*10;}', []),
    ('x=10; let y=x*10;', []),
    ('if true {x=10;} let y=x*10;', []),
    ('let m=phy(sample=x,quantity=customized,schema_ref=s); let y=m.result.value*10;', ['reference']),
    ('dest << [source:x];', ['mutation_amount']),
    ('dest << [x:10uL];', ['reference']),
    ('x << [source:10uL];', ['reference']),
    ('dest << [x];', ['reference']),
    ('let local=tube(capacity=1mL); local << [x:10uL];', ['reference']),
    ('let local=tube(capacity=1mL); let y=x*local.contents.volume;', ['numeric']),
    ('sep(sample=s,program=centrifuge_program(drive=x));', ['program', 'argument']),
    ('sep(sample=s,program=x);', ['program']),
    ('let p=markers([x]);', ['argument']),
])
def test_infer_only_entry_stable_unconditional_uses(body, kinds):
    assert [u['kind'] for u in infer(body)['uses']] == kinds


def test_entry_list_projection_preserves_ast_and_ir_shape_and_defers_live_values():
    from culsma.parser import ast_nodes as ast
    from culsma.pipeline import ir_nodes as ir

    inference = ProtocolInputInference(['x'])
    for list_type, name_type, text_type, member_type in (
        (ast.ListLiteral, ast.Identifier, ast.StringLiteral, ast.MemberExpr),
        (ir.IRList, ir.IRIdentifier, ir.IRString, ir.IRMember),
    ):
        expression = list_type([name_type('alias'), list_type([text_type('label')])])
        projected = inference.entry_expression(expression, {'alias': name_type('x')})
        assert isinstance(projected, list_type)
        assert projected.elements[0].name == 'x'
        assert projected.elements[1].elements[0].value == 'label'
        assert expression.elements[0].name == 'alias'
        assert inference.entry_expression(list_type([]), {}) == list_type([])
        assert inference.entry_expression(list_type([name_type('body_local')]), {}) is None
        assert inference.entry_expression(list_type([member_type(name_type('sample'), 'volume')]), {}) is None


def test_nested_parameter_forwarding_uses_callee_contract():
    program = parse('protocol Inner(amount) {d << [s:amount];} protocol Outer(x) {Inner(amount=x);}')
    outer = program.protocols[1]
    contract = ProtocolInputInference(['x'], {p.name:p for p in program.protocols}).infer(outer)
    assert contract['uses'][0]['kind'] == 'mutation_amount'
    assert contract['uses'][0]['parameters'] == ['x']


def test_map_does_not_change_original_contract():
    contract = infer('let y=x*2;')
    mapped = map_protocol_inputs(contract, lambda v: 'translated')
    assert mapped['uses'][0]['expression'] == 'translated'
    assert contract['uses'][0]['expression'].left.name == 'x'
    assert contract['uses'][0]['expression'].right.value == 2
    assert map_protocol_inputs(None, lambda v:v) is None


SOURCE = '''
protocol Consume(source, x) {
  let dest=tube(capacity=1mL);
  dest << [source:10uL];
  let schema=data_schema(label="Derived",fields=["count"]);
  let result=data_ref(kind=count_summary,schema_ref=schema);
  result.result.count=x*10;
  return value=dest;
}
let sample=tube(capacity=1mL,load=[content(kind=formulation,type=buffer,code="PBS"):100uL]);
let schema=data_schema(label="Input",fields=["value"]);
let m=phy(sample=sample,quantity=customized,schema_ref=schema);
let result=Consume(source=sample,x=m.result.value);
'''


@pytest.mark.parametrize('value', [None, 'wrong', True])
@pytest.mark.parametrize('on_error', ['abort', 'continue'])
def test_bad_input_prevents_body_side_effects(value, on_error):
    plan = _build_plan_from_source(SOURCE)
    driver = RecordingDriver(op_payloads={'phy':{'result':{'value':value}}})
    result = run(plan=plan,driver=driver,on_error=on_error)
    assert not result.ok
    assert any(d.code=='RT_PROTOCOL_INPUT_INVALID' for d in result.diagnostics)
    diagnostic = next(d for d in result.diagnostics if d.code == 'RT_PROTOCOL_INPUT_INVALID')
    assert 'phy[' in diagnostic.message and '.result.value' in diagnostic.message
    assert 'Mutation' not in driver.calls
    assert [c['volume_uL'] for c in result.state.artifacts['material_state']['containers'].values()] == [100]


def test_valid_input_and_serialized_check_pass():
    plan = _build_plan_from_source(SOURCE)
    driver = RecordingDriver(op_payloads={'phy':{'result':{'value':1000}}})
    result = run(plan=plan,driver=driver)
    assert result.ok, result.diagnostics
    assert 'check_protocol_inputs' not in driver.calls
    assert [c['volume_uL'] for c in result.state.artifacts['material_state']['containers'].values()] == [90,10]
    assert any(step['op']=='check_protocol_inputs' for step in plan.to_dict()['plans'][0]['steps'])


@pytest.mark.parametrize('body', ['return value=x;', 'if false {let n=x*2;} return value=x;'])
def test_null_passthrough_and_unused_branch_remain_legal(body):
    source=SOURCE.replace(SOURCE[SOURCE.index('  let dest'):SOURCE.index('\n}\n')], body)
    plan = _build_plan_from_source(source)
    result = run(plan=plan,driver=StubDriver())
    assert result.ok, result.diagnostics
    assert not any(s.op=='check_protocol_inputs' for s in plan.plans[0].steps)


def test_direct_runtime_checker_is_read_only():
    checker=ProtocolInputChecker()
    state=RuntimeState(artifacts={'local_bindings':{'x':None}})
    expression={'kind':'IRIdentifier','name':'x'}
    step=PlanStep('call','check_protocol_inputs',args={'protocol':'P','uses':[
        {**use(), 'expression':expression,'parameters':['x']}]})
    assert checker.read(expression,RuntimeValueResolver(),state) is None
    assert checker.diagnostics(step,RuntimeValueResolver(),state)[0].code=='RT_PROTOCOL_INPUT_INVALID'
    assert state.artifacts=={'local_bindings':{'x':None}}


def test_reference_entry_checks_type_without_requiring_allocation():
    checker = ProtocolInputChecker()
    state = RuntimeState(artifacts={'local_bindings': {'x': {'kind': 'IRIdentifier', 'name': 'created_later'}}})
    step = PlanStep('call', 'check_protocol_inputs', args={'protocol': 'P', 'uses': [
        {**use('reference'), 'expression': {'kind': 'IRIdentifier', 'name': 'x'}, 'parameters': ['x']}]})
    assert checker.diagnostics(step, RuntimeValueResolver(), state) == []
    assert state.artifacts == {'local_bindings': {'x': {'kind': 'IRIdentifier', 'name': 'created_later'}}}
    state.artifacts['local_bindings']['x'] = None
    assert checker.diagnostics(step, RuntimeValueResolver(), state)[0].code == 'RT_PROTOCOL_INPUT_INVALID'
    assert state.artifacts == {'local_bindings': {'x': None}}


@pytest.mark.parametrize('reference', ['sample', 'events', '[sample]'])
def test_readout_sample_forwarding_keeps_container_stream_and_group_references(reference):
    source = SOURCE.replace('result.result.count=x*10;',
        'let observation=img(sample=x,quantity=customized,schema_ref=schema);')
    source = source.replace('let result=Consume(source=sample,x=m.result.value);',
        'let events=stream(sample=sample,unit=single_cell);'
        f'let result=Consume(source=sample,x={reference});')
    result = run(plan=_build_plan_from_source(source), driver=StubDriver())
    assert result.ok, result.diagnostics
    assert [c['volume_uL'] for c in result.state.artifacts['material_state']['containers'].values()] == [90, 10]


def replace_body_action(action):
    start=SOURCE.index('  let schema=data_schema')
    end=SOURCE.index('  return value=dest;')
    return SOURCE[:start]+action+'\n'+SOURCE[end:]


@pytest.mark.parametrize('action, value', [
    ('dest << [source:x];', None),
    ('dest << [source:x];', (10,'min')),
    ('sep(sample=source,program=centrifuge_program(drive=x));', None),
    ('sep(sample=source,program=centrifuge_program(drive=x));', (10,'uL')),
    ('agit(sample=source,mode=x,duration=1min,rate=20rpm);', None),
    ('with env(thermal=x,duration=1min) {hold(source);}', None),
    ('dest << [x:10uL];', None),
    ('dest << [x:10uL];', 10),
    ('x << [source:10uL];', None),
    ('sep(sample=x,program=centrifuge_program(drive=1000g));', None),
    ('let y=x+1uL;', (1, 'min')),
    ('let y=10/x;', 0),
    ('let y=10/(x-1);', 1),
])
@pytest.mark.parametrize('on_error', ['abort', 'continue'])
def test_other_builtin_parameter_uses_reject_before_earlier_transfer(action, value, on_error):
    plan=_build_plan_from_source(replace_body_action(action))
    driver=RecordingDriver(op_payloads={'phy':{'result':{'value':value}}})
    result=run(plan=plan,driver=driver,on_error=on_error)
    assert not result.ok
    assert any(d.code=='RT_PROTOCOL_INPUT_INVALID' for d in result.diagnostics)
    assert 'Mutation' not in driver.calls
    assert [c['volume_uL'] for c in result.state.artifacts['material_state']['containers'].values()]==[100]


@pytest.mark.parametrize('expression, value, expected', [
    ('x+1uL', (1, 'mL'), (1.001, 'mL')),
    ('10/x', 2, 5),
    ('10/(x-1)', 3, 5),
    ('-x', 2, -2),
])
def test_complete_entry_expression_reuses_quantity_arithmetic(expression, value, expected):
    source = SOURCE.replace('x*10', expression)
    plan = _build_plan_from_source(source)
    result = run(plan=plan, driver=StubDriver(op_payloads={'phy': {'result': {'value': value}}}))
    assert result.ok, result.diagnostics
    assert [c['volume_uL'] for c in result.state.artifacts['material_state']['containers'].values()] == [90, 10]
    checker = ProtocolInputChecker()
    entry = next(s for s in plan.plans[0].steps if s.op == 'check_protocol_inputs')
    numeric = next(u for u in entry.args['uses'] if u['kind'] == 'numeric')
    assert checker.read(numeric['expression'], RuntimeValueResolver(), result.state) == expected


def test_nested_call_rejects_before_outer_body():
    source=SOURCE.replace('protocol Consume(source, x)', 'protocol Inner(source, x)')
    source='''protocol Consume(source,x) {
      let outer=tube(capacity=1mL);
      outer << [source:1uL];
      let result=Inner(source=source,x=x);
      return value=result;
    }\n'''+source
    driver=RecordingDriver()
    result=run(plan=_build_plan_from_source(source),driver=driver)
    assert not result.ok
    assert 'Mutation' not in driver.calls
    assert any("'Consume'" in d.message for d in result.diagnostics)


def test_loop_expansion_preserves_input_check():
    source=SOURCE.replace('let result=Consume(source=sample,x=m.result.value);',
        'repeat i in [1,2] {let result=Consume(source=sample,x=m.result.value+i);}')
    plan=_build_plan_from_source(source)
    assert any(s.op=='check_protocol_inputs' for s in plan.plans[0].steps)
    driver=RecordingDriver()
    result=run(plan=plan,driver=driver)
    assert not result.ok
    assert 'Mutation' not in driver.calls


def test_compatibility_entry_and_reference_calls_share_inference():
    from culsma.frontend.resolver import resolve_program
    from culsma.pipeline.compile import compile_ast
    from culsma.pipeline.plan import lower_ir_to_plan
    program=resolve_program(parse('protocol P(x) {let y=x*2;}')).prepared_program
    compiled=compile_ast(program)
    plan=lower_ir_to_plan(compiled.ir,entry_args_by_protocol={'P':{'x':'wrong'}})
    assert any(d.code=='PLAN_PROTOCOL_INPUT_INVALID' for d in plan.diagnostics)


def test_runtime_check_survives_plan_json_round_trip():
    import json
    from culsma.pipeline.plan_nodes import PlanProgram, ProtocolPlan
    payload=json.loads(json.dumps(_build_plan_from_source(SOURCE).to_dict()))
    plan=PlanProgram(plans=[ProtocolPlan(p['protocol_id'],p['protocol_name'],
        steps=[PlanStep(s['step_id'],s['op'],s['args'],s['deps'],s['gate']) for s in p['steps']]) for p in payload['plans']])
    driver=RecordingDriver()
    result=run(plan=plan,driver=driver)
    assert not result.ok
    assert 'Mutation' not in driver.calls


def test_constructor_capacity_reuses_canonical_allocation_contract():
    contract=infer('let dest=tube(capacity=x);')
    assert contract['uses'][0]['owner']=='AllocContainer'
    assert contract['uses'][0]['argument']=='capacity'
    DEFAULT_PARAMETER_VALIDATOR.validate(contract['uses'][0], (100,'uL'))
    with pytest.raises(ValueError):
        DEFAULT_PARAMETER_VALIDATOR.validate(contract['uses'][0], (100,'min'))


def test_inference_helpers_preserve_aliases_and_invalidate_writes():
    from culsma.parser.ast_nodes import Identifier
    inference=ProtocolInputInference(['x'])
    value=Identifier('x')
    assert inference.entry_expression(Identifier('alias'), {'alias':value}) is value
    assert inference.parameter_names([value,Identifier('unrelated')])=={'x'}
    assert inference.assigned_names(parse('protocol P {if true {x=2;}}').protocols[0].statements)=={'x'}
    inference.require('numeric',value,{'x':value})
    inference.require('numeric',value,{'x':value})
    assert len(inference.uses)==1


def test_expression_call_and_statement_inference_share_the_same_uses():
    p=parse('protocol P(x) {let y=x*2; sep(sample=s,program=centrifuge_program(drive=x));}').protocols[0]
    from culsma.parser.ast_nodes import Identifier
    scope={'x':Identifier('x')}
    inference=ProtocolInputInference(['x'])
    inference.expression(p.statements[0].value,scope,())
    assert inference.uses[0]['kind']=='numeric'
    call=p.statements[1]
    inference.call(call.name,call.args,scope,())
    assert any(u['kind']=='argument' for u in inference.uses)
    other=ProtocolInputInference(['x'])
    other.statements(p.statements,scope,())
    assert other.uses==inference.uses


def test_plan_input_lowering_checks_constants_and_preserves_pending_values():
    from types import SimpleNamespace
    from culsma.pipeline.protocol_inputs import protocol_input_steps
    from culsma.pipeline.plan.serialization import PlanExpressionSerializer
    from culsma.pipeline.ir_nodes import IRIdentifier
    diagnostics=[]
    ctx=SimpleNamespace(serializer=PlanExpressionSerializer(),local_env={'x':2},gate_base=None,emit_diagnostic=diagnostics.append)
    contract={'protocol':'P','uses':[{**use(),'expression':IRIdentifier('x'),'parameters':['x']}]}
    assert protocol_input_steps(contract,ctx,'call',None)==[]
    ctx.local_env['x']='bad'
    assert protocol_input_steps(contract,ctx,'call',None)==[]
    assert diagnostics[0].code=='PLAN_PROTOCOL_INPUT_INVALID'
    ctx.local_env={}
    pending=protocol_input_steps(contract,ctx,'call',None)
    assert pending[0].op=='check_protocol_inputs'
    assert protocol_input_steps(None,ctx,'call',None)==[]


def test_cross_argument_native_rules_are_not_reduced_to_unit_checks():
    source=replace_body_action('agit(sample=source,mode=AgitationMode.ROTATION,duration=x,rate=20rpm);')
    plan=_build_plan_from_source(source)
    driver=RecordingDriver(op_payloads={'phy':{'result':{'value':(-1,'min')}}})
    result=run(plan=plan,driver=driver)
    assert not result.ok
    assert any(d.code=='RT_PROTOCOL_INPUT_INVALID' for d in result.diagnostics)
    assert 'Mutation' not in driver.calls
    valid=RecordingDriver(op_payloads={'phy':{'result':{'value':(1,'min')}}})
    result=run(plan=plan,driver=valid)
    assert result.ok, result.diagnostics


@pytest.mark.parametrize('return_body', [
    'return x;', 'return value=x;', 'return Forward(x=x);',
])
@pytest.mark.parametrize('value', [None, 0, 1000])
def test_nested_argument_keeps_outer_entry_check(return_body, value):
    nested = f'protocol Forward(x) {{return x;}} protocol Value(x) {{{return_body}}}'
    source = nested + SOURCE.replace('x=m.result.value', 'x=Value(x=m.result.value)')
    plan = _build_plan_from_source(source)
    assert any(step.op == 'check_protocol_inputs' for step in plan.plans[0].steps)
    result = run(plan=plan, driver=StubDriver(op_payloads={'phy': {'result': {'value': value}}}))
    volumes = [c['volume_uL'] for c in result.state.artifacts['material_state']['containers'].values()]
    if value is None:
        assert not result.ok
        assert any(d.code == 'RT_PROTOCOL_INPUT_INVALID' for d in result.diagnostics)
        assert volumes == [100]
    else:
        assert result.ok, result.diagnostics
        assert volumes == [90, 10]


@pytest.mark.parametrize('expression,value', [('x+1uL', (1,'min')), ('10/x', 0)])
@pytest.mark.parametrize('return_body', ['return value;', 'return result=value;'])
@pytest.mark.parametrize('on_error', ['abort', 'continue'])
def test_nested_actual_expressions_are_checked_even_when_result_is_unused(expression, value, return_body, on_error):
    source = f'protocol Pass(value) {{{return_body}}}' + replace_body_action(f'let unused=Pass(value={expression});')
    driver = RecordingDriver(op_payloads={'phy': {'result': {'value': value}}})
    result = run(plan=_build_plan_from_source(source), driver=driver, on_error=on_error)
    assert not result.ok
    assert any(d.code == 'RT_PROTOCOL_INPUT_INVALID' for d in result.diagnostics)
    assert 'Mutation' not in driver.calls
    assert [c['volume_uL'] for c in result.state.artifacts['material_state']['containers'].values()] == [100]


def test_nested_default_expression_uses_outer_parameter_requirements():
    source = 'protocol Pass(value,derived=value+1uL) {return derived;}' + replace_body_action('let unused=Pass(value=x);')
    for value, valid in [((1,'min'), False), ((1,'mL'), True)]:
        driver = RecordingDriver(op_payloads={'phy': {'result': {'value': value}}})
        result = run(plan=_build_plan_from_source(source), driver=driver)
        assert result.ok is valid, result.diagnostics
        assert ('Mutation' in driver.calls) is valid


def test_nested_ir_named_return_expression_is_inferred():
    inner = ir.IRProtocol(id='inner',name='Inner',params=[ir.IRParam('x')],statements=[],
                         return_bindings=[ir.IRArg('value', ir.IRBinary('+', ir.IRIdentifier('x'), ir.IRQuantity(1,'uL')))])
    outer = ir.IRProtocol(id='outer',name='Outer',params=[ir.IRParam('x')],
                         statements=[ir.IRStep(id='call',name='Inner',args=[ir.IRArg('x',ir.IRIdentifier('x'))])])
    contract = ProtocolInputInference(['x'], {'Inner':inner}).infer(outer)
    assert [u['kind'] for u in contract['uses']] == ['numeric']


def test_result_source_diagnostics_use_existing_observation_identity_without_writes():
    checker = ProtocolInputChecker()
    root = {'kind':'IRIdentifier','name':'m'}
    field = {'kind':'IRMember','base':{'kind':'IRMember','base':root,'member':'result'},'member':'density'}
    expression = {'kind':'IRBinary','left':field,'right':field,'op':'+'}
    state = RuntimeState(artifacts={'local_bindings':{'m':{'kind':'data_ref','op':'phy','step_id':'read0','result':{'density':None}}}})
    original = deepcopy(state.artifacts)
    assert checker.result_sources(expression, RuntimeValueResolver(), state) == ['phy[read0].result.density']
    assert checker.result_sources(root, RuntimeValueResolver(), state) == []
    assert checker.result_sources(field, RuntimeValueResolver(), RuntimeState()) == ['m.result.density']
    assert state.artifacts == original
