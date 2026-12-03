from __future__ import annotations

from pathlib import Path

import pytest

from culsma.frontend.resolver import resolve_files, resolve_program
from culsma.parser.ast_nodes import (
    CallExpr,
    LetStatement,
    ProtocolCallExpr,
    ProtocolDecl,
    ReturnStatement,
)
from culsma.parser.parser import parse


def test_resolve_program_injects_bundled_stdlib_before_component_expansion():
    src = """
protocol T {
  let gel_obs_schema = data_schema(label = "GelObs", fields = [bands]);
  let gel_obs = Electrophoresis(
    sample = gel_lane,
    gel_type = "Agarose_1.5pct",
    stain = stain_input,
    voltage = 100V,
    duration = 30min,
    readout_schema = gel_obs_schema
  );
}
"""
    bundle = resolve_program(parse(src))
    assert not any(
        isinstance(stmt, LetStatement)
        and isinstance(stmt.value, CallExpr)
        and stmt.value.name == "Electrophoresis"
        for stmt in bundle.prepared_program.protocols[0].statements
    )


def test_resolve_files_loads_included_library_protocols_from_library_root(tmp_path: Path):
    library_root = tmp_path / "installed"
    library_root.mkdir()
    library = library_root / "Bio.culs"
    library.write_text(
        """
protocol Helper(sample) {
  return sample;
}
""",
        encoding="utf-8",
    )

    main = tmp_path / "main.culs"
    main.write_text(
        """
include \"Bio.culs\";
protocol T(sample) {
  Bio.Helper(sample = sample);
}
""",
        encoding="utf-8",
    )

    bundle = resolve_files([main], library_roots=[library_root])
    assert any(protocol.name == "Helper" and protocol.module == "Bio" for protocol in bundle.parsed_program.protocols)


def test_resolve_files_expands_qualified_include_call_with_return_value(tmp_path: Path):
    library = tmp_path / "Bio.culs"
    library.write_text(
        "protocol Helper(sample) returns (prepared) { return prepared = sample; }",
        encoding="utf-8",
    )
    main = tmp_path / "main.culs"
    main.write_text(
        """
include \"Bio.culs\";
protocol T(sample) returns (prepared) {
  let prepared = Bio.Helper(sample = sample);
  return prepared = prepared;
}
""",
        encoding="utf-8",
    )

    bundle = resolve_files(
        [main],
        library_roots=[tmp_path],
        include_bundled_stdlib=False,
    )
    protocol = next(item for item in bundle.prepared_program.protocols if item.name == "T")

    assert not any(
        isinstance(statement, LetStatement)
        and isinstance(statement.value, ProtocolCallExpr)
        for statement in protocol.statements
    )
    assert isinstance(protocol.statements[0], LetStatement)
    assert protocol.statements[0].name == "__cmp_T_s0_sample"
    assert isinstance(protocol.statements[-1], ReturnStatement)


def test_resolve_files_expands_qualified_include_call_in_return_expression(tmp_path: Path):
    library = tmp_path / "Bio.culs"
    library.write_text(
        "protocol Helper(sample) returns (prepared) { return prepared = sample; }",
        encoding="utf-8",
    )
    main = tmp_path / "main.culs"
    main.write_text(
        """
include \"Bio.culs\";
protocol T(sample) returns (prepared) {
  return Bio.Helper(sample = sample);
}
""",
        encoding="utf-8",
    )

    bundle = resolve_files(
        [main],
        library_roots=[tmp_path],
        include_bundled_stdlib=False,
    )
    protocol = next(item for item in bundle.prepared_program.protocols if item.name == "T")

    assert isinstance(protocol.statements[0], LetStatement)
    assert isinstance(protocol.statements[-1], ReturnStatement)
    let_names = {
        statement.name
        for statement in protocol.statements
        if isinstance(statement, LetStatement)
    }
    assert protocol.statements[-1].value.name in let_names


def test_resolve_files_expands_qualified_include_call_in_named_return_binding(tmp_path: Path):
    library = tmp_path / "Bio.culs"
    library.write_text(
        "protocol Helper(sample) returns (prepared) { return prepared = sample; }",
        encoding="utf-8",
    )
    main = tmp_path / "main.culs"
    main.write_text(
        """
include \"Bio.culs\";
protocol T(sample) returns (prepared) {
  return prepared = Bio.Helper(sample = sample);
}
""",
        encoding="utf-8",
    )

    bundle = resolve_files(
        [main],
        library_roots=[tmp_path],
        include_bundled_stdlib=False,
    )
    protocol = next(item for item in bundle.prepared_program.protocols if item.name == "T")
    return_statement = protocol.statements[-1]

    assert isinstance(return_statement, ReturnStatement)
    assert return_statement.value is None
    assert return_statement.bindings[0].name == "prepared"
    assert return_statement.bindings[0].value.name in {
        statement.name
        for statement in protocol.statements
        if isinstance(statement, LetStatement)
    }


