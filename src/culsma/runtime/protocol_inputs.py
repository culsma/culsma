"""Read and validate inferred protocol inputs before executing its body."""
from culsma.common.diagnostics import Diagnostic
from culsma.common.value_contracts import UNRESOLVED_VALUE
from culsma.pipeline.parameter_validation import DEFAULT_PARAMETER_VALIDATOR
from culsma.pipeline.program_registry import get_program_spec
from culsma.runtime.values import resolve_runtime_arg_value


class ProtocolInputChecker:
    def result_sources(self, expression, resolver, state):
        """Describe result reads using existing expressions and observation identities."""
        sources = []
        if isinstance(expression, dict) and expression.get('kind') == 'IRMember':
            root, members = expression, []
            while isinstance(root, dict) and root.get('kind') == 'IRMember':
                members.insert(0, root['member'])
                root = root['base']
            if members and members[0] == 'result':
                record = resolver.read_value(root, state)
                if isinstance(record, dict) and record.get('op') and record.get('step_id'):
                    producer = f"{record['op']}[{record['step_id']}]"
                else:
                    producer = root.get('name', 'input') if isinstance(root, dict) else 'input'
                return [f"{producer}.{'.'.join(members)}"]
        children = expression.values() if isinstance(expression, dict) else expression if isinstance(expression, list) else ()
        for child in children:
            for source in self.result_sources(child, resolver, state):
                if source not in sources:
                    sources.append(source)
        return sources

    def read(self, expression, resolver, state):
        static = DEFAULT_PARAMETER_VALIDATOR.static_value(expression)
        if static is not UNRESOLVED_VALUE:
            return static
        if isinstance(expression, dict) and expression.get('kind') == 'IRCall' and get_program_spec(expression.get('name')) is not None:
            args = [{**arg, 'value': self.read(arg['value'], resolver, state)} for arg in expression['args']]
            if any(arg['value'] is UNRESOLVED_VALUE for arg in args):
                return UNRESOLVED_VALUE
            return {**expression, 'args': args}
        return resolver.read_value(expression, state)

    def diagnostics(self, step, resolver, state):
        for use in step.args['uses']:
            try:
                value = (resolve_runtime_arg_value(use['expression'], state) if use['kind'] == 'reference'
                         else self.read(use['expression'], resolver, state))
                if value is UNRESOLVED_VALUE:
                    raise ValueError('required input could not be resolved')
                DEFAULT_PARAMETER_VALIDATOR.validate(use, value)
            except (TypeError, ValueError, OverflowError) as error:
                consumer = '.'.join(part for part in (use['owner'], use['argument']) if part) or use['kind']
                sources = self.result_sources(use['expression'], resolver, state)
                origin = f" from {', '.join(sources)}" if sources else ''
                return [Diagnostic(code='RT_PROTOCOL_INPUT_INVALID',
                    message=f"Protocol '{step.args['protocol']}' input {', '.join(use['parameters'])}{origin} for {consumer}: {error}",
                    span=step.span, node_id=step.step_id)]
        return []
