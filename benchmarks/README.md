# Culsma workflow benchmark

Each workflow pairs a numbered procedure (`source.md`) with a Culsma program
(`protocol.culs`). The [coverage table](#recorded-coverage) compares the
paper's original evaluation in Culsma 1.0.7 with later releases through 1.0.12.

## Reproduce the paper

The paper and its supplementary materials use the
[benchmark package distributed with Culsma 1.0.11](https://github.com/culsma/culsma/tree/v1.0.11/benchmarks).
From the root of a Git checkout or extracted source ZIP, run the following
command with Python 3.10 or later. First-time setup requires network access
and Python's `venv` module.

```sh
python3 benchmarks/replay.py
```

The runner automatically installs the recorded Culsma versions, the public
Opentrons simulator driver and other dependencies in isolated environments.
By default it runs all three sets of checks in software, without operating
laboratory instruments. To run just one set, append the corresponding option.

- `--only benchmark` reproduces the [archived workflow evaluations](#records)
  for 1.0.7, 1.0.9 and 1.0.11.
- `--only automation` runs the five [automation scenarios](automation/README.md).
- `--only comparison` checks all eight [cross-system criteria](#cross-system-comparison).

Each run writes to a new `benchmarks/local-results/paper-replay-<timestamp>/`
directory and prints the path to `summary.json`. The published records stay unchanged.

To download and run the paper's benchmark package from an empty directory,
use Python 3.10 or later and `curl`.

```sh
curl -fsSL https://raw.githubusercontent.com/culsma/culsma/v1.0.11/benchmarks/replay.py | python3 -
```

This command creates `culsma-reproduction/` and stops if that directory
already exists. Both commands use a private installation of uv to obtain
any missing Python versions.

## Recorded coverage

Each cell shows **matched steps / total numbered source steps**. A dash (—)
means the workflow was not evaluated in that version. Each composite counts
only its own steps to avoid counting the steps of its modules twice.

| Workflow | 1.0.7 | 1.0.9 | 1.0.11 | 1.0.12 |
| --- | ---: | ---: | ---: | ---: |
| [Module 01: Cell transfection](modules/01-cell-transfection/source.md) | 13/13 | 13/13 | 13/13 | 13/13 |
| [Module 02: Selective plating and colony isolation](modules/02-selective-plating-candidate-colony-isolation/source.md) | 12/12 | 12/12 | 12/12 | 12/12 |
| [Module 03: Cell lysate preparation](modules/03-cell-lysate-preparation/source.md) | 10/10 | 10/10 | 10/10 | 10/10 |
| [Module 04: Suspension-cell staining](modules/04-suspension-cell-staining/source.md) | 29/29 | 29/29 | 29/29 | 29/29 |
| [Module 05: Magnetic-bead immunoprecipitation](modules/05-magnetic-bead-immunoprecipitation/source.md) | 23/23 | 23/23 | 23/23 | 23/23 |
| [Module 06: Western blot](modules/06-western-blot/source.md) | 32/32 | 32/32 | 32/32 | 32/32 |
| [Module 07: Sandwich ELISA](modules/07-sandwich-elisa/source.md) | 41/42 | 42/42 | 42/42 | 42/42 |
| [Composite 01: Flow-cytometry immunophenotyping](composites/01-flow-cytometry-immunophenotyping/source.md) | 5/5 | 5/5 | 5/5 | 5/5 |
| [Composite 02: Magnetic-bead IP with Western blot](composites/02-magnetic-bead-ip-western-blot/source.md) | 7/7 | 7/7 | 7/7 | 7/7 |
| [Module 08: Qubit 1X dsDNA HS quantification](modules/08-qubit-dsdna-hs/source.md) | — | 13/13 | 13/13 | 13/13 |
| [Module 09: Double-sided SPRI selection](modules/09-double-sided-spri/source.md) | — | 21/21 | 21/21 | 21/21 |
| [Composite 03: Qubit quantification and double-sided SPRI selection](composites/03-qubit-double-sided-spri/source.md) | — | 3/3 | 3/3 | 3/3 |
| [Module 11: PBMC stimulation, staining and flow acquisition](modules/11-pbmc-hia-staining-flow/source.md) | 21/21 | 21/21 | 21/21 | 21/21 |

In 1.0.7, the original seven modules and two composites covered **172/173**
steps. Module 07 gained the missing plate-tapping step in 1.0.9, bringing
coverage to **173/173** in all three subsequent evaluations.

Two sets of results are reported separately from the original nine workflows.

- The Qubit and double-sided SPRI workflows (Modules 08 and 09, Composite 03)
  cover **37/37** steps from 1.0.9 onward.
- Module 11 pairs a [procedure supplied by a neighboring laboratory](modules/11-pbmc-hia-staining-flow/source.md)
  with its [Culsma program](modules/11-pbmc-hia-staining-flow/protocol.culs).
  Its [1.0.7 coverage](evaluations/1.0.7/modules/11-pbmc-hia-staining-flow/coverage.json)
  was **21/21** and remains unchanged across the later versions.

The [counting script](reproduce.py) applies the same rule across versions.
It matches numbered instructions to program statements and excludes steps
marked `COVERAGE GAP` from the matched count. Equal coverage does not imply
identical numerical results or experimental success.

## Cross-system comparison

The [comparison package](comparison/README.md) groups the Culsma, LabOP and
BPL programs and results by criterion (M1–M4 and L1–L4). The paper supplement
defines each criterion. These checks are independent of workflow coverage.

## Evaluate

To rerun one recorded evaluation, use a Git checkout with Python 3.12 and
Lark 1.3.1. Choose a new output directory for each run.

```sh
python benchmarks/evaluate.py --version 1.0.11 --output benchmarks/local-results/check-1.0.11
```

The `--version` option selects one of the [recorded evaluations](#records).
The runner reconstructs the specified runtime from Git and verifies the input
hashes in its manifest. For 1.0.7 it retrieves the program revision that
predates plate tapping in Module 07. Versions 1.0.9 and 1.0.11 share the
programs in `modules/` and `composites/`, including the
[dropwise transfers in Module 01](modules/01-cell-transfection/requirement-review/README.md)
and the plate-tapping step in Module 07.

Maintainers can replace a stored evaluation in `evaluations/<version>/` by
using `--replace` in place of `--output` and its directory.

## Records

The manifests in `evaluations/` identify the runtime and inputs for each
version. The results show whether each program completed, which diagnostics
it produced and whether replaying its events reproduced the final material state.

- **1.0.7:** [manifest](evaluations/1.0.7/manifest.json), [results](evaluations/1.0.7/summary.json).
- **1.0.9:** [manifest](evaluations/1.0.9/manifest.json), [results](evaluations/1.0.9/summary.json).
- **1.0.11:** [manifest](evaluations/1.0.11/manifest.json), [results](evaluations/1.0.11/summary.json).

The paper's examples have separate checks in Culsma 1.0.7.
[The introductory checker](check_introduction_example.py) uses `modules/example-00/`.
[The worked example checker](check_manuscript_examples.py) uses
`modules/example-01/` through `modules/example-04/`. These examples, the
[PCR variants](pcr_alternative/README.md), the
[concentration accounting case](concentration/README.md) and the automation
scenarios are excluded from workflow coverage.
