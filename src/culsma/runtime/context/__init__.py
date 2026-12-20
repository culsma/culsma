"""Portable semantic state. Execution services stay in RuntimeSession."""
from .state import RuntimeState, init_state

__all__ = ["RuntimeState", "init_state"]
