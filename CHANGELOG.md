# Changelog

## Unreleased

### Fixed

- Protocol calls check inferred, entry-stable numeric and native parameter
  requirements before entering the body. Missing or invalid runtime inputs stop
  dependent actions; pass-through values and conditional uses retain their own
  contracts. No parameter type annotations are required.

- In-place `sep` and `frac` accept explicit container groups across their program
  families, preserving one authored operation and independent per-container
  portions. Scoped calls retain and expire access for every selected member;
  failed batch calculations leave material state unchanged.

- File dependencies use `include "Module.culs";`. Includes search beside their
  source file first, then configured `--library-root` directories in order. Absolute
  paths resolve directly. Installed-library clients supply their directories
  through the same search roots.

## 1.0.12rc1 — 2026-12-02

Internal preview, published as `internal-1.0.12rc1` on GitHub.

### Added

- Filtration uses typed `MembraneType` options for container surfaces, filter
  membranes and gel matrices, with validated drive combinations and material
  routing rules. Authored separation fractions accept bound parameters and
  arithmetic expressions such as `x` and `1-x`.
- Unknown-mass material follows the shared separation, relationship-transition
  and movement rules. Explicit surface binding and subsequent washes preserve
  unknown mass, origin shares and provenance without inventing an absolute yield.

### Fixed

- Static indices evaluate addition, subtraction, multiplication and division,
  including bounded loop indices and named intermediate values. Validation and
  plan lowering agree on the result; negative, fractional, undefined and
  out-of-range indices remain invalid.
- Source partition selection rejects plates and groups before execution;
  select an individual container or well for each partition operation.
- Material replacement, separation and collection preserve actual input-lot
  attribution and transferred composition. Replacement alone records no
  consumption in stock reconciliation.
- Invalidated separation contexts clear stale derived material state. Cell-count
  aliquots can be selected from a separated pellet using the existing proportional
  quantity model rather than being rejected solely because of the pellet relation.

### Compatibility and Runtime

- Material Scientific Model capabilities use contract `2.0`, carrying either
  numeric quantities or unknown mass with conserved origin shares. Custom
  providers must explicitly support this contract; numeric-only `1.0` providers
  are not selected for `2.0` requests. Association targets remain required for
  relationships that need them, including unknown-mass material.
- Material preparation and commit share session-owned entry points. Quantity
  baselines and single-portion projection reduce redundant copies while retaining
  failed-step isolation and independent historical snapshots.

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

- Canonical material enums and validation of material classification.
- Author-declared, selector-keyed material replacement with one or more products.
- Explicit surface spreading, dropwise delivery, scoped sealed holds, and tube flicking.
- Compact CLI results and a source-linked benchmark with seven modules, one
  composite, and four independently checked manuscript examples.

### Fixed

- Qualified imported protocol calls can be used in `let` and `return`
  expressions. Their returned groups remain indexable, and caller-owned
  containers retain identity through nested imported protocol calls.

## 1.0.7rc3 — 2026-09-18

Internal prerelease for explicit execution results, expanded material
replacement, execution requirements, and benchmark coverage.

### Added

- Compact CLI execution results show materials used, resources used, and
  returned values. `--results PATH` writes the same result as JSON.
- `spread` for surface-delivery transfers and `sealed` for environment holds
  are standard execution requirements retained through plan and driver
  projection, including capability checks and explicit human instructions.
  Sandwich ELISA Case 04 marks its five plate-sealed incubations directly.
- Four standalone benchmark modules and versioned source-coverage snapshots,
  with dependency-aware evidence capture.

### Changed

- Author-declared material replacement uses selector-keyed mappings, resolves
  targets atomically against the pre-change state, and supports one-to-many
  products with known or unknown quantities.

## 1.0.7rc2 — 2026-09-16

Internal prerelease for repeat-expansion correctness and benchmark source
correspondence. Published as GitHub prerelease `internal-1.0.7rc2` with wheel
and source archives.

### Added

- A case-local source-step correspondence record for migrated benchmark cases.
  Each numbered source instruction is copied above its implementing code and
  checked for verbatim text, order, and a meaningful adjacent code region.
- A dedicated `Source step S<n>:` annotation prefix and explicit continuation
  syntax distinguish source correspondence from ordinary program comments.

### Fixed

