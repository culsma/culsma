"""Shared static quantity evaluation for Pipeline consumers.

Resolve bindings, preserve deferred dimensions, and use common quantity arithmetic.
Callers own parameter-specific constraints and diagnostics.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from culsma.common.quantity_arithmetic import (
    QuantityArithmeticError, quantity_binary, quantity_parts, quantity_result_unit,
)
from culsma.pipeline.container_views import is_container_contents_volume, is_material_concentration_read
from culsma.pipeline.expression_resolution import resolve_expression, ResolutionStatus
from culsma.pipeline.ir_nodes import IRIdentifier, IRMember, IRQuantity, IRUnary, IRBinary


@dataclass(frozen=True)
class DeferredNumeric:
    """Numeric kind retained when control flow prevents static value inference."""

    kind: str
    unit: str | None = None
    span: Any = None


@dataclass(frozen=True)
class InvalidNumeric:
    """A known invalid calculation retained for the consuming slot's diagnostic."""

    kind: str
    error: QuantityArithmeticError


class DeferredQuantity(Exception):
    """A quantity has a known kind/dimension but no statically known value."""

    def __init__(self, numeric: DeferredNumeric | None = None, *, names: frozenset[str] = frozenset()):
        self.numeric = numeric or DeferredNumeric("unknown")
        self.names = names


def evaluate_quantity(
    value: Any, expr_bindings: dict[str, Any], seen: frozenset[Any] = frozenset(),
) -> IRQuantity | None:
    """Return a known quantity, defer a numeric value, or reject a nonnumeric expression."""
    match value:
        # Plan bindings contain serialized IR. Adapt one node at a time so both
        # representations use the same arithmetic, reference and error handling.
        case {"kind": "IRQuantity", "value": number}:
            return evaluate_quantity(IRQuantity(number, value.get("unit")), expr_bindings, seen)
        case {"kind": "IRIdentifier", "name": name}:
            return evaluate_quantity(IRIdentifier(name), expr_bindings, seen)
        case {"kind": "IRMember", "base": base, "member": member}:
            return evaluate_quantity(IRMember(base, member), expr_bindings, seen)
        case {"kind": "IRUnary", "op": op, "operand": operand}:
            return evaluate_quantity(IRUnary(op, operand), expr_bindings, seen)
        case {"kind": "IRBinary", "op": op, "left": left, "right": right}:
            return evaluate_quantity(IRBinary(op, left, right), expr_bindings, seen)
        case int() | float() if not isinstance(value, bool):
            return evaluate_quantity(IRQuantity(value, None), expr_bindings, seen)
        case IRQuantity(value=number, unit=unit):
            quantity_parts(number if unit is None else (number, unit))
            return value
        case IRIdentifier() | IRMember():
            return evaluate_quantity_reference(value, expr_bindings, seen)
        case IRUnary(op="-", operand=operand):
            inner = evaluate_quantity(operand, expr_bindings, seen)
            if inner is None:
                return None
            return IRQuantity(value=-inner.value, unit=inner.unit, span=value.span or inner.span)
        case IRBinary(op="+" | "-" | "*" | "/"):
            return evaluate_binary_quantity(value, expr_bindings, seen)
        case DeferredNumeric():
            raise DeferredQuantity(value)
        case InvalidNumeric(error=error):
            raise error
        case _:
            return None


def evaluate_quantity_reference(
    reference: IRIdentifier | IRMember, bindings: dict[str, Any], seen: frozenset[Any],
) -> IRQuantity | None:
    """Follow a binding or retain the dimension of a runtime material read."""
    result = resolve_expression(reference, bindings, seen)
    if result.status is ResolutionStatus.RESOLVED:
        return evaluate_quantity(result.value, bindings, result.visited)
    if result.status is ResolutionStatus.INVALID:
        return None

    names = frozenset({result.detail}) if result.detail else frozenset()
    if is_container_contents_volume(result.value):
        raise DeferredQuantity(DeferredNumeric("quantity", "uL", reference.span), names=names)
    if is_material_concentration_read(result.value, bindings):
        raise DeferredQuantity(DeferredNumeric("quantity", "mg_per_uL", reference.span), names=names)
    raise DeferredQuantity(names=names)


def evaluate_binary_quantity(
    expression: IRBinary, bindings: dict[str, Any], seen: frozenset[Any],
) -> IRQuantity | None:
    """Check both operands so a pending value does not hide a known arithmetic error."""
    operands = []
    names: set[str] = set()
    for operand in (expression.left, expression.right):
        try:
            operands.append(evaluate_quantity(operand, bindings, seen))
        except DeferredQuantity as pending:
            operands.append(pending.numeric)
            names.update(pending.names)

    left, right = operands
    if left is None or right is None:
        return None
    if expression.op == "/" and isinstance(right, IRQuantity) and right.value == 0:
        raise QuantityArithmeticError("zero", "Division by zero in quantity expression")

    pending_operands = [operand for operand in operands if isinstance(operand, DeferredNumeric)]
    if pending_operands:
        for operand in pending_operands:
            if operand.kind == "unknown" or (operand.kind == "quantity" and operand.unit is None):
                raise DeferredQuantity(names=frozenset(names))
        unit = quantity_result_unit(expression.op, left.unit, right.unit)
        numeric = DeferredNumeric("quantity" if unit is not None else "int", unit)
        raise DeferredQuantity(numeric, names=frozenset(names))

    result = quantity_binary(
        expression.op,
        (left.value, left.unit) if left.unit is not None else left.value,
        (right.value, right.unit) if right.unit is not None else right.value,
    )
    number, unit = quantity_parts(result)
    return IRQuantity(value=number, unit=unit, span=expression.span)
