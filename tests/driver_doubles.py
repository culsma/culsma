"""Observe the public driver boundary without translating to a device command."""
from copy import deepcopy
from dataclasses import replace

from culsma.driver.interface import DriverCapabilities, DriverResult, ExecutionStatus
from culsma.driver.stub import StubDriver


class StepRecorder(StubDriver):
    def execute(self, step):
        result = super().execute(step)
        return replace(result, payload={**result.payload, "args": deepcopy(step.args),
                                        "gate": deepcopy(step.gate or {})})


class PreparedRecorder(StepRecorder):
    def check_prepared(self, proposal):
        return self.check(proposal.driver_step)

    def execute_prepared(self, prepared):
        assert prepared.capability.ok
        return self.execute(prepared.driver_step)


class PreviewDriver(StubDriver):
    driver_capabilities = DriverCapabilities(projection_only=True)

    def execute(self, step):
        return DriverResult.from_status(ExecutionStatus.PROJECTED, "PREVIEW", {"step_id": step.step_id})
