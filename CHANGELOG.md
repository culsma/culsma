# Changelog

## 1.0.13rc1 — Local candidate

### Changed

- The top-level CLI help now focuses on running programs. Existing
  `culsma replay` scripts and `culsma replay --help` continue to work.

### Fixed

- Check constraint applicability against the Reference before evaluating
  device-specific support in the host or driver.
- Saved execution contexts preserve the identity of language enum values,
  including registered extensions. A suspended step can resume with its
  original typed parameters.
- The runtime now leaves a step waiting when a driver reports that its
  command is queued, accepted, running, timed out or unconfirmed. It records
  the evidence without committing the step's effects or starting dependent
  steps. Replaying those events preserves the waiting state.
- Command previews use isolated state. A preview cannot mark work as
  completed in a subsequent execution.

### Added

- `culsma.driver.interface` exposes typed execution outcomes, driver errors
  and prepared steps. Existing synchronous adapters can still return
  `DriverResult(ok, code, payload)` without an explicit status.
- Hosts can save a pending language execution and resume it with a matching
  receipt. The checkpoint preserves the pending effects and control flow
  so confirmed steps need not run again.

### Removed

- Retired the example `HumanDriver` and `RobotDriver` adapters and the
  `culsma.driver.framework` projection package. Step adapters can implement
  `Driver` or `PreparedStepDriver` from `culsma.driver.interface`. The built-in
  `StubDriver` remains available for language simulation. The Opentrons
  plugin still supplies the standalone `--driver opentrons-simulator` entry.

## 1.0.12 — 2026-12-12

### Added

- In-place `sep` and `frac` now accept explicit container groups. Each
  container has its own output portions. If any member fails validation,
  the whole group keeps its previous material state.
- Filtration programs accept `MembraneType` values for container surfaces,
  filter membranes and gel matrices. The runtime validates the drive and
  membrane combination and applies the corresponding allocation rules.
- Separation fractions can use bound parameters and arithmetic expressions
  such as `x` and `1 - x`.

### Changed

- Protocol calls validate inputs before entering the body when the parameter
  requirements are known at entry. Conditional uses are checked when reached.
  Protocol authors do not need to add type annotations.
- File dependencies use `include "Module.culs";`. Relative paths resolve
  beside the source file first, then in the directories supplied with
  `--library-root`, in order. Absolute paths resolve directly.

### Fixed

- Static indices support addition, subtraction, multiplication and division
  with loop variables and named values. Expressions such as `i - 1` work
  when the result is a valid index. Negative, fractional, undefined and
  out-of-range indices still fail validation.
- Source partition selection now rejects a whole plate or group before
  execution. Select an individual well or container for each partition.
- Material with unknown mass follows the same state transitions as material
  with known mass. Separation and transfer preserve its origin shares without
  assigning an absolute quantity.
- Separation now evaluates binding for each output independently. A component
  released from its beads can return to the free state automatically, while
  components that remain bound keep their associations.
- Invalidating a separation clears stale material states derived from it.
  Cell-count transfers from a pellet now use the proportional quantity model.
- Replacement, separation and collection preserve input lots and transferred
  composition. Stock reconciliation records no consumption for replacement alone.

### Compatibility

- Custom Material Scientific Model providers must support contract `2.0`
  to handle requests that allow unknown mass. Providers that support only
  `1.0` remain ineligible for those requests. Bound material still requires
  a valid association target even when its mass is unknown.

## 1.0.11 — 2026-11-22

### Added

- Density-gradient fractionation accepts optional centrifugal `drive` in `g`
  or `rpm`, preserved alongside ENV temperature and duration through execution.
  Centrifugal programs share finite positive setting validation, including
  bound values. Omitted drive retains existing fractionation behavior.

- Environment scopes support typed gas and liquid media. Liquid media accept
  contents maps keyed by declared content references, with explicit component
  volumes or percentages on a declared composition basis. Ordinary atmosphere
  remains the default. Media describe execution requirements without inferring
  material uptake, reactions, or inventory consumption.