- Repeat expansion preserves declarations within each generated iteration, so
  later statements in the same iteration can resolve their local bindings.
- Benchmark Cases 10 and 11 preserve materials across brief centrifugation and
  gate dependent continuation on precipitation, bead suspension, clarity, and
  equipment checks while retaining source instructions and review decisions.
- Grouped and returned benchmark outputs count as meaningful code regions for
  source-step correspondence.

## 1.0.7rc1 — 2026-09-11

Internal prerelease for content enum validation, execution, and conformance.
Published as GitHub prerelease `internal-1.0.7rc1` with wheel and source archives.

### Added

- A reproducible workflow evaluation snapshot in the source repository, with
  source records, expected results, and a pinned 1.0.6 evaluation environment.
- README links to the official VS Code extension.
- A content reference conformance pilot extracts the owning Markdown sections
  into a derived source snapshot with hashes and requirement-to-test hooks.
  Checks compare canonical pairs, fallbacks, selected legacy conversions and
  diagnostic ownership, plus volume/mass/count calculations and event replay.
  Implementation CI checks the frozen snapshot; an implementation-owned manual
  workflow checks a selected reference revision. Test mappings stay in the
  implementation repository, while the reference defines independent acceptance
  criteria.
  These development artifacts are not runtime dependencies.
- Immutable `ContentClassification` values enforce actual enum families and
  valid kind/type pairs at construction. Semantic checks, cell-count checks,
  and legacy-result promotion share this contract; unknown historical data
  remains preserved without being treated as a validated classification.
- Frontend validation for explicit `ContentKind`, `ContentType`, and
  `ContainerKind` members, including aliases, parameter defaults, lexical
  shadowing, and enum-family checks. Explicit enum pair errors are rejected
  in compatibility mode as well as strict mode. Legacy text inputs remain
  supported through the centralized compatibility adapter.
- Explicit content enums now execute through aliases, protocol defaults,
  entry arguments, assignments, conditionals, and loops. Plans retain enum
  family/member identity in JSON; final classification is checked after
  static binding and again before material writes. The temporary frontend-only
  execution guard has been removed.

### Fixed

- Nested content constructors now reject unknown and duplicate argument names
  through the shared call contract. A misplaced top-level `role` cannot be
  silently discarded, and duplicate kind/type values cannot override validation.
- Semantic diagnostics from repeated expansion of one source occurrence are
  reported once. Equal coordinates in separate files and different bound-value
  messages remain distinct. File-entry tests cover recommended roles, legacy
  metadata preservation, rejected arguments and event replay.
- Plan validation rejects an already-known wrong content enum family even when
  the other classification argument remains deferred.
- Runtime content definition rejects missing, nontext, wrong-family, and
  unsupported classifications before modifying the registry. Invalid explicit
  enum pairs cannot be repaired by legacy fallback. Container enums and surface
  capacity are checked before allocation.
- Runtime local aliases capture their value at declaration. Branch and loop
  assignments no longer leave stale enum values in static content checks, and
  conditional bodies receive type checking.
- Bare `kind` tokens in content and container constructors now receive the
  same vocabulary checks as quoted tokens, including content kind/type
  pairing and the surface-capacity restriction. String bindings, deferred
  kind parameters, and legacy taxonomy normalization remain compatible.

### Changed

- Scientific material classification rules use shared enum members. Snapshot
  and registry string fields, legacy metadata, and unknown-history behavior
  remain compatible.
- Canonical content pair tables and queries now live in the shared contract
  module and retain their old import paths. The tables are read-only; legacy
  alias/fallback selection remains in the compatibility adapter. Classification
  serialization explicitly emits existing string values.
- Moved content enum definitions to `common/content_contracts.py`, retaining
  the same enum classes through the existing `pipeline.content_vocab` imports.
- Centralized legacy content syntax and taxonomy conversion under
  `pipeline/compat`, with separate source and historical-data adapters.
  Canonical vocabulary and validation remain independent of legacy aliases.

## 1.0.6 — 2026-09-07

This release consolidates the 1.0.6 internal prereleases and subsequent
development changes since 1.0.5. The historical prerelease records below
retain their original scope.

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
  namespaced output and relation enum members. Earlier prerelease bare-token
  or string forms must be migrated to this final authoring contract.
