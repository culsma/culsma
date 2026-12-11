"""Shared parameter checks for native operations and user-call boundaries.

Domain registries own accepted values. This module owns value/quantity checking,
not execution, resource availability, protocol inference or AST traversal.
TypecheckExpressionServices inherits these checks for ordinary IR statements;
runtime and deferred call-entry checks use the same implementation directly.
"""
from __future__ import annotations

from typing import Any, Literal
from enum import Enum

from culsma.parser.ast_nodes import PairExpr
from culsma.common.enum_parameters import RecordParameterContract
from culsma.pipeline.validate.programs import ProgramContractValidator

from culsma.common.diagnostics import Diagnostic
from culsma.common.quantity_arithmetic import UNIT_TO_DIMENSION, QuantityArithmeticError, QuantityDimension
from culsma.common.value_contracts import UNRESOLVED_VALUE
from culsma.common.parameter_contracts import ReferenceParameter
from culsma.domains.separation import validate_centrifugal_drive
from culsma.domains.environment import SOURCE_ENVIRONMENT_KEYS, ENVIRONMENT_DIMENSIONS, validate_environment_quantity
from culsma.enum_services import PARAMETER_CONTRACTS, CALL_PARAMETER_CONTRACTS
from culsma.pipeline import ir_nodes as ir
from culsma.pipeline.ir_nodes import IRCall, IRQuantity, IRBoolean, IRList, IRString, IRIdentifier
from culsma.pipeline.quantity_evaluation import evaluate_quantity, DeferredQuantity, DeferredNumeric
from culsma.pipeline.expression_resolution import resolve_expression, ResolutionStatus
from culsma.pipeline.operation_specs import BUILTIN_OPERATION_SPECS
from culsma.pipeline.program_registry import get_program_spec
from culsma.pipeline.content_vocab import CONTENT_SPEC_SUGAR_TO_CANONICAL
from culsma.pipeline.external_boundary import (
    DEFAULT_EXTERNAL_PARAMETER_NORMALIZER, DEFAULT_EXTERNAL_ENUM_CODEC, ExternalParameterNormalizer,
)

_UNIT_TO_DIMENSION = UNIT_TO_DIMENSION
_LEGACY_UNIT_ALIASES = {'sec': 's', 'hr': 'h', 'pct': '%', 'ul': 'uL', 'ml': 'mL'}


class ParameterValidationError(ValueError):
    """A resolved native input violates an existing type or value contract."""