- Fractionation accepts optional `component_fates` with an ordered ratio list
  per source content identity. Scoped, standalone and returned-group forms
  preserve the declared composition through collection. Unmentioned content
  retains equal allocation; no automatic fractionation prediction or absolute
  allocation quantities are introduced.

- External drivers support whole-program execution lifecycle hooks, preserving
  structured failure diagnostics through the CLI.
- The public benchmark package includes PBMC stimulation and staining, a complete
  Opentrons Flex software automation workflow, and eight reproducible comparison
  cases for Culsma, LabOP and BPL. One command prepares isolated environments and
  reproduces workflow evaluations across versions, automation, and comparisons.

### Fixed

- Grouped magnetic separation applies shared exposure as one atomic material
  step, preserving group identity and component accounting.
- Source-step coverage counting honors explicit gap annotations. Module 01
  explicitly declares dropwise delivery supported by Culsma 1.0.7; historical
  evaluations use the corrected counting rule.
- Input-lot accounting follows the actual components transferred from separated
  fractions, including partial collection, instead of applying the original
  container's bulk mixture proportions to the collected volume.

## 1.0.10 — 2026-11-09

### Fixed

- Protocol returns recursively project container references inside records and
  lists, preserving nested values instead of exporting the composite as `null`.
- Event replay preserves skip reasons so control-flow skips still satisfy
  downstream dependencies on continuation. Restored material snapshots are
  independent copies of the saved events.
- Runs with unresolved in-flight steps are no longer reported as successful.
  Continuing such a state does not automatically repeat the unresolved action.

### Added

- Scoped separation and fractionation use `with sep(...) { ... }`
  and `with frac(...) { ... }`. Entry runs once; the block can
  access the sample's indexed contents under the enclosing ENV requirements. Existing
  statement/assignment forms and legacy indexed contents access remain valid,
  including disruption's `contents[0]`. Environment timing remains independent
  of the separation or fractionation context.

- Magnetic separation preserves explicitly declared binding and release
  transitions for solution solutes. Solute mass and carrier volume remain
  independent; bead-associated mixtures do not expose a homogeneous
  concentration. Unknown dissolved protein products preserve their carrier
  volume without inventing mass. Benchmark 05 includes an explicit stock-
  concentration workflow simulation variant.

- Environment scopes accept `o2` alongside existing `co2/rh`. Percent, scalar
  temperature and duration values receive physical-bound checks, repeated after
  runtime binding. Public execution gates preserve every declared condition,
  normalize `rh` to `humidity`, and accept legacy serialized `rh` without adding
  defaults. Invalid values that previously escaped range checking now fail.

- Concentration expressions support concentration × volume and mass ÷
  concentration with unit conversion. An exact `materials.get(...)` selection
  exposes current `.concentration` as a read-only quantity; scalar bindings
  capture the read value for subsequent calculations and volume transfers.

- Optional mass/volume `concentration` on initial content loads derives solute
  mass from declared solution volume. Whole and volume transfers conserve each
  solute through mixing and dilution; result data exposes current concentration.
  Unsupported solid/unknown/associated mixtures fail atomically. Magnetic
  separation supports the explicit binding/release path described above;
  other separation, fractionation, mass transfers and material replacement
  remain unsupported for these homogeneous solutions. A dedicated accounting
  benchmark covers protein, RNA, small molecules and event replay.

- Added `print(expression);` to display the current value immediately on the
  console during execution, without a driver call or material change. Printed
  values are separate from protocol returns and saved run results. Shared value
  contracts and registered adapters support program/schedule configurations,
  container target views, exact material selection and read-only predicates.

## 1.0.9 — 2026-10-19

### Added

- Added `AgitationMode.TAP` for container tapping with independent handling
  requirements. Whole-plate tapping preserves a first-class carrier reference,
  dispatches once, and invalidates indexed contents organization in its allocated
  wells without moving material between them. Tapping does not infer duration,
  rate or count parameters.