- `materials.get(entry_id)` matches an exact container-local entry ID, with
  no content-code, label, or prefix fallback. Ordered selectors address live,
  positive-quantity entries.
- Free count-only cellular constructors can materialize an auditable implicit
  carrier from configured concentration. Adherent material does not gain an
  implicit carrier, and direct count aliquots require a homogeneous suspension.
- `field_program(field=...)` remains a compatibility alias for `voltage` and
  emits `SEM_FIELD_PROGRAM_FIELD_ALIAS`; it accepts voltage units only.
- Existing `sep`, `frac`, source-local `partition`, and optional
  `inventory_check` entry points remain available. Published internal tags and
  assets retain their original contents.

## Internal 1.0.6rc8

### Scope

This internal GitHub prerelease corrects and generalizes the PM #99
author-controlled material relationship transition introduced in rc7. The
state vocabulary remains closed and enum-backed, while the directed transition
graph is open between every author-settable `MaterialRelation` member.

It includes:

- removal of the rc7 `container_surface -> free` relation-pair whitelist
- one authoritative `MaterialRelation` target domain shared by frontend,
  Runtime, and Scientific Model validation
- rejection of quoted free text, unknown identifiers, and the internal
  `unresolved` sentinel at the semantic and runtime contract boundaries
- typed `associated_with = sample.materials[index]` targets for `bead_bound`,
  `membrane_bound`, and `cell_bound` output relationships
- output-container association for other non-`free` target relations and
  deterministic association clearing for `free`
- validation that both a transitioned material and its component-entry
  association target have positive quantity in the selected output
- support for multiple independently indexed material transitions in one
  separation statement
- synchronized PM #99 activity, state, sequence, and class diagrams plus the
  promoted reference-language contract

### Compatibility

- The published `internal-1.0.6rc7` tag and release remain unchanged.
- Existing separation statements without `transitions` continue to use the
  configured Scientific Model provider exactly as before.
- This prerelease adds no separation operation, program, trypsinization model,
  or implicit chemical-state inference.
- `container.materials[index]` remains the zero-based, ordered material selector;
  codes and labels are not selector keys.
- Every author-settable enum relation may transition to every other
  author-settable enum relation, subject to target association and output
  invariants.

### Install

After the GitHub prerelease assets are published:

```bash
python -m pip install https://github.com/culsma/culsma/releases/download/internal-1.0.6rc8/culsma-1.0.6rc8-py3-none-any.whl
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@internal-1.0.6rc8"
```

### Verified

- `python -m pytest -q`
  - result: `1116 passed`
- PM #99 unit and integration selection
  - result: `124 passed`
- transition coverage includes all 9 x 9 author-settable state pairs, five
  container-associated targets, all three component-bound targets, multiple
  transitions in one separation, and the real `bead_bound -> free` elution case
- negative coverage rejects free text, unknown identifiers, `unresolved`,
  invalid association shapes, and zero-quantity subject or association outputs
- all seven Mermaid architecture diagrams render successfully
- source CLI and isolated installed-wheel CLI smoke checks passed
- `python -m build`
  - result: `culsma-1.0.6rc8.tar.gz` and
    `culsma-1.0.6rc8-py3-none-any.whl` built
- `python -m twine check`
  - result: passed for both distributions
- isolated wheel install reports `culsma.__version__ == "1.0.6rc8"`

## Internal 1.0.6rc7

### Scope

This internal GitHub prerelease adds an explicit, author-controlled material
state transition to the existing separation surface. It lets a protocol select
one authoritative material entry by its ordered `source.materials[index]`
position and declare the accepted relationship state of that entry in a named
separation output.

It includes:

- zero-based `container.materials[index]` selectors backed by the authoritative
  ordered component-entry list rather than content codes or labels
- an optional `transitions` tuple on the existing separation statement, with no
  new separation operation or program
- enum-backed relationship targets and typed source/output validation
- exact resolution of the selected source entry, its current relationship, and
  its association target before the transition is accepted
- deterministic projection of an accepted transition into the requested output
  while leaving unrelated material entries under the Scientific Model result
- rejection of invalid indices, duplicate subjects, incompatible preconditions,
  unavailable outputs, and zero-fraction output transitions
- corrected assignment-string validation and corrected identity allocation for
  newly created containers