class ParameterValidation:
    def __init__(self, *, call_contracts=None, normalizer=None):
        self.call_contracts = CALL_PARAMETER_CONTRACTS if call_contracts is None else call_contracts
        self.normalizer = normalizer or ExternalParameterNormalizer(call_contracts=self.call_contracts)

    def typecheck_thermal_program_call(self, call: IRCall, *, node_id: str, expr_bindings: dict[str, Any] | None = None) -> list[Diagnostic]:
        diagnostics: list[Diagnostic] = []
        for arg in call.args:
            if arg.name in {"from", "to"}:
                diagnostics.extend(
                    self.validate_quantity_dimensions(
                        arg.value,
                        expr_bindings=expr_bindings,
                        expected=[QuantityDimension.TEMPERATURE],
                        non_quantity_code="TYPE_ENV_THERMAL_DIMENSION_MISMATCH",
                        mismatch_code="TYPE_ENV_THERMAL_DIMENSION_MISMATCH",
                        unknown_code="TYPE_UNKNOWN_UNIT",
                        label=f"thermal_program arg '{arg.name}'",
                        span=arg.span or call.span,
                        node_id=node_id,
                    )
                )
            elif arg.name == "duration":
                diagnostics.extend(
                    self.validate_quantity_dimensions(
                        arg.value,
                        expr_bindings=expr_bindings,
                        expected=[QuantityDimension.TIME],
                        non_quantity_code="TYPE_ENV_DURATION_DIMENSION_MISMATCH",
                        mismatch_code="TYPE_ENV_DURATION_DIMENSION_MISMATCH",
                        unknown_code="TYPE_UNKNOWN_UNIT",
                        label="thermal_program arg 'duration'",
                        span=arg.span or call.span,
                        node_id=node_id,
                    )
                )
        return diagnostics

    def validate_quantity_dimensions(
        self,
        value: Any,
        *,
        expected: list[QuantityDimension],
        non_quantity_code: str,
        mismatch_code: str,
        unknown_code: str,
        missing_unit_code: str | None = None,
        label: str,
        span,
        node_id: str | None,
        expr_bindings: dict[str, Any] | None = None,
    ) -> list[Diagnostic]:
        try:
            resolved = evaluate_quantity(value, expr_bindings or {})
        except DeferredQuantity as exc:
            resolved = exc.numeric
            if resolved.kind == "unknown" or (resolved.kind == "quantity" and resolved.unit is None):
                return []
        except QuantityArithmeticError as exc:
            code = {
                "zero": "TYPE_QUANTITY_DIVISION_BY_ZERO",
                "unit": unknown_code,
                "nonfinite": "TYPE_QUANTITY_VALUE_NONFINITE",
                "dimension": mismatch_code,
            }.get(exc.reason, non_quantity_code)
            return [Diagnostic(code=code, message=f"{label}: {exc}", span=span, node_id=node_id)]
        if resolved is None:
            return [
                Diagnostic(
                    code=non_quantity_code,
                    message=f"{label} expects quantity with unit in dimensions {list(map(str, expected))}",
                    span=span,
                    node_id=node_id,
                )
            ]
        unit = resolved.unit
        if unit is None:
            return [
                Diagnostic(
                    code=missing_unit_code or unknown_code,
                    message=f"Unknown or missing unit for {label}",
                    span=resolved.span or span,
                    node_id=node_id,
                )
            ]

        if unit not in _UNIT_TO_DIMENSION:
            return [
                Diagnostic(
                    code=unknown_code,
                    message=f"Unknown or missing unit for {label}",
                    span=resolved.span or span,
                    node_id=node_id,
                )
            ]

        got_dim = _UNIT_TO_DIMENSION[unit]
        if got_dim not in expected:
            return [
                Diagnostic(
                    code=mismatch_code,
                    message=f"{label} expects {list(map(str, expected))}, got unit '{unit}' ({got_dim})",
                    span=resolved.span or span,
                    node_id=node_id,
                )
            ]
        if unit in _LEGACY_UNIT_ALIASES:
            canonical = _LEGACY_UNIT_ALIASES[unit]
            return [
                Diagnostic(
                    code="TYPE_UNIT_LEGACY_ALIAS",
                    message=(
                        f"Unit '{unit}' is a legacy alias for {label}; "
                        f"use canonical unit '{canonical}' to avoid this warning."
                    ),
                    span=resolved.span or span,
                    severity="warning",
                    node_id=node_id,
                )
            ]
        return []

    def coerce_quantity_like(self, value: Any, expr_bindings: dict[str, Any] | None = None) -> IRQuantity | None:
        try:
            return evaluate_quantity(value, expr_bindings or {})
        except (DeferredQuantity, QuantityArithmeticError):
            return None

    def resolve_bound_expr(self, expr: Any, expr_bindings: dict[str, Any]) -> Any:
        result = resolve_expression(expr, expr_bindings)
        return result.value if result.status is not ResolutionStatus.INVALID else expr

    def typecheck_program_call(self, call: IRCall, *, node_id: str, expr_bindings: dict[str, Any]) -> list[Diagnostic]:
        diagnostics: list[Diagnostic] = []
        spec = get_program_spec(call.name)
        if spec is None:
            return diagnostics

        field_specs = {field.name: field for field in spec.fields}
        for arg in call.args:
            field_spec = field_specs.get(arg.name)
            if field_spec is None:
                continue
            resolved = self.resolve_bound_expr(arg.value, expr_bindings)
            if isinstance(resolved, (ir.IRIdentifier, ir.IRMember, ir.IRIndex)) and field_spec.value_kind in {'bool', 'int', 'list'}:
                continue  # Known values are checked now; dynamic inputs at their call boundary.
            if field_spec.value_kind == "quantity":
                diagnostics.extend(
                    self.validate_program_quantity_field(
                        resolved,
                        expr_bindings=expr_bindings,
                        field_name=arg.name,
                        program_name=call.name,
                        dimension=field_spec.dimension,
                        span=arg.span or call.span,
                        node_id=node_id,
                    )
                )
                continue
            if field_spec.value_kind == "bool" and not isinstance(resolved, IRBoolean):
                diagnostics.append(
                    Diagnostic(
                        code="TYPE_PROGRAM_FIELD_KIND_MISMATCH",
                        message=f"Program arg '{arg.name}' in '{call.name}' expects a boolean value",
                        span=arg.span or call.span,
                        node_id=node_id,
                    )
                )
                continue
            if field_spec.value_kind == "int":
                if isinstance(resolved, DeferredNumeric) and resolved.kind == "int":
                    continue
                if not isinstance(resolved, IRQuantity) or resolved.unit is not None or int(resolved.value) != resolved.value:
                    diagnostics.append(
                        Diagnostic(
                            code="TYPE_PROGRAM_FIELD_KIND_MISMATCH",
                            message=f"Program arg '{arg.name}' in '{call.name}' expects an integer literal",
                            span=arg.span or call.span,
                            node_id=node_id,
                        )
                    )
                continue
            if field_spec.value_kind == "list" and not isinstance(resolved, IRList):
                diagnostics.append(
                    Diagnostic(
                        code="TYPE_PROGRAM_FIELD_KIND_MISMATCH",
                        message=f"Program arg '{arg.name}' in '{call.name}' expects a list value",
                        span=arg.span or call.span,
                        node_id=node_id,
                    )
                )
                continue
            if (call.name, arg.name) in PARAMETER_CONTRACTS:
                continue  # Exact family/shape checks are owned by external parameter contracts.
            if field_spec.value_kind in {"text", "text_enum"} and not isinstance(resolved, (IRString, IRIdentifier)):
                diagnostics.append(
                    Diagnostic(
                        code="TYPE_PROGRAM_FIELD_KIND_MISMATCH",
                        message=f"Program arg '{arg.name}' in '{call.name}' expects a text-like value",
                        span=arg.span or call.span,
                        node_id=node_id,
                    )
                )
        return diagnostics

    def validate_program_quantity_field(
        self,
        value: Any,
        *,
        field_name: str,
        program_name: str,
        dimension: QuantityDimension | Literal["centrifuge_speed"] | None,
        span,
        node_id: str,
        expr_bindings: dict[str, Any] | None = None,
    ) -> list[Diagnostic]:
        if dimension == "centrifuge_speed":
            diagnostics = self.validate_quantity_dimensions(
                value, expr_bindings=expr_bindings,
                expected=[QuantityDimension.MASS, QuantityDimension.ROTATION_RATE],
                non_quantity_code="TYPE_PROGRAM_FIELD_KIND_MISMATCH",
                mismatch_code="TYPE_PROGRAM_FIELD_DIMENSION_MISMATCH",
                unknown_code="TYPE_UNKNOWN_UNIT",
                missing_unit_code="TYPE_PROGRAM_FIELD_KIND_MISMATCH",
                label=f"Program arg '{field_name}' in '{program_name}'",
                span=span, node_id=node_id,
            )
            if any(d.severity == "error" for d in diagnostics):
                return diagnostics
            try:
                value = evaluate_quantity(value, expr_bindings or {})
            except DeferredQuantity as exc:
                value = exc.numeric
                if value.kind == "unknown" or value.unit is None:
                    return diagnostics
            return diagnostics + self.validate_centrifuge_speed_quantity(
                value,
                field_name=field_name,
                program_name=program_name,
                span=span,
                node_id=node_id,
            )
        if dimension is None:
            return []
        return self.validate_quantity_dimensions(
            value,
            expr_bindings=expr_bindings,
            expected=[dimension],
            non_quantity_code="TYPE_PROGRAM_FIELD_KIND_MISMATCH",
            mismatch_code="TYPE_PROGRAM_FIELD_DIMENSION_MISMATCH",
            unknown_code="TYPE_UNKNOWN_UNIT",
            missing_unit_code="TYPE_PROGRAM_FIELD_KIND_MISMATCH",
            label=f"Program arg '{field_name}' in '{program_name}'",
            span=span,
            node_id=node_id,
        )

    def validate_centrifuge_speed_quantity(self, value: Any, *, field_name: str, program_name: str, span, node_id: str) -> list[Diagnostic]:
        if not isinstance(value, IRQuantity) and not (isinstance(value, DeferredNumeric) and value.kind == "quantity"):
            return [
                Diagnostic(
                    code="TYPE_PROGRAM_FIELD_KIND_MISMATCH",
                    message=f"Program arg '{field_name}' in '{program_name}' expects a centrifuge speed quantity",
                    span=span,
                    node_id=node_id,
                )
            ]
        if value.unit not in {"g", "rpm"}:
            return [
                Diagnostic(
                    code="TYPE_PROGRAM_FIELD_DIMENSION_MISMATCH",
                    message=f"Program arg '{field_name}' in '{program_name}' expects unit 'g' or 'rpm'",
                    span=span,
                    node_id=node_id,
                )
            ]
        if isinstance(value, IRQuantity):
            try:
                validate_centrifugal_drive((value.value, value.unit))
            except ValueError as error:
                return [Diagnostic(
                    code="TYPE_PROGRAM_FIELD_VALUE_INVALID",
                    message=f"Program arg '{field_name}' in '{program_name}': {error}",
                    span=span, node_id=node_id,
                )]
        return []

    @staticmethod
    def ir_value(value):
        """Adapt resolved runtime values and serialized IR without losing kinds."""
        match value:
            case Enum():
                return value
            case bool():
                return ir.IRBoolean(value)
            case int() | float():
                return ir.IRQuantity(value, None)
            case str():
                return ir.IRString(value)
            case (number, unit) if isinstance(value, tuple):
                return ir.IRQuantity(number, unit)
            case list():
                return ir.IRList([ParameterValidation.ir_value(item) for item in value])
            case {'kind': 'IRQuantity', 'value': number}:
                return ir.IRQuantity(number, value.get('unit'))
            case {'kind': 'IRString', 'value': text}:
                return ir.IRString(text)
            case {'kind': 'IRBoolean', 'value': boolean}:
                return ir.IRBoolean(boolean)
            case {'kind': 'IRIdentifier', 'name': name}:
                return ir.IRIdentifier(name)
            case {'kind': 'IRList', 'elements': elements}:
                return ir.IRList([ParameterValidation.ir_value(item) for item in elements])
            case {'kind': 'IRCall', 'name': name, 'args': args}:
                return ir.IRCall(name, [ir.IRArg(arg['name'], ParameterValidation.ir_value(arg['value'])) for arg in args])
            case {'kind': 'IRMember', 'base': base, 'member': member}:
                return ir.IRMember(ParameterValidation.ir_value(base), member)
            case {'kind': 'IRBinary', 'op': op, 'left': left, 'right': right}:
                return ir.IRBinary(op, ParameterValidation.ir_value(left), ParameterValidation.ir_value(right))
            case {'kind': 'IRUnary', 'op': op, 'operand': operand}:
                return ir.IRUnary(op, ParameterValidation.ir_value(operand))
            case {'kind': 'IRRecord', 'entries': entries}:
                return ir.IRRecord({key: ParameterValidation.ir_value(item) for key, item in entries.items()})
            case dict():
                return ir.IRRecord({key: ParameterValidation.ir_value(item) for key, item in value.items()})
        return value

    @staticmethod
    def static_value(expression):
        """Resolve only literals and arithmetic, never resource reads or constructors."""
        if not isinstance(expression, dict):
            return expression
        kind = expression.get('kind')
        if kind is None:
            values = {name: ParameterValidation.static_value(value) for name, value in expression.items()}
            return UNRESOLVED_VALUE if any(value is UNRESOLVED_VALUE for value in values.values()) else values
        if kind == 'IRList':
            values = [ParameterValidation.static_value(item) for item in expression['elements']]
            return UNRESOLVED_VALUE if any(value is UNRESOLVED_VALUE for value in values) else values
        if kind == 'IRCall' and get_program_spec(expression.get('name')) is not None:
            args = [{**arg, 'value': ParameterValidation.static_value(arg['value'])} for arg in expression['args']]
            return (UNRESOLVED_VALUE if any(a['value'] is UNRESOLVED_VALUE for a in args)
                    else {**expression, 'args': args})
        if kind in {'IRString', 'IRBoolean'}:
            return expression['value']
        if kind in {'ExternalEnum', 'DomainEnum', 'ChromatographyEnum'}:
            return DEFAULT_EXTERNAL_ENUM_CODEC.decode(expression)
        if kind in {'IRQuantity', 'IRBinary', 'IRUnary'}:
            try:
                quantity = evaluate_quantity(expression, {})
            except DeferredQuantity:
                return UNRESOLVED_VALUE
            if quantity is not None:
                return (quantity.value, quantity.unit) if quantity.unit else quantity.value
            return expression  # A known nonnumeric expression must not become pending.
        return UNRESOLVED_VALUE


    def argument_requirements(self, owner, arguments):
        """Project existing operation contracts onto the supplied argument slots."""
        owner = CONTENT_SPEC_SUGAR_TO_CANONICAL.get(owner, owner)
        spec = get_program_spec(owner)
        operation = BUILTIN_OPERATION_SPECS.get(owner)
        contract = self.call_contracts.get(owner)
        if contract is not None and contract.parameters is not None:
            return [({'kind': 'reference' if isinstance(parameter.value_contract, ReferenceParameter) else 'argument',
                      'owner': owner, 'argument': name}, arguments[name])
                    for name, parameter in contract.parameters.items() if name in arguments]
        requirements = []
        if spec is None and contract is not None and contract.rules and arguments:
            requirements.append((
                {'kind': 'native_call', 'owner': owner, 'argument': ''},
                {name: value for name, value in arguments.items() if name != 'sample'},
            ))
        for name, value in arguments.items():
            kinds = []
            if operation and name in operation.reference_args:
                kinds.append('reference')
            if owner == 'env' and SOURCE_ENVIRONMENT_KEYS.get(name) in ENVIRONMENT_DIMENSIONS:
                kinds.append('environment')
            if ((owner, name) in PARAMETER_CONTRACTS
                    or (spec and any(field.name == name for field in spec.fields))
                    or (operation and name in operation.arg_dimensions)):
                kinds.append('argument')
            if owner in {'sep', 'frac'} and name == 'program':
                kinds.append('program')
            requirements.extend(({'kind': kind, 'owner': owner, 'argument': name}, value) for kind in kinds)
        return requirements

    def mutation_requirements(self, target, sources):
        """Project mutation's target, source and amount slots at every boundary."""
        requirements = [({'kind': 'reference', 'owner': 'Mutation', 'argument': 'target'}, target)]
        for source in sources:
            match source:
                case PairExpr(left=left, right=right) | ir.IRPair(left=left, right=right) | {'kind': 'IRPair', 'left': left, 'right': right}:
                    requirements.append(({'kind': 'mutation_amount', 'owner': 'Mutation', 'argument': 'amount'}, right))
                    source = left
            requirements.append(({'kind': 'reference', 'owner': 'Mutation', 'argument': 'source'}, source))
        return requirements

    def check_reference(self, use, value):
        """Check reference shape, leaving allocation, selection and stock to execution."""
        contract = self.call_contracts.get(use.get('owner'))
        if contract is not None and contract.parameters is not None:
            contract.parameters[use['argument']].validate(value)
            return []
        match value:
            case Enum():
                raise ValueError('requires a resource reference, not an enum option')
            case str() if value:
                return []  # Existing runtime bindings also carry bare resource IDs.
            case {'kind': 'IRIdentifier', 'name': str(name)} if name:
                return []
            case {'kind': 'IRString', 'value': str(name)} if name:
                return []
            case {'kind': 'container_ref' | 'plate_ref' | 'unit_ref' | 'unit_stream_ref', 'id': str(identity)} if identity:
                return []
            case {'kind': 'IRGroup' | 'IRList', 'elements': list(elements)} | {'kind': 'container_group_ref', 'members': list(elements)}:
                for element in elements:
                    self.validate(use, element)
                return []
            case {'kind': 'IRIndex' | 'IRMember', 'base': base}:
                return self.check_reference(use, base)
            case {'kind': 'IRSourcePartitionRef', 'source': source}:
                return self.check_reference(use, source)
            case {'kind': 'IRCall', 'runtime_ref': reference}:
                return self.check_reference(use, reference)
            case {'kind': 'IRCall', 'name': name} if CONTENT_SPEC_SUGAR_TO_CANONICAL.get(name, name) in {'AllocContainer', 'DefineContent', 'plate', 'group'}:
                return []  # Descriptor/constructor validation belongs to its own contract.
        raise ValueError('requires a resource reference')

    def validate(self, use, value):
        """Check a resolved input against its consuming slot's existing rules."""
        if value is None:
            contract = self.call_contracts.get(use.get('owner'))
            parameter = (contract.parameters or {}).get(use.get('argument')) if contract else None
            if parameter is None:
                raise ValueError('required input is empty')
            parameter.validate(value)
        if value is UNRESOLVED_VALUE:
            raise ValueError('required input could not be resolved')
        handler = self.USE_CHECKS.get(use['kind'])
        if handler is None:
            raise ValueError(f"Unsupported parameter use: {use['kind']}")
        errors = [d.message for d in handler(self, use, value) if d.severity == 'error']
        if errors:
            raise ValueError('; '.join(errors))

    def check_numeric(self, use, value):
        try:
            quantity = evaluate_quantity(self.ir_value(value), {})
        except DeferredQuantity as error:
            raise ValueError('numeric input could not be resolved') from error
        if quantity is None:
            raise ValueError('arithmetic requires a number or quantity')
        return []

    def check_mutation_amount(self, use, value):
        self.check_numeric(use, value)
        return self.validate_mutation_amount(self.ir_value(value), expr_bindings={}, span=None, node_id='input')

    def validate_mutation_amount(self, value, *, expr_bindings, span, node_id):
        """The quantified-source contract shared by mutation and call inputs."""
        amount = self.resolve_bound_expr(value, expr_bindings)
        diagnostics = self.validate_quantity_dimensions(
            amount, expr_bindings=expr_bindings,
            expected=[QuantityDimension.VOLUME, QuantityDimension.MASS, QuantityDimension.COUNT],
            non_quantity_code='TYPE_MUTATION_QUANTITY_UNIT_REQUIRED',
            mismatch_code='TYPE_MUTATION_QUANTITY_DIMENSION_MISMATCH',
            unknown_code='TYPE_UNKNOWN_UNIT', missing_unit_code='TYPE_MUTATION_QUANTITY_UNIT_REQUIRED',
            label='mutation quantified source', span=span, node_id=node_id,
        )
        amount = self.coerce_quantity_like(amount, expr_bindings)
        if isinstance(amount, IRQuantity) and amount.unit == 'cells' and (
            amount.value < 0 or not float(amount.value).is_integer()
        ):
            diagnostics.append(Diagnostic(
                code='TYPE_CELL_COUNT_VALUE_INVALID',
                message='mutation cell count must be a non-negative integer', span=span, node_id=node_id,
            ))
        return diagnostics

    def check_argument(self, use, value):
        owner, argument = use['owner'], use['argument']
        contract = self.call_contracts.get(owner)
        if contract is not None and contract.parameters is not None:
            normalized = self.normalizer.normalize_runtime_arguments(owner, {argument: value})
            contract.parameters[argument].validate(normalized[argument])
            return []
        field = PARAMETER_CONTRACTS.get((owner, argument))
        if isinstance(field, RecordParameterContract):
            DEFAULT_EXTERNAL_PARAMETER_NORMALIZER.normalize_record(value, field, runtime=True)
        elif field is not None:
            DEFAULT_EXTERNAL_PARAMETER_NORMALIZER.require_member(value, field)
        expression = self.ir_value(value)
        spec = get_program_spec(owner)
        if spec is not None:
            field_spec = next((f for f in spec.fields if f.name == argument), None)
            if field_spec is not None and field_spec.value_kind == 'quantity':
                self.check_numeric(use, value)
            if field_spec is not None and field_spec.value_kind in {'bool', 'int', 'list'}:
                if isinstance(expression, (ir.IRIdentifier, ir.IRMember, ir.IRIndex, DeferredNumeric)):
                    raise ValueError(f'{owner}.{argument} could not be resolved')
            return self.typecheck_program_call(ir.IRCall(owner, [ir.IRArg(argument, expression)]),
                                              node_id='input', expr_bindings={})
        operation = BUILTIN_OPERATION_SPECS.get(owner)
        dimensions = operation.arg_dimensions.get(argument) if operation else None
        if not dimensions:
            return []
        self.check_numeric(use, value)
        return self.validate_quantity_dimensions(
            expression, expected=list(dimensions),
            non_quantity_code='TYPE_ARGUMENT', mismatch_code='TYPE_ARGUMENT', unknown_code='TYPE_ARGUMENT',
            label=f'{owner}.{argument}', span=None, node_id='input',
        )

    def check_program(self, use, value):
        expression = self.ir_value(value)
        diagnostics = ProgramContractValidator.validate_attached_program(
            owner=use['owner'], program_expr=expression, node_id='input', span=None,
            expr_bindings={}, literal_bindings={},
        )
        if not isinstance(expression, ir.IRCall) or diagnostics:
            return diagnostics
        diagnostics.extend(ProgramContractValidator.validate_program_call(expression, literal_bindings={}, node_id='input'))
        diagnostics.extend(self.typecheck_program_call(expression, node_id='input', expr_bindings={}))
        self.normalize_runtime_arguments(expression.name,
            {arg['name']: arg['value'] for arg in value['args']})
        return diagnostics

    def check_environment(self, use, value):
        argument = use['argument']
        expression = self.ir_value(value)
        if argument == 'thermal' and isinstance(expression, ir.IRCall) and expression.name == 'thermal_program':
            for arg in expression.args:
                if arg.name in {'from', 'to', 'duration'}:
                    self.check_numeric(use, arg.value)
            return self.typecheck_thermal_program_call(expression, node_id='input', expr_bindings={})
        if not isinstance(expression, ir.IRQuantity):
            raise ValueError(f'env {argument} requires a quantity')
        validate_environment_quantity(SOURCE_ENVIRONMENT_KEYS[argument], expression.value, expression.unit)
        return []

    def check_native_call(self, use, value):
        if not isinstance(value, dict):
            raise ValueError('native arguments must resolve to a record')
        DEFAULT_EXTERNAL_PARAMETER_NORMALIZER.normalize_runtime_arguments(use['owner'], value)
        return []

    def validate_call(self, owner, arguments):
        """Check every argument of a migrated call using its injected contract."""
        contract = self.call_contracts.get(owner)
        if contract is None or contract.parameters is None:
            raise ParameterValidationError(f'No complete parameter contract for {owner}')
        try:
            bound = contract.bind_arguments(arguments)
        except (TypeError, ValueError) as error:
            raise ParameterValidationError(f'{owner}: {error}') from error
        # Preserve the existing enum-boundary diagnostic category.
        normalized = self.normalizer.normalize_runtime_arguments(owner, bound)
        try:
            return {name: contract.parameters[name].validate(value) for name, value in normalized.items()}
        except (TypeError, ValueError, OverflowError) as error:
            raise ParameterValidationError(f'{owner}: {error}') from error

    def normalize_runtime_arguments(self, owner, arguments):
        """Resolve existing enum compatibility, then check every declared slot."""
        contract = self.call_contracts.get(owner)
        if contract is not None and contract.parameters is not None:
            return self.validate_call(owner, arguments)
        # Unmigrated operations retain their one existing implementation.
        arguments = dict(arguments)
        normalized = DEFAULT_EXTERNAL_PARAMETER_NORMALIZER.normalize_runtime_arguments(owner, arguments)
        try:
            for use, value in self.argument_requirements(owner, normalized):
                # Full-call enum and dependent rules were checked during normalization.
                if use['kind'] != 'native_call':
                    self.validate(use, value)
            if owner == 'Mutation':
                for use, value in self.mutation_requirements(normalized.get('target'), normalized.get('sources', ())):
                    self.validate(use, value)
        except (TypeError, ValueError, OverflowError) as error:
            raise ParameterValidationError(str(error)) from error
        return normalized

    USE_CHECKS = {
        'reference': check_reference,
        'numeric': check_numeric,
        'mutation_amount': check_mutation_amount,
        'argument': check_argument,
        'program': check_program,
        'environment': check_environment,
        'native_call': check_native_call,
    }


DEFAULT_PARAMETER_VALIDATOR = ParameterValidation()
