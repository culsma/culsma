"""Compatibility imports. New adapters use culsma.driver.interface."""

from culsma.driver.interface.result import DriverError, DriverResult, ExecutionStatus

__all__ = ["DriverError", "DriverResult", "ExecutionStatus"]