- synchronized PM #99 architecture diagrams plus unit, integration, runtime,
  validation, planning, material-ledger, and CLI regression coverage

### Compatibility

- The published `internal-1.0.6rc6` tag and release remain unchanged.
- Existing separation statements without `transitions` continue to use the
  configured Scientific Model provider exactly as before.
- This prerelease does not introduce a trypsinization program or another
  built-in separation mode; the new contract is optional author-supplied state.
- Material selectors use list position deliberately, so repeated materials with
  the same code remain independently addressable.
- Unsupported or contradictory declarations fail before runtime material state
  is committed.

### Install

After the GitHub prerelease assets are published:

```bash
python -m pip install https://github.com/culsma/culsma/releases/download/internal-1.0.6rc7/culsma-1.0.6rc7-py3-none-any.whl
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@internal-1.0.6rc7"
```

### Verified

- `python -m pytest -q`
  - result: `1014 passed`
- PM #99 integration cases cover indexed adherent-cell release, multiple
  transitions, duplicate material codes, invalid selectors, and rejected
  preconditions
- all seven Mermaid architecture diagrams render successfully
- source CLI and isolated installed-wheel CLI smoke checks passed
- `python -m build`
  - result: `culsma-1.0.6rc7.tar.gz` and
    `culsma-1.0.6rc7-py3-none-any.whl` built
- `python -m twine check`
  - result: passed for both distributions
- isolated wheel install reports `culsma.__version__ == "1.0.6rc7"`

## Internal 1.0.6rc6

### Scope

This internal GitHub prerelease moves material-state decisions behind the
pluggable Scientific Model boundary while keeping validation and atomic state
commit inside the runtime kernel.

It includes:

- a stable resolver/provider contract with capability, lifecycle, version, and
  provenance validation
- the built-in Material Rulebook provider for classification, separation fate,
  and relationship-state transitions
- one centralized separation application path used by `sep`, `frac`, and the
  compatibility `partition` entry point
- authoritative component-entry identity across repeated mixing, movement,
  separation, and recompression
- typed association targets that distinguish container identity from related
  component-entry identity
- correct release of container-local adherent state on cross-container movement
  and preservation of unaffected material relationships
- operation-level free-phase routing for adherent-cell-surface aspiration:
  every `free` entry follows the aspirated phase while surface-associated cells
  remain in the retained part
- inventory reconciliation as a post-result advisory calculation without
  synthetic top-up or mutation of runtime material state
- synchronized architecture diagrams and regression coverage for provider
  selection, proposal validation, state transitions, entry identity, repeated
  separations, and mixed free-phase aspiration

### Compatibility

- The published `internal-1.0.6rc5` tag and release remain unchanged.
- The built-in Material Rulebook is configured by default, so ordinary runtime
  construction continues to resolve supported material operations without an
  external provider.
- Existing `sep`, `frac`, `partition`, and `inventory_check` language/API
  surfaces remain available in this prerelease.
- External scientific-model providers may replace the built-in provider only
  through the same versioned resolver contract; invalid or incomplete
  proposals are rejected before runtime state mutation.
- Unsupported scientific cases return an explicit unresolved diagnostic rather
  than a guessed split or synthetic material.

### Install

After the GitHub prerelease assets are published:

```bash
python -m pip install https://github.com/culsma/culsma/releases/download/internal-1.0.6rc6/culsma-1.0.6rc6-py3-none-any.whl
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@internal-1.0.6rc6"
```

### Verified

- `python -m pytest -q`
  - result: `976 passed`
- Case 09 mixed adherent-cell aspiration regression
  - result: surface-associated HEK293T retained; free medium, DNA, and PEI
    routed completely to the aspirated phase
- source CLI and isolated installed-wheel CLI smoke checks passed
- `python -m build`
  - result: `culsma-1.0.6rc6.tar.gz` and
    `culsma-1.0.6rc6-py3-none-any.whl` built
- `python -m twine check`
  - result: passed for both distributions
- isolated wheel install reports `culsma.__version__ == "1.0.6rc6"`

## Internal 1.0.6rc5

### Scope

This internal GitHub prerelease makes dimensioned component quantities the
single authoritative material ledger for separation and downstream movement.
Container-level volume and mass are now projections of routed component detail,
not independently partitioned quantities.

