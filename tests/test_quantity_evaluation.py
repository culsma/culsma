"""Shared Pipeline quantity evaluation preserves values, dimensions and dependencies."""
import pytest

from culsma.common.quantity_arithmetic import QuantityArithmeticError
from culsma.pipeline.ir_nodes import IRBinary, IRIdentifier, IRMember, IRQuantity, IRRecord, IRUnary
from culsma.pipeline.quantity_evaluation import (
    DeferredNumeric, DeferredQuantity, InvalidNumeric, evaluate_quantity,
    evaluate_binary_quantity, evaluate_quantity_reference,
)


def test_shared_evaluator_resolves_records_and_converts_compatible_units():
    value = IRBinary("-", IRMember(IRIdentifier("settings"), "volume"), IRQuantity(250, "uL"))
    bindings = {"settings": IRRecord({"volume": IRQuantity(1, "mL")})}
    result = evaluate_quantity(value, bindings)
    assert (result.value, result.unit) == (0.75, "mL")
    negative = evaluate_quantity(IRUnary("-", value), bindings)
    assert (negative.value, negative.unit) == (-0.75, "mL")


def test_shared_evaluator_keeps_all_unbound_names_through_arithmetic():
    value = IRBinary("+", IRIdentifier("x"), IRUnary("-", IRIdentifier("y")))
    with pytest.raises(DeferredQuantity) as pending:
        evaluate_binary_quantity(value, {}, frozenset())
    assert pending.value.names == {"x", "y"}


def test_deferred_numeric_keeps_dimension_and_rejects_incompatible_arithmetic():
    value = IRBinary("+", IRIdentifier("volume"), IRQuantity(1, "mL"))
    with pytest.raises(DeferredQuantity) as pending:
        evaluate_quantity(value, {"volume": DeferredNumeric("quantity", "uL")})
    assert pending.value.numeric.unit == "uL"
    with pytest.raises(QuantityArithmeticError):
        evaluate_quantity(value, {"volume": DeferredNumeric("quantity", "mg")})


def test_known_errors_survive_deferred_operands_and_bindings():
    with pytest.raises(QuantityArithmeticError):
        evaluate_quantity(IRBinary("/", IRIdentifier("x"), IRQuantity(0, None)), {})
    error = QuantityArithmeticError("zero", "division by zero")
    with pytest.raises(QuantityArithmeticError) as caught:
        evaluate_quantity(IRIdentifier("x"), {"x": InvalidNumeric("int", error)})
    assert caught.value is error


def test_runtime_volume_read_defers_with_its_dimension():
    volume = IRMember(IRMember(IRIdentifier("sample"), "contents"), "volume")
    for reference in (volume, IRIdentifier("v")):
        with pytest.raises(DeferredQuantity) as pending:
            evaluate_quantity_reference(reference, {"v": volume}, frozenset())
        assert pending.value.numeric.unit == "uL"
        assert pending.value.names == {"sample"}
    assert evaluate_quantity_reference(volume, {"sample": IRRecord({})}, frozenset()) is None


def test_shared_evaluator_terminates_record_projection_cycles():
    value = IRMember(IRIdentifier("settings"), "fraction")
    record = IRRecord({"fraction": IRBinary("-", IRQuantity(1, None), value)})
    assert evaluate_quantity(value, {"settings": record}) is None


@pytest.mark.parametrize('expression,bindings,expected', [
    (IRQuantity(2, None), {}, (2, None)),
    (IRIdentifier('n'), {'n': IRQuantity(3, None)}, (3, None)),
    (IRMember(IRIdentifier('options'), 'n'), {'options': IRRecord({'n': IRQuantity(4, None)})}, (4, None)),
    (IRUnary('-', IRQuantity(2, None)), {}, (-2, None)),
    (IRBinary('/', IRQuantity(1, 'mL'), IRQuantity(500, 'uL')), {}, (2, None)),
    (IRBinary('-', IRIdentifier('n'), IRQuantity(1, None)), {'n': IRQuantity(3, None)}, (2, None)),
])
def test_serialized_and_ir_quantities_share_evaluation(expression, bindings, expected):
    from culsma.pipeline.plan.serialization import PlanExpressionSerializer
    serializer = PlanExpressionSerializer()
    encoded = serializer.serialize_expr(expression)
    encoded_bindings = {key: serializer.serialize_expr(value) for key, value in bindings.items()}
    for expr, env in ((expression, bindings), (encoded, encoded_bindings)):
        result = evaluate_quantity(expr, env)
        assert (result.value, result.unit) == expected


def test_serialized_quantities_preserve_failure_and_deferred_behavior():
    from culsma.pipeline.plan.serialization import PlanExpressionSerializer
    serializer = PlanExpressionSerializer()
    for expression in (
        IRBinary('/', IRQuantity(1, None), IRQuantity(0, None)),
        IRQuantity(float('inf'), None),
        IRQuantity(True, None),
    ):
        with pytest.raises(QuantityArithmeticError):
            evaluate_quantity(serializer.serialize_expr(expression), {})
    pending = serializer.serialize_expr(IRBinary('+', IRIdentifier('missing'), IRQuantity(1, None)))
    with pytest.raises(DeferredQuantity):
        evaluate_quantity(pending, {})
    cycle = {'x': serializer.serialize_expr(IRBinary('+', IRIdentifier('x'), IRQuantity(1, None)))}
    assert evaluate_quantity(serializer.serialize_expr(IRIdentifier('x')), cycle) is None
    assert evaluate_quantity(True, {}) is None
    assert evaluate_quantity(2, {}).value == 2
