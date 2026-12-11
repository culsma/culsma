"""Expand callable protocols into core AST with isolated local bindings."""

from __future__ import annotations

from dataclasses import replace
from typing import Iterable

from culsma.common.source import Span
from culsma.parser import ast_nodes as ast
from .component_bindings import (
    ComponentBindings,
    assert_no_nested_component_calls,
    component_call_name,
    split_component_body,
)
from .protocol_inputs import ProtocolInputInference, map_protocol_inputs


def build_component_lookup(
    program: ast.Program, *, external_protocols: Iterable[ast.ProtocolDecl] = (),
) -> dict[str, ast.ProtocolDecl]:
    lookup: dict[str, ast.ProtocolDecl] = {}
    for protocol in [*external_protocols, *program.protocols]:
        lookup[protocol.name] = protocol
        if protocol.module is not None:
            lookup[f"{protocol.module}.{protocol.name}"] = protocol
    return lookup


def expand_component_calls(
    program: ast.Program, *, external_protocols: Iterable[ast.ProtocolDecl] = (),
) -> ast.Program:
    """Expand explicit user/external protocols without implicitly loading libraries."""
    expander = ComponentExpander(build_component_lookup(program, external_protocols=external_protocols))
    return replace(
        program,
        protocols=[replace(
            protocol,
            statements=expander.expand_statements(
                protocol.statements, call_stack=[protocol.name], token_seed=protocol.name,
            ),
        ) for protocol in program.protocols],
        statements=expander.expand_statements(program.statements, call_stack=["entry"], token_seed="entry"),
    )