It includes:

- one normalized `component_quantities` ledger for count, volume, and mass
- API-boundary conversion of compatibility-only aggregate input into movable,
  provenance-bearing component detail
- rejection of invalid dimensions, units, negative values, and non-finite
  quantity or density values before material calculation
- component-fate routing of native-axis detail followed by aggregate volume and
  mass projection from each output slot
- removal of the independent conservative `50 / 50` aggregate split that could
  disagree with already-routed component detail
- detail-based transfer, capacity, contents-state, suspension, and estimate
  accounting through the same ledger
- preservation of authored `component_fates` and explicit uncertainty warnings
  when a component fate itself still requires conservative `50 / 50` fallback
- synchronized architecture, reference, conformance, and language-guide
  documentation

### Compatibility

- The published `internal-1.0.6rc4` tag and release remain unchanged.
- Aggregate-only compatibility input is accepted at the material-compute API
  boundary and converted to component detail before use.
- When complete component quantity detail exists, stale supplied aggregate
  volume or mass is discarded and reprojected from detail.
- Conservative `50 / 50` component-fate fallback remains available for unknown
  scientific routing and emits `MAT_CONTENT_PARTITION_FALLBACK`; it no longer
  creates an independent aggregate accounting path.

### Install

After the GitHub prerelease assets are published:

```bash
python -m pip install https://github.com/culsma/culsma/releases/download/internal-1.0.6rc5/culsma-1.0.6rc5-py3-none-any.whl
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@internal-1.0.6rc5"
```

### Verified

- `python -m pytest -q`
  - result: `838 passed`
- canonical Case07 source run
  - result: `133/133` steps completed with documented fate/entry warnings
- vendor Case13 source run
  - result: `56/56` steps completed with `0 diagnostics`
- source CLI and isolated installed-wheel CLI smoke checks passed
- `python -m build`
  - result: `culsma-1.0.6rc5.tar.gz` and
    `culsma-1.0.6rc5-py3-none-any.whl` built
- `python -m twine check`
  - result: passed for both distributions
- isolated wheel install reports `culsma.__version__ == "1.0.6rc5"`

## Internal 1.0.6rc4

### Scope

This internal GitHub prerelease completes the cell-count material model started
in rc3 and makes separation fate depend on physical association and the full
operation description rather than quantity units or a program name alone.

It includes:

- constructor finalization after all load items, with explicit carrier
  preference and a recorded default `500 cells/uL` policy for free count-only
  cellular populations
- typed cell-material relationships covering suspension, adherent, pellet, and
  other non-homogeneous states, including concentration provenance and
  transferability
- concentration-resolved count aliquots that move the corresponding carrier
  volume through the ordinary transfer path instead of moving cells with zero
  bulk material
- shared count-transfer behavior for ordinary sources, source-local partition
  selectors, and indexed `container.contents[i]` sources
- atomic diagnostics for invalid suspension concentration, ambiguous cellular
  populations, non-suspension count transfer, implicit-carrier overflow,
  insufficient count, and cross-axis content merge conflicts
- complete separation program descriptors at material-fate resolution,
  association-aware retention/release, native count/volume/mass allocation,
  and inspectable fate provenance
- the optional public `sep(..., component_fates = {...})` override with semantic
  output names, ratio/conservation validation, and runtime source-content checks
- adherent-cell aspiration coverage using standalone `sep(...)` followed by
  `container.contents[0]`, while preserving cell count on the retained surface
- driver-facing pre-resolution fields for physical count-transfer volume and
  synchronized architecture, reference, and user-guide documentation

### Compatibility

- The published `internal-1.0.6rc3` tag and release remain unchanged.
- Existing volume- and mass-only material behavior remains compatible.
- A free count-only cellular constructor may now gain inferred carrier volume
  during finalization and may fail capacity validation if that physical volume
  does not fit.
- Adherent count remains count-only unless explicit liquid is loaded; direct
  count aliquots from adherent, pellet, or other non-homogeneous states are
  rejected.
- `source.partition(program)[i]` remains a compatibility selector and shares
  the same material model, while standalone `sep(...)` plus
  `container.contents[i]` is the preferred reusable contents-state path.
- `component_fates` describes conservative two-output allocation only. Explicit
  recovery loss and predictive scientific models remain outside this release.

