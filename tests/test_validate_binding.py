"""Direct tests for collecting and validating name reads in semantic validation."""

import pytest

from culsma.common.source import Span
from culsma.pipeline.ir_nodes import (
    IRArg, IRCall, IRGroup, IRIdentifier, IRMember, IRPlateSelector, IRQuantity,
    IRSourcePartitionRef, IRString,
)
from culsma.pipeline.validate.binding import (
    surface_reads_from_container_expr,
    surface_reads_from_current_call,
    validate_unbound_name_references_from_reads,
)


def test_container_reads_follow_group_members_selectors_and_partition_bindings():
    plate_span = Span(1, 1, 0, 5)
    sample_span = Span(2, 1, 6, 12)
    program_span = Span(2, 9, 14, 21)
    group = IRGroup([
        IRPlateSelector(IRIdentifier("plate_alias"), span=plate_span),
        IRSourcePartitionRef(
            IRMember(IRIdentifier("sample", sample_span), "contents"),
            IRIdentifier("program_alias"), IRQuantity(0, None),
        ),
    ])
    reads = surface_reads_from_container_expr(
        IRIdentifier("targets"),
        expr_bindings={"targets": group, "program_alias": IRIdentifier("program", program_span)},
        literal_bindings={"plate_alias": "plate"},
    )
    assert reads == {"plate": plate_span, "sample": sample_span, "program": program_span}


def test_lookup_reads_report_receiver_and_key_until_each_is_bound():
    call_span = Span(1, 1, 0, 25)
    key_span = Span(1, 21, 20, 23)
    call = IRCall("get", [
        IRArg("self", IRMember(IRIdentifier("sample"), "materials")),
        IRArg("arg0", IRIdentifier("key"), span=key_span),
    ], span=call_span)
    assert surface_reads_from_current_call(call, literal_bindings={}, expr_bindings={}) == {
        "sample": call_span, "key": key_span,
    }
    assert surface_reads_from_current_call(
        call, literal_bindings={}, expr_bindings={"key": IRString("A")},
    ) == {"sample": call_span}


@pytest.mark.parametrize("call,expected", [
    (IRCall("sep", [IRArg("sample", IRIdentifier("source")), IRArg("program", IRIdentifier("p"))]),
     {"source": None}),
    (IRCall("sep"), {}),
    (IRCall("other", [IRArg("sample", IRIdentifier("source"))]), {}),
    (IRCall("get", [IRArg("self", IRMember(IRIdentifier("source"), "materials"))]), {}),
    (IRCall("get", [IRArg("self", IRMember(IRIdentifier("source"), "other")),
                    IRArg("arg0", IRIdentifier("key"))]), {}),
])
def test_call_reads_follow_the_declared_call_shape(call, expected):
    assert surface_reads_from_current_call(call, literal_bindings={}, expr_bindings={}) == expected


@pytest.mark.parametrize("strict_mode", [True, False])
def test_unbound_read_diagnostics_respect_scope_and_preserve_locations(strict_mode):
    read_span = Span(2, 1, 10, 15)
    fallback = Span(1, 1, 0, 25)
    diagnostics = validate_unbound_name_references_from_reads(
        {"bound": None, "first": read_span, "second": None},
        defined_names={"bound"}, strict_mode=strict_mode, node_id="step", default_span=fallback,
    )
    expected = [("first", read_span), ("second", fallback)] if strict_mode else []
    assert len(diagnostics) == len(expected)
    for diagnostic, (name, span) in zip(diagnostics, expected):
        assert diagnostic.code == "SEM_UNBOUND_NAME_REFERENCE"
        assert f"'{name}'" in diagnostic.message
        assert (diagnostic.node_id, diagnostic.span) == ("step", span)