class ComponentExpander:
    """Dispatch statement forms; bind, expand and return each protocol call."""

    def __init__(self, lookup: dict[str, ast.ProtocolDecl]) -> None:
        self.lookup = lookup

    def expand_statements(
        self, statements: list[ast.Statement], *, call_stack: list[str], token_seed: str,
    ) -> list[ast.Statement]:
        return [
            expanded
            for index, stmt in enumerate(statements)
            for expanded in self.expand_statement(stmt, call_stack=call_stack, token_seed=f"{token_seed}_s{index}")
        ]

    def expand_statement(
        self, stmt: ast.Statement, *, call_stack: list[str], token_seed: str,
    ) -> list[ast.Statement]:
        handler = self.STATEMENT_HANDLERS.get(type(stmt))
        if handler is None:
            raise TypeError(f"Unsupported AST statement type for component expansion: {type(stmt).__name__}")
        return handler(self, stmt, call_stack=call_stack, token_seed=token_seed)

    def resolve_call(self, value: object) -> ast.ProtocolDecl | None:
        """Recognize known protocols and reject unknown qualified value calls."""
        name = component_call_name(value)
        protocol = self.lookup.get(name)
        if protocol is None and isinstance(value, ast.ProtocolCallExpr):
            raise ValueError(f"Unknown qualified protocol call '{name}'")
        return protocol

    def expand_let(
        self, stmt: ast.LetStatement, *, call_stack: list[str], token_seed: str,
    ) -> list[ast.Statement]:
        protocol = self.resolve_call(stmt.value)
        if protocol is None:
            assert_no_nested_component_calls(stmt.value, self.lookup, owner=f"let {stmt.name}")
            return [stmt]
        return self.inline_call(
            protocol, stmt.value.args, result_name=stmt.name, result_inputs=stmt.protocol_inputs,
            call_stack=call_stack, token_seed=token_seed, call_span=stmt.span,
        )

    def expand_step(
        self, stmt: ast.StepCall, *, call_stack: list[str], token_seed: str,
    ) -> list[ast.Statement]:
        protocol = self.resolve_call(stmt)
        if protocol is None:
            self.validate_arguments(stmt.args, owner=f"step {stmt.name}")
            return [stmt]
        return self.inline_call(
            protocol, stmt.args, result_name=None,
            call_stack=call_stack, token_seed=token_seed, call_span=stmt.span,
        )

    def expand_return_value(
        self, value: ast.Expression | None, *, result_name: str, call_stack: list[str],
        token_seed: str, call_span: Span | None, owner: str,
    ) -> tuple[list[ast.Statement], ast.Expression | None]:
        """Expand a scalar/named return value and retain its public output label."""
        protocol = self.resolve_call(value)
        if protocol is None:
            if value is not None:
                assert_no_nested_component_calls(value, self.lookup, owner=owner)
            return [], value
        prefix = self.inline_call(
            protocol, value.args, result_name=result_name,
            call_stack=call_stack, token_seed=token_seed, call_span=call_span,
        )
        return prefix, ast.Identifier(name=result_name, span=value.span)

    def expand_return(
        self, stmt: ast.ReturnStatement, *, call_stack: list[str], token_seed: str,
    ) -> list[ast.Statement]:
        prefix, value = self.expand_return_value(
            stmt.value, result_name=f"__cmp_{token_seed}_return",
            call_stack=call_stack, token_seed=token_seed, call_span=stmt.span, owner="return",
        )
        bindings = []
        for index, binding in enumerate(stmt.bindings):
            name = f"{token_seed}_return_{index}"
            before, result = self.expand_return_value(
                binding.value, result_name=f"__cmp_{name}", call_stack=call_stack,
                token_seed=name, call_span=binding.span or stmt.span, owner=f"return {binding.name}",
            )
            prefix.extend(before)
            bindings.append(replace(binding, value=result))
        return [*prefix, replace(stmt, value=value, bindings=bindings)]

    def validate_arguments(self, args: list[ast.Arg], *, owner: str) -> None:
        for arg in args:
            assert_no_nested_component_calls(arg.value, self.lookup, owner=owner)

    def expand_context(
        self, stmt: ast.WithSepStmt | ast.WithEnvStmt | ast.WithConstraintStmt, *, call_stack: list[str], token_seed: str,
    ) -> list[ast.Statement]:
        """Contexts share body expansion; their headers stay operation-specific."""
        argument_field, suffix = self.CONTEXT_HEADERS[type(stmt)]
        suffix = stmt.operation if isinstance(stmt, ast.WithSepStmt) else suffix
        self.validate_arguments(getattr(stmt, argument_field), owner=f"with {suffix}")
        return [replace(stmt, statements=self.expand_statements(
            stmt.statements, call_stack=call_stack, token_seed=f"{token_seed}_{suffix}",
        ))]

    def expand_repeat(
        self, stmt: ast.RepeatStatement, *, call_stack: list[str], token_seed: str,
    ) -> list[ast.Statement]:
        for field in ("times", "iterable"):
            value = getattr(stmt, field)
            if value is not None:
                assert_no_nested_component_calls(value, self.lookup, owner=f"repeat {field}")
        return [replace(stmt, statements=self.expand_statements(
            stmt.statements, call_stack=call_stack, token_seed=f"{token_seed}_repeat",
        ))]

    def expand_if(
        self, stmt: ast.IfStatement, *, call_stack: list[str], token_seed: str,
    ) -> list[ast.Statement]:
        assert_no_nested_component_calls(stmt.condition, self.lookup, owner="if condition")
        return [replace(stmt, **{
            f"{branch}_statements": self.expand_statements(
                getattr(stmt, f"{branch}_statements"), call_stack=call_stack, token_seed=f"{token_seed}_{branch}",
            ) for branch in ("then", "else")
        })]

    def validate_leaf(
        self, stmt: ast.Statement, *, call_stack: list[str], token_seed: str,
    ) -> list[ast.Statement]:
        """Leaf statements cannot contain protocol calls inside expressions."""
        match stmt:
            case ast.AssignStatement(target=target, value=value):
                assert_no_nested_component_calls(target, self.lookup, owner="assign target")
                assert_no_nested_component_calls(value, self.lookup, owner="assign")
            case ast.ExprStatement(value=value):
                assert_no_nested_component_calls(value, self.lookup, owner="expr statement")
            case ast.MutationStmt(target=target, sources=sources):
                assert_no_nested_component_calls(target, self.lookup, owner="mutation target")
                for source in sources:
                    assert_no_nested_component_calls(source, self.lookup, owner="mutation source")
        return [stmt]

    def inline_call(
        self, protocol: ast.ProtocolDecl, call_args: list[ast.Arg], *, result_name: str | None,
        call_stack: list[str], token_seed: str, call_span: Span | None = None, result_inputs: dict | None = None,
    ) -> list[ast.Statement]:
        if protocol.name in call_stack:
            cycle = " -> ".join([*call_stack, protocol.name])
            raise ValueError(f"Component call cycle detected: {cycle}")
        body, tail = split_component_body(protocol)
        self.validate_return_binding(protocol, tail, result_name=result_name)
        scope = ComponentBindings(protocol, token_seed=token_seed)
        direct_bind = self.bind_direct_result(scope, tail, result_name=result_name, result_inputs=result_inputs)
        prefix = scope.bind_arguments(call_args, call_span=call_span)
        if prefix:
            contract = ProtocolInputInference([p.name for p in protocol.params], self.lookup).infer(protocol)
            prefix[-1].protocol_inputs = map_protocol_inputs(contract, scope.rename)
        nested_stack = [*call_stack, protocol.name]
        expanded = self.expand_statements(
            [*prefix, *(scope.rename(stmt) for stmt in body)],
            call_stack=nested_stack, token_seed=f"{token_seed}_{protocol.name}",
        )
        if result_name is None or direct_bind:
            return expanded
        assert tail is not None
        value = tail.bindings[0].value if tail.bindings else tail.value
        assert value is not None
        # A let's input check belongs after its value has finished evaluating.
        # Preserve that binding when the value is another protocol call.
        result = ast.LetStatement(
            name=result_name, value=scope.rename(value), span=call_span, protocol_inputs=result_inputs,
        )
        expanded.extend(self.expand_statements(
            [result], call_stack=nested_stack, token_seed=f"{token_seed}_{protocol.name}_ret",
        ))
        return expanded

    @staticmethod
    def validate_return_binding(
        protocol: ast.ProtocolDecl, tail: ast.ReturnStatement | None, *, result_name: str | None,
    ) -> None:
        if result_name is None:
            return
        if tail is None:
            raise ValueError(f"Component '{protocol.name}' does not define a return value")
        if tail.bindings and (len(tail.bindings) != 1 or (protocol.returns and len(protocol.returns) != 1)):
            raise ValueError(
                f"Component '{protocol.name}' uses named multi-return and cannot be let-bound until bundle return semantics are implemented"
            )

    @staticmethod
    def bind_direct_result(
        scope: ComponentBindings, tail: ast.ReturnStatement | None, *,
        result_name: str | None, result_inputs: dict | None,
    ) -> bool:
        """Reuse a local return binding only when no post-call check needs it."""
        if result_name is None or result_inputs is not None or tail is None or tail.bindings:
            return False
        if not isinstance(tail.value, ast.Identifier) or tail.value.name not in scope.rename_map:
            return False
        scope.rename_map[tail.value.name] = result_name
        return True

    CONTEXT_HEADERS = {
        ast.WithSepStmt: ("args", "sep"),
        ast.WithEnvStmt: ("env_args", "env"),
        ast.WithConstraintStmt: ("options", "constraint"),
    }
    STATEMENT_HANDLERS = {
        ast.LetStatement: expand_let,
        ast.StepCall: expand_step,
        ast.ReturnStatement: expand_return,
        ast.WithSepStmt: expand_context,
        ast.WithEnvStmt: expand_context,
        ast.WithConstraintStmt: expand_context,
        ast.RepeatStatement: expand_repeat,
        ast.IfStatement: expand_if,
        ast.AssignStatement: validate_leaf,
        ast.ExprStatement: validate_leaf,
        ast.MutationStmt: validate_leaf,
        ast.IncludeStatement: validate_leaf,
        ast.ProtocolRefStatement: validate_leaf,
        ast.BreakStmt: validate_leaf,
        ast.ContinueStmt: validate_leaf,
    }
