"""Online material input provenance and consumption accounting."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from culsma.pipeline.plan_nodes import PlanStep
from culsma.runtime.material.movements import native_component_quantities
from culsma.runtime.material.result import MaterialUpdateResult
from culsma.runtime.material.ledger import container_count_cells
from culsma.runtime.material.units import COUNT_TO_CELLS, MASS_TO_MG, VOLUME_TO_UL


EPSILON = 1e-9


@dataclass(frozen=True)
class MaterialQuantity:
    volume_uL: float = 0.0
    mass_mg: float = 0.0
    count_cells: float = 0.0


@dataclass(frozen=True)
class InputLot:
    lot_id: str
    container_id: str
    name: str
    origin: str
    initial: MaterialQuantity
    content_id: str | None = None


@dataclass(frozen=True)
class MaterialMovement:
    step_id: str
    source: str
    destination: str | None
    quantity: MaterialQuantity
    lot_allocations: dict[str, MaterialQuantity]


class BalanceKey(NamedTuple):
    lot_id: str
    content_id: str | None
    axis: str


def quantities_by_lot(balances: dict[BalanceKey, float]) -> dict[str, MaterialQuantity]:
    totals: dict[str, Counter[str]] = defaultdict(Counter)
    for key, amount in balances.items():
        totals[key.lot_id][key.axis] += amount
    return {lot: MaterialQuantity(**axes) for lot, axes in totals.items()}


def allocate_withdrawal(
    balances: dict[BalanceKey, float], quantity: MaterialQuantity,
    components: dict[str, dict[str, float]] | None,
) -> Counter[BalanceKey]:
    """Debit known components first. Split opaque withdrawals on their native lot axes."""
    available: Counter[tuple[str | None, str]] = Counter()
    for key, amount in balances.items():
        available[key.content_id, key.axis] += amount

    shares = {}
    unresolved = not components
    for content, axes in (components or {}).items():
        for axis, amount in axes.items():
            total = available[content, axis]
            if total > 0 and amount <= total + EPSILON:
                shares[content, axis] = min(1.0, amount / total)
            elif amount > 0:
                unresolved = True

    moved: Counter[BalanceKey] = Counter()
    matched: Counter[str] = Counter()
    candidates: Counter[str] = Counter()
    for key, amount in balances.items():
        share = shares.get((key.content_id, key.axis))
        if share is None:
            candidates[key.axis] += amount
        elif share > 0:
            moved[key] = amount * share
            matched[key.axis] += moved[key]

    if unresolved:
        # Carrier-volume lots can lack the solute mass axis. Preserve available
        # evidence and apportion only the unmatched bulk quantity.
        for key, amount in balances.items():
            if (key.content_id, key.axis) in shares:
                continue
            outstanding = getattr(quantity, key.axis) - matched[key.axis]
            if outstanding > 0:
                moved[key] = amount * min(1.0, outstanding / candidates[key.axis])
    return moved


@dataclass
class MaterialAccounting:
    input_lots: dict[str, InputLot] = field(default_factory=dict)
    # Each current component retains its share of the original input lot.
    balances: dict[str, Counter[BalanceKey]] = field(default_factory=dict)
    movements: list[MaterialMovement] = field(default_factory=list)
    consumed_allocations: dict[str, MaterialQuantity] = field(default_factory=dict)

    def register_input_lot(self, lot: InputLot) -> None:
        self.input_lots[lot.lot_id] = lot
        balances = self.balances.setdefault(lot.container_id, Counter())
        for axis, amount in vars(lot.initial).items():
            if amount > 0:
                balances[BalanceKey(lot.lot_id, lot.content_id, axis)] += amount

    def replace_components(
        self, container: str, replacements: dict[str | None, dict[str, dict[str, float]]],
    ) -> None:
        """Relabel attributable quantities in place, without recording a withdrawal."""
        before = self.balances.get(container, {})
        totals: Counter = Counter()
        for key, amount in before.items():
            totals[key.content_id, key.axis] += amount
        after: Counter[BalanceKey] = Counter()
        for key, amount in before.items():
            if key.content_id not in replacements:
                after[key] += amount
                continue
            products = replacements[key.content_id]
            total = totals[key.content_id, key.axis]
            declared = sum(axes.get(key.axis, 0.0) for axes in products.values())
            # A replacement can be partial or change dimensions. Only attribute
            # amounts supported on the original lot axis; keep the rest opaque.
            if declared <= total + EPSILON:
                for product, axes in products.items():
                    share = amount * (axes.get(key.axis, 0.0) / max(total, declared))
                    if share > 0:
                        after[BalanceKey(key.lot_id, product, key.axis)] += share
                amount *= max(0.0, 1.0 - declared / total)
            if amount > EPSILON:
                after[BalanceKey(key.lot_id, None, key.axis)] += amount
        if after:
            self.balances[container] = after

    def record_movement(
        self,
        *,
        step_id: str,
        source: str,
        destination: str | None,
        quantity: MaterialQuantity,
        component_quantities: dict[str, dict[str, float]] | None = None,
    ) -> None:
        if source == destination:
            return
        moved = self.withdraw_balances(source, quantity, component_quantities)
        if not moved:
            return
        if destination is not None:
            self.balances.setdefault(destination, Counter()).update(moved)
        self.movements.append(MaterialMovement(
            step_id=step_id, source=source, destination=destination,
            quantity=quantity, lot_allocations=quantities_by_lot(moved),
        ))

    def list_input_lots(self) -> list[InputLot]:
        return sorted(self.input_lots.values(), key=lambda lot: (lot.name, lot.lot_id))

    def consumption_by_input(self) -> dict[str, MaterialQuantity]:
        return dict(self.consumed_allocations)

    @property
    def container_allocations(self) -> dict[str, dict[str, MaterialQuantity]]:
        return {source: self.container_allocation(source) for source in self.balances}

    def container_allocation(self, container_id: str) -> dict[str, MaterialQuantity]:
        return quantities_by_lot(self.balances.get(container_id, {}))

    def withdraw_components(
        self, *, source: str, quantity: MaterialQuantity,
        component_quantities: dict[str, dict[str, float]] | None,
    ) -> dict[str, MaterialQuantity]:
        return quantities_by_lot(self.withdraw_balances(source, quantity, component_quantities))

    def withdraw(
        self, *, source: str, quantity: MaterialQuantity, content_id: str | None = None,
    ) -> dict[str, MaterialQuantity]:
        moved = self.withdraw_balances(source, quantity, None, content_id=content_id)
        return quantities_by_lot(moved)

    def withdraw_balances(
        self, source: str, quantity: MaterialQuantity,
        component_quantities: dict[str, dict[str, float]] | None, *, content_id: str | None = None,
    ) -> Counter[BalanceKey]:
        balances = self.balances.get(source, Counter())
        selected = {key: amount for key, amount in balances.items()
                    if content_id is None or key.content_id == content_id}
        moved = allocate_withdrawal(selected, quantity, component_quantities)
        for key, debit in moved.items():
            balances[key] -= debit
            if balances[key] <= EPSILON:
                del balances[key]
        if not balances:
            self.balances.pop(source, None)
        for lot_id, debit in quantities_by_lot(moved).items():
            lot = self.input_lots[lot_id]
            if lot.container_id == source:
                current = self.consumed_allocations.get(lot_id, MaterialQuantity())
                self.consumed_allocations[lot_id] = MaterialQuantity(**{
                    axis: min(getattr(lot.initial, axis), getattr(current, axis) + amount)
                    for axis, amount in vars(debit).items()
                })
        return moved


class MaterialAccountingRecorder:
    def initialize(self, initial_material_state: dict[str, Any] | None) -> MaterialAccounting:
        accounting = MaterialAccounting()
        containers = _containers(initial_material_state)
        for container_id, raw in sorted(containers.items()):
            quantity = _container_quantity(raw)
            if not _has_quantity(quantity) or "::" in container_id:
                continue
            accounting.register_input_lot(
                InputLot(
                    lot_id=f"initial:{container_id}",
                    container_id=container_id,
                    name=_container_name(container_id, raw),
                    origin="initial_state",
                    initial=quantity,
                )
            )
            accounting.replace_components(container_id, {None: native_component_quantities(raw)})
        return accounting

    def record(
        self,
        *,
        step: PlanStep,
        result: MaterialUpdateResult,
        accounting: MaterialAccounting,
    ) -> None:
        if not result.ok:
            return
        delta = result.delta
        if delta.get("op") == "LoadContent":
            self._record_load(step=step, delta=delta, state=result.material_state, accounting=accounting)
            return
        if delta.get("op") == "replace":
            container = delta["container_id"]
            products = native_component_quantities(result.material_state["containers"][container])
            accounting.replace_components(container, {
                record["retired_entry"]["content_ref"]: {
                    entry: products[entry] for entry in record["product_entry_ids"] if entry in products
                }
                for record in delta["replacements"]
            })
            return
        for movement in result.movements:
            accounting.record_movement(
                step_id=step.step_id,
                source=movement.source,
                destination=movement.destination,
                quantity=MaterialQuantity(
                    volume_uL=movement.volume_uL,
                    mass_mg=movement.mass_mg,
                    count_cells=movement.count_cells,
                ),
                component_quantities=movement.component_quantities,
            )

    def _record_load(
        self,
        *,
        step: PlanStep,
        delta: dict[str, Any],
        state: dict[str, Any],
        accounting: MaterialAccounting,
    ) -> None:
        container_id = delta.get("container")
        amount = delta.get("amount")
        unit = delta.get("unit")
        if not isinstance(container_id, str) or not isinstance(amount, (int, float)) or not isinstance(unit, str):
            return
        quantity = _quantity_from_amount(float(amount), unit)
        if quantity is None:
            return
        raw_container = _containers(state).get(container_id)
        accounting.register_input_lot(
            InputLot(
                lot_id=f"load:{step.step_id}:{container_id}",
                container_id=container_id,
                name=_container_name(container_id, raw_container),
                origin="load_content",
                initial=quantity,
                content_id=delta.get("content_id") if isinstance(delta.get("content_id"), str) else None,
            )
        )

def _containers(state: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(state, dict):
        return {}
    containers = state.get("containers")
    return containers if isinstance(containers, dict) else {}


def _container_quantity(raw: Any) -> MaterialQuantity:
    if not isinstance(raw, dict):
        return MaterialQuantity()
    return MaterialQuantity(
        volume_uL=float(raw.get("volume_uL", 0.0)),
        mass_mg=float(raw.get("mass_mg", 0.0)),
        count_cells=container_count_cells(raw),
    )


def _quantity_from_amount(amount: float, unit: str) -> MaterialQuantity | None:
    if unit in VOLUME_TO_UL:
        return MaterialQuantity(volume_uL=amount * VOLUME_TO_UL[unit])
    if unit in MASS_TO_MG:
        return MaterialQuantity(mass_mg=amount * MASS_TO_MG[unit])
    if unit in COUNT_TO_CELLS:
        return MaterialQuantity(count_cells=amount * COUNT_TO_CELLS[unit])
    return None


def _container_name(container_id: str, raw: Any) -> str:
    if isinstance(raw, dict):
        metadata = raw.get("metadata")
        if isinstance(metadata, dict):
            label = metadata.get("label")
            if isinstance(label, str) and label:
                return label
    return container_id


def _has_quantity(quantity: MaterialQuantity) -> bool:
    return quantity.volume_uL > EPSILON or quantity.mass_mg > EPSILON or quantity.count_cells > EPSILON
