# pyjev examples

These examples are deliberately verbose. They are meant to be understandable from
their terminal output without reading the source first.

Set `TYPESAFE_API_KEY` or run `pyjev auth set`, then run from the repository root:

`grounded_extraction.py` starts in offline preview mode. It calls a provider only with the explicit `--send` option, which sends the full input document and candidate list.

```bash
python examples/emergency_snack.py
python examples/haunted_ci.py
python examples/connect_four.py
python examples/support_triage.py
python examples/grounded_extraction.py --show-candidates
python examples/emoji_jev.py
python examples/semantic_linter.py pyjev/client.py
python examples/semantic_linter.py pyjev --threshold 0.80
python examples/semantic_linter.py pyjev/client.py --show-all
python examples/semantic_linter.py pyjev/client.py --json
python examples/structured_decisions.py
python examples/image_localization.py path/to/photo.jpg
python examples/image_inspection.py path/to/photo.jpg
python examples/image_compare.py path/to/candidate.jpg path/to/reference.jpg
```

`grounded_extraction.py --show-candidates` is a local preview and needs no credentials. Add `--send` only after deciding that the full document and its invoice candidates may be sent to the selected provider.

Jev evaluates **state + a typed question** and returns structured data rather than
free-form text.

- `emergency_snack.py` uses a direct `Choice`. It prints the state, allowed options,
  selected label, complete probability distribution, confidence, and a tiny
  confidence-gated application policy. A Choice is a closed-set decision, so Python
  can inspect every allowed alternative without parsing model prose.
- `haunted_ci.py` uses the named `haunted-ci` `Score` from `.pyjev.toml`. It shows
  that a Score can be fractional, prints the ordered legend and level probabilities,
  and demonstrates how ordinary Python can decline to act when confidence is low.

- `connect_four.py` is an interactive human-vs-Jev game. Python owns exact game
  mechanics and one-ply tactical facts: gravity, legal moves, immediate wins,
  forced blocks, and the board resulting from each candidate. Jev receives that
  structured tactical view and chooses among the remaining genuine alternatives.
  Forced moves do not call Jev because there is no decision to make. When Jev
  does choose, the example prints its selected column, confidence, and complete
  probability distribution over the candidate moves.

- `semantic_linter.py` is the bundle + async example. Python's standard-library AST finds exact function boundaries, including decorators, methods, async functions, and nested functions. The `semantic-lint` named bundle contains 14 plain-English Noul rules; all 14 are evaluated in one request per function, while `AsyncJev` evaluates independent functions concurrently.
  The terminal summary reports actual requests, judgments, token usage, and elapsed time. The reporting threshold is application policy and should be calibrated against labeled examples before using the linter as a CI gate.

  The JSON report preserves every rule probability and request metadata. Use `--fail-on-findings` only when you deliberately want findings at the selected threshold to fail the command.

  The selected function source is sent to the configured Jev API. Do not run the example on code you are not permitted to send to that service.

- `support_triage.py` asks six questions in one bundle, then applies confidence thresholds, refund and reproducibility boundaries, routing, and score weights in ordinary Python. Low-confidence intent or severity routes to human review; the model never dispatches a handler. The sample sends only a synthetic `message` field. Real applications should project out unrelated or sensitive customer data before sending a request.
- `grounded_extraction.py` discovers invoice ID literals with Python, adds only those candidates plus an explicit `none` option, and applies local integer normalization. The candidate cap is four and overflow fails rather than truncating. The default preview makes no provider request; `--show-candidates` reveals the literal values locally, and `--send` explicitly sends the full source document and candidates. A confidence threshold controls whether the result is `auto` or `review`; neither action performs an application side effect.

- `emoji_jev.py` is an interactive named-bundle example. Each non-empty message is one request containing a 64-way emoji Choice and side questions for emotion, mood, urgency, energy, reply intent, sarcasm, and jokes. The selected emoji comes from the Choice value, while the same preserved probability distribution supplies the top alternatives. Runtime output includes available token counts, model, request ID, and client-observed elapsed time. No free-form model prose is parsed: Jev supplies typed results, and ordinary Python ranks and formats them.
  This split is intentional. Jev is used as a judgment/decision model, not as a
  Connect Four board parser or deterministic rules engine. Giving the model
  precomputed facts makes the decision interface stronger and keeps exact logic in
  ordinary Python.
  The examples intentionally show the boundary between Jev/TypeSafe and pyjev:

- TypeSafe supplies state evaluation, Choice and Score semantics, the selected answer
  or score, probabilities, confidence, and model response metadata.
- pyjev supplies the `Jev` Python client, direct primitive calls, named decisions from
  `.pyjev.toml`, and convenient typed result fields such as `value`, `probabilities`,
  `legend`, and `request_id`. It wraps and preserves TypeSafe's semantics; it does
  not invent the probability or confidence calculations.

Confidence is useful as an input to ordinary deterministic application policy. The
thresholds in these examples are teaching examples, not universal recommendations:
a program can automate a low-stakes action when confidence clears its threshold and
otherwise leave the decision to a human. Confidence is separate from the selected
option's probability and should not be described as the probability that an answer is
correct.

Connect Four deliberately does not confidence-gate Jev's move. Low confidence is
shown to the player, but Jev still has to choose a legal move because uncertainty
is part of the game.

Do not put this decision in `.pyjev.toml`; its options are dynamic.

For the Score example, the numeric result is the probability-weighted position over
ordered levels, so a fractional score is expected and meaningful. The legend and full
probability distribution show what that fraction means. Choosing the nearest level is
application logic in this example, not a Jev rule.

The examples intentionally do not assert specific Jev outputs. Model results and
confidence values may vary. The shared `.pyjev.toml` also contains named Noul and
Choice declarations for CLI experiments.

## Structured decisions

`structured_decisions.py` runs a pure-text named bundle whose Noul question and criteria, Choice question and options, and Score rubric contain JSON/TOML objects. pyjev preserves the nested data as question structure rather than formatting it into prompt prose. The contract stays in schema 1 and thresholds remain application policy.

```bash
python examples/structured_decisions.py
```

## Box localization

`image_localization.py` runs a named bundle containing Box and a companion Noul presence question. It prints normalized coordinates and optional pixel edges without cropping or writing files. Box and image support are experimental upstream, require `images=True`, and send the supplied image to the configured API. Box has no not-found result, and this example supplies no universal presence or confidence threshold.

```bash
python examples/image_localization.py path/to/photo.jpg --width 1920 --height 1080
```

## Image inputs (experimental)

`image_inspection.py` accepts one PNG or JPEG path and demonstrates an inline SDK `Image` in structured state. `image_compare.py` accepts candidate and reference paths and demonstrates a named `assets=` reference. Both examples explicitly opt in with `Jev(images=True)`. They send the supplied image data to the configured TypeSafe-compatible API, so they require API credentials and are not offline examples. A visual match is not authentication, identity proof, or authorization.
