"""Direct contracts for protocol expansion, local scope and AST traversal."""

from copy import deepcopy
from typing import get_args

import pytest

from culsma.parser import ast_nodes as ast
from culsma.parser.parser import parse
from culsma.pipeline.component_bindings import (
    ComponentBindings, assert_no_nested_component_calls, component_call_name,
    contains_component_call, declared_names, ensure_no_nested_return,
    expressions_in, split_component_body, statement_blocks,
)
from culsma.pipeline.component_expander import (
    ComponentExpander, build_component_lookup, expand_component_calls,
)


@pytest.fixture
def child():
    return parse('protocol Child(x=1) {let y=x; return y;}').protocols[0]


@pytest.fixture
def expander(child):
    return ComponentExpander({'Child': child, 'lib.Child': child})


CONTEXT = dict(call_stack=['entry'], token_seed='entry')


def test_lookup_prefers_local_protocol_and_keeps_qualified_names(child):
    external = ast.ProtocolDecl(name='Child', module='external')
    assert build_component_lookup(ast.Program(protocols=[child]), external_protocols=[external]) == {
        'Child': child, 'external.Child': external,
    }


@pytest.mark.parametrize('node, name', [
    (ast.CallExpr('Child'), 'Child'),
    (ast.StepCall('Child'), 'Child'),
    (ast.ProtocolCallExpr('lib', 'Child'), 'lib.Child'),
    (ast.Identifier('Child'), None),
])
def test_call_name_distinguishes_invocation_from_identifier(node, name):
    assert component_call_name(node) == name


@pytest.mark.parametrize('value', [
    ast.Identifier('x'), ast.Arg('slot', ast.Identifier('x')),
    [ast.Arg('slot', ast.Identifier('x'))], {'slot': (ast.Identifier('x'),)},
])
def test_expression_wrappers_preserve_value_reads(value):
    assert list(expressions_in(value)) == [ast.Identifier('x')]
    assert list(expressions_in('label')) == []


@pytest.mark.parametrize('block', [
    ast.WithSepStmt(), ast.WithEnvStmt(), ast.WithConstraintStmt(),
    ast.RepeatStatement(), ast.IfStatement(ast.BooleanLiteral(True)),
])
def test_nested_blocks_and_declarations_include_every_context(block):
    attr = 'then_statements' if isinstance(block, ast.IfStatement) else 'statements'
    setattr(block, attr, [ast.LetStatement('local', ast.Quantity(1, None))])
    assert list(statement_blocks(block))[0] == getattr(block, attr)
    assert declared_names([block]) == {'local'}
    assert declared_names([
        ast.RepeatStatement(binding='i'), ast.AssignStatement(ast.Identifier('assigned'), ast.Quantity(2, None)),
        ast.AssignStatement(ast.MemberExpr(ast.Identifier('resource'), 'field'), ast.Quantity(2, None)),
    ]) == {'i', 'assigned'}
    assert list(statement_blocks(ast.BreakStmt())) == []


@pytest.mark.parametrize('block', [
    ast.WithSepStmt(), ast.WithEnvStmt(), ast.WithConstraintStmt(),
    ast.RepeatStatement(), ast.IfStatement(ast.BooleanLiteral(True)),
])
def test_nested_return_validation_covers_all_block_forms(block):
    attr = 'else_statements' if isinstance(block, ast.IfStatement) else 'statements'
    setattr(block, attr, [ast.ReturnStatement(ast.Quantity(1, None))])
    with pytest.raises(ValueError, match='top-level tail'):
        ensure_no_nested_return([block], protocol_name='P')
    ensure_no_nested_return([ast.LetStatement('x', ast.Quantity(1, None))], protocol_name='P')


def test_split_body_validates_earlier_return_even_with_tail_return(child):
    body, tail = split_component_body(child)
    assert body == child.statements[:-1] and tail is child.statements[-1]
    assert split_component_body(ast.ProtocolDecl('Empty')) == ([], None)
    assert split_component_body(ast.ProtocolDecl('NoReturn', statements=body)) == (body, None)
    bad = ast.ProtocolDecl('P', statements=[tail, *body, tail])
    with pytest.raises(ValueError, match='tail return'):
        split_component_body(bad)


