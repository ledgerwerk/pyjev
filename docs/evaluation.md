# Evaluation workflows

PyJev evaluates a named decision against labeled cases. The `decision test`,
`decision check`, `decision calibrate`, and `decision benchmark` commands execute
the explicitly selected provider. They need its credentials and may send dataset
state to that provider. Provider selection never falls back to another profile.

## Define a decision and dataset

For example, declare a Choice decision in `.pyjev.toml`:

```toml
[pyjev]
schema = 1

[decision.ticket-route]
type = "choice"
question = "Which team should handle this support request?"

[decision.ticket-route.options]
billing = "Billing, invoice, payment, or refund issue"
engineering = "Technical problem or product bug"
```

An evaluation dataset is UTF-8 JSON Lines. Each nonblank line is one JSON object
with a unique, nonempty `id`, a `state`, and an `expected` value. For example,
`tests/ticket-route.jsonl`:

```json
{"id":"duplicate-charge","state":"The customer was charged twice.","expected":"billing","tags":["billing"]}
{"id":"checkout-crash","state":"Checkout fails with a server error.","expected":"engineering","tags":["technical"]}
```

The `expected` value depends on the decision:

| Decision | Expected value                                                                                                   |
| -------- | ---------------------------------------------------------------------------------------------------------------- |
| Choice   | The key of one declared option, as a JSON string                                                                 |
| Noul     | A JSON boolean, `true` or `false`                                                                                |
| Score    | A finite number from zero through the last level's zero-based index                                              |
| Box      | An object containing exactly `top`, `bottom`, `left`, and `right`, with normalized coordinates and positive area |
| Bundle   | A nonempty object mapping declared question names to their expected values                                       |

Optional `metadata` must be a JSON object. Optional `tags` is an array of
nonempty strings. A Score case may set a nonnegative `tolerance`; a Box case may
set `min_iou` from zero to one. Unknown fields, duplicate IDs, malformed JSON,
invalid expected values, empty datasets, and invalid asset references are
rejected before provider execution. Asset paths are relative to the dataset file.
Box evaluation requires the explicit `--images` opt-in, and image assets are
sent to the selected provider.

A schema 2 state contract is also checked while loading the dataset. Keep
credentials out of configuration and dataset files. Treat state and referenced
assets as potentially sensitive input.

## Required offline checks

Configuration and compilation checks are local and do not resolve credentials or
contact a provider:

```bash
pyjev decision validate
pyjev decision compile ticket-route --state "A customer was charged twice."
```

There is no dataset-validation CLI command. Use the Python loader to validate a
dataset without constructing an engine or making a request:

```python
from pyjev.decisions import load_decision
from pyjev.evaluation import load_dataset

config = ".pyjev.toml"
decision = load_decision("ticket-route", config)
dataset = load_dataset("tests/ticket-route.jsonl", decision)
print(f"Validated {len(dataset.cases)} cases for {dataset.decision_name}")
```

The regular test suite uses injected or fake providers and is intended to run
without API credentials. The repository test workflow also compiles sources,
runs pytest and Ruff, builds the HTML documentation and package, and checks the
distributions. For the release checks, run `ruff format --check .` as well.

## Run an evaluation

`decision test` makes provider requests and prints metrics and reproducibility
identities. This smoke-test command also makes failed cases a quality assertion:

```bash
pyjev decision test ticket-route \
  --dataset tests/ticket-route.jsonl \
  --provider typesafe \
  --max-failed-cases 0 \
  --json
```

Use `--tag` and `--case` to select cases, `--concurrency` to bound concurrent
requests, and `--fail-fast` to stop scheduling after an error. Add measured
quality thresholds such as `--min-accuracy` or `--max-error-rate` when they are
appropriate for the dataset. Quality assertion failures exit with code `4`;
provider, credential, and runtime failures use code `1`. See [CLI and exit
codes](cli.md).

Reports omit dataset state and raw provider payloads. Per-case values are opt-in
with `--include-cases`; those values, case IDs, and labels may still be sensitive.
Do not publish reports or datasets without reviewing their contents.

## Save and compare baselines

