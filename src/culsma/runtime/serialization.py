"""Encode registered runtime values as JSON without importing types from input."""

from collections import Counter
from dataclasses import fields, is_dataclass
from enum import Enum
from functools import cache
from hashlib import sha256
import json

from culsma.common.diagnostics import Diagnostic
from culsma.common.source import Span
from culsma.driver.interface import DriverCapabilityResult, PreparedDriverStep, PreparedExecutionGroup
from culsma.enum_services import PARAMETER_ENUM_TYPES
from culsma.pipeline.external_boundary import DEFAULT_EXTERNAL_ENUM_CODEC
from culsma.pipeline.plan_nodes import PlanProgram, PlanStep, ProtocolPlan
from .context.control_flow import RepeatPosition, SuspendedExecution
from .context.state import RuntimeState
from .event_log import RuntimeEvent
from .executor import RunResult
from .material import accounting as accounting_types
from .material.accounting import (
    MaterialAccounting,
    InputLot,
    MaterialQuantity,
    MaterialMovement,
)
from .material.result import MaterialUpdateResult, MaterialMovementSpec


class CheckpointError(ValueError):
    """The snapshot does not match the supported language representation."""


CHECKPOINT_SCALAR_TYPES = frozenset((type(None), str, int, float, bool))
CHECKPOINT_TAG_KEYS = frozenset(('t', 'c', 'v'))