- Added optional `culsma run --driver` and `--driver-config` selection for
  installed whole-program executors. The CLI submits the complete invocation
  through a vendor-neutral request; its default standalone path is preserved.

### Changed

- Plate carrier identity no longer requires eagerly bound geometry or labels.
  Aliases, protocol arguments and returned plate values preserve that identity.
  Existing source, old serialized plans and environment/readout/non-TAP descriptor payloads
  remain supported. New carrier-assignment plans require a carrier-aware runtime.
  Inline unallocated TAP targets and whole-carrier effects on incomplete
  legacy well membership fail before dispatch or mutation.

- Multi-target material mutations preserve an ordered group through compilation
  and planning. Runtime retains scalar member semantics and supports optional
  prepared-group driver handoff. Plan and event consumers must recognize group
  nodes; this does not introduce physical parallelism or whole-group rollback.

- Non-fractionating centrifugation is authored as `agit(mode=CENTRIFUGE,
  drive=..., duration=...)`. It preserves the same
  container without creating separation parts, so later whole-container
  material declarations remain valid.
- `<<` source lists may mix whole-source and quantified transfers; items run in
  source order within one mutation step, with no material-state commit if an item fails.
- Tail `return` statements now declare named protocol outputs without a
  `returns (...)` header. The header remains valid for 1.x compatibility and
  emits `SEM_RETURNS_HEADER_DEPRECATED` with a migration hint; it is planned for
  removal in the next major version.

## 1.0.8 — 2026-10-08

### Constraint integration
- Allow gentle, aseptic, cross-contamination control, cold-chain, dark-protected,
  and controlled-atmosphere requirements on mechanical agitation.
- Centralize constraint applicability and thermal checks. Validate explicit bound
  cold-chain temperatures before execution, including Kelvin values, and enforce
  customized-requirement exclusivity across nested scopes. Previously unchecked
  conflicting programs or replay plans now fail before the affected action.

### Added

- Added explicit `ShakeMotion.LINEAR`, `ORBITAL`, `ROCK`, and `ROTATION`
  trajectories for `AgitationMode.SHAKE`, with shared source and runtime
  parameter validation. Linear and rocking rates use `Hz` or `cycle/min`;
  orbital and rotation rates use `rpm`. Unspecified shake motion and existing
  rotation forms remain compatible.

- Added `AgitationMode.ROTATION` for continuous sample rotation, requiring a finite
  positive action duration and allowing an optional positive rotation rate. Cycles
  are rejected; existing agitation modes remain unchanged. Older runtimes do not
  recognize this new enum member.

- Typed filtration drives and local data-reference kinds, with separate Python
  extension bases, scoped registration and source-to-runtime validation. Standard
  and historical text inputs remain compatible. Data-kind extension identity
  survives plan replay and result persistence without defining measurement behavior.

- Typed observation units, execution requirements, and content role/state/bead
  metadata, with separate Python extension bases and scoped stable identities.
  Legacy spellings remain supported; metadata extensions add no material
  behavior, and requirement extensions need explicit driver support.

### Changed

- Language contracts now follow flat syntax modules: content, stream, constraints,
  data, and fractionation. Unused development-time import forwarding modules
  have been removed. Common retains shared content classification and technical
  enum/name services; application assembly lives in `culsma.enum_services`.
  Standalone extension hosts import that entry point or inject a naming service
  before activation. Chromatography types are imported from `culsma.domains.fractionation`
  and content attribute types from `culsma.domains.content`;
  stored identities remain supported.

### Fixed

- Compact CLI observation output resolves the declared label of the actual
  subject container, including protocol returns and grouped observations;
  unlabeled subjects retain their internal-name fallback.