### Install

After the GitHub prerelease assets are published:

```bash
python -m pip install https://github.com/culsma/culsma/releases/download/internal-1.0.6rc4/culsma-1.0.6rc4-py3-none-any.whl
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@internal-1.0.6rc4"
```

### Verified

- `python -m pytest -q`
  - result: `830 passed`
- corrected canonical Case08 source run
  - result: `133/133` steps completed with `0 diagnostics`
- source CLI and isolated installed-wheel CLI smoke checks passed
- `python -m build`
  - result: `culsma-1.0.6rc4.tar.gz` and
    `culsma-1.0.6rc4-py3-none-any.whl` built
- `python -m twine check`
  - result: passed for both distributions
- isolated wheel install reports `culsma.__version__ == "1.0.6rc4"`

## Internal 1.0.6rc3

### Scope

This internal GitHub prerelease adds an independent cell-count quantity axis so
cell identity and quantity no longer need to be encoded as carrier-liquid
volume. It also makes count-aware separation bulk mass follow the partitioned
carrier-volume ratio when no explicit component mass is available.

It includes:

- the `count` quantity dimension with `cells` as the initial cellular unit
- constructor loads such as `RPE1:100000cells`, restricted to non-negative
  integer counts on `bio_cellular` content
- per-component `dimension`, `unit`, and `value` records that keep cell count
  independent from carrier volume and container capacity
- proportional cell-count carry-forward for volume/mass transfers plus direct
  count transfers such as `target << [source:25000cells]`
- count preservation through `sep`, `frac`, indexed contents, material
  movements, conservation checks, accounting, reports, CLI output, and public
  protocol returns
- count-aware separation volume derived from volume-bearing components, with
  source bulk mass distributed by the resulting carrier-volume ratio when no
  explicit mass-bearing component quantity is available
- inspectable separation bulk-quantity policy metadata and focused end-to-end
  centrifuge, filtration, fractionation, mixing, and downstream-transfer tests
- material-state and runtime architecture documentation aligned with the new
  quantity axis and bulk-mass fallback

### Compatibility

- Existing volume- and mass-only constructor loads and transfers retain their
  prior behavior.
- Count does not add container volume or consume volume capacity.
- `cells` is intentionally limited to cellular content in this prerelease;
  general piece, particle, copy, amount-of-substance, or scientific-model
  plugin support is not introduced.
- Legacy volume/mass-only separation retains conservative bulk accounting.
- The future injectable scientific-model gateway is tracked separately and is
  not part of this prerelease.

### Install

After the GitHub prerelease assets are published:

```bash
python -m pip install https://github.com/culsma/culsma/releases/download/internal-1.0.6rc3/culsma-1.0.6rc3-py3-none-any.whl
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@internal-1.0.6rc3"
```

### Verified

- `python -m pytest -q`
  - result: `792 passed`
- canonical Case 08 source and strict-inventory CLI runs
  - result: `108/108` steps completed with `0 diagnostics` in both modes
- source CLI and installed-wheel CLI smoke checks passed
- `python -m build`
  - result: `culsma-1.0.6rc3.tar.gz` and
    `culsma-1.0.6rc3-py3-none-any.whl` built
- `python -m twine check`
  - result: passed for both distributions
- isolated wheel install reports `culsma.__version__ == "1.0.6rc3"`

## Internal 1.0.6rc2

### Scope

This internal GitHub prerelease fixes plate-selector well identity and capacity
handling found while validating paper benchmark Case 06.

It includes:

- inheritance of an explicit `plate(..., capacity = Q)` value by every concrete
  well synthesized from that plate's selectors
- static indexing of plate selector-derived container groups, with the indexed
  binding resolving to the original selected well rather than a reconstructed
  container
- early `SEM_INDEX_OUT_OF_RANGE` validation for statically known container
  group cardinality
- focused compiler, plan, validation, and runtime regression coverage for a
  24-well plate receiving 1 mL and for selected clone-well aliases
- synchronized reference and user-guide clarification that plate capacity is
  per well and static group indexing preserves container identity

### Compatibility

- No new constructor or indexing syntax is introduced.
- A plate without an explicit `capacity` retains the existing runtime default
  for synthesized wells; capacity is not inferred from manufacturer-dependent
  plate-format conventions.
