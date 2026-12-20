"""Save and restore the language state at a pending host handoff."""

from ..serialization import CheckpointError, RuntimeCodec
from .state import RuntimeState

__all__ = ["CheckpointError", "RuntimeCheckpoint"]


class RuntimeCheckpoint(RuntimeCodec):
    """Version the language context independently of the host's run record."""

    def export_context(self, state: RuntimeState) -> str:
        if not isinstance(state, RuntimeState):
            raise TypeError("Expected RuntimeState")
        return self.dumps({"version": 1, "state": state})

    def restore_context(self, snapshot: str) -> RuntimeState:
        data = self.loads(snapshot)
        if (not isinstance(data, dict) or type(data.get("version")) is not int
                or data["version"] != 1 or not isinstance(data.get("state"), RuntimeState)):
            raise self.error("RT_CONTEXT_INVALID")
        return data["state"]
