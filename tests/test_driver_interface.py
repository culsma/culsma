"""Public language execution contracts, including the legacy plugin entry points."""
from copy import deepcopy
from importlib import import_module
import json
import subprocess
import sys

import pytest

from culsma.driver.interface import DriverResult
from driver_doubles import PreviewDriver
from culsma.driver.stub import StubDriver
from culsma.pipeline.plan_nodes import PlanProgram, PlanStep, ProtocolPlan
from culsma.runtime.executor import run
from culsma.runtime.replay import replay_events
from culsma.runtime.state import init_state


def plan_with_repeat():
    body = PlanStep("A", "phy", {"sample": {"kind": "IRIdentifier", "name": "probe"}})
    repeat = PlanStep("R", "repeat_bind", {
        "binding": "i", "iterable": {"kind": "IRIdentifier", "name": "items"}, "body_steps": [body],
    })
    plan = PlanProgram([ProtocolPlan("p", "p", steps=[repeat, PlanStep("B", "phy", body.args, deps=["R"])])])
    state = init_state(plan)
    state.artifacts["local_bindings"]["items"] = [1, 2]
    return plan, state


@pytest.mark.parametrize("policy", ["continue", "abort"])
def test_waiting_receipt_suspends_repeat_and_parent(policy):
    plan, state = plan_with_repeat()
    result = run(plan, StubDriver(step_payloads={"R.i0.A": {"execution_status": "running"}}), state, on_error=policy)
    assert result.state.step_status == {"R.i0.A": "waiting", "R": "waiting", "B": "pending"}
    assert "i" not in result.state.artifacts["local_bindings"]
    restored = replay_events(json.loads(json.dumps([e.to_dict() for e in result.events])))
    assert restored.step_status == result.state.step_status
    assert not run(plan, StubDriver(), restored).events


def test_nested_projections_share_one_isolated_state():
    plan, state = plan_with_repeat()
    before = deepcopy(state)
    result = run(plan, PreviewDriver(), state)
    assert state == before
    assert result.ok
    assert result.state.step_status["R.i1.A"] == "completed"
    assert result.state.step_status == replay_events(result.events).step_status


def test_real_driver_does_not_inherit_projected_completions():
    plan, state = plan_with_repeat()
    preview = run(plan, PreviewDriver(), state)
    for simulated in (preview.state, replay_events(preview.events)):
        before = deepcopy(simulated)
        result = run(plan, StubDriver(), simulated)
        assert not result.ok and not result.events
        assert result.diagnostics[-1].code == "RT_PROJECTION_STATE"
        assert simulated == before
    executed = run(plan, StubDriver(), state)
    assert executed.ok and executed.events


def test_terminal_receipt_uses_execution_state():
    class External(StubDriver):
        def execute(self, step):
            return DriverResult(True, "OK", {"receipt": {"status": "completed", "step_id": step.step_id}})

    plan, state = plan_with_repeat()
    result = run(plan, External(), state)
    assert result.ok and state is result.state
    assert state.step_status["R.i0.A"] == "completed"
    assert "projection_only" not in state.artifacts


def test_public_contracts_load_without_implementations():
    subprocess.run([sys.executable, "-c", """
import sys
from culsma.driver.interface import Driver, DriverResult, PlanStep, ProgramExecutorPort
assert not any(k.startswith("culsma.runtime") for k in sys.modules)
from culsma.runtime.executor import run
assert not any(k.startswith(('culsma.driver.framework', 'culsma.driver.robot',
                            'culsma.driver.human', 'culsma.driver.stub')) for k in sys.modules)
from culsma.driver import StubDriver
from importlib.util import find_spec
for name in ("framework", "human", "robot", "human_driver", "robot_driver"):
    assert find_spec("culsma.driver." + name) is None
"""], check=True)


def test_default_cli_needs_no_projection_framework(tmp_path):
    source = tmp_path / "input.culs"
    source.write_text('let sample = tube(label="test", capacity=2mL);')
    subprocess.run([sys.executable, "-c", """
import sys
from pathlib import Path
class NoProjection:
    def find_spec(self, name, *args):
        if name.startswith(("culsma.driver.framework", "culsma.driver.robot", "culsma.driver.human")):
            raise AssertionError(name)
sys.meta_path.insert(0, NoProjection())
from culsma.cli import execute_pipeline
result = execute_pipeline([Path(sys.argv[1])])
assert result["summary"]["runtime_ok"]
""", str(source)], check=True)