- `group[index]` aliases the existing ordered group member. Explicit container
  constructors such as `well(...)` continue to allocate new containers.
- Separation and source-partition behavior is unchanged.

### Install

After the GitHub prerelease assets are published:

```bash
python -m pip install https://github.com/culsma/culsma/releases/download/internal-1.0.6rc2/culsma-1.0.6rc2-py3-none-any.whl
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@internal-1.0.6rc2"
```

### Verified

- `python -m pytest -q`
  - result: `779 passed`
- source CLI and installed-wheel CLI smoke checks passed
- `python -m build`
  - result: `culsma-1.0.6rc2.tar.gz` and
    `culsma-1.0.6rc2-py3-none-any.whl` built
- `python -m twine check`
  - result: passed for both distributions
- isolated wheel install reports `culsma.__version__ == "1.0.6rc2"`

## Internal 1.0.6rc1

### Scope

This internal GitHub prerelease adds first-class centrifugal filtration while
keeping filtration, rather than sedimentation, as the material separation
semantics.

It includes:

- `centrifugal_filtration_program(...)` with required `membrane` and
  centrifugal `drive` fields plus optional action-local `duration`
- `g` and `rpm` validation through the existing centrifugal-setting type
- stable `filtrate` / `retentate` outputs using the filtration material
  partition strategy
- distinct human and robot driver bindings for centrifugal filtration
- validation, typecheck, runtime, material-compute, and driver regression tests
- architecture and material-strategy documentation aligned with the accepted
  reference ratios

### Compatibility

- `filtration_program(...)` remains the general filtration descriptor with a
  named text drive.
- `centrifuge_program(...)` remains a sedimentation-oriented separation with
  `supernatant` / `pellet` outputs.
- Existing separation partition ratios and fallback behavior are unchanged.

### Install

After the GitHub prerelease assets are published:

```bash
python -m pip install https://github.com/culsma/culsma/releases/download/internal-1.0.6rc1/culsma-1.0.6rc1-py3-none-any.whl
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@internal-1.0.6rc1"
```

### Verified

- `python -m pytest -q`
  - result: `775 passed`
- source CLI and installed-wheel CLI smoke checks passed
- `python -m build`
  - result: `culsma-1.0.6rc1.tar.gz` and
    `culsma-1.0.6rc1-py3-none-any.whl` built
- `python -m twine check`
  - result: passed for both distributions
- isolated wheel install reports `culsma.__version__ == "1.0.6rc1"`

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

### Verified

- `python -m pytest -q`
  - Python 3.11: `763 passed`
  - Python 3.12: `763 passed`
  - Python 3.13: `763 passed`
- CLI source and installed-wheel smoke checks passed.
- Wheel and source distribution builds passed `twine check`.

## Culsma v1.0.5rc2

### Scope

This second 1.0.5 prerelease keeps the entry-source release-candidate surface
from `v1.0.5rc1` and adds two focused compiler/runtime fixes found during
canonical protocol verification.

It includes:

- repeat iterator bindings are validated as repeat-body-local names so sibling
  repeat blocks may reuse an iterator name without changing protocol semantics
- `agit(sample = group([...]))` and `agit(sample = let_bound_group)` apply the
  agitation material-state effect independently to each grouped sample
- regression coverage for repeat-binding shadowing boundaries and grouped
  agitation over explicit and let-bound groups

### Verified

- `python -m pytest -q`
  - result: `750 passed`

## Culsma v1.0.5rc1

### Scope

This prerelease separates entry-source script execution from protocol
definitions while preserving a temporary 1.0.5 compatibility adapter for
single entry-source protocol files.

It includes:

- entry-source top-level script statements compiled as a first-class script
  entry
- imported and included dependency files load definitions without executing
  their top-level scripts
- protocol definitions no longer become default run entries by name
- repeated CLI input files now run as independent batch items instead of one
  merged entry program
- isolated 1.0.5 fallback for legacy single entry-source protocol files
- parser, IR, plan, scope, validation, typecheck, runtime, and architecture
  diagram updates for the entry boundary

### Verified

- `python -m pytest -q`
  - result: `744 passed`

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

### Install

PyPI install:

```bash
python -m pip install culsma
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@v1.0.4"
```

### Verified