class RuntimeCodec:
    """Encode runtime values. Each host may add its own explicitly allowed record types."""

    error = CheckpointError

    def encode_enum(self, value):
        try:
            identity = DEFAULT_EXTERNAL_ENUM_CODEC.encode(value)
        except (TypeError, ValueError) as error:
            raise self.error(f"RT_CHECKPOINT_TYPE_UNSUPPORTED: {type(value).__name__}") from error
        # Keep the original checkpoint representation for closed enum types.
        if identity["kind"] == "ExternalEnum":
            return {"t": "enum", "c": identity["enum"], "v": identity["member"]}
        return {"t": "enum", "v": identity}

    def decode_enum(self, value):
        identity = value.get("v")
        if "c" in value:
            if not isinstance(value["c"], str) or not isinstance(identity, str):
                raise self.error("RT_CHECKPOINT_ENUM_INVALID")
            identity = {"kind": "ExternalEnum", "enum": value["c"], "member": identity}
        elif not isinstance(identity, dict):
            raise self.error("RT_CHECKPOINT_ENUM_INVALID")
        try:
            return DEFAULT_EXTERNAL_ENUM_CODEC.decode(identity)
        except (KeyError, TypeError, ValueError) as error:
            raise self.error("RT_CHECKPOINT_ENUM_INVALID") from error

    types = {
        c.__name__: c
        for c in (
            Span,
            Diagnostic,
            PlanProgram,
            PlanStep,
            ProtocolPlan,
            RuntimeState,
            RuntimeEvent,
            MaterialAccounting,
            InputLot,
            MaterialQuantity,
            MaterialMovement,
            MaterialUpdateResult,
            MaterialMovementSpec,
            DriverCapabilityResult,
            PreparedDriverStep,
            PreparedExecutionGroup,
            RepeatPosition,
            SuspendedExecution,
            RunResult,
        )
    }

    named_tuple_types = {name: getattr(accounting_types, name) for name in ('BalanceKey',)
                         if hasattr(accounting_types, name)}
    types.update(named_tuple_types)

    def encode_counter(self, value):
        entries = [[self.encode(key), self.encode(amount)] for key, amount in value.items()]
        entries.sort(key=lambda pair: json.dumps(pair[0], sort_keys=True, separators=(',', ':')))
        return {'t': 'counter', 'v': entries}

    def decode_counter(self, entries):
        if not isinstance(entries, list):
            raise self.error('RT_CHECKPOINT_INVALID')
        result = Counter()
        for entry in entries:
            if not isinstance(entry, list) or len(entry) != 2:
                raise self.error('RT_CHECKPOINT_INVALID')
            key, amount = (self.decode(item) for item in entry)
            try:
                if key in result or type(amount) not in (int, float):
                    raise self.error('RT_CHECKPOINT_INVALID')
                result[key] = amount
            except TypeError as error:
                raise self.error('RT_CHECKPOINT_INVALID') from error
        return result

    def include_field(self, value, name):
        # Old, non-suspended states have no control-flow field.
        return not (isinstance(value, RuntimeState) and name == "continuation" and value.continuation is None)

    def encode(self, value):
        kind = type(value)
        if kind in CHECKPOINT_SCALAR_TYPES:
            return value
        if kind is Counter:
            return self.encode_counter(value)
        # Registered records (including named tuples) take precedence over containers.
        if self.types.get(kind.__name__) is kind:
            return self._encode_object(value)
        if isinstance(value, dict):
            return self.encode_mapping(value)
        if isinstance(value, (list, tuple)):
            return {
                "t": "tuple" if isinstance(value, tuple) else "list",
                "v": [item if type(item) in CHECKPOINT_SCALAR_TYPES else self.encode(item) for item in value],
            }
        # Registered string enums must keep their identity before scalar fallback.
        if isinstance(value, Enum) and (
            kind in PARAMETER_ENUM_TYPES.closed_types.values()
            or PARAMETER_ENUM_TYPES.base_for_type(kind) is not None
        ):
            return self.encode_enum(value)
        if isinstance(value, (str, int, float)):
            return value
        raise self.error(f"RT_CHECKPOINT_TYPE_UNSUPPORTED: {kind.__name__}")

    @staticmethod
    @cache
    def _field_names(kind):
        # Cache only the registered schema. Field inclusion depends on each instance.
        return tuple(field.name for field in fields(kind))

    def _encode_object(self, value):
        kind = type(value)
        if self.named_tuple_types.get(kind.__name__) is kind:
            data = {name: self.encode(getattr(value, name)) for name in value._fields}
        elif is_dataclass(value):
            data = {
                name: self.encode(getattr(value, name))
                for name in self._field_names(kind) if self.include_field(value, name)
            }
        else:
            raise self.error(f"RT_CHECKPOINT_TYPE_UNSUPPORTED: {kind.__name__}")
        return {"t": "object", "c": kind.__name__, "v": data}

    def encode_mapping(self, value):
        encoded = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise self.error(f'RT_CHECKPOINT_TYPE_UNSUPPORTED: {type(value).__name__}')
            encoded[key] = item if type(item) in CHECKPOINT_SCALAR_TYPES else self.encode(item)
        return {'t': 'map', 'v': encoded}

    def decode(self, value):
        if not isinstance(value, dict):
            if value is None or isinstance(value, (str, int, float)):
                return value
            raise self.error("RT_CHECKPOINT_INVALID")
        if not value.keys() <= CHECKPOINT_TAG_KEYS:
            raise self.error("RT_CHECKPOINT_INVALID")

        data = value.get("v")
        match value.get("t"):
            case "map" if isinstance(data, dict):
                return self.decode_mapping(data)
            case "object":
                return self.decode_object(value.get("c"), data)
            case "list" | "tuple" as tag if isinstance(data, list):
                items = [v if type(v) in CHECKPOINT_SCALAR_TYPES else self.decode(v) for v in data]
                return tuple(items) if tag == "tuple" else items
            case "counter":
                return self.decode_counter(data)
            case "enum":
                return self.decode_enum(value)
            case _:
                raise self.error("RT_CHECKPOINT_INVALID")

    def decode_mapping(self, data):
        return {k: v if type(v) in CHECKPOINT_SCALAR_TYPES else self.decode(v) for k, v in data.items()}

    def decode_object(self, name, data):
        cls = self.types.get(name) if isinstance(name, str) else None
        if cls is None or not isinstance(data, dict):
            raise self.error("RT_CHECKPOINT_TYPE_UNSUPPORTED")
        try:
            return cls(**self.decode_mapping(data))
        except TypeError as error:
            raise self.error("RT_CHECKPOINT_INVALID") from error

    def dumps(self, value):
        return json.dumps(
            self.encode(value), sort_keys=True, separators=(",", ":"), allow_nan=False
        )

    def loads(self, text):
        try:
            return self.decode(json.loads(text))
        except (json.JSONDecodeError, KeyError, TypeError) as error:
            raise self.error("RT_CHECKPOINT_INVALID") from error

    def fingerprint(self, value):
        return sha256(self.dumps(value).encode()).hexdigest()
