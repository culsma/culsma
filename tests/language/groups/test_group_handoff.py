"""Optional native group driver boundary conformance, without a device."""
from dataclasses import replace
import pytest
from culsma.driver.stub import StubDriver
from culsma.driver.base import DriverResult, ExecutionStatus
from culsma.driver.groups import GroupDriverResult
from culsma.driver.interface import DriverCapabilities
from culsma.pipeline.plan_nodes import PlanStepTree
from culsma.runtime.executor import run
from culsma.runtime.replay import replay_events
from culsma.runtime.state import init_state
from test_group_execution import compile_program, PREFIX


class NativeTestDriver(StubDriver):
    supports_group_execution = True

    def __init__(self, state=None, invalid=False):
        super().__init__()
        self.groups = []
        self.state = state
        self.invalid = invalid
        self.formal_volumes_at_handoff = []

    def execute(self, step):
        assert step.op != 'Mutation', 'Native path must not call the external scalar execute'
        return super().execute(step)

    def execute_group(self, group):
        self.groups.append(group)
        if self.state is not None:
            containers=self.state.artifacts['material_state']['containers'].values()
            self.formal_volumes_at_handoff.append(next(c['volume_uL'] for c in containers if c['metadata'].get('label')=='Stock'))
        identities=tuple(m.driver_step.step_id for m in group.members)
        results=tuple(DriverResult(True,'DRV_OK',{'step_id':identity,'op':'Mutation'}) for identity in identities)
        return GroupDriverResult(identities[:-1] if self.invalid else identities, results)


def test_runtime_hands_group_once_without_scalar_external_calls():
    _,plan=compile_program(PREFIX+'assay[A1:H1] << [stock:20uL];')
    state=init_state(plan);driver=NativeTestDriver(state)
    result=run(plan,driver,state)
    assert result.ok, result.diagnostics
    assert len(driver.groups)==1 and len(driver.groups[0].members)==8
    assert driver.formal_volumes_at_handoff==[1000]
    assert driver.groups[0].members[-1].material_result.material_state!=driver.groups[0].members[0].before_material_state


def test_native_and_scalar_semantics_match():
    _,plan=compile_program(PREFIX+'assay[A1:H1] << [stock:20uL];')
    native=run(plan,NativeTestDriver())
    scalar=run(plan,StubDriver())
    assert native.ok and scalar.ok
    assert native.state.to_dict()==scalar.state.to_dict()
    assert native.events==scalar.events
    assert native.material_accounting==scalar.material_accounting


def test_group_opt_in_via_public_capabilities():
    class GroupAdapter(NativeTestDriver):
        supports_group_execution = False
        driver_capabilities = DriverCapabilities(supports_group_execution=True)

    _, plan = compile_program(PREFIX + 'assay[A1:A3] << [stock:20uL];')
    driver = GroupAdapter()
    result = run(plan, driver)
    assert result.ok and len(driver.groups) == 1


def test_preparation_error_preserves_scalar_prefix():
    _,plan=compile_program(PREFIX+'assay[A1:A3] << [series(stock,[20uL,300uL,10uL])];')
    driver=NativeTestDriver()
    native=run(plan,driver);scalar=run(plan,StubDriver())
    assert not native.ok and native.state.to_dict()==scalar.state.to_dict()
    assert [d.code for d in native.diagnostics]==[d.code for d in scalar.diagnostics]
    assert len(driver.groups)==1 and len(driver.groups[0].members)==1
    assert len(driver.groups[0].source_member_ids)==3


def test_invalid_results_never_commit_formal_state():
    _,plan=compile_program(PREFIX+'assay[A1:A2] << [stock:20uL];')
    driver=NativeTestDriver(invalid=True)
    result=run(plan,driver)
    assert not result.ok and any(d.code=='RT_GROUP_RESULT_INVALID' for d in result.diagnostics)
    assert next(c['volume_uL'] for c in result.state.artifacts['material_state']['containers'].values() if c['metadata'].get('label')=='Stock')==1000