def test_stub_limits_are_optional_and_independent():
    constraint = {"requirements": ["customized"], "options": {"schema_ref": "example"}}
    step = PlanStep("request", "Mutation", gate={"constraint": constraint})
    assert StubDriver().check(step).ok
    missing = StubDriver(supported_requirements=set()).check(step)
    assert missing.unsupported_requirements == ("customized",)
    options = StubDriver(supported_constraint_option_keys=set()).check(step)
    assert options.unsupported_constraint_options == ("schema_ref",)
    assert options.payload["constraint"] == constraint


def test_legacy_imports_reference_the_same_types():
    from culsma.driver import interface
    for module, names in {
        "base": "Driver DriverResult DriverCapabilityResult ExecutionStatus DriverError",
        "result": "DriverResult ExecutionStatus DriverError",
        "models": "ProgramExecutionRequest ProgramExecutorFactory ProgramExecutorPort ProgramExecutionError",
        "groups": "GroupDriver GroupDriverResult PreparedDriverStep PreparedExecutionGroup",
    }.items():
        legacy = import_module("culsma.driver." + module)
        for name in names.split():
            assert getattr(legacy, name) is getattr(interface, name)


def test_declared_capabilities_are_immutable_and_take_priority_over_legacy_flags():
    from culsma.driver.interface import DriverCapabilities
    requirements = {("example.requirement", 1)}

    class Legacy:
        supported_requirement_types = requirements
        supports_group_execution = True

    class Current(Legacy):
        driver_capabilities = DriverCapabilities(supported_requirement_types=requirements)

    snapshot = DriverCapabilities.resolve(Legacy())
    assert snapshot.supports_group_execution
    assert not DriverCapabilities.resolve(Current()).supports_group_execution
    requirements.clear()
    assert snapshot.supported_requirement_types == Current.driver_capabilities.supported_requirement_types == {
        ("example.requirement", 1)}
    with pytest.raises(TypeError):
        DriverCapabilities(projection_only="false")


def test_driver_can_declare_capabilities_without_framework_or_legacy_attributes():
    from culsma.driver.interface import DriverCapabilities, DriverCapabilityResult, DriverResult, ExecutionStatus

    class Projector:
        driver_capabilities = DriverCapabilities(projection_only=True)

        def check(self, step):
            return DriverCapabilityResult(True, "SUPPORTED")

        def execute(self, step):
            return DriverResult.from_status(ExecutionStatus.PROJECTED, "PREVIEW")

    plan, state = plan_with_repeat()
    before = deepcopy(state)
    result = run(plan, Projector(), state)
    assert result.ok and result.state.artifacts["projection_only"] and state == before


def test_public_contract_annotations_resolve_without_private_runtime_imports():
    from typing import get_type_hints
    from culsma.driver import interface
    from culsma.runtime.material.result import MaterialUpdateResult

    for name in interface.__all__:
        get_type_hints(getattr(interface, name))
    assert "state" in get_type_hints(interface.ProjectionBinding.bind_projection)
    hints = get_type_hints(interface.PreparedDriverStep)
    assert hints["material_result"] == MaterialUpdateResult | None
    assert get_type_hints(interface.Driver.execute) == {"step": interface.PlanStep, "return": interface.DriverResult}


def test_host_handoff_is_distinct_from_device_acceptance():
    from culsma.driver.interface import DriverResult, ExecutionStatus

    class Host(StubDriver):
        def execute(self, step):
            return DriverResult.from_status(ExecutionStatus.AWAITING_HOST, "HOST_PENDING")

    plan = PlanProgram([ProtocolPlan("p", "p", steps=[PlanStep("A", "phy", {})])])
    result = run(plan, Host())
    assert result.awaiting_host == "A" and not result.ok
    assert "host dispatch" in result.user_result["headline"]
    assert result.state.step_status == {"A": "waiting"}
    assert replay_events(result.events).history[-1] == result.state.history[-1]
    accepted = run(plan, StubDriver(step_payloads={"A": {"execution_status": "accepted"}}))
    assert accepted.awaiting_host is None and not accepted.ok
    assert DriverResult(True, "RAW", {"execution_status": "awaiting_host"}).status is ExecutionStatus.UNKNOWN
    assert run(plan, StubDriver(), replay_events(result.events)).awaiting_host == "A"