def test_resolve_files_binds_qualified_include_positional_args_by_parameter_order(tmp_path: Path):
    library = tmp_path / "Bio.culs"
    library.write_text(
        "protocol Helper(sample) { return sample; }",
        encoding="utf-8",
    )
    main = tmp_path / "main.culs"
    main.write_text(
        "include \"Bio.culs\"; protocol T(sample) { let prepared = Bio.Helper(sample); }",
        encoding="utf-8",
    )

    bundle = resolve_files(
        [main],
        library_roots=[tmp_path],
        include_bundled_stdlib=False,
    )
    protocol = next(item for item in bundle.prepared_program.protocols if item.name == "T")

    assert isinstance(protocol.statements[0], LetStatement)
    assert protocol.statements[0].name == "prepared"


def test_resolve_program_rejects_unknown_qualified_protocol_expression():
    program = parse("protocol T { let prepared = Missing.Prepare(); }")

    with pytest.raises(ValueError, match="Unknown qualified protocol call 'Missing.Prepare'"):
        resolve_program(program, include_bundled_stdlib=False)


def test_resolve_files_reports_missing_library_include_root(tmp_path: Path):
    main = tmp_path / "main.culs"
    main.write_text(
        """
include \"Bio.culs\";
protocol T {}
""",
        encoding="utf-8",
    )

    with pytest.raises(FileNotFoundError, match="LOAD_SOURCE_NOT_FOUND"):
        resolve_files([main])


def test_resolve_files_rejects_empty_entry_source_set():
    with pytest.raises(ValueError, match="LOAD_NO_INPUT_SOURCES"):
        resolve_files([])


def test_resolve_files_returns_canonical_entry_sources(tmp_path: Path):
    main = tmp_path / "main.culs"
    main.write_text("protocol T {}", encoding="utf-8")

    bundle = resolve_files([main])
    assert bundle.entry_sources == (main.resolve(),)


def test_resolve_program_can_disable_bundled_stdlib_injection():
    src = """
protocol T {
  let gel_obs = Electrophoresis(sample = gel_lane, gel_type = "Agarose_1.5pct", stain = stain_input, voltage = 100V, duration = 30min);
}
"""
    bundle = resolve_program(parse(src), include_bundled_stdlib=False)
    stmt = bundle.prepared_program.protocols[0].statements[0]
    assert isinstance(stmt, LetStatement)
    assert isinstance(stmt.value, CallExpr)
    assert stmt.value.name == "Electrophoresis"
    assert bundle.external_protocol_registry == ()


def test_resolve_files_uses_first_matching_library_root(tmp_path: Path):
    root_a = tmp_path / "lib_a"
    root_b = tmp_path / "lib_b"
    root_a.mkdir()
    root_b.mkdir()

    (root_a / "Bio.culs").write_text("protocol First(sample) { return sample; }", encoding="utf-8")
    (root_b / "Bio.culs").write_text("protocol Second(sample) { return sample; }", encoding="utf-8")

    main = tmp_path / "main.culs"
    main.write_text("include \"Bio.culs\"; protocol T(sample) { return sample; }", encoding="utf-8")

    bundle = resolve_files([main], library_roots=[root_a, root_b])
    names = [protocol.name for protocol in bundle.parsed_program.protocols]
    assert "First" in names
    assert "Second" not in names


def test_resolve_files_recursively_loads_nested_library_includes(tmp_path: Path):
    (tmp_path / "Bio.culs").write_text(
        """
include \"Helpers.culs\";
protocol BioMain(sample) {
  return sample;
}
""",
        encoding="utf-8",
    )
    (tmp_path / "Helpers.culs").write_text(
        """
protocol Helper(sample) {
  return sample;
}
""",
        encoding="utf-8",
    )
    main = tmp_path / "main.culs"
    main.write_text("include \"Bio.culs\"; protocol T(sample) { return sample; }", encoding="utf-8")

    bundle = resolve_files([main], library_roots=[tmp_path])
    protocol_names = {protocol.name for protocol in bundle.parsed_program.protocols}
    assert {"BioMain", "Helper", "T"} <= protocol_names


def test_resolve_files_rejects_library_include_cycle(tmp_path: Path):
    (tmp_path / "Bio.culs").write_text(
        """
include \"Helpers.culs\";
protocol BioMain(sample) {
  return sample;
}
""",
        encoding="utf-8",
    )
    (tmp_path / "Helpers.culs").write_text(
        """
include \"Bio.culs\";
protocol Helper(sample) {
  return sample;
}
""",
        encoding="utf-8",
    )
    main = tmp_path / "main.culs"
    main.write_text("include \"Bio.culs\"; protocol T(sample) { return sample; }", encoding="utf-8")

    with pytest.raises(ValueError, match="Include cycle detected"):
        resolve_files([main], library_roots=[tmp_path])