- Configuration record fields preserve text, quantities, units, enums and nested
  separation fates across aliases and nested/imported protocol calls. Semantic
  checks, type checks, plan lowering and runtime share record projection;
  missing fields and non-record bases receive precise semantic diagnostics.
  Text quantities remain text and operation unit/dimension checks remain active.
  Schedule boundaries and material replacement quantities use the same resolver;
  centrifuge drives accept quantity arithmetic, and record-based cell loads
  retain container finalization. Compile and plan scheduling share the common
  time-unit table.

- Fixed false non-group errors when indexing group parameters in reusable
  protocols and imported wrappers.

- Enum registration rejects inheritance across unrelated parameter families,
  including mixed chromatography axes and orders. Open enum types cannot use
  closed class-name payloads to bypass their scoped identity/version checks.

- Extension activation and frontend lookup share one source type namespace,
  including every separation output family. Conflicting names fail before
  activation; scoped registries restore together after errors and nested use.
  Domain registries depend on an injected naming protocol; the composition
  root supplies its implementation, also used by frontend resolution.

- Content metadata retains enum identity through aliases, protocol arguments,
  conditional bindings and serialized execution plans.

## 1.0.7 — 2026-09-21

### Added

- Explicit content and container enums retain their identity through aliases,
  protocol calls and control flow. Validation checks enum families and
  kind/type pairs while preserving support for legacy text inputs.
- Author-declared, selector-keyed material replacement with one or more products.
- Explicit surface spreading, dropwise delivery, scoped sealed holds, and tube flicking.
- The CLI reports materials, resources and returned values. Use `--results PATH`
  to save these results as JSON.
- A source-linked benchmark includes seven modules, one composite and four
  independently checked manuscript examples.

### Fixed

- Declarations inside a repeat block remain available to later statements
  in the same iteration.
- Nested content constructors reject unknown or duplicate arguments.
- Qualified imported protocol calls can be used in `let` and `return`
  expressions. Their returned groups remain indexable, and caller-owned
  containers retain identity through nested imported protocol calls.

## 1.0.6 — 2026-09-07

### Added

- `centrifugal_filtration_program(...)` with centrifugal `drive` in `g` or
  `rpm`, required `membrane`, optional `duration`, and filtrate/retentate
  outputs distinct from centrifugal sedimentation.
- Independent cellular quantities in `cells`, with count-aware construction,
  transfer, separation, conservation, inventory accounting, and reports.
- Explicit `component_fates` for per-content allocation and a normalized
  component ledger from which aggregate volume and mass are projected.
- A pluggable Scientific Model resolver with versioned capabilities,
  provider provenance, validated proposals, explicit unresolved results, and
  a built-in Material Rulebook provider.
- Typed `sep.transitions` declarations using `transition(...)`, program-owned
  output enums, `MaterialRelation` members, and component-entry associations.
- Live-material selection by ordered `materials[index]` or exact
  `materials.get(entry_id)`, including static selector aliases.
- Device-independent disruption methods: `mechanical`, `sonication`,
  `shear_homogenization`, `high_pressure_disruption`, and `bead_impact`.
- Typed constant-voltage and constant-current field-program controls, with
  mutually exclusive `voltage` and `current` parameters.

### Fixed

- Plate selectors inherit declared per-well capacity, preserve original well
  identity through group indexing, and reject statically known index overflow.
- Runtime container allocation and material-entry identity remain distinct
  across repeated calls, mixing, movement, and separation.
- Separation derives aggregate quantities from routed component detail,
  avoiding disagreement between the material ledger and container totals.
- Adherent-cell movement, free-phase aspiration, and unrelated relationship
  preservation follow the accepted material-state contracts.
- Assignment and protocol string arguments are treated as data at validation.
- Inventory reconciliation compares external stock after execution without
  creating material or changing runtime results.
- Onboarding and separation documentation now use explicit entry execution,
  authored filtration fate, and current scientific-model diagnostics.

### Compatibility and Migration

