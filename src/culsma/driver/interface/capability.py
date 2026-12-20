"""Public declarations shared by standalone and hosted step adapters."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from culsma.domains.constraints import CONSTRAINT_REQUIREMENTS, ConstraintRequirement
from .result import DriverError
from culsma.domains.fractionation import ACTIVE_CHROMATOGRAPHY_REGISTRY


@dataclass(frozen=True)
class DriverCapabilityResult:
    ok: bool
    code: str
    unsupported_requirements: tuple[str, ...] = ()
    unsupported_constraint_options: tuple[str, ...] = ()
    payload: dict[str, Any] = field(default_factory=dict)
    error: DriverError | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if self.error is not None and not isinstance(self.error, DriverError):
            raise TypeError("Expected DriverError")
        if self.ok and self.error is not None:
            raise ValueError("A successful check cannot report an error")
        if not self.ok and self.error is None:
            retry = self.payload.get("retry_safe")
            object.__setattr__(self, "error", DriverError(
                self.code, phase="check", retryable=retry if type(retry) is bool else None,
            ))


@dataclass(frozen=True)
class DriverCapabilities:
    """Optional features for one run. Unmarked drivers use individual execution."""

    projection_only: bool = False
    supports_group_execution: bool = False
    supported_requirement_types: frozenset[tuple[str, int]] = frozenset()
    supported_chromatography_types: frozenset[tuple[str, int]] = frozenset()

    def __post_init__(self):
        if type(self.projection_only) is not bool or type(self.supports_group_execution) is not bool:
            raise TypeError("Driver capability flags must be booleans")
        object.__setattr__(self, "supported_requirement_types", frozenset(self.supported_requirement_types))
        object.__setattr__(self, "supported_chromatography_types", frozenset(self.supported_chromatography_types))

    @classmethod
    def resolve(cls, driver: object) -> DriverCapabilities:
        """Prefer the explicit contract. Read pre-contract attributes only here."""
        if isinstance(driver, cls):
            return driver
        declared = getattr(driver, "driver_capabilities", None)
        if declared is not None:
            if not isinstance(declared, cls):
                raise TypeError("driver_capabilities must be DriverCapabilities")
            return declared
        return cls(
            projection_only=getattr(driver, "projection_only", False) is True,
            supports_group_execution=getattr(driver, "supports_group_execution", False) is True,
            supported_requirement_types=getattr(driver, "supported_requirement_types", ()),
            supported_chromatography_types=getattr(driver, "supported_chromatography_types", ()),
        )


class CapabilityProvider(Protocol):
    """Optional companion to Driver. Wrappers can forward this one property."""

    @property
    def driver_capabilities(self) -> DriverCapabilities: ...


class RequirementCapability:
    @staticmethod
    def resolve_standard(constraint) -> tuple[str, ...]:
        """Decode a standard constraint for hosts that accept no custom options or extensions."""
        if not isinstance(constraint, dict) or set(constraint) - {"requirements", "options", "requirement_types"}:
            raise ValueError("Invalid constraint")
        names = constraint.get("requirements", [])
        identities = constraint.get("requirement_types", {})
        options = constraint.get("options", {})
        if (not isinstance(names, (list, tuple)) or not isinstance(identities, dict)
                or not isinstance(options, dict) or options):
            raise ValueError("Invalid standard constraint fields")
        result = []
        for name in names:
            if type(name) is ConstraintRequirement:
                member = CONSTRAINT_REQUIREMENTS.validate(name)
            elif type(name) is str:
                member = CONSTRAINT_REQUIREMENTS.decode(name)
            else:
                raise ValueError("Expected a standard requirement")
            if member.value not in result:
                result.append(member.value)
        for wire, payload in identities.items():
            member = CONSTRAINT_REQUIREMENTS.current.decode(payload)
            if type(wire) is not str or type(member) is not ConstraintRequirement or member.value != wire or wire not in result:
                raise ValueError("Invalid standard requirement identity")
        return tuple(result)

    @staticmethod
    def require_support(gate, driver):
        constraint = (gate or {}).get('constraint', {})
        identities = constraint.get('requirement_types', {})
        for wire, payload in identities.items():
            member = CONSTRAINT_REQUIREMENTS.current.decode(payload)
            if member.value != wire or wire not in constraint.get('requirements', []):
                raise ValueError('Requirement identity does not match its gate')
            identity = (payload['id'], payload['version'])
            if identity not in DriverCapabilities.resolve(driver).supported_requirement_types:
                raise ValueError(f'Driver does not support requirement type {identity}')


class ChromatographyCapability:
    @staticmethod
    def required_types(value):
        registry = ACTIVE_CHROMATOGRAPHY_REGISTRY.get()
        if registry.is_extension(value):
            entry = registry.registration(value)
            return {(entry.stable_id, entry.version)}
        if isinstance(value, dict):
            return set().union(*(ChromatographyCapability.required_types(item) for item in value.values()))
        if isinstance(value, (list, tuple)):
            return set().union(*(ChromatographyCapability.required_types(item) for item in value))
        return set()

    @staticmethod
    def require_support(arguments, driver):
        required = ChromatographyCapability.required_types(arguments)
        supported = DriverCapabilities.resolve(driver).supported_chromatography_types
        missing = required - set(supported)
        if missing:
            raise ValueError(f'Driver does not support chromatography types: {sorted(missing)}')