def test_resolve_files_deduplicates_repeated_library_includes(tmp_path: Path):
    (tmp_path / "Bio.culs").write_text(
        """
protocol Helper(sample) {
  return sample;
}
""",
        encoding="utf-8",
    )
    main = tmp_path / "main.culs"
    main.write_text(
        """
include \"Bio.culs\";
include \"Bio.culs\";
protocol T(sample) {
  return sample;
}
""",
        encoding="utf-8",
    )

    bundle = resolve_files([main], library_roots=[tmp_path])
    helpers = [protocol for protocol in bundle.parsed_program.protocols if protocol.name == "Helper"]
    assert len(helpers) == 1
    assert helpers[0].module == "Bio"


def test_included_single_protocol_does_not_create_legacy_entry(tmp_path: Path):
    from culsma.pipeline.compile import compile_ast
    from culsma.pipeline.entrypoints import resolve_entry

    (tmp_path / "Bio.culs").write_text(
        """
protocol OnlyLibraryProtocol {
  StepFromLibrary();
}
""",
        encoding="utf-8",
    )
    main = tmp_path / "main.culs"
    main.write_text("include \"Bio.culs\";\n", encoding="utf-8")

    bundle = resolve_files([main], include_bundled_stdlib=False, library_roots=[tmp_path])
    ir = compile_ast(bundle.prepared_program).ir
    entry = resolve_entry(ir)

    assert entry.kind == "none"
    assert entry.protocol_name is None
    assert [protocol.source_role for protocol in ir.protocols] == ["dependency"]


def test_resolve_files_rejects_included_protocol_name_conflict_with_entry_program(tmp_path: Path):
    (tmp_path / "Bio.culs").write_text(
        """
protocol Helper(sample) {
  return sample;
}
""",
        encoding="utf-8",
    )
    main = tmp_path / "main.culs"
    main.write_text(
        """
include \"Bio.culs\";
protocol Helper(sample) {
  return sample;
}
""",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="LOAD_DUPLICATE_PROTOCOL_NAME"):
        resolve_files([main], library_roots=[tmp_path])


def test_resolve_program_rejects_conflict_between_local_protocol_and_bundled_stdlib():
    program = parse(
        """
protocol Electrophoresis(sample) {
  return sample;
}
"""
    )

    with pytest.raises(ValueError, match="LIB_PROTOCOL_NAME_CONFLICT"):
        resolve_program(program)


def test_resolver_external_registry_contains_bundled_protocols_not_included_library_protocols(tmp_path: Path):
    (tmp_path / "Bio.culs").write_text(
        """
protocol Helper(sample) {
  return sample;
}
""",
        encoding="utf-8",
    )
    main = tmp_path / "main.culs"
    main.write_text("include \"Bio.culs\"; protocol T(sample) { return sample; }", encoding="utf-8")

    bundle = resolve_files([main], library_roots=[tmp_path])
    registry_names = {protocol.name for protocol in bundle.external_protocol_registry}
    assert "Helper" not in registry_names
    assert any(isinstance(protocol, ProtocolDecl) for protocol in bundle.external_protocol_registry)


def test_library_include_keeps_nested_file_module_identity(tmp_path):
    root = tmp_path / 'installed'
    root.mkdir()
    (root / 'Bio.culs').write_text('include "Helpers.culs"; protocol BioMain(x) { return Helpers.Helper(x = x); }')
    (root / 'Helpers.culs').write_text('protocol Helper(x) { return x; } let ignored = 7;')
    entry = tmp_path / 'main.culs'
    entry.write_text('include "Bio.culs"; include "Helpers.culs"; let answer = Bio.BioMain(x = 42);')
    bundle = resolve_files([entry], library_roots=[root])
    assert {(p.name, p.module) for p in bundle.parsed_program.protocols} == {('BioMain', 'Bio'), ('Helper', 'Helpers')}
    assert len(bundle.parsed_program.statements) == 1
    assert all(p.source_role == 'dependency' for p in bundle.parsed_program.protocols)


@pytest.mark.parametrize("legacy", [False, True])
def test_source_loading_warning_survives_expansion_and_static_validation(tmp_path, legacy):
    from culsma.pipeline.compile import compile_ast
    from culsma.pipeline.validate import validate

    root = tmp_path / "installed"
    root.mkdir()
    (root / "Helpers.culs").write_text("protocol Helper(x) { return x; }")
    (root / "Bio.culs").write_text('import Helpers; protocol Pass(x) { return Helpers.Helper(x = x); }')
    entry = tmp_path / "main.culs"
    declaration = "import Bio;" if legacy else 'include "Bio.culs";'
    entry.write_text(declaration + ' include "Bio.culs"; let answer = Bio.Pass(x = 42);')
    frontend = resolve_files([entry], library_roots=[root])
    assert len(frontend.parsed_program.protocols) == 2
    compiled = compile_ast(frontend.prepared_program)
    validated = validate(compiled.ir, analysis=compiled.analysis)
    assert validated.ok
    warnings = [d for d in validated.diagnostics if d.code == "LOAD_IMPORT_DEPRECATED"]
    assert len(warnings) == (2 if legacy else 1)
    assert tuple(warnings) == compiled.analysis.source_diagnostics
    assert all(w.severity == "warning" for w in warnings)
