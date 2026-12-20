"""Runtime records retain their registered identity across container dispatch."""
from collections import Counter
from dataclasses import make_dataclass

import pytest

from culsma.runtime.context.state import RuntimeState
from culsma.runtime.material.accounting import BalanceKey
from culsma.runtime.serialization import CheckpointError, RuntimeCodec


def test_nested_record_preserves_counter_and_named_tuple():
    codec = RuntimeCodec()
    key = BalanceKey("lot", None, "volume_uL")
    data = {"artifacts": {"t": "map", "v": {"balances": codec.encode(Counter({key: 1}))}}}
    state = codec.decode_object("RuntimeState", data)
    assert isinstance(state, RuntimeState)
    balances = state.artifacts["balances"]
    assert type(balances) is Counter
    assert type(next(iter(balances))) is BalanceKey
    assert codec.decode_mapping(data)["artifacts"] == state.artifacts


def test_same_name_cannot_register_a_foreign_type():
    codec = RuntimeCodec()
    codec.encode(RuntimeState())
    foreign = make_dataclass("RuntimeState", [])
    with pytest.raises(CheckpointError, match="RT_CHECKPOINT_TYPE_UNSUPPORTED"):
        codec.encode(foreign())


@pytest.mark.parametrize("tag, data", [("map", []), ("list", "abc"), ("tuple", {})])
def test_container_tag_requires_matching_payload(tag, data):
    with pytest.raises(CheckpointError, match="RT_CHECKPOINT_INVALID"):
        RuntimeCodec().decode({"t": tag, "v": data})
