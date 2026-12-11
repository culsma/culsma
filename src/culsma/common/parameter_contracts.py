"""Shared parameter definitions; no language families or execution imports."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import AbstractSet, Any, Mapping, Protocol

MISSING_ARGUMENT = object()


class ValueContract(Protocol):
    def validate(self, value: Any) -> Any: ...


@dataclass(frozen=True)
class TextParameter:
    def validate(self, value):
        if type(value) is not str:
            raise TypeError('Expected text')
        return value


@dataclass(frozen=True)
class ListParameter:
    """List shape, optionally with a declared contract for each item."""
    item_contract: ValueContract | None = None

    def validate(self, value):
        if not isinstance(value, list):
            raise TypeError('Expected a list')
        if self.item_contract is None:
            return value
        result = []
        for index, item in enumerate(value):
            try:
                result.append(self.item_contract.validate(item))
            except (TypeError, ValueError) as error:
                raise ValueError(f'List item {index}: {error}') from error
        return result


class ParameterRule(Protocol):
    parameters: AbstractSet[str]

    def validate(self, values: Mapping[str, Any], present: AbstractSet[str]) -> None: ...


class ReferenceKind(Enum):
    CONTAINER = 'container_ref'
    MARKER_PANEL = 'marker_panel_ref'


@dataclass(frozen=True)
class ReferenceParameter:
    kind: ReferenceKind

    def __post_init__(self):
        if not isinstance(self.kind, ReferenceKind):
            raise TypeError('Reference kind must be a ReferenceKind member')

    def validate(self, value):
        """Preserve reference identity; allocation remains an execution concern."""
        if type(value) is str and value:
            return value
        if isinstance(value, dict):
            if value.get('kind') == 'IRIdentifier' and type(value.get('name')) is str and value['name']:
                return value['name']
            if value.get('kind') == self.kind.value:
                if self.kind is ReferenceKind.MARKER_PANEL and isinstance(value.get('items'), list):
                    return value
                if self.kind is ReferenceKind.CONTAINER and type(value.get('id')) is str and value['id']:
                    return value['id']
        raise ValueError(f'Expected {self.kind.value}')


@dataclass(frozen=True)
class ParameterSpec:
    value_contract: ValueContract
    required: bool = True
    nullable: bool = False
    default: Any = MISSING_ARGUMENT

    def __post_init__(self):
        if not callable(getattr(self.value_contract, 'validate', None)):
            raise TypeError('Every parameter requires a value contract')
        if self.default is not MISSING_ARGUMENT:
            self.validate(self.default)

    def validate(self, value):
        if value is None:
            if self.nullable:
                return None
            raise ValueError('required input is empty')
        # Only an explicitly existing enum compatibility contract admits text.
        if type(value) is str and getattr(self.value_contract, 'allow_legacy_text', False):
            return value
        return self.value_contract.validate(value)


@dataclass(frozen=True)
class CallParameterContract:
    """One call definition, with a legacy field view during incremental migration."""
    fields: Mapping[str, Any]
    rules: tuple[ParameterRule, ...] = ()
    parameters: Mapping[str, ParameterSpec] | None = None

    def __post_init__(self):
        object.__setattr__(self, 'fields', MappingProxyType(dict(self.fields)))
        object.__setattr__(self, 'rules', tuple(self.rules))
        if self.parameters is not None:
            if any(not isinstance(spec, ParameterSpec) for spec in self.parameters.values()):
                raise TypeError('Every declared parameter requires a ParameterSpec')
            object.__setattr__(self, 'parameters', MappingProxyType(dict(self.parameters)))
            expected = {name: spec.value_contract for name, spec in self.parameters.items()
                        if hasattr(spec.value_contract, 'enum_type')}
            if dict(self.fields) != expected:
                raise ValueError('Boundary fields must be derived from the parameter definition')
        names = self.fields.keys() if self.parameters is None else self.parameters.keys()
        for rule in self.rules:
            if not set(rule.parameters) <= names:
                raise ValueError('Rule dependencies must have registered parameter contracts')

    @classmethod
    def from_parameters(cls, parameters, rules=()):
        """Derive enum-boundary registration from the complete parameter definition."""
        if any(not isinstance(spec, ParameterSpec) for spec in parameters.values()):
            raise TypeError('Every declared parameter requires a ParameterSpec')
        fields = {name: spec.value_contract for name, spec in parameters.items()
                  if hasattr(spec.value_contract, 'enum_type')}
        return cls(fields, rules, parameters)

    @property
    def required_parameters(self):
        if self.parameters is None:
            raise ValueError('This legacy contract has no complete parameter signature')
        return frozenset(name for name, spec in self.parameters.items()
                         if spec.required and spec.default is MISSING_ARGUMENT)

    def bind_arguments(self, arguments):
        """Bind every supplied slot; omission and an explicit empty value differ."""
        if self.parameters is None:
            raise ValueError('This legacy contract has no complete parameter signature')
        items = arguments.items() if isinstance(arguments, Mapping) else arguments
        bound = {}
        for name, value in items:
            if name not in self.parameters:
                raise ValueError(f'Unknown argument: {name}')
            if name in bound:
                raise ValueError(f'Duplicate argument: {name}')
            bound[name] = value
        for name, spec in self.parameters.items():
            if name in bound:
                continue
            if spec.default is not MISSING_ARGUMENT:
                bound[name] = spec.default
            elif spec.required:
                raise ValueError(f'Missing required argument: {name}')
        return bound

    def validate_resolved(self, values: Mapping[str, Any], present: AbstractSet[str]) -> None:
        for rule in self.rules:
            if set(rule.parameters) <= values.keys():
                rule.validate(values, present)
