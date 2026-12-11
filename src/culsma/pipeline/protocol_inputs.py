"""Infer protocol input uses without adding source-level type annotations.

Only unconditional, entry-stable uses are lifted. The resulting obligations name
existing operation/parameter contracts; they do not contain a second type table.
"""
from __future__ import annotations

from dataclasses import fields, is_dataclass, replace
from typing import Any, Callable

from culsma.common.value_contracts import UNRESOLVED_VALUE
from culsma.common.diagnostics import Diagnostic
from culsma.common.enum_parameters import RecordParameterContract
from culsma.pipeline.plan_nodes import PlanStep
from culsma.pipeline.external_boundary import DEFAULT_EXTERNAL_PARAMETER_NORMALIZER

from culsma.parser import ast_nodes as ast
from culsma.pipeline import ir_nodes as ir
from culsma.pipeline.program_registry import get_program_spec
from culsma.enum_services import PARAMETER_CONTRACTS, SOURCE_TYPE_NAMES
from culsma.pipeline.parameter_validation import DEFAULT_PARAMETER_VALIDATOR


class ProtocolInputInference:
    def __init__(self, parameters, lookup=None):
        self.parameters = frozenset(parameters)
        self.lookup = lookup or {}
        self.uses: list[dict] = []

    def infer(self, protocol, stack=()):
        identifier = ir.IRIdentifier if isinstance(protocol, ir.IRProtocol) else ast.Identifier
        bindings = {p.name: identifier(p.name, span=p.span) for p in protocol.params}
        self.statements(protocol.statements, bindings, (*stack, protocol.name))
        # IR keeps tail returns outside the statement list.
        self.expression(getattr(protocol, 'return_value', None), bindings, stack)
        for binding in getattr(protocol, 'return_bindings', ()):
            self.expression(binding.value, bindings, stack)
        return {'protocol': protocol.name, 'uses': self.uses}

    def entry_expression(self, value, bindings):
        """Substitute pure aliases; state reads and body-produced values stay local."""
        if isinstance(value, (ast.Identifier, ir.IRIdentifier)):
            return bindings.get(value.name)
        if isinstance(value, (ast.Quantity, ast.StringLiteral, ast.BooleanLiteral,
                              ir.IRQuantity, ir.IRString, ir.IRBoolean)):
            return value
        if isinstance(value, (ast.MemberExpr, ir.IRMember)):
            base = value.base
            if isinstance(base, (ast.Identifier, ir.IRIdentifier)) and base.name not in bindings and SOURCE_TYPE_NAMES.get(base.name) is not None:
                return value
            return None
        if isinstance(value, (ast.BinaryOp, ir.IRBinary)):
            left, right = self.entry_expression(value.left, bindings), self.entry_expression(value.right, bindings)
            return replace(value, left=left, right=right) if left is not None and right is not None else None
        if isinstance(value, (ast.UnaryOp, ir.IRUnary)):
            operand = self.entry_expression(value.operand, bindings)
            return replace(value, operand=operand) if operand is not None else None
        if isinstance(value, (ast.RecordLiteral, ir.IRRecord)):
            entries = {name: self.entry_expression(item, bindings) for name, item in value.entries.items()}
            return replace(value, entries=entries) if all(item is not None for item in entries.values()) else None
        if isinstance(value, (ast.ListLiteral, ir.IRList)):
            elements = [self.entry_expression(item, bindings) for item in value.elements]
            return replace(value, elements=elements) if all(item is not None for item in elements) else None
        if isinstance(value, (ast.CallExpr, ir.IRCall)) and get_program_spec(value.name) is not None:
            args = [replace(a, value=self.entry_expression(a.value, bindings)) for a in value.args]
            return replace(value, args=args) if all(a.value is not None for a in args) else None
        return None

    def parameter_names(self, value):
        if isinstance(value, (ast.Identifier, ir.IRIdentifier)):
            return {value.name} & self.parameters
        if is_dataclass(value):
            return set().union(*(self.parameter_names(getattr(value, f.name)) for f in fields(value) if f.name not in {'span', 'protocol_inputs'}))
        if isinstance(value, (list, tuple)):
            return set().union(*(self.parameter_names(item) for item in value))
        if isinstance(value, dict):
            return set().union(*(self.parameter_names(item) for item in value.values()))
        return set()

    def require(self, kind, value, bindings, *, owner='', argument=''):
        expression = self.entry_expression(value, bindings)
        names = self.parameter_names(expression)
        if not names:
            return
        use = {'kind': kind, 'expression': expression, 'parameters': sorted(names),
               'owner': owner, 'argument': argument}
        if use not in self.uses:
            self.uses.append(use)

    def expression(self, value, bindings, stack):
        if isinstance(value, (ast.BinaryOp, ir.IRBinary)):
            if value.op in {'+', '-', '*', '/'}:
                if self.entry_expression(value, bindings) is not None:
                    self.require('numeric', value, bindings)
                else:
                    self.require('numeric', value.left, bindings)
                    self.require('numeric', value.right, bindings)
            self.expression(value.left, bindings, stack)
            # Logical RHS may be conditional; do not infer an unconditional use.
            if value.op not in {'and', 'or'}:
                self.expression(value.right, bindings, stack)
        elif isinstance(value, (ast.UnaryOp, ir.IRUnary)):
            if value.op == '-':
                self.require('numeric', value, bindings)
            self.expression(value.operand, bindings, stack)
        elif isinstance(value, (ast.CallExpr, ir.IRCall, ast.StepCall, ir.IRStep)):
            self.call(value.name, value.args, bindings, stack)
        elif isinstance(value, ast.ProtocolCallExpr):
            self.call(f'{value.module}.{value.protocol}', value.args, bindings, stack)
        elif isinstance(value, ast.ProtocolRefStatement):
            self.call(f'{value.module}.{value.protocol}', value.args, bindings, stack)
        elif isinstance(value, ir.IRInclude):
            self.call(value.name, value.args, bindings, stack)
        elif isinstance(value, (ast.PairExpr, ir.IRPair)):
            self.expression(value.left, bindings, stack)
            self.expression(value.right, bindings, stack)
        elif is_dataclass(value):
            for field in fields(value):
                if field.name not in {'span', 'protocol_inputs'}:
                    self.expression(getattr(value, field.name), bindings, stack)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self.expression(item, bindings, stack)
        elif isinstance(value, dict):
            for item in value.values():
                self.expression(item, bindings, stack)

    def call(self, owner, args, bindings, stack):
        target = self.lookup.get(owner)
        if target is not None and owner not in stack:
            # Arguments are evaluated even when the callee only passes them through.
            for arg in args:
                self.expression(arg.value, bindings, stack)
            supplied = {a.name: a.value for a in args}
            child = {}
            for index, param in enumerate(target.params):
                value = supplied.get(param.name, supplied.get(f'arg{index}', supplied.get(f'$arg{index}')))
                if value is None:
                    self.expression(param.default, child, stack)
                child[param.name] = (self.entry_expression(value, bindings) if value is not None
                                    else self.entry_expression(param.default, child))
            self.statements(target.statements, child, (*stack, owner))
            self.expression(getattr(target, 'return_value', None), child, stack)
            for binding in getattr(target, 'return_bindings', ()):
                self.expression(binding.value, child, stack)
            return
        # Infer dependencies only. The consuming operation owns every check.
        values = {a.name: a.value for a in args}
        for use, value in DEFAULT_PARAMETER_VALIDATOR.argument_requirements(owner, values):
            if use['kind'] == 'native_call':
                record = ir.IRRecord if args and isinstance(args[0], ir.IRArg) else ast.RecordLiteral
                value = record(value, span=args[0].span if args else None)
            self.require(use['kind'], value, bindings, owner=use['owner'], argument=use['argument'])
        for arg in args:
            self.expression(arg.value, bindings, stack)

    def assigned_names(self, statements):
        names = set()
        for stmt in statements:
            if isinstance(stmt, (ast.AssignStatement, ir.IRAssign)) and isinstance(stmt.target, (ast.Identifier, ir.IRIdentifier)):
                names.add(stmt.target.name)
            for field in ('statements', 'then_statements', 'else_statements'):
                names.update(self.assigned_names(getattr(stmt, field, ())))
        return names

    def statements(self, statements, bindings, stack):
        for stmt in statements:
            if isinstance(stmt, ir.IRMutationGroup):
                self.statements(stmt.members, bindings, stack)
                continue
            if isinstance(stmt, (ast.IfStatement, ir.IRConditional)):
                self.expression(stmt.condition, bindings, stack)
                for name in self.assigned_names([stmt]):
                    bindings[name] = None
                continue
            if isinstance(stmt, (ast.RepeatStatement, ir.IRRepeat)):
                self.expression(getattr(stmt, 'times', None), bindings, stack)
                for name in self.assigned_names([stmt]):
                    bindings[name] = None
                continue
            if isinstance(stmt, (ast.MutationStmt, ir.IRMutation)):
                for use, value in DEFAULT_PARAMETER_VALIDATOR.mutation_requirements(stmt.target, stmt.sources):
                    self.require(use['kind'], value, bindings, owner=use['owner'], argument=use['argument'])
                self.expression(stmt.sources, bindings, stack)
            elif isinstance(stmt, (ast.LetStatement, ir.IRLet)):
                self.expression(stmt.value, bindings, stack)
                bindings[stmt.name] = self.entry_expression(stmt.value, bindings)
            elif isinstance(stmt, (ast.AssignStatement, ir.IRAssign)):
                self.expression(stmt.value, bindings, stack)
                if isinstance(stmt.target, (ast.Identifier, ir.IRIdentifier)):
                    bindings[stmt.target.name] = None
            elif isinstance(stmt, (ast.WithSepStmt,)):
                self.call(stmt.operation, stmt.args, bindings, stack)
                self.statements(stmt.statements, bindings, stack)
            elif isinstance(stmt, (ast.WithEnvStmt, ir.IRWithEnv)):
                self.call('env', stmt.env_args, bindings, stack)
                self.statements(stmt.statements, bindings, stack)
            elif isinstance(stmt, (ast.WithConstraintStmt, ir.IRWithConstraint, ir.IRWithSep)):
                self.statements(stmt.statements, bindings, stack)
            else:
                self.expression(stmt, bindings, stack)


