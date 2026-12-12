"""Official built-in material Rulebook provider."""

from __future__ import annotations

from dataclasses import dataclass

from ..contracts import (
    CapabilityDescriptor,
    ModelDiagnostic,
    ModelRequest,
    ModelResult,
    ProviderDescriptor,
    ProviderProvenance,
)
from .contracts import (
    MATERIAL_CONTRACT_VERSION,
    MATERIAL_SEPARATION_FATE,
    MATERIAL_STATE_TRANSITION,
    ComponentFate,
    MaterialModelPayload,
    RelationshipTransition,
    SeparationDecision,
    StateTransitionDecision,
)
from .classification import classify_component
from .rulebook import resolve_separation_fate_rule
from .state_machine import MaterialStateMachine, context_predicate


BUILTIN_MATERIAL_RULEBOOK_PROVIDER_ID = "culsma.builtin.material_rulebook"


@dataclass(frozen=True)
class BuiltinMaterialRulebookProvider:
    provider_version: str = "1.2"

    @property
    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            provider_id=BUILTIN_MATERIAL_RULEBOOK_PROVIDER_ID,
            provider_version=self.provider_version,
            capabilities=(
                CapabilityDescriptor(
                    capability=MATERIAL_SEPARATION_FATE,
                    contract_version=MATERIAL_CONTRACT_VERSION,
                ),
                CapabilityDescriptor(
                    capability=MATERIAL_STATE_TRANSITION,
                    contract_version=MATERIAL_CONTRACT_VERSION,
                ),
            ),
        )

    def resolve(self, request: ModelRequest) -> ModelResult:
        provenance = ProviderProvenance.from_descriptor(self.descriptor)
        if not self.descriptor.supports(request.capability, request.contract_version):
            return ModelResult.not_applicable(
                provenance=provenance,
                diagnostics=(
                    ModelDiagnostic(
                        code="MATERIAL_RULEBOOK_CAPABILITY_NOT_APPLICABLE",
                        message=(
                            f"built-in material Rulebook does not support capability "
                            f"'{request.capability}' version '{request.contract_version}'"
                        ),
                        severity="warning",
                    ),
                ),
            )
        if not isinstance(request.payload, MaterialModelPayload):
            return self.unresolved(
                provenance,
                "built-in material Rulebook requires MaterialModelPayload",
            )
        if request.capability == MATERIAL_SEPARATION_FATE:
            return self.resolve_separation_fate(request.payload, provenance)
        if request.capability == MATERIAL_STATE_TRANSITION:
            return self.resolve_state_transition(request.payload, provenance)
        return self.unresolved(provenance, "material Rulebook capability is unresolved")

    def resolve_separation_fate(
        self,
        payload: MaterialModelPayload,
        provenance: ProviderProvenance,
    ) -> ModelResult:
        ordered_outputs = tuple(payload.operation.output_roles)
        if len(ordered_outputs) != 2:
            return self.unresolved(
                provenance,
                "Table 2 requires exactly two ordered outputs",
            )

        fates: list[ComponentFate] = []
        for component in payload.components:
            classification = classify_component(component)
            fate = resolve_separation_fate_rule(
                program_kind=payload.operation.program_kind,
                group=classification.group,
                current_relation=component.relationship.relation,
                filter_medium=context_predicate(payload.context, "filter_medium", component.entry_id),
                gel_bath=context_predicate(payload.context, "gel_bath", component.entry_id),
                free_phase_passes=context_predicate(
                    payload.context, "free_phase_passes", component.entry_id
                ),
                filter_retains=context_predicate(
                    payload.context, "filter_retains", component.entry_id
                ),
                is_magnetic_support=context_predicate(
                    payload.context, "is_magnetic_support", component.entry_id
                ),
                surface_preserved=context_predicate(
                    payload.context, "surface_preserved", component.entry_id
                ),
            )
            if fate is None:
                return self.unresolved(
                    provenance,
                    (
                        f"Table 2 cannot resolve component '{component.entry_id}' for "
                        f"program '{payload.operation.program_kind}', group "
                        f"'{classification.group.value}', relation "
                        f"'{component.relationship.relation}'"
                    ),
                )
            fates.append(
                ComponentFate(
                    component_entry_id=component.entry_id,
                    fractions={
                        ordered_outputs[0].part_id: fate.ordered_fractions[0],
                        ordered_outputs[1].part_id: fate.ordered_fractions[1],
                    },
                )
            )

        decision = SeparationDecision(
            component_fates=tuple(fates),
            decision_source="provider",
            provenance=provenance,
        )
        return ModelResult.resolved(proposal=decision, provenance=provenance)

    def resolve_state_transition(
        self,
        payload: MaterialModelPayload,
        provenance: ProviderProvenance,
    ) -> ModelResult:
        if len(payload.operation.output_roles) != 1:
            return self.unresolved(
                provenance,
                "Table 3 requires exactly one selected output role per request",
            )
        output_role = payload.operation.output_roles[0].semantic_role
        raw_release_declared = payload.context.get("release_declared", False)
        if not isinstance(raw_release_declared, bool):
            return self.unresolved(
                provenance,
                "Table 3 context field 'release_declared' must be boolean",
            )

        transitions: list[RelationshipTransition] = []
        for component in payload.components:
            transition = MaterialStateMachine.resolve_transition(component, payload)
            if transition is None:
                return self.unresolved(
                    provenance,
                    (
                        f"Table 3 cannot resolve component '{component.entry_id}' for "
                        f"effect '{payload.operation.effect_kind}', output '{output_role}', "
                        f"group '{classify_component(component).group.value}', relation "
                        f"'{component.relationship.relation}' or its association target"
                    ),
                )
            transitions.append(transition)

        decision = StateTransitionDecision(
            transitions=tuple(transitions),
            decision_source="provider",
            provenance=provenance,
        )
        return ModelResult.resolved(proposal=decision, provenance=provenance)

    def unresolved(
        self,
        provenance: ProviderProvenance,
        message: str,
    ) -> ModelResult:
        return ModelResult.not_applicable(
            provenance=provenance,
            diagnostics=(
                ModelDiagnostic(
                    code="MATERIAL_RULEBOOK_UNRESOLVED",
                    message=message,
                    severity="warning",
                ),
            ),
        )