- The built-in Material Rulebook no longer guesses a 50/50 split when it lacks
  the facts needed to resolve an allocation. Supply an applicable provider
  decision or explicit `component_fates`; unresolved operations fail before
  material-state commit.
- `component_fates` controls quantity allocation; `transitions` controls
  relationship state in an output. Neither bypasses the other's validation.
- Transition declarations use a list of typed `transition(...)` calls with
  namespaced output and relation enum members. Replace bare tokens and
  quoted relation names with the corresponding enum members.
- `materials.get(entry_id)` matches an exact container-local entry ID, with
  no content-code, label, or prefix fallback. Ordered selectors address live,
  positive-quantity entries.
- Free count-only cellular constructors can materialize an auditable implicit
  carrier from configured concentration. Adherent material does not gain an
  implicit carrier, and direct count aliquots require a homogeneous suspension.
- `field_program(field=...)` remains a compatibility alias for `voltage` and
  emits `SEM_FIELD_PROGRAM_FIELD_ALIAS`; it accepts voltage units only.
- Existing `sep`, `frac`, source-local `partition`, and optional
  `inventory_check` entry points remain available.

## Culsma v1.0.5

### Scope

This release makes entry-source scripts the explicit execution boundary,
strengthens runtime report material accounting, and includes focused compiler
and grouped-sample fixes while retaining the 1.0.5 compatibility adapter for
legacy single-protocol entry sources.

It includes:

- top-level entry-source statements as the executable script, with include and
  import dependencies contributing definitions without executing their scripts
- independent CLI batch runs for repeated input files
- a hard `ENTRY_NO_ENTRYPOINT` failure when an entry source has neither script
  statements nor an eligible legacy single-protocol entry
- repeat-body-local iterator validation so sibling repeats may reuse names
- grouped-sample agitation effects for explicit and let-bound sample groups
- structured runtime report models and complete input-lot material accounting
  across external inventory, protocol-created inputs, and material movements
- complete, untruncated reagent-consumption output that excludes generated
  intermediate material from input consumption
- runtime rejection of quantity changes without an auditable material-movement
  contract

### Compatibility

- Existing accepted single-protocol entry files continue to run through the
  isolated 1.0.5 compatibility adapter and emit a deprecation diagnostic.
- Protocol return values remain separate from the generated execution report.
- Existing report serialization fields are preserved for this patch release.

## Culsma v1.0.4

### Scope

This release extends the public execution kernel with durable container
contents-state tracking, indexed contents-state reads, field-retention
preservation, and updated `with env(...)` / `hold(...)` authoring semantics.

It includes:

- durable container contents-state records for standalone `sep(...)` and
  `frac(...)`
- indexed contents-state reads in mutation sources using
  `container.contents[i]`
- stale/mixed contents-state handling for ordinary mutation and agitation
- source-local `source.partition(program)[i]` compatibility preservation
- a narrowed magnetic `field_retention` preservation hook for compatible
  operations under matching field context
- material runtime module split into smaller services for arguments,
  conservation, contents state, ledger, mutation, refs, results, separation,
  and units
- material architecture documentation for the contents-state manager boundary
- direct `hold(...)` target markers may appear anywhere in the immediate
  `with env(...)` body
- active scalar thermal environment blocks may omit `duration` when they contain
  executable work
- pure scalar thermal holds still require explicit `duration`
- release workflow cleanup so normal public GitHub Releases remain manual
  after PyPI publication

### Compatibility

- Existing named `sep(...)` / `frac(...)` group behavior remains compatible.
- Existing `source.partition(program)[i]` remains a transfer-local selector and
  is not redefined as a prior-state reader.
- `container.contents[i]` is valid only where a current indexed contents state
  exists and remains valid.
- Existing direct `hold(...)` uses remain valid. `hold(...)` remains invalid
  outside a direct `with env(...)` body or inside nested `if`, `repeat`, or
  `with constraint` blocks.