def test_projection_binding_receives_private_runtime_state_once():
    from culsma.driver.interface import DriverCapabilities

    class Preview(StubDriver):
        driver_capabilities = DriverCapabilities(projection_only=True)

        def bind_projection(self, state):
            bound.append(state)

    bound = []
    plan, state = plan_with_repeat()
    before = deepcopy(state)
    result = run(plan, Preview(), state)
    assert result.ok and state == before
    assert len(bound) == 1 and bound[0] is result.state


def test_check_rejection_preserves_typed_error_without_dispatch():
    from culsma.driver.interface import DriverCapabilityResult, DriverError

    class Unsupported(StubDriver):
        def check(self, step):
            return DriverCapabilityResult(False, "UNAVAILABLE", error=DriverError(
                "NO_BINDING", phase="preflight", retryable=True))

        def execute(self, step):
            pytest.fail("A failed check must not dispatch")

    plan = PlanProgram([ProtocolPlan("p", "p", steps=[PlanStep("A", "phy", {})])])
    result = run(plan, Unsupported())
    event = next(e for e in result.events if e.kind == "STEP_FAILED")
    assert event.payload["driver_error"] == {
        "code": "NO_BINDING", "phase": "preflight", "retryable": True, "severity": "fatal",
    }
    assert DriverCapabilityResult(False, "UNAVAILABLE").error.phase == "check"
    with pytest.raises(ValueError):
        DriverCapabilityResult(True, "OK", error=DriverError("CONFLICT"))


@pytest.mark.parametrize("accepted", [True, False])
def test_prepared_adapter_receives_isolated_inputs_only_after_check(accepted):
    from culsma.driver.interface import DriverCapabilityResult, DriverResult, PreparedDriverStep

    plan, state = plan_with_repeat()
    original = deepcopy(plan)
    executed = []

    class Adapter:
        def check_prepared(self, proposal):
            proposal.driver_step.args.clear()
            proposal.before_material_state.clear()
            return DriverCapabilityResult(accepted, "CHECK")

        def execute_prepared(self, prepared):
            assert isinstance(prepared, PreparedDriverStep)
            assert prepared.capability.ok
            assert prepared.driver_step.args["sample"]["name"] == "probe"
            assert "containers" in prepared.before_material_state
            executed.append(prepared.driver_step.step_id)
            prepared.driver_step.args.clear()
            return DriverResult(True, "DONE")

    result = run(plan, Adapter(), state)
    assert result.ok == accepted
    assert executed == (["R.i0.A", "R.i1.A", "B"] if accepted else [])
    assert plan == original


def test_standard_requirements_preserve_identity_and_order():
    from culsma.domains.constraints import ConstraintRequirement, CONSTRAINT_REQUIREMENTS
    from culsma.driver.interface import RequirementCapability
    name = ConstraintRequirement.HIGH_PRECISION
    gate = {"requirements": [name, "low_carryover", name.value],
            "requirement_types": {name.value: CONSTRAINT_REQUIREMENTS.current.encode(name)}}
    assert RequirementCapability.resolve_standard(gate) == ("high_precision", "low_carryover")
    assert RequirementCapability.resolve_standard({}) == ()
    gate["requirements"] = ["low_carryover"]
    with pytest.raises(ValueError):
        RequirementCapability.resolve_standard(gate)


def test_standard_requirements_reject_other_domains_and_invalid_options():
    from enum import StrEnum
    from culsma.driver.interface import RequirementCapability
    class Other(StrEnum):
        PRECISION = "high_precision"

    for value in ({"requirements": [Other.PRECISION]}, {"requirements": "high_precision"},
                  {"options": []}, {"options": {"extra": 1}}, {"unknown": 1}):
        with pytest.raises(ValueError):
            RequirementCapability.resolve_standard(value)
