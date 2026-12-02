---
name: pyjev
description: Inspect, validate, compile, and safely execute named pyjev decision contracts.
---

# pyjev agent workflow

Use `typesafe-sdk` directly for isolated or low-level System One requests that do not need pyjev's contract, recipe, policy, or automation layers.

Prefer pyjev when:

- the decision has a stable project-level name;
- it must be inspected or validated without execution;
- Python and shell/CI should share the same decision;
- a pyjev recipe encodes the desired semantics;
- explicit local policy and review states are important.

Do not reimplement SDK transport, retry, authentication, asset, or API-error behavior in pyjev. The official SDK owns those boundaries.
Use this skill when a project contains `.pyjev.toml` or asks an agent to use
pyjev. Prefer the named-decision contract over re-spelling stable criteria in a
prompt or one-off command.

## Inspect before execution

Run these commands from the project directory:

```bash
pyjev decision list --json
pyjev decision show DECISION --json
pyjev decision validate
pyjev decision compile DECISION --state '...'
```

Validation and compilation are offline. They do not need credentials and do not
contact the Jev API. Inspect the compiled request, schema marker, and
specification fingerprint before executing a decision.

## Provider and capability checks

Schema 1 and the legacy `Jev` API retain their TypeSafe defaults. For schema 2 or a provider change, inspect profiles and select the provider explicitly:

```bash
pyjev provider list --json
pyjev provider show typesafe --json
pyjev provider show liquid --json
```

Use only capabilities displayed for the selected adapter. A configured endpoint does not imply support for every primitive, image, bundle, or model listing operation. Schema 2 may select a decision-level provider or configured default; an explicit call provider overrides the engine provider and configured binding. Provider selection is never inferred from which credentials happen to exist. Pass `--provider` when intentionally overriding a binding or selecting a provider for a direct primitive or evaluation. PyJev never switches providers after an error. `models --provider` is available only when that adapter advertises model listing.

## Execute deliberately

Execute only after validation and offline compilation succeed:

```bash
echo '...' | pyjev decide DECISION --provider typesafe --json
```

Use `--config` when the declaration is not found by normal discovery. Preserve
the full JSON result when uncertainty, probabilities, usage, model, or request
ID matters. Do not flatten a result to `--value` unless downstream automation
is safe to consume a scalar.

For Choice and Score, use an explicit application threshold when automation
needs a confidence policy:

```bash
pyjev decide DECISION --min-confidence 0.85 --value
```

A valid result below the threshold exits `3` and emits no actionable value on
stdout. Treat that as a human-review path, not as an API or authentication
failure.

## Keep deterministic logic in code

Use normal Python for exact rules, legal-action filtering, permissions, and
other deterministic constraints. Use a named Jev decision for a stable
judgment contract. If criteria are dynamic, build them with `Jev` or
`AsyncJev` after deterministic filtering. Never treat a decision or proposal as authorization: caller code owns review rules, permissions, and handler side effects.

## Evaluate named contracts

For labeled named-decision tests, create UTF-8 JSONL data with one `id`, `state`, and `expected` value per line:

```json
{
  "id": "ticket-1",
  "state": "A customer was charged twice.",
  "expected": "billing"
}
```

Validate a dataset locally without credentials or a client:

```python
from pyjev.decisions import load_decision
from pyjev.evaluation import load_dataset

decision = load_decision("route")
dataset = load_dataset("tests/route.jsonl", decision)
```

`pyjev decision test ROUTE --dataset tests/route.jsonl --provider typesafe --max-failed-cases 0 --json` executes the selected provider. Protect the dataset because its state is sent to that provider. Add measured accuracy or error-rate assertions only when the labeled sample justifies them. Exit code `4` means an evaluation quality assertion failed, not a transport failure.

Use `decision diff BASELINE CANDIDATE` for a provider-free comparison of saved baselines. `decision check ROUTE --dataset ... --baseline ... --provider ...` performs a live evaluation and compares it with an approved baseline. Calibration and benchmarking also make provider requests; verify the resolved binding or provide every provider/model binding explicitly, and protect credentials. Evaluation reports omit state and raw payloads by default, but baselines retain case IDs, expected values, and predictions. Review artifacts before sharing them.

## Baselines, records, replay, and re-evaluation

Use `decision test`, `decision baseline`, and `decision check` to establish and compare labeled behavior. These commands make provider requests; select the provider deliberately and protect credentials. Baseline creation does not replace an existing file without `--force`.

