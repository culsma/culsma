"""CLI for end-to-end execution kernel pipeline."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout, nullcontext
import json
import sys
from copy import deepcopy
from dataclasses import asdict, is_dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, ContextManager

from culsma.frontend.resolver import resolve_files
from culsma.pipeline.compile import compile_ast
from culsma.driver.interface import Driver, PreparedStepDriver, ProgramExecutionRequest, ProgramExecutionError
from culsma.pipeline.plan_nodes import PlanProgram
from culsma.runtime.state import RuntimeState
from culsma.driver.interactors import ProgramExecutionInteractor
from culsma.pipeline.entrypoints import resolve_entry
from culsma.pipeline.plan import lower_ir_to_plan
from culsma.runtime.replay import replay_events
from culsma.runtime.executor import run
from culsma.runtime.inventory import reconcile_external_inventory
from culsma.runtime.results import build_results
from culsma.runtime.state import init_state
from culsma.runtime.user_result import build_unexecuted_report
from culsma.pipeline.typecheck import typecheck
from culsma.pipeline.validate import validate
from culsma.pipeline.validate.validator import deduplicate_diagnostics


def _to_jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return _to_jsonable(asdict(value))
    if isinstance(value, dict):
        return {k: _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_jsonable(v) for v in value]
    return value


def _json_text(payload: Any) -> str:
    return json.dumps(_to_jsonable(payload), ensure_ascii=True, indent=2, sort_keys=True) + "\n"


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json_text(payload), encoding="utf-8")


def _protocol_returns_from_state(state: Any) -> dict[str, Any]:
    artifacts = getattr(state, "artifacts", {})
    if not isinstance(artifacts, dict):
        return {}
    outputs = artifacts.get("protocol_outputs")
    if not isinstance(outputs, dict):
        return {}
    return {str(name): payload for name, payload in outputs.items() if isinstance(payload, dict)}


def build_run_output(*, ok: bool, returns: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": "culsma_run_output_v1",
        "ok": ok,
        "returns": returns,
        "report": report,
    }


def build_batch_run_output(*, run_items: list[dict[str, Any]]) -> dict[str, Any]:
    runs = []
    for item in run_items:
        bundle = item["bundle"]
        runs.append(
            {
                "input": str(item["input"]),
                "ok": bool(bundle["output"].get("ok")),
                "output": bundle["output"],
                "summary": bundle["summary"],
            }
        )
    return {
        "schema": "culsma_batch_run_output_v1",
        "ok": all(run["ok"] for run in runs),
        "runs": runs,
    }


class TerminalResultFormatter:
    """Format one run with its subject labels and recursive value renderers."""

    def __init__(self, bundle: dict[str, Any]) -> None:
        self._bundle = bundle
        artifacts = bundle.get("run", {}).get("state", {}).get("artifacts", {})
        containers = artifacts.get("material_state", {}).get("containers", {})
        self._subject_labels = {
            container_id: metadata["label"]
            for container_id, container in containers.items()
            if isinstance(container, dict)
            and isinstance(metadata := container.get("metadata"), dict)
            and isinstance(metadata.get("label"), str) and metadata["label"]
        }
        self._value_renderers = {
            "container_group_ref": self.format_container_group,
            "container_ref": self.format_container,
            "data_ref": self.format_data,
            "data_group_ref": self.format_data_group,
            "IRQuantity": self.format_quantity,
        }

    @staticmethod
    def _number(value: Any) -> str:
        if not isinstance(value, (int, float)):
            return str(value)
        number = float(value)
        if number.is_integer():
            return str(int(number))
        return f"{number:.6f}".rstrip("0").rstrip(".")

    def format_container(self, value: dict[str, Any], *, indent: str = "  ") -> list[str]:
        label = value.get("label") or value.get("id") or "container"
        container_kind = value.get("container_kind") or value.get("kind") or "container"
        lines = [f"{indent}{label} ({container_kind})"]
        if value.get("volume_uL") is not None:
            lines.append(f"{indent}  volume: {self._number(value.get('volume_uL'))} uL")
        elif value.get("mass_mg") is not None:
            lines.append(f"{indent}  mass: {self._number(value.get('mass_mg'))} mg")
        if float(value.get("count_cells", 0.0) or 0.0) > 0.0:
            lines.append(f"{indent}  cells: {self._number(value.get('count_cells'))}")
        return lines

    def format_container_group(self, value: dict[str, Any], *, indent: str = "  ", preview_limit: int = 3) -> list[str]:
        members = value.get("members")
        members = members if isinstance(members, list) else []
        member_count = value.get("member_count")
        if not isinstance(member_count, int):
            member_count = len(members)
        member_kind = self._member_kind(members)
        summary = f"{member_count} {member_kind}" if member_kind is not None else f"{member_count} containers"
        lines = [f"{indent}container group: {summary}"]
        for member in members[:preview_limit]:
            if isinstance(member, dict) and (member.get("label") or member.get("container_kind")):
                lines.extend(self.format_container(member, indent=indent))
        if member_count > preview_limit:
            lines.append(f"{indent}...")
        return lines

    @staticmethod
    def _member_kind(members: list[Any]) -> str | None:
        kinds = {
            item.get("container_kind")
            for item in members
            if isinstance(item, dict) and isinstance(item.get("container_kind"), str)
        }
        if len(kinds) != 1:
            return None
        kind = next(iter(kinds))
        return kind if kind.endswith("s") else f"{kind}s"

    def format_data(self, value: dict[str, Any], *, indent: str) -> list[str]:
        subject = value.get("subject_ref")
        subject = subject if isinstance(subject, dict) else {}
        unit = subject.get("unit_kind")
        description = value.get("contract_kind") or value.get("program_kind") or value.get("data_kind") or "data"
        if unit == "single_cell":
            description = "single-cell acquisition"
        lines = [f"{indent}data: {description}"]
        if unit:
            lines.append(f"{indent}  unit: {unit}")
        else:
            subject_name = (
                self._subject_labels.get(value.get("resolved_sample"))
                or subject.get("label") or subject.get("name") or value.get("subject_ref")
            )
            if isinstance(subject_name, str):
                lines.append(f"{indent}  subject: {subject_name}")
        panel = subject.get("panel_ref")
        if isinstance(panel, dict) and isinstance(panel.get("items"), list):
            lines.append(f"{indent}  panel: {', '.join(str(item) for item in panel['items'])}")
        result = value.get("result")
        if isinstance(result, dict):
            populated = [(key, item) for key, item in result.items() if item is not None]
            for key, item in populated[:8]:
                if isinstance(item, (list, dict)):
                    rendered = f"{len(item)} items"
                else:
                    rendered = str(item)
                lines.append(f"{indent}  {key}: {rendered}")
            if len(populated) > 8:
                lines.append(f"{indent}  ... {len(populated) - 8} more fields")
        return lines

    def format_value(self, value: Any, *, indent: str = "  ") -> list[str]:
        if isinstance(value, dict):
            kind = value.get("kind")
            renderer = self._value_renderers.get(kind, self.format_object) if isinstance(kind, str) else self.format_object
            return renderer(value, indent=indent)
        if isinstance(value, list):
            return self.format_list(value, indent=indent)
        return [f"{indent}{value}"]

    def format_data_group(self, value: dict[str, Any], *, indent: str) -> list[str]:
        items = value.get("items")
        items = items if isinstance(items, list) else []
        item_ids = value.get("item_ids")
        item_ids = item_ids if isinstance(item_ids, list) else []
        count = len(items) if items else len(item_ids)
        noun = "observations" if item_ids else "items"
        lines = [f"{indent}data group: {count} {noun}"]
        for item in items[:3]:
            lines.extend(self.format_value(item, indent=indent + "  "))
        if len(items) > 3:
            lines.append(f"{indent}... {len(items) - 3} more items")
        return lines

    def format_quantity(self, value: dict[str, Any], *, indent: str) -> list[str]:
        return [f"{indent}{self._number(value.get('value'))} {value.get('unit')}"]

    def format_list(self, value: list[Any], *, indent: str) -> list[str]:
        if not value:
            return [f"{indent}[]"]
        lines = [f"{indent}["]
        for item in value:
            rendered = self.format_value(item, indent=indent + "  ")
            if len(rendered) == 1:
                lines.append(f"{rendered[0]},")
            else:
                lines.extend(rendered)
        lines.append(f"{indent}]")
        return lines

    def format_object(self, value: dict[str, Any], *, indent: str) -> list[str]:
        lines = [f"{indent}{value.get('kind', 'object')}"]
        for key, item in sorted(value.items()):
            if key == "kind":
                continue
            if isinstance(item, (dict, list)):
                lines.append(f"{indent}  {key}: {json.dumps(_to_jsonable(item), ensure_ascii=True, sort_keys=True)}")
            else:
                lines.append(f"{indent}  {key}: {item}")
        return lines

    def format_diagnostic(self, diagnostic: dict[str, Any]) -> str:
        """Render a standard diagnostic without inferring missing source identity."""
        location = []
        span = diagnostic.get("span")
        if isinstance(span, dict) and span.get("line") is not None:
            position = f"line {span['line']}"
            if span.get("col") is not None:
                position += f", column {span['col']}"
            location.append(position)
        if diagnostic.get("node_id"):
            location.append(f"step {diagnostic['node_id']}")
        suffix = f" ({'; '.join(location)})" if location else ""
        return (
            f"  {diagnostic.get('severity', 'error')} {diagnostic['code']}{suffix}: "
            f"{diagnostic['message']}"
        )

    def failure_details(self) -> list[str]:
        """Show errors first, retaining alerts from providers without diagnostics."""
        diagnostics = self._bundle.get("run", {}).get("diagnostics", [])
        diagnostics = [
            item for item in diagnostics
            if isinstance(item, dict) and "code" in item and "message" in item
        ]
        for stage in ("validate", "typecheck"):
            diagnostics.extend(item for item in self._bundle.get(stage, []) if item.get("severity") == "error")
        diagnostics.sort(key=lambda item: item.get("severity", "error") != "error")
        lines, seen, represented_alerts = [], set(), set()
        for diagnostic in diagnostics:
            line = self.format_diagnostic(diagnostic)
            if line not in seen:
                lines.append(line)
                seen.add(line)
            represented_alerts.update((
                diagnostic["message"], f"{diagnostic['code']}: {diagnostic['message']}"
            ))
        alerts = self._bundle["output"]["report"].get("alerts", [])
        for alert in alerts:
            if alert not in represented_alerts:
                lines.append(f"  {alert}")
                represented_alerts.add(alert)
        return lines

    def render(self) -> str:
        """Render a compact, human-readable result for the default CLI path."""
        bundle = self._bundle
        if bundle.get("batch"):
            return self.render_batch()

        result = bundle["output"]["report"]
        ok = bundle["output"]["ok"]
        results = bundle["results"]
        outputs = results["returns"]

        names = list(outputs.keys())
        title = names[0] if len(names) == 1 else "Culsma run"
        lines = [] if ok else [f"{title} failed", ""]
        if not ok:
            details = self.failure_details()
            if details:
                lines.extend(["diagnostics:", *details, ""])
            lines.append("partial results:")

        lines.append("materials:")
        for row in results["materials"]:
            lines.append(f"  {row['name']}: {self._number(row['amount'])} {row['unit']}")
        if not results["materials"]:
            lines.append("  (none recorded)")

        lines.extend(["", "resources:"])
        for row in results["resources"]:
            description = row["kind"]
            if "name" in row:
                description += f" {row['name']}"
            elif row.get("capacity_uL") is not None:
                capacity = row["capacity_uL"]
                quantity = f"{self._number(capacity / 1000)} mL" if capacity >= 1000 else f"{self._number(capacity)} uL"
                description += f" ({quantity})"
            lines.append(f"  {row['count']} x {description}")
        if not results["resources"]:
            lines.append("  (none recorded)")

        lines.extend(["", "return:"])
        if outputs:
            for protocol_name, payload in outputs.items():
                if len(outputs) > 1:
                    lines.append(f"  {protocol_name}:")
                    indent = "    "
                else:
                    indent = "  "
                if not isinstance(payload, dict):
                    lines.append(f"{indent}{payload}")
                    continue
                if "bindings" in payload and isinstance(payload["bindings"], dict):
                    for name, value in payload["bindings"].items():
                        lines.append(f"{indent}{name}:")
                        lines.extend(self.format_value(value, indent=indent + "  "))
                elif "value" in payload:
                    lines.extend(self.format_value(payload["value"], indent=indent))
                else:
                    lines.append(f"{indent}(no explicit return value)")
        else:
            lines.append("  (no explicit return value)")
        inventory = result.get("external_inventory", {}) if isinstance(result, dict) else {}
        if isinstance(inventory, dict) and inventory.get("checked") is True:
            shortages = inventory.get("shortages")
            shortage_count = len(shortages) if isinstance(shortages, list) else 0
            if inventory.get("sufficient") is True:
                lines.append("inventory: sufficient")
            else:
                lines.append(f"inventory: insufficient ({shortage_count} shortages)")
        alerts = result.get("alerts", []) if isinstance(result, dict) else []
        if ok and isinstance(alerts, list) and alerts:
            lines.append("alerts:")
            for alert in alerts[:5]:
                lines.append(f"  {alert}")
        return "\n".join(lines) + "\n"

    def render_batch(self) -> str:
        bundle = self._bundle
        ok = bundle["output"]["ok"]
        lines = [] if ok else ["Culsma batch failed"]
        for run_item in bundle["runs"]:
            if lines:
                lines.append("")
            lines.extend([f"{run_item['input']}:", TerminalResultFormatter(run_item["bundle"]).render().rstrip()])
        return "\n".join(lines) + "\n"


def format_terminal_result(bundle: dict[str, Any]) -> str:
    """Render a compact, human-readable result for the default CLI path."""
    return TerminalResultFormatter(bundle).render()


def format_batch_terminal_result(bundle: dict[str, Any]) -> str:
    return TerminalResultFormatter(bundle).render_batch()


def _load_initial_material_state(material_state_path: Path | None) -> dict[str, Any]:
    if material_state_path is None:
        return {"containers": {}}
    payload = json.loads(material_state_path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and isinstance(payload.get("containers"), dict):
        return payload
    return {"containers": {}}


def _load_inventory_snapshot(inventory_path: Path | None) -> dict[str, Any] | None:
    if inventory_path is None:
        return None
    payload = json.loads(inventory_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("INVENTORY_SNAPSHOT_INVALID: snapshot root must be an object")
    return payload


def execute_pipeline(
    input_paths: list[Path],
    fail_ops: set[str] | None = None,
    material_state_path: Path | None = None,
    inventory_check: bool | dict[str, Any] | None = None,
    library_roots: list[Path] | None = None,
    *,
    driver_factory: Callable[[PlanProgram, RuntimeState], ContextManager[Driver | PreparedStepDriver]] | None = None,
) -> dict[str, Any]:
    """Run the language pipeline with an optional context-managed step adapter.

    The factory receives the compiled plan and authoritative runtime state. It
    owns device lifecycle only; material semantics and reports remain here.
    """
    if len(input_paths) != 1:
        raise ValueError("RUN_SINGLE_ENTRY_SOURCE_REQUIRED: execute_pipeline requires exactly one entry source")

    frontend = resolve_files(input_paths, library_roots=library_roots or ())
    compile_result = compile_ast(frontend.prepared_program)
    ir = compile_result.ir

    initial_material_state = _load_initial_material_state(material_state_path)
    initial_containers = initial_material_state.get("containers", {})
    initial_defined_names = set(initial_containers.keys()) if isinstance(initial_containers, dict) else set()

    sem = validate(
        ir,
        analysis=compile_result.analysis,
        initial_defined_names=initial_defined_names,
        enforce_binding=True,
    )

    typ = typecheck(sem.ir, analysis=compile_result.analysis)

    entry = resolve_entry(typ.ir)
    plan = lower_ir_to_plan(typ.ir, analysis=compile_result.analysis, entry_resolution=entry)

    state = init_state(plan)
    state.artifacts["material_state"] = deepcopy(initial_material_state)

    can_run = sem.ok and typ.ok and not any(
        diagnostic.severity == "error" for diagnostic in plan.diagnostics
    )
    if can_run:
        if driver_factory is None:
            from culsma.driver.stub import StubDriver

            driver_context = nullcontext(StubDriver(fail_ops=fail_ops or set()))
        else:
            if fail_ops:
                raise ValueError("RUN_DRIVER_FAIL_OPS_UNSUPPORTED")
            driver_context = driver_factory(plan, state)
        with driver_context as driver:
            run_result = run(plan=plan, driver=driver, state=state)
        if run_result.user_result is None:
            raise RuntimeError("RUN_REPORT_MISSING: Runtime execution completed without a report")
        user_result = run_result.user_result
    else:
        frontend_errors = [d for d in (*sem.diagnostics, *typ.diagnostics) if d.severity == "error"]
        run_result = SimpleNamespace(
            ok=False,
            diagnostics=list(plan.diagnostics),
            state=state,
            events=[],
            material_accounting=None,
        )
        user_result = build_unexecuted_report(
            ok=run_result.ok,
            diagnostics=deduplicate_diagnostics([*frontend_errors, *plan.diagnostics]),
            state=run_result.state,
            plan=plan,
            initial_material_state=initial_material_state,
        )
    user_result = reconcile_external_inventory(
        report=user_result,
        snapshot=inventory_check if isinstance(inventory_check, dict) else None,
    )
    run_payload = {
        "ok": run_result.ok,
        "diagnostics": [d.to_dict() for d in run_result.diagnostics],
        "state": run_result.state.to_dict(),
        "events": [e.to_dict() for e in run_result.events],
        "user_result": user_result,
    }
    returns = _protocol_returns_from_state(run_result.state)
    output = build_run_output(ok=run_result.ok, returns=returns, report=user_result)

    summary = {
        "inputs": [str(p) for p in input_paths],
        "semantic_error_count": sum(1 for d in sem.diagnostics if d.severity == "error"),
        "type_error_count": sum(1 for d in typ.diagnostics if d.severity == "error"),
        "plan_diagnostic_count": len(plan.diagnostics),
        "runtime_diagnostic_count": len(run_result.diagnostics),
        "runtime_ok": run_result.ok,
        "total_steps": len(run_result.state.step_status),
        "completed_steps": sum(1 for s in run_result.state.step_status.values() if s == "completed"),
        "failed_steps": sum(1 for s in run_result.state.step_status.values() if s == "failed"),
        "skipped_steps": sum(1 for s in run_result.state.step_status.values() if s == "skipped"),
        "user_result_available": True,
    }
    return {
        "ast": frontend.parsed_program,
        "ir": ir.to_dict(),
        "validate": [d.to_dict() for d in sem.diagnostics],
        "typecheck": [d.to_dict() for d in typ.diagnostics],
        "plan": plan.to_dict(),
        "run": run_payload,
        "returns": returns,
        "output": output,
        "results": build_results(
            state=run_result.state,
            returns=returns,
            plan=plan,
            material_accounting=run_result.material_accounting,
        ),
        "result": user_result,
        "summary": summary,
    }


def execute_batch_pipeline(
    input_paths: list[Path],
    fail_ops: set[str] | None = None,
    material_state_path: Path | None = None,
    inventory_check: bool | dict[str, Any] | None = None,
    library_roots: list[Path] | None = None,
) -> dict[str, Any]:
    if not input_paths:
        raise ValueError("RUN_NO_INPUT_SOURCES: No input source files were provided")
    if len(input_paths) == 1:
        return execute_pipeline(
            input_paths=input_paths,
            fail_ops=fail_ops,
            material_state_path=material_state_path,
            inventory_check=inventory_check,
            library_roots=library_roots,
        )

    run_items = []
    for input_path in input_paths:
        run_items.append(
            {
                "input": input_path,
                "bundle": execute_pipeline(
                    input_paths=[input_path],
                    fail_ops=fail_ops,
                    material_state_path=material_state_path,
                    inventory_check=inventory_check,
                    library_roots=library_roots,
                ),
            }
        )

    output = build_batch_run_output(run_items=run_items)
    return {
        "batch": True,
        "runs": run_items,
        "output": output,
        "results": [item["bundle"]["results"] for item in run_items],
        "summary": {
            "inputs": [str(path) for path in input_paths],
            "run_count": len(run_items),
            "ok_count": sum(1 for run_item in output["runs"] if run_item["ok"]),
            "runtime_ok": output["ok"],
        },
    }


def write_run_artifacts(bundle: dict[str, Any], outdir: Path) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    if bundle.get("batch"):
        _write_json(outdir / "summary.json", bundle["summary"])
        _write_json(outdir / "output.json", bundle["output"])
        for index, run_item in enumerate(bundle["runs"], start=1):
            input_path = Path(str(run_item["input"]))
            run_dir = outdir / f"{index:03d}_{input_path.stem}"
            write_run_artifacts(run_item["bundle"], run_dir)
        return

    _write_json(outdir / "summary.json", bundle["summary"])
    _write_json(outdir / "ast.json", bundle["ast"])
    _write_json(outdir / "ir.json", bundle["ir"])
    _write_json(outdir / "validate.json", bundle["validate"])
    _write_json(outdir / "typecheck.json", bundle["typecheck"])
    _write_json(outdir / "plan.json", bundle["plan"])
    _write_json(outdir / "run.json", bundle["run"])
    _write_json(outdir / "output.json", bundle["output"])
    _write_json(outdir / "result.json", bundle["result"])


def _argv_for_parser(argv: list[str]) -> list[str]:
    if not argv:
        return argv
    commands = {"run", "replay"}
    first = argv[0]
    if first not in commands and not first.startswith("-"):
        return ["run", *argv]
    return argv


def print_deprecation_warnings(bundle: dict[str, Any]) -> None:
    runs = bundle["runs"] if bundle.get("batch") else [{"bundle": bundle}]
    for item in runs:
        for diagnostic in item["bundle"].get("validate", []):
            if diagnostic.get("severity") == "warning" and diagnostic.get("code", "").endswith("_DEPRECATED"):
                print(f"warning: {diagnostic['message']}", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description="Culsma execution kernel CLI")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    run_cmd = sub.add_parser("run", help="Run end-to-end kernel pipeline on one or more .culs files")
    run_cmd.add_argument(
        "paths",
        nargs="*",
        help="Path to .culs protocol file (repeatable for batch execution)",
    )
    run_cmd.add_argument(
        "--input",
        action="append",
        default=[],
        help="Path to .culs protocol file (repeatable for batch execution)",
    )
    run_cmd.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable run output JSON instead of the default terminal summary.",
    )
    run_cmd.add_argument(
        "--output",
        default=None,
        help="Optional path for machine-readable run output JSON.",
    )
    run_cmd.add_argument(
        "--results",
        metavar="FILE.json",
        help="Save materials, resources, and protocol returns as compact JSON instead of printing them.",
    )
    run_cmd.add_argument(
        "--artifacts-dir",
        default=None,
        help="Optional directory for debug and intermediate JSON artifacts.",
    )
    run_cmd.add_argument(
        "--fail-op",
        action="append",
        default=[],
        help="Stub driver: mark operation as failed (repeatable)",
    )
    run_cmd.add_argument(
        "--material-state-json",
        default=None,
        help="Optional path to initial material_state JSON payload",
    )
    run_cmd.add_argument(
        "--inventory-check",
        nargs="?",
        const=True,
        default=None,
        metavar="INVENTORY_JSON",
        help=(
            "Optionally compare initial input requirements with an external inventory JSON. "
            "The legacy value-less form remains accepted."
        ),
    )
    run_cmd.add_argument(
        "--library-root",
        action="append",
        default=[],
        help="Additional directory searched for include files after the including file directory (repeatable).",
    )

    run_cmd.add_argument("--driver", help="Installed whole-program execution profile for an external driver")
    run_cmd.add_argument("--driver-config", type=Path, help="External driver configuration file")

    # Keep explicit help for existing scripts without listing replay as a normal run step.
    replay_cmd = sub.add_parser("replay", description="Reconstruct step progress from saved run events.")
    replay_cmd.add_argument("--run-json", required=True, help="Path to an explicit run.json artifact")
    replay_cmd.add_argument("--out", required=True, help="Output JSON path for reconstructed state")

    args = parser.parse_args(_argv_for_parser(sys.argv[1:]))
    if args.command == "run":
        if args.results and (args.json or args.output):
            parser.error("--results cannot be combined with --json or --output")
        input_values = [*args.input, *args.paths]
        if not input_values:
            parser.error("run requires at least one input path")
        if args.driver_config is not None and args.driver is None:
            parser.error("--driver-config requires --driver")
        with redirect_stdout(sys.stderr if args.json else sys.stdout):
            if args.driver is not None:
                request = ProgramExecutionRequest(
                    input_paths=tuple(Path(p) for p in input_values),
                    driver_name=args.driver,
                    config_path=args.driver_config,
                    artifacts_dir=Path(args.artifacts_dir) if args.artifacts_dir else None,
                    fail_ops=frozenset(args.fail_op),
                    material_state_path=Path(args.material_state_json) if args.material_state_json else None,
                    inventory_check=(_load_inventory_snapshot(Path(args.inventory_check)) if isinstance(args.inventory_check, str) else args.inventory_check),
                    library_roots=tuple(Path(p) for p in args.library_root),
                )
                try:
                    bundle = ProgramExecutionInteractor().execute(request)
                except (ProgramExecutionError, ValueError, OSError) as error:
                    parser.error(str(error))
            else:
                bundle = execute_batch_pipeline(
                    input_paths=[Path(p) for p in input_values],
                    fail_ops=set(args.fail_op),
                    material_state_path=Path(args.material_state_json) if args.material_state_json else None,
                    inventory_check=(
                        _load_inventory_snapshot(Path(args.inventory_check))
                        if isinstance(args.inventory_check, str)
                        else args.inventory_check
                    ),
                    library_roots=[Path(p) for p in args.library_root],
                )
        print_deprecation_warnings(bundle)
        if args.results:
            _write_json(Path(args.results), bundle["results"])
            if not bundle["output"]["ok"]:
                print("Run failed; the results file contains partial results.", file=sys.stderr)
                runs = bundle["runs"] if bundle.get("batch") else [{"bundle": bundle}]
                for item in runs:
                    if bundle.get("batch"):
                        print(f"{item['input']}:", file=sys.stderr)
                    for detail in TerminalResultFormatter(item["bundle"]).failure_details():
                        print(detail, file=sys.stderr)
        elif args.output:
            _write_json(Path(args.output), bundle["output"])
        else:
            if args.json:
                print(_json_text(bundle["output"]), end="")
            else:
                print(format_terminal_result(bundle), end="")
        if args.artifacts_dir:
            write_run_artifacts(bundle, Path(args.artifacts_dir))
        if not bundle["output"]["ok"]:
            raise SystemExit(1)
        return

    if args.command == "replay":
        run_json = json.loads(Path(args.run_json).read_text(encoding="utf-8"))
        reconstructed = replay_events(run_json.get("events", []))
        _write_json(Path(args.out), reconstructed.to_dict())
        summary = {
            "run_json": args.run_json,
            "out": args.out,
            "event_count": len(run_json.get("events", [])),
            "step_count": len(reconstructed.step_status),
        }
        print(json.dumps(summary, ensure_ascii=True, indent=2, sort_keys=True))
        return


if __name__ == "__main__":
    main()
