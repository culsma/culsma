"""Material diagnostics helpers."""

from __future__ import annotations

from typing import Any

from culsma.common.diagnostics import Diagnostic
from culsma.pipeline.plan_nodes import PlanStep
from culsma.runtime.material.result import MaterialUpdateResult


class MaterialDiagnostics:
    @staticmethod
    def result(step: PlanStep, state: dict[str, Any], code: str, message: str) -> MaterialUpdateResult:
        return diagnostic_result(step, state, code, message)


def diagnostic_result(step: PlanStep, state: dict[str, Any], code: str, message: str) -> MaterialUpdateResult:
    return MaterialUpdateResult(
        material_state=state,
        diagnostics=[Diagnostic(code=code, message=message, span=step.span, node_id=step.step_id)],
        delta={},
    )


def partition_diagnostics(step: PlanStep, partition: dict[str, Any]) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    fates = partition.get("fates_by_component", {})
    if any(fate.get("source") == "source_metadata_override" for fate in fates.values()):
        diagnostics.append(Diagnostic(
            code="MAT_COMPONENT_PARTITION_RATIOS_DEPRECATED",
            message="metadata.component_partition_ratios is deprecated. Use sep component_fates instead.",
            span=step.span, severity="warning", node_id=step.step_id,
        ))
    for entry in partition.get("fallback_components", []):
        if not isinstance(entry, dict):
            continue
        component = str(entry.get("component", "") or "<unknown>")
        partition_class = str(entry.get("partition_class", "") or "unknown")
        reason = str(entry.get("reason", "") or "fallback")
        diagnostics.append(
            Diagnostic(
                code="MAT_CONTENT_PARTITION_FALLBACK",
                message=(
                    f"Component '{component}' used conservative 0.50/0.50 partition "
                    f"for class '{partition_class}' ({reason}); provide explicit "
                    "component_fates if this behavior is intended"
                ),
                span=step.span,
                severity="warning",
                node_id=step.step_id,
            )
        )
    return diagnostics