def map_protocol_inputs(contract: dict | None, transform: Callable[[Any], Any]) -> dict | None:
    if contract is None:
        return None
    return {**contract, 'uses': [{**use, 'expression': transform(use['expression'])} for use in contract['uses']]}


def protocol_input_steps(contract, ctx, step_id, span):
    """Validate constants now; retain runtime obligations at the call boundary."""
    if not contract or not contract['uses']:
        return []
    serialized = map_protocol_inputs(contract, lambda expr: ctx.serializer.serialize_expr(expr, ctx.local_env))
    pending = []
    for use in serialized['uses']:
        try:
            value = DEFAULT_PARAMETER_VALIDATOR.static_value(use['expression'])
            if value is UNRESOLVED_VALUE and use['kind'] == 'argument':
                field_contract = PARAMETER_CONTRACTS.get((use['owner'], use['argument']))
                if field_contract is not None and not isinstance(field_contract, RecordParameterContract):
                    member = DEFAULT_EXTERNAL_PARAMETER_NORMALIZER.plan_member(use['expression'], field_contract)
                    if member is not None:
                        value = member
            if value is UNRESOLVED_VALUE:
                pending.append(use)
            else:
                DEFAULT_PARAMETER_VALIDATOR.validate(use, value)
        except (TypeError, ValueError, OverflowError) as error:
            ctx.emit_diagnostic(Diagnostic(code='PLAN_PROTOCOL_INPUT_INVALID',
                message=f"Protocol '{contract['protocol']}' input {', '.join(use['parameters'])}: {error}",
                span=span, node_id=step_id))
    if not pending:
        return []
    return [PlanStep(step_id=f'{step_id}::inputs', op='check_protocol_inputs',
        args={**serialized, 'uses': pending}, gate=dict(ctx.gate_base) if ctx.gate_base else None, span=span)]