def test_native_protocol_loop_and_constraints_share_reference_semantics():
    source=f'protocol Dose(stock,wells) {{ wells << [stock:20uL] with constraint(gentle); }} {PREFIX} let wells=assay[A1:A2]; repeat 2 {{ Dose(stock=stock,wells=wells); }}'
    _,plan=compile_program(source)
    driver=NativeTestDriver()
    native=run(plan,driver);scalar=run(plan,StubDriver())
    assert native.ok and scalar.ok
    assert native.state.to_dict()==scalar.state.to_dict()
    assert native.events==scalar.events
    assert len(driver.groups)==2


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("status", [ExecutionStatus.QUEUED, ExecutionStatus.ACCEPTED])
def test_waiting_member_preserves_confirmed_prefix_without_replaying_group(native, status):
    _, plan = compile_program(PREFIX + 'assay[A1:A3] << [stock:20uL];')
    group = next(step for step in plan.plans[0].steps if step.op == "MutationGroup")

    class Delayed(NativeTestDriver):
        def execute_group(self, request):
            returned = super().execute_group(request)
            first, _, third = returned.results
            second = DriverResult.from_status(status, "PENDING")
            return replace(returned, results=(first, second, third))

    first, second, third = PlanStepTree.children(group)
    driver = Delayed() if native else StubDriver(step_payloads={second.step_id: {"receipt": {"status": status.value}}})
    result = run(plan, driver)
    assert not result.ok
    statuses = result.state.step_status
    assert statuses[group.step_id] == statuses[second.step_id] == "waiting"
    assert statuses[first.step_id] == "completed" and statuses[third.step_id] == "pending"
    assert next(c["volume_uL"] for c in result.state.artifacts["material_state"]["containers"].values()
                if c["metadata"].get("label") == "Stock") == 980
    if native:
        assert len(driver.groups) == 1
        assert result.events[-1].payload["member_results"][third.step_id]["status"] == "completed"
    restored = replay_events([event.to_dict() for event in result.events])
    assert restored.step_status == statuses
    again = run(plan, driver, restored)
    assert not again.ok and not again.events
    if native:
        assert len(driver.groups) == 1


@pytest.mark.parametrize("invalid", [False, True])
def test_host_handoff_suspends_whole_group_before_member_execution(invalid):
    class Host(NativeTestDriver):
        def execute_group(self, group):
            self.groups.append(group)
            waiting = DriverResult.from_status(ExecutionStatus.AWAITING_HOST, "HOST_PENDING")
            return GroupDriverResult(group.member_ids, (waiting,) if invalid else (), handoff=waiting)

    _, plan = compile_program(PREFIX+'assay[A1:H1] << [stock:20uL];')
    driver = Host()
    result = run(plan, driver)
    group, = driver.groups
    assert not result.ok
    if invalid:
        assert any(d.code == "RT_GROUP_RESULT_INVALID" for d in result.diagnostics)
        assert result.awaiting_host is None
        return
    assert result.awaiting_host == group.step_id
    assert all(result.state.step_status[key] == "pending" for key in group.member_ids)
    assert replay_events(result.events).step_status == result.state.step_status
    assert result.state.artifacts["material_state"] == group.members[0].before_material_state


def test_resume_group_from_checkpoint_without_resubmitting_members():
    from culsma.runtime.context.checkpoint import RuntimeCheckpoint
    from culsma.runtime.executor import RuntimeExecutor

    class Host(NativeTestDriver):
        def execute_group(self, group):
            self.groups.append(group)
            waiting = DriverResult.from_status(ExecutionStatus.AWAITING_HOST, "HOST_PENDING")
            return GroupDriverResult(group.member_ids, (), handoff=waiting)

    _, plan = compile_program(PREFIX + 'assay[A1:H1] << [stock:20uL];')
    expected = run(plan, NativeTestDriver())
    host = Host()
    result = run(plan, host)
    group, = host.groups
    checkpoint = RuntimeCheckpoint().export_context(result.state)
    restored = RuntimeCheckpoint().restore_context(checkpoint)
    receipt = NativeTestDriver().execute_group(group)
    fresh_host = Host()
    with pytest.raises(ValueError, match="RT_GROUP_RESULT_INVALID"):
        RuntimeExecutor.resume(restored, fresh_host, step_id=group.step_id,
                               receipt=GroupDriverResult(group.member_ids[::-1], receipt.results))
    assert RuntimeCheckpoint().export_context(restored) == checkpoint
    resumed = RuntimeExecutor.resume(restored, fresh_host, step_id=group.step_id, receipt=receipt)
    assert not fresh_host.groups
    assert resumed.ok and resumed.events == expected.events
    assert resumed.state == expected.state
    assert resumed.material_accounting == expected.material_accounting
