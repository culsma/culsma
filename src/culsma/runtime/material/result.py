"""Runtime failure mapping and compatible imports of material result values."""

from __future__ import annotations

from dataclasses import dataclass

from culsma.domains.material_update import MaterialMovementSpec, MaterialUpdateResult
from culsma.scientific_model.material import CoordinatedDecision, CoordinationStatus

__all__ = ["MaterialMovementSpec", "MaterialUpdateResult", "MaterialEffectFailure"]


@dataclass(frozen=True)
class MaterialEffectFailure:
    code: str
    message: str

    @classmethod
    def from_coordination(
        cls,
        coordinated: CoordinatedDecision,
        *,
        capability: str,
    ) -> MaterialEffectFailure | None:
        if coordinated.status is CoordinationStatus.RESOLVED:
            return None
        code_by_status = {
            CoordinationStatus.UNRESOLVED: "MAT_SCIENTIFIC_MODEL_UNRESOLVED",
            CoordinationStatus.FAILED: "MAT_SCIENTIFIC_MODEL_FAILED",
            CoordinationStatus.REJECTED: "MAT_SCIENTIFIC_MODEL_REJECTED",
        }
        details: list[str] = []
        if coordinated.model_result is not None:
            details.extend(
                diagnostic.message
                for diagnostic in coordinated.model_result.diagnostics
            )
        details.extend(issue.message for issue in coordinated.validation_issues)
        suffix = f": {'; '.join(details)}" if details else ""
        return cls(
            code_by_status.get(
                coordinated.status,
                "MAT_SCIENTIFIC_MODEL_REJECTED",
            ),
            f"Scientific capability '{capability}' was not resolved{suffix}",
        )
