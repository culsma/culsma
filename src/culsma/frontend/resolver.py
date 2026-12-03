"""Frontend library resolution before core AST -> IR compilation."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from culsma.parser.ast_nodes import Program, ProtocolDecl
from culsma.parser.parser import parse_file, parse_files
from culsma.pipeline.component_expander import expand_component_calls


_STDLIB_PATH = Path(__file__).resolve().parents[1] / "stdlib" / "current_stdlib.culs"


@dataclass(frozen=True)
class ResolveRequest:
    entry_files: tuple[Path, ...] = ()
    include_bundled_stdlib: bool = True
    library_roots: tuple[Path, ...] = ()


@dataclass(frozen=True)
class FrontendBundle:
    entry_sources: tuple[Path, ...]
    parsed_program: Program
    prepared_program: Program
    external_protocol_registry: tuple[ProtocolDecl, ...] = ()


class SourceResolver:
    def resolve_local_sources(self, request: ResolveRequest) -> Program:
        if not request.entry_files:
            raise ValueError("LOAD_NO_INPUT_SOURCES: No input source files were provided")
        return parse_files(list(request.entry_files), library_roots=request.library_roots)


class LibraryResolver:
    @lru_cache(maxsize=1)
    def load_bundled_stdlib(self) -> tuple[ProtocolDecl, ...]:
        if not _STDLIB_PATH.exists():
            return ()
        stdlib_program = parse_file(_STDLIB_PATH)
        return tuple(stdlib_program.protocols)


class NamespaceAssembler:
    def build_external_protocol_registry(
        self,
        *,
        bundled_protocols: Iterable[ProtocolDecl],
    ) -> tuple[ProtocolDecl, ...]:
        registry: list[ProtocolDecl] = []
        seen_protocol_names: set[str] = set()
        for protocol in bundled_protocols:
            if protocol.name in seen_protocol_names:
                raise ValueError(
                    f"LIB_PROTOCOL_NAME_CONFLICT: Duplicate external protocol name '{protocol.name}'"
                )
            registry.append(protocol)
            seen_protocol_names.add(protocol.name)
        return tuple(registry)

    def ensure_no_external_conflicts(
        self,
        program: Program,
        *,
        external_protocol_registry: Iterable[ProtocolDecl],
    ) -> None:
        local_names = {protocol.name for protocol in program.protocols}
        for protocol in external_protocol_registry:
            if protocol.name in local_names:
                raise ValueError(
                    f"LIB_PROTOCOL_NAME_CONFLICT: Protocol name '{protocol.name}' conflicts with bundled stdlib"
                )


class FrontendResolver:
    def __init__(self) -> None:
        self._source_resolver = SourceResolver()
        self._library_resolver = LibraryResolver()
        self._namespace_assembler = NamespaceAssembler()

    def resolve(self, request: ResolveRequest) -> FrontendBundle:
        parsed_program = self._source_resolver.resolve_local_sources(request)
        return self._build_bundle(parsed_program, request=request)

    def resolve_program(
        self,
        program: Program,
        *,
        include_bundled_stdlib: bool = True,
    ) -> FrontendBundle:
        request = ResolveRequest(
            entry_files=(),
            include_bundled_stdlib=include_bundled_stdlib,
        )
        return self._build_bundle(program, request=request)

    def _build_bundle(self, parsed_program: Program, *, request: ResolveRequest) -> FrontendBundle:
        bundled_protocols = (
            self._library_resolver.load_bundled_stdlib() if request.include_bundled_stdlib else ()
        )
        external_registry = self._namespace_assembler.build_external_protocol_registry(
            bundled_protocols=bundled_protocols,
        )
        self._namespace_assembler.ensure_no_external_conflicts(
            parsed_program,
            external_protocol_registry=external_registry,
        )
        prepared_program = expand_component_calls(
            parsed_program,
            external_protocols=external_registry,
        )
        return FrontendBundle(
            entry_sources=request.entry_files,
            parsed_program=parsed_program,
            prepared_program=prepared_program,
            external_protocol_registry=external_registry,
        )


def resolve_files(
    entry_files: Iterable[str | Path],
    *,
    include_bundled_stdlib: bool = True,
    library_roots: Iterable[str | Path] = (),
) -> FrontendBundle:
    request = ResolveRequest(
        entry_files=tuple(Path(path).expanduser().resolve() for path in entry_files),
        include_bundled_stdlib=include_bundled_stdlib,
        library_roots=tuple(Path(root).expanduser().resolve() for root in library_roots),
    )
    return FrontendResolver().resolve(request)


def resolve_program(
    program: Program,
    *,
    include_bundled_stdlib: bool = True,
) -> FrontendBundle:
    return FrontendResolver().resolve_program(
        program,
        include_bundled_stdlib=include_bundled_stdlib,
    )
