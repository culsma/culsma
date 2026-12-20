"""Language Driver contract and runtime settlement, without an external backend."""
from copy import deepcopy
import json

import pytest

from culsma.driver.base import DriverError, DriverResult, ExecutionStatus
from driver_doubles import PreviewDriver
from culsma.driver.stub import StubDriver
from culsma.pipeline.plan_nodes import PlanProgram, PlanStep, ProtocolPlan
from culsma.runtime.executor import run
from culsma.runtime.replay import replay_events
from culsma.runtime.state import init_state


def probe_plan():
    args = {"sample": {"kind": "IRIdentifier", "name": "probe"}}
    return PlanProgram([ProtocolPlan("p", "p", steps=[
        PlanStep("A", "phy", args), PlanStep("B", "phy", args, deps=["A"]),
    ])])


@pytest.mark.parametrize("status", ["queued", "accepted", "running", "timed_out", "unknown"])
@pytest.mark.parametrize("policy", ["abort", "continue"])
def test_nonterminal_receipt_suspends_without_commit_or_replay(status, policy):
    plan = probe_plan()
    driver = StubDriver(step_payloads={"A": {"receipt": {"status": status, "job": "42"}}})
    result = run(plan, driver, on_error=policy)
    assert not result.ok
    assert result.state.step_status == {"A": "waiting", "B": "pending"}
    assert not result.state.artifacts.get("data_objects")
    assert [event.kind for event in result.events] == ["STEP_STARTED", "STEP_WAITING"]
    event = result.events[-1]
    assert event.payload["driver_status"] == status
    assert event.payload["driver_payload"]["receipt"]["job"] == "42"
    assert not any(d.code in {"RT_STUCK_STEP", "RT_ABORTED_AFTER_FAILURE"} for d in result.diagnostics)
    restored = replay_events(json.loads(json.dumps([e.to_dict() for e in result.events])))
    assert restored.step_status == result.state.step_status
    for state in (result.state, restored):
        resumed = run(plan, StubDriver(), state)
        assert not resumed.ok and not resumed.events
        assert resumed.state.step_status == {"A": "waiting", "B": "pending"}


@pytest.mark.parametrize("status", ["failed", "rejected", "cancelled", "aborted"])
def test_failure_never_commits_or_dispatches_dependents(status):
    result = run(probe_plan(), StubDriver(step_payloads={"A": {"receipt": {"status": status}}}))
    assert not result.ok
    assert result.state.step_status == {"A": "failed", "B": "skipped"}
    assert [e.step_id for e in result.events if e.kind == "STEP_STARTED"] == ["A"]
    event = next(e for e in result.events if e.kind == "STEP_FAILED")
    assert event.payload["driver_status"] == status
    assert event.payload["driver_error"]["phase"] == "execute"
    assert not result.state.artifacts.get("data_objects")


def test_synchronous_positional_and_keyword_results_preserve_legacy_contract():
    payload = {"device_record": "example"}
    assert DriverResult(True, "OK", payload) == DriverResult(ok=True, code="OK", payload=payload)
    assert DriverResult(True, "OK", payload).status is ExecutionStatus.COMPLETED
    assert DriverResult(False, "ERROR", payload).status is ExecutionStatus.FAILED
    assert DriverResult.from_status(ExecutionStatus.ACCEPTED, "SUBMITTED").ok is False
    assert DriverResult.from_status(ExecutionStatus.COMPLETED, "DONE").ok is True
    assert not DriverResult(True, "SUBMITTED", status=ExecutionStatus.RUNNING).ok
    with pytest.raises(TypeError):
        DriverResult(True, "OK", status="completed")


@pytest.mark.parametrize("payload", [
    {"receipt": None}, {"receipt": {}}, {"receipt": {"status": []}},
    {"receipt": {"status": "vendor-new"}}, {"execution_status": "accepted"},
    {"receipt": {"status": "completed"}, "execution_status": "running"},
    {"receipt": {"status": "completed", "step_id": "not-A"}},
    {"receipt": {"status": "completed", "error": {"code": "FAULT"}}},
    {"step_id": "not-A", "receipt": {"step_id": "not-A", "status": "completed"}},
])
def test_bad_or_conflicting_feedback_does_not_authorize_effects(payload):
    result = run(probe_plan(), StubDriver(step_payloads={"A": payload}))
    assert not result.ok
    assert result.state.step_status == {"A": "waiting", "B": "pending"}


def test_typed_error_survives_the_public_event_boundary():
    class Failed(StubDriver):
        def execute(self, step):
            return DriverResult.from_status(ExecutionStatus.REJECTED, "REJECTED",
                {"evidence_refs": ["log-01"]}, error=DriverError("OFFLINE", phase="dispatch", retryable=False))

    result = run(probe_plan(), Failed())
    failure = next(e for e in result.events if e.kind == "STEP_FAILED").to_dict()
    assert failure["step_id"] == "A"
    assert failure["payload"]["driver_error"] == {
        "code": "OFFLINE", "phase": "dispatch", "severity": "fatal", "retryable": False}
    assert failure["payload"]["driver_payload"]["evidence_refs"] == ["log-01"]


def test_command_projection_isolated_from_live_state_and_receipt():
    plan = probe_plan()
    state = init_state(plan)
    before = deepcopy(state)
    result = run(plan, PreviewDriver(), state)
    assert result.ok and state == before
    assert result.state.artifacts["projection_only"]
    assert replay_events(result.events).artifacts["projection_only"]
    assert "projection" in result.user_result["headline"].lower()
    command = PreviewDriver().execute(plan.plans[0].steps[0])
    assert command.status is ExecutionStatus.PROJECTED
    assert "receipt" not in command.payload
    assert all(e.payload.get("driver_status") == "projected" for e in result.events if e.kind == "STEP_COMPLETED")


def test_unverified_feedback_preserves_error_and_waits_for_confirmation():
    class External(StubDriver):
        def execute(self, step):
            return DriverResult.from_status(
                ExecutionStatus.UNKNOWN, "UNVERIFIED",
                error=DriverError("FAULT", phase="verify", retryable=False),
            )

    result = run(probe_plan(), External())
    assert result.state.step_status == {"A": "waiting", "B": "pending"}
    failure = result.events[-1].payload["driver_error"]
    assert failure["code"] == "FAULT" and failure["phase"] == "verify"
    assert failure["retryable"] is False


@pytest.mark.parametrize(("payload", "reason"), [
    ({"execution_status": "projected"}, "DRV_UNEXPECTED_PROJECTION"),
    ({"receipt": {"status": "completed", "step_id": "B"}}, "DRV_RECEIPT_STEP_MISMATCH"),
])
def test_non_projecting_driver_cannot_commit_unrelated_success(payload, reason):
    plan = probe_plan()
    state = init_state(plan)
    result = run(plan, StubDriver(step_payloads={"A": payload}), state)
    assert not result.ok
    assert state.step_status == {"A": "waiting", "B": "pending"}
    assert not state.artifacts.get("data_objects")
    assert result.events[-1].payload["driver_error"]["code"] == reason
