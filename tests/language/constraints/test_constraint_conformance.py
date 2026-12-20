"""Verify the Reference catalog and the language simulator without dispatching actions."""

import json
from pathlib import Path

import pytest

from culsma.domains.constraints import ConstraintRequirement
from culsma.domains.constraints.rules import ConstraintRules
from culsma.driver.stub import StubDriver
from culsma.pipeline.plan_nodes import PlanStep


SNAPSHOT = Path(__file__).resolve().parents[3] / "conformance" / "constraint_families.json"
ALLOWED = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["allowed_on"]
FAMILIES = sorted({family for families in ALLOWED.values() for family in families})


def test_reference_covers_all_standard_requirements():
    assert set(ALLOWED) == {member.name for member in ConstraintRequirement}
    for member in ConstraintRequirement:
        assert member.spec.allowed_on == set(ALLOWED[member.name]), member.name


@pytest.mark.parametrize("name", ALLOWED)
@pytest.mark.parametrize("family", FAMILIES)
def test_action_family_matches_reference(name, family):
    member = ConstraintRequirement[name]
    expected = [] if family in ALLOWED[name] else ["family"]
    for spelling in (member, member.value):
        violations = ConstraintRules.applicability_violations(family, [spelling])
        assert [violation.kind for violation in violations] == expected


@pytest.mark.parametrize("name", ALLOWED)
def test_simulated_capability_is_independent_of_language_recognition(name):
    # Probe the public capability check only. No operation or instrument is selected.
    wire = ConstraintRequirement[name].value
    gate = {"constraint": {"requirements": [wire]}}
    step = PlanStep(step_id="probe", op="CapabilityProbe", gate=gate)
    supported = StubDriver(supported_requirements={wire})
    unsupported = StubDriver(supported_requirements=set())

    accepted = supported.check(step)
    assert accepted.ok and accepted.code == "DRV_REQ_OK"
    assert accepted.unsupported_requirements == ()
    rejected = unsupported.check(step)
    assert not rejected.ok and rejected.code == "DRV_REQ_UNSUPPORTED"
    assert rejected.unsupported_requirements == (wire,)
    assert supported.check(step) == accepted
