"""Local bindings and structural AST traversal for protocol expansion.

Only variable declarations and Identifier nodes change names. Operation names,
argument names, record keys, enum members and selector coordinates keep theirs.
"""

from __future__ import annotations

from dataclasses import fields, replace
from typing import Iterator, TypeVar

from culsma.common.source import Span
from culsma.parser import ast_nodes as ast
from .protocol_inputs import map_protocol_inputs


BLOCK_FIELDS = {
    ast.WithSepStmt: ("statements",),
    ast.WithEnvStmt: ("statements",),
    ast.WithConstraintStmt: ("statements",),
    ast.RepeatStatement: ("statements",),
    ast.IfStatement: ("then_statements", "else_statements"),
}
AST_NODE_TYPES = ast.Expression | ast.Statement | ast.Arg | ast.ReturnBinding | ast.SelectorRegion
NodeT = TypeVar("NodeT", bound=AST_NODE_TYPES)


def statement_blocks(statement: ast.Statement) -> Iterator[list[ast.Statement]]:
    """Yield immediate bodies, including both conditional branches."""
    for name in BLOCK_FIELDS.get(type(statement), ()):
        yield getattr(statement, name)


def declared_names(statements: list[ast.Statement]) -> set[str]:
    """Collect local names across all nested statement blocks."""
    names: set[str] = set()
    for stmt in statements:
        match stmt:
            case ast.LetStatement(name=name) | ast.RepeatStatement(binding=name) if name is not None:
                names.add(name)
            case ast.AssignStatement(target=ast.Identifier(name=name)):
                names.add(name)
        for block in statement_blocks(stmt):
            names.update(declared_names(block))
    return names


def split_component_body(protocol: ast.ProtocolDecl) -> tuple[list[ast.Statement], ast.ReturnStatement | None]:
    """Validate the existing single, top-level tail-return contract."""
    ensure_no_nested_return(protocol.statements, protocol_name=protocol.name)
    body = list(protocol.statements)
    tail = body.pop() if body and isinstance(body[-1], ast.ReturnStatement) else None
    if any(isinstance(stmt, ast.ReturnStatement) for stmt in body):
        raise ValueError(f"Component '{protocol.name}' only supports tail return statements")
    return body, tail


def ensure_no_nested_return(statements: list[ast.Statement], *, protocol_name: str) -> None:
    for stmt in statements:
        for block in statement_blocks(stmt):
            if any(isinstance(item, ast.ReturnStatement) for item in block):
                raise ValueError(f"Component '{protocol_name}' only supports top-level tail return statements")
            ensure_no_nested_return(block, protocol_name=protocol_name)


def component_call_name(expr: object) -> str | None:
    match expr:
        case ast.CallExpr(name=name) | ast.StepCall(name=name):
            return name
        case ast.ProtocolCallExpr(module=module, protocol=protocol):
            return f"{module}.{protocol}"
    return None


def expressions_in(value: object) -> Iterator[ast.Expression]:
    """Read expression children through argument/list/record wrappers."""
    match value:
        case ast.Arg(value=expression):
            yield expression
        case list() | tuple():
            for item in value:
                yield from expressions_in(item)
        case dict():
            for item in value.values():
                yield from expressions_in(item)
        case _ if isinstance(value, ast.Expression):
            yield value


def contains_component_call(expr: ast.Expression, lookup: dict[str, ast.ProtocolDecl]) -> bool:
    if component_call_name(expr) in lookup:
        return True
    # key_items duplicates record entries and its keys are labels, not reads.
    return any(
        contains_component_call(child, lookup)
        for field in fields(expr) if field.name not in {"span", "key_items"}
        for child in expressions_in(getattr(expr, field.name))
    )


def assert_no_nested_component_calls(expr: ast.Expression, lookup: dict[str, ast.ProtocolDecl], *, owner: str) -> None:
    if contains_component_call(expr, lookup):
        raise ValueError(f"{owner} does not support nested component calls; hoist them into a let binding first")


class ComponentBindings:
    """Bind one call's arguments and rename its local variable scope."""

    def __init__(self, protocol: ast.ProtocolDecl, *, token_seed: str) -> None:
        self.protocol = protocol
        names = {param.name for param in protocol.params} | declared_names(protocol.statements)
        self.rename_map = {name: f"__cmp_{token_seed}_{name}" for name in sorted(names)}

    def bind_arguments(
        self, call_args: list[ast.Arg], *, call_span: Span | None = None,
    ) -> list[ast.LetStatement]:
        provided = self.resolve_arguments(call_args)
        prefix = []
        for param in self.protocol.params:
            if param.name in provided:
                value = provided[param.name]
            elif param.default is not None:
                value = self.rename(param.default)
            else:
                raise ValueError(f"Component '{self.protocol.name}' requires argument '{param.name}'")
            prefix.append(ast.LetStatement(
                name=self.rename_map[param.name], value=value, span=call_span or param.span,
            ))
        return prefix

    def resolve_arguments(self, call_args: list[ast.Arg]) -> dict[str, ast.Expression]:
        """Resolve positional/named slots without rewriting caller expressions."""
        provided: dict[str, ast.Expression] = {}
        params = self.protocol.params
        param_names = {param.name for param in params}
        for index, arg in enumerate(call_args):
            name = arg.name
            if name == f"$arg{index}" or (name == f"arg{index}" and name not in param_names):
                if index >= len(params):
                    raise ValueError(f"Component '{self.protocol.name}' received too many positional arguments")
                name = params[index].name
            if name in provided:
                raise ValueError(f"Component '{self.protocol.name}' received duplicate argument '{name}'")
            if name not in param_names:
                raise ValueError(f"Component '{self.protocol.name}' does not accept argument '{name}'")
            provided[name] = arg.value
        return provided

    def map_value(self, value: object) -> object:
        """Transform AST children, leaving scalar labels and source spans alone."""
        match value:
            case list():
                return [self.map_value(item) for item in value]
            case dict():
                return {key: self.map_value(item) for key, item in value.items()}
            case _ if isinstance(value, AST_NODE_TYPES):
                return self.rename(value)
        return value

    def rename(self, node: NodeT) -> NodeT:
        """Rebuild an AST node while preserving its non-binding metadata."""
        if not isinstance(node, AST_NODE_TYPES):
            raise TypeError(f"Unsupported AST node for renaming: {type(node).__name__}")
        updates = {
            field.name: self.map_value(getattr(node, field.name))
            for field in fields(node)
            if field.name not in {"span", "protocol_inputs", "key_items"}
        }
        match node:
            case ast.Identifier(name=name) | ast.LetStatement(name=name):
                updates["name"] = self.rename_map.get(name, name)
            case ast.RepeatStatement(binding=name) if name is not None:
                updates["binding"] = self.rename_map.get(name, name)
            case ast.RecordLiteral(key_items=items):
                updates["key_items"] = [(key, self.rename(value)) for key, value in items]
        if isinstance(node, ast.LetStatement):
            updates["protocol_inputs"] = map_protocol_inputs(node.protocol_inputs, self.rename)
        return replace(node, **updates)
