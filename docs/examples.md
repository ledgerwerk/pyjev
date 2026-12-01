# Examples

Runnable source lives under `examples/` in the repository. Each example keeps
application policy visible instead of merely printing a model answer.

## Emergency snack

`emergency_snack.py` demonstrates a direct Choice call, structured state, a closed action
set, the full distribution, and an application-level confidence policy.

## Haunted CI

`haunted_ci.py` demonstrates a named Score decision, an ordered rubric, fractional scores,
a legend, and confidence-aware action.

## Support routing

`support_triage.py` asks six questions in one bundle and then applies confidence gates, routing, refund and reproducibility thresholds, and score weights in ordinary Python. Low-confidence intent or severity leads to human review. The returned route is a proposal; the example does not call a handler. Its sample state contains only a synthetic `message`, but a real message is still sent to the selected provider. Project away unrelated or sensitive state before execution.

```bash
python examples/support_triage.py
python examples/support_triage.py --provider liquid --model "$LIQUID_MODEL"
```

Provider selection is explicit. Liquid requires an explicit model. Thresholds and weights are example application policy, not correctness guarantees.

## Grounded invoice extraction

`grounded_extraction.py` uses Python regex matches as the complete invoice candidate set. The decision can select a supplied literal or `none`; it cannot generate an undeclared invoice ID. Deduplication preserves source order, the four-candidate limit fails locally instead of truncating, and integer normalization is deterministic Python. Results below the caller's confidence threshold remain `review`, and no action is dispatched.

The default command is an offline preview. `--show-candidates` prints literal values locally. Only `--send` makes a provider request, and that request includes the full document and candidate list. The result summary omits the source document and raw provider payload.

```bash
python examples/grounded_extraction.py --show-candidates
python examples/grounded_extraction.py --send
```

The candidate set is document-specific, so this dynamic recipe is not currently a fixed `pyjev decision test` dataset. Its discovery and interpretation are tested with fake evaluators; use `decision test` for a named decision with a stable contract.

## Connect Four

`connect_four.py` demonstrates deterministic preprocessing, dynamic Choice criteria,
request inspection, and credential-free JSONL tracing. Python computes exact legal moves
and removes moves proven to lose under the example's bounded tactical rules. Jev is called
only when multiple tactically admissible actions remain.

> Deterministic constraints belong in ordinary code; ambiguous judgment among valid
> alternatives belongs in Jev.

Read the full source for the playable demo rather than copying its tactical helpers into
an application without understanding their scope.

## Plain-English semantic linter

`semantic_linter.py` demonstrates a named bundle plus native async fan-out. Standard-library Python AST parsing owns exact file discovery, syntax errors, function boundaries, qualified names, decorators, and source locations. The `semantic-lint` bundle contains 14 independent plain-English Noul rules, and all 14 rules are evaluated in one request for each function.

Independent functions are scheduled concurrently with bounded `AsyncJev` concurrency. The human summary calculates actual function, rule, judgment, and request counts, token usage, and observed elapsed time. JSON output preserves every rule probability and request metadata.

```bash
pyjev decision show semantic-lint --config examples/.pyjev.toml --json
pyjev decision validate --config examples/.pyjev.toml
python examples/semantic_linter.py pyjev/client.py
python examples/semantic_linter.py pyjev/client.py --show-all
python examples/semantic_linter.py pyjev/client.py --json
```

> Batch independent semantic questions about one state into one Jev request; use ordinary async concurrency across independent states.

The default threshold is a demo application policy, not a Jev correctness guarantee. Calibrate it against labeled examples before using this linter as a CI gate. The selected function source is sent to the configured Jev API; do not run it on code you are not permitted to send to that service.

## Emoji Jev

`emoji_jev.py` is an interactive named-bundle example. A single request evaluates a 64-way emoji Choice plus tone questions. The terminal displays the selected emoji, top alternatives from the Choice probability distribution, typed side signals, request metadata, token usage, and client-observed round-trip time.

The top-N display is deterministic Python over Jev's preserved probability distribution; it is not a second model call.

## Structured decisions

`structured_decisions.py` demonstrates Noul, Choice, and Score in one named bundle with structured question, criteria, option, and level content. It is a pure-text example; it requires TypeSafe credentials to execute.

```bash
python examples/structured_decisions.py
```

## Box localization

`image_localization.py` executes a named Box/Noul bundle with explicit `images=True`. It prints normalized coordinates and can convert them to pixel edges when dimensions are supplied. Box and image inputs are experimental upstream. A companion Noul provides a separate presence judgment; the example defines no universal threshold and writes no crops or files.

```bash
python examples/image_localization.py path/to/photo.jpg
```

## Image inspection

`image_inspection.py` demonstrates an inline SDK `Image` in structured state and a pyjev Choice with the required experimental opt-in.

```bash
python examples/image_inspection.py path/to/photo.jpg
```

## Image comparison

`image_compare.py` demonstrates a candidate image plus a named `assets=` reference for a Noul comparison. Its returned probability is a model judgment, not an identity or authorization guarantee.

```bash
python examples/image_compare.py path/to/candidate.jpg path/to/reference.jpg
```

Both examples send the supplied images to the configured TypeSafe-compatible API and require credentials. See [Image inputs](images.md) for details.
