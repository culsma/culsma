"""Portable host handoffs must survive a new interpreter without dispatching the prefix."""
from copy import deepcopy
import pytest
from culsma.driver.interface import DriverError, DriverResult, ExecutionStatus, GroupDriverResult, DriverCapabilities
from culsma.driver.stub import StubDriver
from culsma.runtime.context.checkpoint import RuntimeCheckpoint, CheckpointError
from culsma.runtime.executor import run, RuntimeExecutor
from culsma.runtime.state import init_state
from culsma.pipeline.plan_nodes import PlanStep, PlanProgram, ProtocolPlan


class Host(StubDriver):
    def __init__(self, *, groups=False):
        super().__init__()
        self.requests = []
        self.driver_capabilities = DriverCapabilities(supports_group_execution=groups)

    def execute(self, step):
        self.requests.append(step.step_id)
        return DriverResult.from_status(ExecutionStatus.AWAITING_HOST, "WAIT")

    def execute_group(self, prepared):
        self.requests.append(prepared.step_id)
        return GroupDriverResult(prepared.member_ids, (), self.waiting())

    def waiting(self):
        return DriverResult.from_status(ExecutionStatus.AWAITING_HOST, "WAIT")


def repeat_program():
    body = PlanStep("A", "phy", {"sample": {"kind": "IRIdentifier", "name": "probe"}})
    repeat = PlanStep("R", "repeat_bind", {
        "binding": "i", "iterable": {"kind": "IRIdentifier", "name": "items"}, "body_steps": [body],
    })
    plan = PlanProgram([ProtocolPlan("p", "p", steps=[repeat, PlanStep("B", "phy", body.args, deps=["R"])])])
    state = init_state(plan)
    state.artifacts["local_bindings"]["items"] = [1, 2]
    return plan, state


def test_resume_nested_scope_without_revisiting_prior_iteration():
    plan, state = repeat_program()
    expected = run(plan, StubDriver(), deepcopy(state))
    host = Host()
    result = run(plan, host, state)
    for identity in ["R.i0.A", "R.i1.A", "B"]:
        assert result.awaiting_host == identity
        assert host.requests == [identity]
        snapshot = RuntimeCheckpoint().export_context(result.state)
        restored = RuntimeCheckpoint().restore_context(snapshot)
        host = Host()
        request = restored.continuation.request
        while hasattr(request, "child"):
            request = request.child.request
        result = RuntimeExecutor.resume(restored, host, step_id=identity,
            receipt=StubDriver().execute(request.driver_step))
        assert restored.awaiting_host == identity
    assert not host.requests and result.ok and result.state.continuation is None
    assert result.events == expected.events
    assert result.state == expected.state


def test_rejected_host_receipt_closes_nested_request_without_replaying_prefix():
    plan, state = repeat_program()
    initial = run(plan, Host(), state)
    pending = RuntimeExecutor.resume(initial.state, Host(), step_id="R.i0.A", receipt=DriverResult(True, "DONE"))
    codec = RuntimeCheckpoint()
    restored = codec.restore_context(codec.export_context(pending.state))
    host = Host()
    failure = DriverResult.from_status(ExecutionStatus.REJECTED, "REFUSED", {"evidence_refs": ["e1"]},
                                       error=DriverError("OFFLINE", phase="dispatch"))
    result = RuntimeExecutor.resume(restored, host, step_id="R.i1.A", receipt=failure)
    assert not result.ok and not host.requests
    assert result.awaiting_host is None and result.state.continuation is None
    assert result.state.step_status["R.i0.A"] == "completed"
    assert result.state.step_status["R.i1.A"] == result.state.step_status["R"] == "failed"
    assert result.state.step_status["B"] == "skipped"
    event, = (e for e in result.events if e.kind == "STEP_FAILED" and e.step_id == "R.i1.A")
    assert event.payload["driver_status"] == "rejected"
    assert event.payload["driver_error"]["code"] == "OFFLINE"
    assert event.payload["driver_payload"]["evidence_refs"] == ["e1"]


def test_invalid_receipt_or_version_cannot_move_cursor():
    plan, state = repeat_program()
    pending = run(plan, Host(), state)
    codec = RuntimeCheckpoint()
    snapshot = codec.export_context(pending.state)
    for identity, response in [("wrong", DriverResult(True, "DONE")),
            (pending.awaiting_host, DriverResult.from_status(ExecutionStatus.ACCEPTED, "NOT_DONE")),
            (pending.awaiting_host, DriverResult.from_status(ExecutionStatus.UNKNOWN, "UNCONFIRMED")),
            (pending.awaiting_host, DriverResult(True, "DONE", {"receipt": {"step_id": "wrong"}}))]:
        with pytest.raises(ValueError, match="RT_RESUME"):
            RuntimeExecutor.resume(state, Host(), step_id=identity, receipt=response)
        assert codec.export_context(state) == snapshot
    with pytest.raises(CheckpointError):
        codec.restore_context(codec.dumps({"version": 2, "state": state}))
