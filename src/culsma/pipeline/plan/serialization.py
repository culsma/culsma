"""Expression and environment serialization helpers for plan lowering."""

from __future__ import annotations

from dataclasses import fields, is_dataclass, replace
from enum import StrEnum, Enum
from culsma.enum_services import PARAMETER_ENUM_TYPES, PARAMETER_CONTRACTS
from culsma.pipeline.external_boundary import DEFAULT_EXTERNAL_ENUM_CODEC
from typing import Any
from culsma.pipeline.expression_resolution import project_record_member, ResolutionStatus
from culsma.common.quantity_arithmetic import QuantityArithmeticError
from culsma.pipeline.quantity_evaluation import DeferredQuantity, evaluate_quantity

from culsma.common.content_contracts import CONTENT_ENUM_TYPES, serialize_content_enum

from culsma.pipeline.ir_nodes import (
    IRArg,
    IRAssign,
    IRCall,
    IRConditional,
    IRIdentifier,
    IRIndex,
    IRMember,
    IRRecord,
    IRSourcePartitionRef,
    IRRepeat,
    IRString,
    IRWithConstraint,
    IRWithSep,
    IRWithEnv,
)
from culsma.pipeline.plan_nodes import PlanStep
from culsma.pipeline.program_registry import canonical_program_arg_name