- `with env(thermal = ..., duration = ...) { action; hold(target); }` is valid;
  the duration is the author-provided environment window for the executable
  body and declared target.

## Culsma v1.0.3

### Scope

This release extends the current public execution kernel with container target
views, source-local partition selectors, formal-parameter handling fixes, and
return projection fixes.

It includes:

- container structure target views for thermal holds, including
  `container.structure.top`, `container.structure.bottom`, and
  `container.structure.sidewall`
- source-local partition selectors in mutation sources, using
  `source.partition(program)[0]` and `source.partition(program)[1]`
- sep-family program ownership for partition selectors without replacing
  named/indexed `sep(...)` groups
- static-control support for formal protocol parameters
- canonical duration units and compatibility aliases for day-scale durations
- program registry alignment with the reference readout surface
- return projection fixes for container groups and selector-derived well groups
- a tag-driven release workflow for normal `v*` releases
- removal of bundled example files from the public code package; CLI smoke
  checks now generate protocol source during validation

### Compatibility

- Existing `hold(...)` uses remain valid. The recommended current spelling is
  `hold(target)` without the legacy `sample = ...` parameter name.
- Container structure facets are target views for environment/thermal exposure;
  they are not material contents and cannot be used as mutation targets or
  readout samples.
- `source.partition(program)[i]` is valid only inside mutation source items and
  currently supports static indices `0` and `1`.
- `sep(...)` remains the construct for materializing named or indexed separated
  groups. Source-local partition selectors consume a separation result from a
  source expression without creating a group binding.

### Notes

- Requires Python 3.11+
- Runtime dependency: `lark>=1.1.0`
- This is a patch release. It keeps legacy accepted syntax while updating the
  recommended public authoring surface.

## Culsma v1.0.2

### Scope

This release aligns content taxonomy semantics, source authoring examples, and
material partition diagnostics for the current public Culsma execution kernel.

It includes:

- canonical content taxonomy normalization for `kind` and `type`
- compatibility warnings for legacy content sugar and deprecated taxonomy values
- source-level `attrs = { ... }` record literal support for content metadata
- runtime preservation of canonical and original content classification fields
- updated material partition classes and conservative fallback diagnostics
- frontend conformance tests covering current source syntax end to end
- a representative flow-cytometry protocol example using current source syntax
- public documentation updates for content taxonomy, attrs, examples,
  diagnostics, artifacts, replay, and navigation

### Compatibility

- Legacy content forms such as `blood(...)`, `reagent(...)`, `buffer(...)`, and
  old taxonomy tokens are still accepted in compatibility mode.
- Compatibility normalization emits warnings instead of failing the run.
- Current examples use `content(kind = ..., type = ..., attrs = { ... })`.
- The repository example path changed to
  `examples/flow_cytometry_protocol.culs`.

### Notes

- Requires Python 3.11+
- Runtime dependency: `lark>=1.1.0`
- This is a patch release. It does not intentionally remove legacy source
  compatibility, but it does update the recommended public authoring surface.

## Culsma v1.0.1

### Scope

This release prepares the first PyPI distribution for the public Culsma
execution-kernel baseline.

It includes:

- explicit Python package license metadata for Apache-2.0
- bundled third-party notice files in package metadata
- PyPI-friendly project URLs and README install instructions
- the public roadmap and paper/citation placeholder links

### Notes

- Requires Python 3.11+
- Runtime dependency: `lark>=1.1.0`
- This is a packaging and public metadata release; no source-language semantic
  change is intended.

## Culsma v1.0.0

### Scope

This is the first formal public release of the current Culsma execution stack.

It includes:

- parser, compile, validate, typecheck, plan, runtime, and driver structure
  aligned to the current architecture
- runtime scheduler and driver framework cleanup
- install and CLI usage updated to the current package layout

### Notes

- Requires Python 3.11+
- Runtime dependency: `lark>=1.1.0`
- Offline wheel installs still require dependency availability for `lark`