A baseline is a versioned JSON snapshot containing decision and dataset
identities, metrics, usage, and per-case expected and predicted values. It omits
state, raw provider payloads, and credentials. Save one from the Python API after
reviewing the evaluation results:

```python
from pyjev import DecisionEngine
from pyjev.decisions import load_decision
from pyjev.evaluation import evaluate_dataset, load_dataset, save_baseline

config = ".pyjev.toml"
decision = load_decision("ticket-route", config)
dataset = load_dataset("tests/ticket-route.jsonl", decision)
with DecisionEngine(provider="typesafe") as engine:
    report = evaluate_dataset(decision, dataset, engine)
save_baseline("tests/baselines/ticket-route.json", report)
```

This baseline-generation example performs live provider requests. For schema 2
or another provider, configure the engine with the same explicit provider and
model intended for that run. `save_baseline` writes atomically and uses owner-only
permissions where supported. Baselines still contain case IDs, labels, and
predictions, so review them for sensitive data before committing or publishing.

To compare two saved baselines without provider access, use `decision diff`:

```bash
pyjev decision diff \
  tests/baselines/approved.json tests/baselines/candidate.json \
  --fail-on-regression \
  --max-regressions 0 \
  --metric-tolerance accuracy=0.01
```

The diff aligns cases by ID and requires the same decision, dataset identity,
expected values, and case IDs. Provider, model, contract, binding, and policy
identities are reported but can differ. The command can fail on regressions or
metric assertions with exit code `4`; it makes no provider requests.

For a CI check against an approved baseline, `decision check` evaluates the
current provider and compares the result in one command:

```bash
pyjev decision check ticket-route \
  --dataset tests/ticket-route.jsonl \
  --baseline tests/baselines/approved.json \
  --provider typesafe \
  --fail-on-regression \
  --max-regressions 0 \
  --max-failed-cases 0
```

This command is a live evaluation and requires credentials for the selected
provider. Store credentials in the CI secret store and expose them only to a
trusted job. Keep the baseline and dataset aligned; PyJev rejects a different
dataset, case set, decision, or expected values instead of comparing unrelated
runs.

## Calibrate a policy

Calibration evaluates a labeled dataset, then deterministically chooses a
confidence or Noul probability threshold that meets the requested empirical
error target and minimum accepted count. For a Choice decision:

```bash
pyjev decision calibrate ticket-route \
  --dataset tests/ticket-route.jsonl \
  --provider typesafe \
  --kind confidence \
  --target-error-rate 0.10 \
  --min-accepted 30 \
  --policy-output artifacts/ticket-route-policy.json
```

Use a representative dataset with enough eligible cases for the requested
`--min-accepted`. For Noul decisions, use `--kind noul-probability` and optionally
`--comparator at_least` or `at_most`. Calibration reports the threshold table
and observed empirical error. This empirical result is not a statistical
guarantee. Calibration makes provider requests; a failed constraint exits with
code `4`. The policy artifact is written only when requested, and writing it
does not change `.pyjev.toml` or activate the policy. Review and add a policy to
configuration explicitly before using it.

## Benchmarks and CI boundaries

`decision benchmark` accepts repeated `--provider` values or provider/model pairs with repeated `--binding PROVIDER:MODEL` options. Each binding resolves independently. Do not combine `--binding` with the shared `--model` override.

```bash
pyjev decision benchmark ticket-route \
  --dataset tests/ticket-route.jsonl \
  --binding typesafe:jev-latest \
  --binding liquid:your-model-id --markdown
```

When using repeated `--provider` options, one `--model` override applies to every run; otherwise each profile uses its configured defaults. Use `--json` to inspect client-observed end-to-end elapsed time and cases per second for each binding. These are client wall-clock aggregates, not provider-side latency.

Benchmarking is live, can incur provider costs, and never falls back when a selected provider fails. See [provider capabilities](providers.md) before choosing a profile.

Keep required CI credential-free: run the test suite, static checks, offline
configuration and dataset validation, and documentation/package builds without
provider calls. Put live `decision test`, `decision check`, calibration, or
benchmark commands in a separate opt-in or protected workflow that has access
to the required provider secrets. The default tests and documentation build
must not depend on live service availability.