class PlanExpressionSerializer:
    def contains_unresolved_identifier(self, value: Any) -> bool:
        if isinstance(value, dict):
            if value.get("kind") == "IRMember":
                base = value.get("base", {})
                family = PARAMETER_ENUM_TYPES.get(base.get("name")) if isinstance(base, dict) and base.get("kind") == "IRIdentifier" else None
                if family is not None and value.get("member") in family.__members__:
                    return False
            kind = value.get("kind")
            if kind == "IRIdentifier":
                return True
            return any(self.contains_unresolved_identifier(v) for v in value.values())
        if isinstance(value, list):
            return any(self.contains_unresolved_identifier(v) for v in value)
        return False

    def linearize_steps(self, steps: list[PlanStep]) -> list[PlanStep]:
        linearized: list[PlanStep] = []
        previous_step_id: str | None = None
        for step in steps:
            deps = [previous_step_id] if previous_step_id is not None else []
            linearized.append(
                PlanStep(
                    step_id=step.step_id,
                    op=step.op,
                    args=step.args,
                    deps=deps,
                    gate=step.gate,
                    span=step.span,
                )
            )
            previous_step_id = step.step_id
        return linearized

    def serialize_arg_list(self, args: list[IRArg], env: dict[str, Any]) -> dict[str, Any]:
        return {arg.name: self.serialize_expr(arg.value, env) for arg in args}

    def invalidate_local_env_names(self, env: dict[str, Any], statements: list[Any]) -> None:
        for name in self.assigned_local_names_ir(statements):
            env[name] = {"kind": "IRIdentifier", "name": name}

    def assigned_local_names_ir(self, statements: list[Any]) -> set[str]:
        names: set[str] = set()
        for stmt in statements:
            if isinstance(stmt, IRAssign):
                if isinstance(stmt.target, IRIdentifier):
                    names.add(stmt.target.name)
            elif isinstance(stmt, IRConditional):
                names.update(self.assigned_local_names_ir(stmt.then_statements))
                names.update(self.assigned_local_names_ir(stmt.else_statements))
            elif isinstance(stmt, (IRWithSep, IRWithEnv)):
                names.update(self.assigned_local_names_ir(stmt.statements))
            elif isinstance(stmt, IRWithConstraint):
                names.update(self.assigned_local_names_ir(stmt.statements))
            elif isinstance(stmt, IRRepeat):
                names.update(self.assigned_local_names_ir(stmt.statements))
        return names

    def find_arg_by_name(self, args: list[IRArg], name: str) -> IRArg | None:
        for arg in args:
            if arg.name == name:
                return arg
        return None

    def load_content_ref_expr(self, call: IRCall, fallback_ref: str) -> Any:
        code_arg = self.find_arg_by_name(call.args, "code")
        if code_arg is not None:
            return code_arg.value
        name_arg = self.find_arg_by_name(call.args, "name")
        if name_arg is not None:
            return name_arg.value
        return IRString(value=fallback_ref, span=call.span)

    def serialize_expr(self, value: Any, env: dict[str, Any] | None = None) -> Any:
        """Dispatch semantic expressions before recursively encoding plain structure."""
        match value:
            case Enum() if type(value) in PARAMETER_ENUM_TYPES.values():
                return DEFAULT_EXTERNAL_ENUM_CODEC.encode(value)
            case StrEnum() if type(value) in CONTENT_ENUM_TYPES.values():
                return serialize_content_enum(value)
            case IRIdentifier(name=name) if env is not None and name in env:
                bound = env[name]
                # Preserve the distinction between a deferred binding and a legacy token.
                if isinstance(bound, dict) and bound.get("kind") == "IRIdentifier":
                    return {**bound, "bound": True}
                return bound
            case IRMember():
                return self.serialize_member(value, env)
            case IRIndex():
                return self.serialize_index_access(value, env)
            case IRSourcePartitionRef():
                return {
                    "kind": "IRSourcePartitionRef",
                    "source": self.serialize_expr(value.source, env),
                    "program": self.serialize_expr(value.program, env),
                    "index": self.serialize_index(value.index, env),
                    "span": self.serialize_expr(value.span, env),
                }
            case IRCall():
                normalized = replace(value, args=[
                    replace(arg, name=canonical_program_arg_name(value.name, arg.name))
                    for arg in value.args
                ])
                return self.serialize_dataclass(normalized, env)
            case IRRecord(entries=entries):
                return {key: self.serialize_expr(item, env) for key, item in entries.items()}
            case _ if is_dataclass(value):
                return self.serialize_dataclass(value, env)
            case list():
                return [self.serialize_expr(item, env) for item in value]
            case dict():
                return {key: self.serialize_expr(item, env) for key, item in value.items()}
            case _:
                return value

    def serialize_member(self, value: IRMember, env: dict[str, Any] | None = None) -> Any:
        """Resolve enum namespaces and bound record fields without confusing the two."""
        if isinstance(value.base, IRIdentifier) and value.base.name not in (env or {}):
            name = value.base.name
            if name in PARAMETER_ENUM_TYPES and name != "CentrifugeProgramOutput":
                family = PARAMETER_ENUM_TYPES[name]
                registry = PARAMETER_ENUM_TYPES.registry_for_type(family)
                if registry is not None:
                    return {**registry.encode(next(iter(family))), "member": value.member}
                return {"kind": "ExternalEnum", "enum": name, "member": value.member}
            if name in CONTENT_ENUM_TYPES:
                return {"kind": "ContentEnum", "enum": name, "member": value.member}
        if env is not None:
            base = self.serialize_expr(value.base, env)
            projected = project_record_member(base, value.member)
            if projected.status is ResolutionStatus.RESOLVED:
                return projected.value
        return self.serialize_dataclass(value, env)

    def serialize_index_access(self, value: IRIndex, env: dict[str, Any] | None = None) -> Any:
        """Select a known group member or retain a normalized runtime-owned access."""
        base = self.serialize_expr(value.base, env)
        index = self.serialize_index(value.index, env)
        static_index = self.static_nonnegative_index(index)
        elements = base.get("elements") if isinstance(base, dict) and base.get("kind") == "IRGroup" else None
        if static_index is not None and isinstance(elements, list) and static_index < len(elements):
            return elements[static_index]
        return {
            "kind": "IRIndex", "base": base, "index": index,
            "span": self.serialize_expr(value.span, env),
        }

    def serialize_dataclass(self, value: Any, env: dict[str, Any] | None = None) -> dict[str, Any]:
        """Encode node fields recursively, keeping source spans free of node tags."""
        payload = {field.name: self.serialize_expr(getattr(value, field.name), env) for field in fields(value)}
        if value.__class__.__name__ != "Span":
            payload["kind"] = value.__class__.__name__
        return payload

    def serialize_index(self, value: Any, env: dict[str, Any] | None = None) -> Any:
        """Lower a resolved index to a literal; preserve unresolved or invalid inputs."""
        serialized = self.serialize_expr(value, env)
        index = self.static_nonnegative_index(serialized)
        if index is None:
            return serialized
        return {
            "kind": "IRQuantity", "value": index, "unit": None,
            "span": serialized.get("span") if isinstance(serialized, dict) else None,
        }

    @staticmethod
    def static_nonnegative_index(value: Any) -> int | None:
        try:
            quantity = evaluate_quantity(value, {})
        except (DeferredQuantity, QuantityArithmeticError):
            return None
        if quantity is None or quantity.unit is not None:
            return None
        if quantity.value < 0 or not float(quantity.value).is_integer():
            return None
        return int(quantity.value)


DEFAULT_PLAN_EXPRESSION_SERIALIZER = PlanExpressionSerializer()
