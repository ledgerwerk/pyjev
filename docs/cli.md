# CLI

The CLI is designed for shell composition and stable automation.

## Input sources

Decision commands accept state from `--state`, `--state-file`, or stdin. `--state` and
`--state-file` are mutually exclusive. Add `--state-json` to decode the selected source
as JSON.

## Output modes

- Default output is compact human-readable output.
- `--json` emits structured metadata.
- `--value` emits only the selected value.

`--json` and `--value` cannot be combined.

`--pluck PATH` selects from the same structured dictionary used by `.to_dict()` (and by `--json`). It is available on `ask`/`noul`, `choice`, `score`, `decide`, and raw `run`; `run` already emits structured JSON and therefore needs no `--json` flag. It supports dotted keys and numeric array indexes, such as `--pluck choice`, `--pluck answers.intent.choice`, or `--pluck results[0].verdict. A missing key, bad index, or malformed path is an error; selectors never silently emit empty output. On commands that expose the flags, `--json`, `--value`, and `--pluck` are mutually exclusive.

A pluck selector cannot bypass an active confidence gate: when `--min-confidence` fails, `--pluck` is unavailable, stdout remains empty, and the command exits 3. For a failed gate, use the existing `--json` gate envelope or consume the exit status instead.

## Commands

Primitive commands are `ask`/`noul`, `choice`, and `score`. Named decisions use `decide`, which can apply a named policy and append a decision record. Management commands include `provider list`, `provider show`, `decision list`, `decision show`, `decision validate`, and `decision compile`. Evaluation and lifecycle commands include `decision test`, `baseline`, `check`, `calibrate`, `benchmark`, `diff`, `replay`, and `reevaluate`. `auth set`, `auth status`, `auth test`, and `auth delete` manage provider-scoped credentials. `run` is the raw mixed-question escape hatch; `models` lists models only for adapters that advertise model listing.

## Decision lifecycle

`decision baseline NAME --dataset PATH --out PATH` performs a live evaluation and writes a new baseline. It refuses to replace an existing baseline unless `--force` is supplied. `decision check` compares a live candidate with an approved baseline; see [Evaluation workflows](evaluation.md) for dataset, baseline, and quality-threshold details.

`decide --policy NAME` applies a named local policy after the provider result. A policy rejection exits `3`; application code owns review, authorization, and side effects.

`decide --record PATH` appends a state-free, raw-free JSONL record by default. `--record-state` and `--record-raw` are explicit privacy opt-ins and require `--record`; credential fields are redacted in all cases. Existing event logs are preserved.

`decision replay RECORDS.jsonl` reconstructs typed results and applies the decision's configured policy, or an explicit `--policy NAME`. It supports `--record-id`, `--json`, and `--markdown`, makes no provider calls, and does not look up credentials. A rejected policy exits `3`.

`decision reevaluate RECORDS.jsonl` sends opted-in recorded state through the current named contract. It resolves the recorded provider unless `--provider` overrides it, accepts `--model` and `--policy`, and performs a new live request. Without `--out`, it only prints a comparison. `--out PATH` appends new records to a separate file; it never replaces the source log. Missing or contract-invalid state is rejected before provider construction. See [Decision records](recording.md) for privacy and Python API details.

Evaluation datasets, testing, calibration, baselines, diffs, and CI checks are covered in [Evaluation workflows](evaluation.md).

## Provider selection

`provider list` and `provider show NAME` display registered profile metadata and verified capabilities without contacting a provider or showing credential values. Use `--json` for machine-readable output. The built-in profiles are `typesafe` and `liquid`; see [Providers and capability limits](providers.md) for their capabilities and custom System One-compatible endpoint configuration.

The `ask`, `noul`, `choice`, `score`, `decide`, `run`, and `models` commands accept `--provider`. Provider-aware evaluation commands also accept `--provider` and can use profiles from a schema 2 configuration. An explicit provider selection never falls back to another profile. `models --provider` is rejected locally when the selected adapter does not advertise model listing.

```bash
pyjev provider list --json
pyjev provider show liquid
pyjev decide ticket-route --provider liquid --model "$LIQUID_MODEL" --state "Duplicate charge"
```

## Inspection

```bash
pyjev decision list --json
pyjev decision show ticket-route --json
pyjev decision validate
pyjev decision compile ticket-route --state "Stripe checkout fails"
```

Compilation is offline and emits JSON by default. It never includes credentials.

## Structured named decisions

`decision show --json` preserves nested objects and arrays. Human-readable `decision show` renders a structured question as JSON instead of a Python representation. `decision validate` and `decision compile` remain offline, and compilation preserves the official SDK question shape. Live `decide` remains available for normal text or JSON state with structured declarations.

## Box limitation

The CLI has no image-path or image-asset transport. Box declarations can be listed, shown, validated, and compiled offline, but live `decide` requests for a Box decision or a bundle containing Box, and raw `run` requests with a Box question, are rejected locally before credential resolution. Use the Python API with `Jev(images=True)` and an SDK `Image` for live execution. pyjev adds no Box-upload CLI command.

## Confidence gates

Choice and Score support `--min-confidence`. A valid result below the invocation threshold
exits with code 3. With `--value`, failed gates emit no actionable stdout. With `--json`,
the result is wrapped with gate details. Noul exposes probability of true rather than the
Choice/Score confidence signal, so Noul has no confidence gate.

## Exit codes

| Exit | Meaning                                                                                                            |
| ---: | ------------------------------------------------------------------------------------------------------------------ |
|    0 | Successful result and any gate passed                                                                              |
|    1 | Runtime, credential, API, network, or I/O failure                                                                  |
|    2 | Usage or local validation error                                                                                    |
|    3 | Valid decision result rejected by the caller's policy gate (including confidence gates, replay, or re-evaluation). |
|    4 | Evaluation quality assertion failed (for example, a test/check threshold or baseline regression).                  |

Keep these codes stable in scripts.

## Shell composition

These are pyjev-specific automation codes. They are not interchangeable with
another `jev` CLI's exit-code taxonomy; code `3` means a valid result failed
the caller's policy gate.

```bash
if TEAM="$(cat ticket.txt | pyjev choice "Route this ticket" \
  --option billing --option engineering --option sales \
  --min-confidence 0.85 --value)"; then
  route_to "$TEAM"
else
  case "$?" in
    3) human_review ;;
    *) exit 1 ;;
  esac
fi
```

A failed gate means Jev returned a valid result but the caller's policy did not permit
automated use; it does not mean that the model was universally untrustworthy.
