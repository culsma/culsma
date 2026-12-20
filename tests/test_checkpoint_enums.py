"""Parameter identities must survive a host handoff and a fresh checkpoint reader."""
from copy import deepcopy

import pytest

from culsma.domains.separation import (
    CentrifugeProgramOutput, FiltrationDrive, FiltrationDriveBase, STANDARD_FILTRATION_DRIVES,
)
from culsma.driver.interface import DriverResult, ExecutionStatus
from culsma.driver.stub import StubDriver
from culsma.enum_services import PARAMETER_ENUM_TYPES
from culsma.runtime.context.checkpoint import CheckpointError, RuntimeCheckpoint
from culsma.runtime.executor import RuntimeExecutor, run
from culsma.runtime.material.args import call_arg_value
from culsma.runtime.serialization import RuntimeCodec
from test_remaining_external_enums import checked_plan


@pytest.mark.parametrize("family", PARAMETER_ENUM_TYPES.snapshot().values())
def test_parameter_members_retain_identity(family):
    members = list(family)
    codec = RuntimeCodec()
    encoded = codec.dumps({"values": members})
    restored = codec.loads(encoded)["values"]
    for original, decoded in zip(members, restored, strict=True):
        assert decoded is original


def test_original_enum_checkpoint_stays_readable_and_stable():
    original = '{"c":"CentrifugeProgramOutput","t":"enum","v":"PELLET"}'
    codec = RuntimeCheckpoint()
    assert codec.loads(original) is CentrifugeProgramOutput.PELLET
    assert codec.dumps(CentrifugeProgramOutput.PELLET) == original


def test_extension_requires_its_registered_identity():
    class CustomDrive(FiltrationDriveBase):
        CUSTOM = "custom"

    codec = RuntimeCodec()
    registry = STANDARD_FILTRATION_DRIVES.with_type(CustomDrive, "example.custom", version=2)
    with registry.activate():
        encoded = codec.encode(CustomDrive.CUSTOM)
        assert codec.decode(encoded) is CustomDrive.CUSTOM
        wrong_version = deepcopy(encoded)
        wrong_version["v"]["version"] = 1
        with pytest.raises(CheckpointError):
            codec.decode(wrong_version)
    with pytest.raises(CheckpointError):
        codec.decode(encoded)
    with pytest.raises(CheckpointError):
        codec.encode(CustomDrive.CUSTOM)


@pytest.mark.parametrize("value", [
    {"t": "enum", "c": "FiltrationDrive", "v": "PRESSURE"},
    {"t": "enum", "c": "CentrifugeProgramOutput", "v": "MISSING"},
    {"t": "enum", "c": "Unknown", "v": "VALUE"},
    {"t": "enum", "v": []},
])
def test_invalid_or_incomplete_identity_is_rejected(value):
    with pytest.raises(CheckpointError):
        RuntimeCodec().decode(value)


def test_resume_preserves_typed_program_parameter():
    class Host(StubDriver):
        def check_prepared(self, proposal):
            return self.check(proposal.driver_step)

        def execute_prepared(self, prepared):
            if prepared.driver_step.op == "sep":
                return DriverResult.from_status(ExecutionStatus.AWAITING_HOST, "WAIT")
            return self.execute(prepared.driver_step)

    plan = checked_plan("""protocol T {
        let input=tube();
        let split=sep(sample=input, program=filtration_program(
            membrane=MembraneType.FILTER_MEMBRANE, drive=FiltrationDrive.PRESSURE));
    }""")
    expected = run(deepcopy(plan), StubDriver())
    pending = run(plan, Host())
    assert expected.ok and pending.awaiting_host
    saved = RuntimeCheckpoint().export_context(pending.state)
    restored = RuntimeCheckpoint().restore_context(saved)
    step = restored.continuation.request.driver_step
    assert call_arg_value(step.args["program"], "drive") is FiltrationDrive.PRESSURE
    result = RuntimeExecutor.resume(restored, Host(), step_id=pending.awaiting_host,
                                    receipt=StubDriver().execute(step))
    assert result.ok
    assert result.state == expected.state
    assert result.events == expected.events
    assert result.material_accounting == expected.material_accounting