`decide --record PATH` appends JSONL history. State and raw provider data are omitted by default; `--record-state` and `--record-raw` require `--record` and should be used only for a documented need. Credentials are redacted even with opt-ins.

```bash
pyjev decide DECISION --provider typesafe --record .pyjev/records/decision.jsonl --record-state
pyjev decision replay .pyjev/records/decision.jsonl --config .pyjev.toml --policy production --json
pyjev decision reevaluate .pyjev/records/decision.jsonl --config .pyjev.toml \
  --provider typesafe --out .pyjev/records/reevaluated.jsonl --json
```

Replay reconstructs the recorded typed result and applies a configured or explicit local named policy without credentials or provider calls. Re-evaluation is a new live request. It requires explicitly recorded state, validates it against the current contract before provider construction, uses the recorded provider unless overridden, and appends to a separate `--out` file without changing the source log. The report compares results and policy outcomes; caller code still owns authorization and all side effects.

## Choosing a semantic recipe

- Stable reusable contract: use `.pyjev.toml`; inspect, validate, and compile offline first.
- Candidate ranking with a meaningful no-match result: use `pyjev.recipes.find` (Choice plus separate Noul applicability).
- Literal extraction: use deterministic regex/custom candidate discovery and `pyjev.recipes.extract`; Jev can select only an actual source literal or `none`.
- Check supplied claims against supplied evidence: use `pyjev.recipes.verify`; `unsupported` is not `contradicted`, and evidence is never fetched automatically.
- Fixed taxonomy: use `pyjev.recipes.classify`; multi-label mode uses independent Nouls and an explicit unclear band.
- Entity linkage: use `pyjev.recipes.match` for categorical `same` / `unclear` / `different` results.
- Independent candidate scoring: use `pyjev.recipes.rerank`, not `find`, when zero, one, or many candidates may qualify.
- `pyjev.recipes.screen` is advisory only; a `pass` result does not make untrusted content safe.
- Many independent inputs: use `pyjev.amap` with explicit bounded concurrency and inspect ordered row results/errors.
- Routing recipes return a typed proposal only. Application code owns handlers, thresholds, and side effects.

Before recipe execution, inspect its `build_*` plan for exact request state, IDs, candidate/source limits, and caller policy. Do not send sensitive content without review. Keep the full typed result when a human may need confidence, probabilities, usage, model, request ID, or raw evidence.

`--pluck PATH` selects a field from the structured result, but it is mutually exclusive with `--json` and `--value`. It is unavailable when a confidence gate fails; never use it to expose a rejected actionable value. Use the exit code or the gate JSON envelope for review.

## Credential safety

Do not place keys in `.pyjev.toml`, prompts, skill files, command arguments, or logs.
Prefer `TYPESAFE_API_KEY` for TypeSafe and `LIQUID_API_KEY` for Liquid automation, with the corresponding explicit provider selection. Use hidden `pyjev auth set` input for local setup. Run `pyjev auth test --provider typesafe --json` or `pyjev auth test --provider liquid --model "$LIQUID_MODEL" --json` to verify; each makes a real request and reports safe metadata only.

## Failure handling

- Exit `2`: fix usage or local validation before retrying.
- Exit `1`: inspect safe runtime, credential, API, network, or I/O diagnostics.
- Exit `3`: route the valid but below-policy result to review.
- Exit `4`: an evaluation quality assertion failed; inspect the metrics or regression report rather than retrying as a transport error.

These are pyjev-specific codes and must not be assumed to match another `jev`
CLI. Never retry a low-confidence result as if it were a transport error.

## Experimental image inputs

## Structured question content

Prefer objects and arrays when named fields, relationships, or an existing schema make the question clearer. Keep content structured in Python and named schema-1 contracts; do not serialize objects into prompt strings. pyjev uses the official SDK `Content` and `JSONContent` aliases. The SDK validates primitive schemas and owns serialization and transport. See `docs/structured-content.md` for supported fields and examples.

## Experimental image inputs and Box

Use the official SDK `Image` through pyjev's Python API with explicit `Jev(images=True)` or `AsyncJev(images=True)`. Box returns one set of coordinates and has no not-found outcome. Pair Box with a Noul in the same bundle when target presence matters, and choose thresholds in caller policy. Keep the Box result and confidence visible for review; do not invent a universal threshold.

Named Box contracts can be inspected and compiled offline. The CLI does not upload images or execute live Box requests. Do not add image/base64 serialization or implement multipart transport. Let `typesafe-sdk` own question models, assets, serialization, and transport, and follow the project's policy for image content.
