"""Session-owned preflight and commit boundaries, independent of handlers."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from culsma.common.diagnostics import Diagnostic
from culsma.driver.stub import StubDriver
from culsma.pipeline.plan_nodes import PlanProgram, PlanStep
from culsma.runtime.event_log import EventLog
from culsma.runtime.material.compute import MaterialCompute
from culsma.runtime.material.result import MaterialUpdateResult
from culsma.runtime.observation import ObservationRecorder
from culsma.runtime.session import RuntimeSession
from culsma.runtime.state import RuntimeState


@pytest.fixture
def session():
    return RuntimeSession(
        plan=PlanProgram(), driver=StubDriver(), state=RuntimeState(),
        diagnostics=[], event_log=EventLog(), step_by_id={}, ordered_steps=[],
        step_index_by_id={}, protocol_plan_by_last_step_id={}, ref_groups={},
        ref_groups_by_first={}, ref_cache={}, material_compute=MaterialCompute(),
        observation_recorder=ObservationRecorder(),
    )


def test_preflight_returns_isolated_candidate_without_committing(session):
    original = {'containers': {}}
    session.state.artifacts['material_state'] = original
    before = deepcopy(original)
    candidate = session.preflight_material_step(PlanStep('step', 'FutureNoop'))
    assert candidate.ok
    candidate.material_state['containers']['candidate_only'] = {}
    assert session.state.artifacts['material_state'] is original
    assert original == before
    assert not session.event_log.events


@pytest.mark.parametrize('op,args,should_compute', [
    ('AllocContainer', {}, True), ('DefineContent', {}, True),
    ('LoadContent', {}, True), ('AnnotateContent', {}, True),
    ('FinalizeContainerContents', {}, True),
    ('agit', {'sample': {'kind': 'plate_ref', 'id': 'plate'}}, True),
    ('agit', {'sample': {'kind': 'container_ref', 'id': 'tube'}}, False),
    ('sep', {}, False), ('img', {}, False),
])
def test_preflight_bootstraps_only_material_initialization_or_plate_action(session, op, args, should_compute):
    candidate = MaterialUpdateResult({'containers': {}})
    session.material_compute = Mock(spec=MaterialCompute)
    session.material_compute.apply_step.return_value = candidate
    step = PlanStep('step', op, args)
    result = session.preflight_material_step(step)
    if should_compute:
        assert result is candidate
        session.material_compute.apply_step.assert_called_once_with(
            step=step, material_state={'containers': {}})
    else:
        assert result is None
        session.material_compute.apply_step.assert_not_called()
    assert 'material_state' not in session.state.artifacts


def test_failed_preflight_preserves_published_state(session):
    original = {'containers': {}}
    session.state.artifacts['material_state'] = original
    result = session.preflight_material_step(PlanStep('bad', 'sep'))
    assert not result.ok
    assert session.state.artifacts['material_state'] is original
    assert original == {'containers': {}}
    assert not session.event_log.events


@pytest.mark.parametrize('with_accounting', [False, True])
def test_commit_publishes_candidate_records_accounting_and_binding_events(session, with_accounting):
    step = PlanStep('resolved', 'Mutation')
    source_step = PlanStep('source', 'Mutation')
    binding_event = {'event': 'BINDING_OVERWRITTEN', 'name': 'sample'}
    result = MaterialUpdateResult({'containers': {'new': {}}}, delta={
        'binding_events': [binding_event, {'event': 'UNRELATED'}]})
    if with_accounting:
        session.material_accounting = object()
        session.material_accounting_recorder = Mock()
    session.commit_material_result(step=step, source_step=source_step, material_result=result)
    assert session.state.artifacts['material_state'] is result.material_state
    if with_accounting:
        session.material_accounting_recorder.record.assert_called_once_with(
            step=step, result=result, accounting=session.material_accounting)
    assert len(session.event_log.events) == 1
    event = session.event_log.events[0]
    assert (event.kind, event.step_id, event.payload) == ('BINDING_OVERWRITTEN', 'source', binding_event)


def test_commit_rejects_failed_candidate_without_state_accounting_or_events(session):
    original = {'containers': {'original': {}}}
    session.state.artifacts['material_state'] = original
    session.material_accounting = object()
    session.material_accounting_recorder = Mock()
    step = PlanStep('bad', 'sep')
    result = MaterialUpdateResult({'containers': {}}, diagnostics=[
        Diagnostic('MAT_TEST_FAILURE', 'Rejected candidate', None)])
    with pytest.raises(ValueError, match='failed material result'):
        session.commit_material_result(step=step, source_step=step, material_result=result)
    assert session.state.artifacts['material_state'] is original
    assert not session.event_log.events
    session.material_accounting_recorder.record.assert_not_called()
