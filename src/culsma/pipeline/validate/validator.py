"""Semantic validation for Canonical IR v0.1."""

from __future__ import annotations

from typing import Mapping

from culsma.common.diagnostics import Diagnostic
from culsma.pipeline.compat.returns_header import returns_header_diagnostics
from culsma.pipeline.analysis import CompileAnalysis, ProtocolAnalysis
from culsma.pipeline.content_inputs import ContentArgumentResolver, ContentArgumentScope, content_enum_diagnostics
from culsma.pipeline.ir_nodes import IRBoolean, IRList, IRParam, IRProgram, IRQuantity, IRScriptEntry, IRString
from culsma.pipeline.operation_specs import BUILTIN_OPERATION_SPECS, OperationSpec
from culsma.pipeline.scope import ScopeQueryService

from .context import ValidationResult, _GroupBinding
from .expression_contracts import validate_print_expression_position
from .groups import GroupIndexValidator
from .statements import StatementValidationContext, validate_statement_list_with_context


def validate(
    ir: IRProgram,
    *,
    analysis: CompileAnalysis,
    operation_specs: Mapping[str, OperationSpec] = BUILTIN_OPERATION_SPECS,
    initial_defined_names: set[str] | None = None,
    enforce_binding: bool = False,
    content_whitelist_mode: str = "compat",
    content_type_policy: str = "required",
) -> ValidationResult:
    """Validate IR against builtin operation signature rules."""
    diagnostics: list[Diagnostic] = [*analysis.source_diagnostics, *returns_header_diagnostics(ir)]
    operations = operation_specs
    scope_query = ScopeQueryService.from_model(analysis.scope)

    for unit in [*ir.protocols, *([ir.script_entry] if ir.script_entry is not None else [])]:
        expressions = [unit.return_value, *(arg.value for arg in unit.return_bindings)]
        expressions.extend(param.default for param in getattr(unit, "params", []))
        for expr in expressions:
            diagnostics.extend(validate_print_expression_position(expr, node_id=unit.id))

    if ir.script_entry is not None:
        validate_script_entry(
            ir.script_entry,
            analysis=analysis,
            operations=operations,
            scope_query=scope_query,
            diagnostics=diagnostics,
            initial_defined_names=initial_defined_names,
            enforce_binding=enforce_binding,
            content_whitelist_mode=content_whitelist_mode,
            content_type_policy=content_type_policy,
        )

    for protocol in ir.protocols:
        literal_bindings = literal_param_bindings(protocol.params)
        expr_bindings = {
            param.name: param.default
            for param in protocol.params
            if param.default is not None
        }
        group_bindings: dict[str, _GroupBinding] = {}
        for param in protocol.params:
            # Definitions have no concrete actuals. Validate the index itself
            # here; expanded calls validate the actual group kind and size.
            binding = (
                _GroupBinding(kind="unbound_parameter") if param.default is None
                else GroupIndexValidator.classify_binding(
                    param.default, literal_bindings=literal_bindings,
                    expr_bindings=expr_bindings, group_bindings=group_bindings,
                )
            )
            if binding is not None:
                group_bindings[param.name] = binding
        defined_names: set[str] = set(initial_defined_names or set()) | {param.name for param in protocol.params}
        content_scope = ContentArgumentScope(literal_bindings, expr_bindings, defined_names)
        for param in protocol.params:
            if param.default is not None:
                result = ContentArgumentResolver.resolve_argument(param.default, None, content_scope)
                diagnostics.extend(content_enum_diagnostics(result, span=param.default.span, node_id=protocol.id))
        protocol_analysis = analysis.protocols.get(protocol.id, ProtocolAnalysis())
        ctx = StatementValidationContext(
            literal_bindings=literal_bindings,
            expr_bindings=expr_bindings,
            group_bindings=group_bindings,
            defined_names=defined_names,
            active_requirements=(),
            diagnostics=diagnostics,
            operations=operations,
            analysis=analysis,
            protocol_analysis=protocol_analysis,
            enforce_binding=enforce_binding,
            content_whitelist_mode=content_whitelist_mode,
            content_type_policy=content_type_policy,
            scope_query=scope_query,
        )
        validate_statement_list_with_context(protocol.statements, ctx)

    return ValidationResult(ir=ir, diagnostics=deduplicate_diagnostics(diagnostics))


def validate_script_entry(
    script: IRScriptEntry,
    *,
    analysis: CompileAnalysis,
    operations: Mapping[str, OperationSpec],
    scope_query: ScopeQueryService,
    diagnostics: list[Diagnostic],
    initial_defined_names: set[str] | None,
    enforce_binding: bool,
    content_whitelist_mode: str,
    content_type_policy: str,
) -> None:
    ctx = StatementValidationContext(
        literal_bindings={},
        expr_bindings={},
        group_bindings={},
        defined_names=set(initial_defined_names or set()),
        active_requirements=(),
        diagnostics=diagnostics,
        operations=operations,
        analysis=analysis,
        protocol_analysis=analysis.protocols.get(script.id, ProtocolAnalysis()),
        enforce_binding=enforce_binding,
        content_whitelist_mode=content_whitelist_mode,
        content_type_policy=content_type_policy,
        scope_query=scope_query,
    )
    validate_statement_list_with_context(script.statements, ctx)


def literal_param_bindings(params: list[IRParam]) -> dict[str, object]:
    bindings: dict[str, object] = {}
    for param in params:
        literal = literal_param_value(param.default)
        if literal is not None:
            bindings[param.name] = literal
    return bindings


def literal_param_value(value: object) -> object | None:
    if isinstance(value, IRString):
        return value.value
    if isinstance(value, IRBoolean):
        return value.value
    if isinstance(value, IRQuantity) and value.unit is None:
        return float(value.value)
    if isinstance(value, IRList):
        items = [literal_param_value(item) for item in value.elements]
        if all(isinstance(item, str) for item in items):
            return items
    return None


def deduplicate_diagnostics(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    """Collapse repeated visits to one source occurrence, not equal coordinates.

    Expansion and compilation retain the original immutable Span object. Its
    identity distinguishes source occurrences even across files with identical
    text. Without a span, node identity is the conservative fallback.
    """
    seen: set[tuple[object, ...]] = set()
    unique: list[Diagnostic] = []
    for diagnostic in diagnostics:
        span = diagnostic.span
        if span is not None:
            origin = ("span", id(span))
        elif diagnostic.node_id is not None:
            origin = ("node", diagnostic.node_id)
        else:
            origin = ("diagnostic", id(diagnostic))
        key = (
            diagnostic.code,
            diagnostic.message,
            diagnostic.severity,
            origin,
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(diagnostic)
    return unique
