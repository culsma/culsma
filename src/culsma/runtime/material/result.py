"""Material update result values."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from culsma.common.diagnostics import Diagnostic
from culsma.scientific_model.material import CoordinatedDecision, CoordinationStatus


@dataclass(frozen=True)
class MaterialMovementSpec:
    source: str
    destination: str | None
    volume_uL: float = 0.0
    mass_mg: float = 0.0
    count_cells: float = 0.0
    component_quantities: dict[str, dict[str, float]] | None = None


@dataclass(frozen=True)
class MaterialUpdateResult:
    material_state: dict[str, Any]
    diagnostics: list[Diagnostic] = field(default_factory=list)
    delta: dict[str, Any] = field(default_factory=dict)
    movements: list[MaterialMovementSpec] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(d.severity == "error" for d in self.diagnostics)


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