@pytest.mark.parametrize('args, message', [
    ([ast.Arg('bad', ast.Quantity(1, None))], 'does not accept'),
    ([ast.Arg('x', ast.Quantity(1, None)), ast.Arg('x', ast.Quantity(2, None))], 'duplicate'),
    ([ast.Arg('$arg0', ast.Quantity(1, None)), ast.Arg('$arg1', ast.Quantity(2, None))], 'too many'),
])
def test_resolve_arguments_reports_slot_errors(child, args, message):
    scope = ComponentBindings(child, token_seed='test')
    with pytest.raises(ValueError, match=message):
        scope.resolve_arguments(args)


def test_argument_defaults_use_callee_scope_but_provided_values_use_caller_scope():
    protocol = ast.ProtocolDecl('P', params=[
        ast.ParamDecl('x'), ast.ParamDecl('y', ast.Identifier('x')),
    ])
    scope = ComponentBindings(protocol, token_seed='call')
    caller = ast.Identifier('x')
    assert scope.resolve_arguments([ast.Arg('$arg0', caller)]) == {'x': caller}
    bound = scope.bind_arguments([ast.Arg('arg0', caller)])
    assert bound[0].value is caller
    assert bound[1].value.name == '__cmp_call_x'
    assert [b.name for b in bound] == ['__cmp_call_x', '__cmp_call_y']
    with pytest.raises(ValueError, match="requires argument 'x'"):
        scope.bind_arguments([])
    named_arg = ComponentBindings(ast.ProtocolDecl('P', params=[ast.ParamDecl('arg0')]), token_seed='n')
    assert named_arg.resolve_arguments([ast.Arg('arg0', caller)]) == {'arg0': caller}


# Each expression shape is exercised directly; labels intentionally collide with
# a variable name to ensure renaming affects reads, not public identities.
EXPRESSIONS = [
    ast.Identifier('x'),
    ast.BinaryOp('+', ast.Identifier('x'), ast.Quantity(1, None)),
    ast.UnaryOp('-', ast.Identifier('x')),
    ast.ListLiteral([ast.Identifier('x')]),
    ast.RecordLiteral({'x': ast.Identifier('x')}, key_items=[(ast.Identifier('x'), ast.Identifier('x'))]),
    ast.GroupExpr([ast.Identifier('x')]),
    ast.CallExpr('x', [ast.Arg('x', ast.Identifier('x'))]),
    ast.ProtocolCallExpr('x', 'x', [ast.Arg('x', ast.Identifier('x'))]),
    ast.PlateSelectorExpr(ast.Identifier('x'), [ast.SelectorRegion('A1', 'B2')]),
    ast.IndexExpr(ast.Identifier('x'), ast.Quantity(0, None)),
    ast.MemberExpr(ast.Identifier('x'), 'x'),
    ast.MethodCallExpr(ast.Identifier('x'), 'x', [ast.Arg('x', ast.Identifier('x')), ast.Identifier('x')]),
    ast.SourcePartitionExpr(ast.Identifier('x'), ast.CallExpr('program'), ast.Quantity(1, None)),
    ast.PairExpr(ast.Identifier('x'), ast.Quantity(1, 'uL')),
    ast.Quantity(1, 'uL'), ast.StringLiteral('x'), ast.BooleanLiteral(True),
]


@pytest.mark.parametrize('expression', EXPRESSIONS)
def test_rename_expression_preserves_labels_and_original(child, expression):
    scope = ComponentBindings(child, token_seed='call')
    original = deepcopy(expression)
    renamed = scope.rename(expression)
    assert expression == original
    if isinstance(expression, ast.Identifier):
        assert renamed.name == '__cmp_call_x'
    else:
        for attr in ('name', 'module', 'protocol', 'member', 'method', 'value', 'unit'):
            if hasattr(expression, attr):
                assert getattr(renamed, attr) == getattr(expression, attr)
    if isinstance(expression, ast.RecordLiteral):
        assert renamed.entries == {'x': ast.Identifier('__cmp_call_x')}
        assert renamed.key_items == [(ast.Identifier('x'), ast.Identifier('__cmp_call_x'))]
    assert set(get_args(ast.Expression)) == {type(value) for value in EXPRESSIONS}


