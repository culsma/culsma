"""Legacy external-parameter inputs; domain contracts themselves require enums."""
from enum import Enum
from culsma.common.enum_parameters import E, EnumParameter


def resolve_legacy_enum(value: str | E, contract: EnumParameter[E]) -> E:
    """Convert resolved old text, never coerce a foreign enum to its string value.

    Binding and source-token eligibility are checked by the caller. This adapter
    does not interpret identifiers or namespace expressions.
    """
    if isinstance(value, Enum):
        return contract.validate(value)
    if type(value) is not str and getattr(contract, 'preserve_legacy_values', False):
        return value
    if type(value) is not str:
        raise TypeError(f"Expected {contract.enum_type.__name__} or legacy text")
    if getattr(contract, 'allow_legacy_text', False) and value not in contract.wire_values:
        return value
    return contract.decode(value)


def preserved_legacy_spelling(value, contract) -> str | None:
    """Return a validated descriptor whose original text carries equipment detail."""
    spellings = getattr(contract, "preserved_wire_values", ())
    if isinstance(value, dict):
        if value.get("kind") == "IRString":
            value = value.get("value")
        elif value.get("kind") == "IRIdentifier" and not value.get("bound"):
            value = value.get("name")
    return value if type(value) is str and value in spellings else None
