"""Driver requests preserve the language's typed carrier target."""

import pytest

from culsma.domains.agitation import AgitationMode
from culsma.domains.constraints import ConstraintRequirement
from culsma.domains.labware import PlateReference
from culsma.runtime.executor import run
from driver_doubles import StepRecorder, PreparedRecorder
from test_remaining_external_enums import checked_plan


@pytest.mark.parametrize('driver_type', [StepRecorder, PreparedRecorder])
def test_plate_tap_reaches_driver(driver_type):
    plan = checked_plan('let p=plate(label="ReactionPlate", format=PlateFormat.WELL_96); '
                        'agit(sample=p, mode=tap) with constraint(gentle);')
    result = run(plan, driver_type())
    assert result.ok, result.diagnostics
    payload, = [e.payload['driver_payload'] for e in result.events
                if e.kind == "STEP_COMPLETED" and e.payload.get('driver_payload', {}).get('op') == "agit"]
    reference, = result.state.artifacts['material_state']['plates'].values()
    assert payload['args']['mode'] is AgitationMode.TAP
    assert payload['args']['sample'] == reference
    assert PlateReference.from_dict(reference).label == 'ReactionPlate'
    assert payload['gate']['constraint']['requirements'] == [ConstraintRequirement.GENTLE]
    payload['args']['sample']['label'] = 'edited'
    assert reference['label'] == 'ReactionPlate'