def test_rename_statements_preserves_contracts_and_output_labels(child):
    scope = ComponentBindings(child, token_seed='call')
    contract = {'protocol': 'P', 'uses': [{'expression': ast.Identifier('x'), 'parameters': ['x']}]}
    statement = ast.LetStatement('y', ast.Identifier('x'), protocol_inputs=contract)
    changed = scope.rename(statement)
    assert changed.name == '__cmp_call_y'
    assert changed.value.name == '__cmp_call_x'
    assert changed.protocol_inputs['uses'][0]['expression'].name == '__cmp_call_x'
    assert changed.protocol_inputs['uses'][0]['parameters'] == ['x']
    assert contract['uses'][0]['expression'].name == 'x'
    returned = scope.rename(ast.ReturnStatement(bindings=[ast.ReturnBinding('x', ast.Identifier('x'))]))
    assert returned.bindings[0].name == 'x'
    assert returned.bindings[0].value.name == '__cmp_call_x'
    loop = scope.rename(ast.RepeatStatement(binding='x', statements=[statement]))
    assert loop.binding == '__cmp_call_x'
    assert loop.statements[0] == changed
    assert scope.map_value({'x': [ast.Identifier('x'), 'x']}) == {'x': [ast.Identifier('__cmp_call_x'), 'x']}
    with pytest.raises(TypeError, match='Unsupported AST node'):
        scope.rename(object())


@pytest.mark.parametrize('wrapper', [
    lambda call: ast.BinaryOp('+', call, ast.Quantity(1, None)),
    lambda call: ast.ListLiteral([call]),
    lambda call: ast.RecordLiteral({'output': call}),
    lambda call: ast.MethodCallExpr(ast.Identifier('s'), 'm', [ast.Arg('value', call)]),
    lambda call: ast.SourcePartitionExpr(ast.Identifier('s'), call, ast.Quantity(0, None)),
])
def test_nested_call_search_and_rejection(expander, wrapper):
    value = wrapper(ast.ProtocolCallExpr('lib', 'Child'))
    assert contains_component_call(value, expander.lookup)
    with pytest.raises(ValueError, match='hoist'):
        assert_no_nested_component_calls(value, expander.lookup, owner='test')
    assert not contains_component_call(ast.CallExpr('native', [ast.Arg('x', ast.Quantity(1, None))]), expander.lookup)
    assert_no_nested_component_calls(ast.Identifier('Child'), expander.lookup, owner='test')


def test_resolve_call_and_argument_validation(expander, child):
    assert expander.resolve_call(ast.CallExpr('Child')) is child
    assert expander.resolve_call(ast.CallExpr('native')) is None
    with pytest.raises(ValueError, match='Unknown qualified'):
        expander.resolve_call(ast.ProtocolCallExpr('missing', 'Child'))
    expander.validate_arguments([ast.Arg('x', ast.Quantity(1, None))], owner='native')
    with pytest.raises(ValueError, match='hoist'):
        expander.validate_arguments([ast.Arg('x', ast.CallExpr('Child'))], owner='native')


def test_expand_let_keeps_result_check_after_entire_nested_call(expander, child):
    # The returned local is allocated early; a post-call check must still wait
    # until all body statements have completed.
    child.statements.insert(1, ast.StepCall('Finish'))
    contract = {'protocol': 'Outer', 'uses': []}
    bound = ast.LetStatement('output', ast.CallExpr('Child'), protocol_inputs=contract)
    expanded = expander.expand_let(bound, **CONTEXT)
    assert isinstance(expanded[-2], ast.StepCall) and expanded[-2].name == 'Finish'
    assert expanded[-1].name == 'output' and expanded[-1].protocol_inputs is contract
    assert expanded[0].protocol_inputs['protocol'] == 'Child'
    native = ast.LetStatement('resource', ast.CallExpr('tube'))
    assert expander.expand_let(native, **CONTEXT) == [native]


def test_expand_step_and_return_forms(expander):
    assert all(not isinstance(s, ast.StepCall) for s in expander.expand_step(ast.StepCall('Child'), **CONTEXT))
    native = ast.StepCall('native')
    assert expander.expand_step(native, **CONTEXT) == [native]
    prefix, result = expander.expand_return_value(
        ast.CallExpr('Child'), result_name='output', call_span=None, owner='return', **CONTEXT,
    )
    assert prefix and result.name == 'output'
    for returned in [ast.ReturnStatement(ast.CallExpr('Child')),
                     ast.ReturnStatement(bindings=[ast.ReturnBinding('public', ast.CallExpr('Child'))])]:
        expanded = expander.expand_return(returned, **CONTEXT)
        assert len(expanded) > 1 and isinstance(expanded[-1], ast.ReturnStatement)
        value = expanded[-1].value or expanded[-1].bindings[0].value
        assert isinstance(value, ast.Identifier)
    passthrough = ast.ReturnStatement(ast.Identifier('x'))
    assert expander.expand_return(passthrough, **CONTEXT) == [passthrough]