- `python -m pytest -q`
  - result: `723 passed`
- `python -m build --outdir /private/tmp/culsma-1.0.4-dist`
  - result: `culsma-1.0.4.tar.gz` and
    `culsma-1.0.4-py3-none-any.whl` built
- `python -m twine check /private/tmp/culsma-1.0.4-dist/*`
  - result: passed
- local wheel install check
  - result: installed package reports `culsma.__version__ == "1.0.4"`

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

### Install

PyPI install:

```bash
python -m pip install culsma
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@v1.0.3"
```

### Notes

- Requires Python 3.11+
- Runtime dependency: `lark>=1.1.0`
- This is a patch release. It keeps legacy accepted syntax while updating the
  recommended public authoring surface.

### Verified

- `python -m pytest -q`
  - result: `668 passed`
- `python -m culsma.cli run /private/tmp/cli_smoke.culs`
  - result: `3/3 steps completed, 0 diagnostics`
- `python -m pip wheel . -w /private/tmp/culsma-v1.0.3-dist --no-deps --no-build-isolation`
  - result: `culsma-1.0.3-py3-none-any.whl` built
- `python -m twine check /private/tmp/culsma-v1.0.3-dist/*`
  - result: passed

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

### Install

PyPI install:

```bash
python -m pip install culsma
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@v1.0.2"
```

### Notes

- Requires Python 3.11+
- Runtime dependency: `lark>=1.1.0`
- This is a patch release. It does not intentionally remove legacy source
  compatibility, but it does update the recommended public authoring surface.

### Verified

- `python -m pytest -q`
  - result: `544 passed`
- `python -m culsma.cli run examples/flow_cytometry_protocol.culs`
  - result: `46/46 steps completed, 0 diagnostics`
- `npm --prefix ../culsma-docs run build`
  - result: passed
- `python -m pip wheel . -w /private/tmp/culsma-v1.0.2-dist --no-deps --no-build-isolation`
  - result: `culsma-1.0.2-py3-none-any.whl` built

Not run locally:

- `twine check`
  - reason: `twine` is not installed in the current virtual environment

## Culsma v1.0.1

### Scope

This release prepares the first PyPI distribution for the public Culsma
execution-kernel baseline.

It includes:

- explicit Python package license metadata for Apache-2.0
- bundled third-party notice files in package metadata
- PyPI-friendly project URLs and README install instructions
- the public roadmap and paper/citation placeholder links

### Install

PyPI install:

```bash
python -m pip install culsma
```

Source tag install:

```bash
python -m pip install "culsma @ git+https://github.com/culsma/culsma.git@v1.0.1"
```

### Notes

- Requires Python 3.11+
- Runtime dependency: `lark>=1.1.0`
- This is a packaging and public metadata release; no source-language semantic
  change is intended.

### Verified

- `python -m pytest -q`
  - result: `522 passed`
- `python -m build --sdist --wheel --outdir /tmp/culsma-v1.0.1-dist --no-isolation`
  - result: `culsma-1.0.1.tar.gz` and `culsma-1.0.1-py3-none-any.whl` built
    successfully
- `python -m twine check /tmp/culsma-v1.0.1-dist/*`
  - result: passed

## Culsma v1.0.0

### Scope

This is the first formal public release of the current Culsma execution stack.

It includes:

- parser, compile, validate, typecheck, plan, runtime, and driver structure
  aligned to the current architecture
- runtime scheduler and driver framework cleanup
- install and CLI usage updated to the current package layout

### Install

Source install:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

Wheel install:

```bash
python -m pip install culsma-1.0.0-py3-none-any.whl
```

### Run

```bash
culsma run --input examples/flow_cytometry_protocol.culs --artifacts-dir tmp/run
```

### Verified

Release candidate verification:

- `python -m pytest -q`
  - result: full test suite passed
- `python -m culsma.cli run --input examples/flow_cytometry_protocol.culs`
  - result: CLI smoke test passed and emitted the primary run result JSON
- `python -m pip wheel . -w /tmp/culsma-dist --no-deps --no-build-isolation`
  - result: `culsma-1.0.0-py3-none-any.whl` built successfully

### Notes

- Requires Python 3.11+
- Runtime dependency: `lark>=1.1.0`
- Offline wheel installs still require dependency availability for `lark`
