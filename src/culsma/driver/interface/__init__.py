"""Public execution contracts, independent of concrete drivers.

Implement Driver for PlanSteps or PreparedStepDriver for resolved proposals.
Optionally publish driver_capabilities
and implement GroupDriver for grouped steps. ProgramExecutorFactory is the
separate CLI entry point for hosts that accept a complete program.
"""
from culsma.pipeline.plan_nodes import PlanStep

from .capability import (
    CapabilityProvider, ChromatographyCapability, DriverCapabilities,
    DriverCapabilityResult, RequirementCapability,
)
from .driver import Driver, DriverStepProposal, PreparedDriverStep, PreparedStepDriver, ProjectionBinding
from .group import GroupDriver, GroupDriverResult, PreparedExecutionGroup
from .program import ProgramExecutionError, ProgramExecutionRequest, ProgramExecutorFactory, ProgramExecutorPort
from .result import DriverError, DriverResult, ExecutionStatus

__all__ = [
    "Driver", "DriverStepProposal", "PreparedStepDriver", "ProjectionBinding", "PlanStep", "DriverCapabilityResult", "DriverResult", "DriverError", "ExecutionStatus",
    "DriverCapabilities", "CapabilityProvider", "RequirementCapability", "ChromatographyCapability",
    "GroupDriver", "PreparedDriverStep", "PreparedExecutionGroup", "GroupDriverResult",
    "ProgramExecutionRequest", "ProgramExecutionError", "ProgramExecutorFactory", "ProgramExecutorPort",
]