@pytest.mark.parametrize('block', [ast.WithSepStmt(), ast.WithEnvStmt(), ast.WithConstraintStmt()])
def test_expand_context_preserves_header_and_expands_body(expander, block):
    block.statements = [ast.StepCall('Child')]
    result = expander.expand_context(block, **CONTEXT)[0]
    assert type(result) is type(block)
    assert isinstance(result.statements[0], ast.LetStatement)
    assert isinstance(block.statements[0], ast.StepCall)


def test_expand_loop_and_both_conditional_branches(expander):
    loop = ast.RepeatStatement(times=ast.Quantity(2, None), binding='i', statements=[ast.StepCall('Child')])
    expanded = expander.expand_repeat(loop, **CONTEXT)[0]
    assert expanded.binding == 'i' and expanded.times == loop.times
    assert isinstance(expanded.statements[0], ast.LetStatement)
    conditional = ast.IfStatement(ast.BooleanLiteral(True), [ast.StepCall('Child')], [ast.StepCall('Child')])
    expanded = expander.expand_if(conditional, **CONTEXT)[0]
    assert isinstance(expanded.then_statements[0], ast.LetStatement)
    assert expanded.then_statements[0].name != expanded.else_statements[0].name


@pytest.mark.parametrize('statement', [
    ast.AssignStatement(ast.Identifier('x'), ast.CallExpr('Child')),
    ast.ExprStatement(ast.CallExpr('Child')),
    ast.MutationStmt(ast.Identifier('s'), [ast.CallExpr('Child')]),
])
def test_leaf_validation_rejects_embedded_calls(expander, statement):
    with pytest.raises(ValueError, match='hoist'):
        expander.validate_leaf(statement, **CONTEXT)
    leaf = ast.IncludeStatement('dependency')
    assert expander.validate_leaf(leaf, **CONTEXT) == [leaf]


def test_dispatch_and_statement_list_use_distinct_scopes(expander):
    assert set(expander.STATEMENT_HANDLERS) == set(get_args(ast.Statement))
    expanded = expander.expand_statements([ast.StepCall('Child'), ast.StepCall('Child')], **CONTEXT)
    assert len({s.name for s in expanded}) == len(expanded)
    assert expander.expand_statement(ast.ContinueStmt(), **CONTEXT) == [ast.ContinueStmt()]
    with pytest.raises(TypeError, match='Unsupported AST statement'):
        expander.expand_statement(object(), **CONTEXT)


def test_inline_call_and_return_binding_contract(expander, child):
    result = expander.inline_call(child, [], result_name='out', **CONTEXT)
    assert result[-1].name == 'out'
    with pytest.raises(ValueError, match='cycle'):
        expander.inline_call(child, [], result_name=None, call_stack=['Child'], token_seed='call')
    with pytest.raises(ValueError, match='does not define a return'):
        expander.validate_return_binding(child, None, result_name='out')
    expander.validate_return_binding(child, None, result_name=None)
    multiple = ast.ReturnStatement(bindings=[ast.ReturnBinding('a', ast.Quantity(1, None)), ast.ReturnBinding('b', ast.Quantity(2, None))])
    with pytest.raises(ValueError, match='named multi-return'):
        expander.validate_return_binding(child, multiple, result_name='out')
    scope = ComponentBindings(child, token_seed='test')
    tail = child.statements[-1]
    assert not expander.bind_direct_result(scope, tail, result_name='out', result_inputs={})
    assert expander.bind_direct_result(scope, tail, result_name='out', result_inputs=None)
    assert scope.rename_map['y'] == 'out'


def test_program_expansion_preserves_source_metadata_and_input_tree():
    program = parse('protocol P(x) {return x;} let a=P(x=1); let b=P(x=2);')
    program.source_path = '/source.culs'
    program.entry_source_paths = ('/source.culs',)
    original = deepcopy(program)
    expanded = expand_component_calls(program)
    assert program == original
    assert expanded.source_path == program.source_path
    assert expanded.entry_source_paths == program.entry_source_paths
    assert [s.name for s in expanded.statements] == ['a', 'b']
