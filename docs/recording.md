# Decision records, replay, and re-evaluation

Decision records are available through both the Python API and the CLI. They use a versioned JSONL format and are separate from evaluation baselines. `decide --record` appends records; replay is provider-free, while re-evaluation makes an explicit new provider request. See [Evaluation workflows](evaluation.md) for datasets and CI baselines.

## Create and write records

Create a record from a named decision and its typed result with
`DecisionRecord.from_result`. For example:

```python
from pyjev import DecisionEngine, DecisionRecord, write_records
from pyjev.decisions import load_decision

config = ".pyjev.toml"
state = {"ticket": "A customer was charged twice."}
decision = load_decision("ticket-route", config)

with DecisionEngine(provider="typesafe") as engine:
    result = engine.decide("ticket-route", state=state, config=config)
    record = DecisionRecord.from_result(
        decision,
        result,
        engine.provider.name,
        state=state,
    )

write_records("records/ticket-route.jsonl", [record])
```

`write_records` writes one compact JSON object per line, validates each record,
and atomically replaces the destination. It is a replacement API, not an append
API. Use `iter_records` to stream existing records or `load_records` to load them
all. Invalid lines report their file and line number.

Use `append_record` or `JSONLRecorder.record()` when preserving a JSONL history:

```python
from pyjev import JSONLRecorder, append_record

append_record("records/ticket-route.jsonl", record)
JSONLRecorder("records/ticket-route.jsonl").record(record)
```

Appending creates parent directories, writes a complete flushed record, and uses
owner-only file permissions where supported. Existing history is not replaced.

A default record contains the decision and execution identities, timestamp,
normalized result values, usage, and request ID. It omits state and the raw
provider response. If the record is to be re-evaluated later, provide `state`
when creating it and explicitly include state when writing:

```python
from pyjev import RecordPrivacy, write_records

write_records(
    "records/for-reevaluation.jsonl",
    [record],
    privacy=RecordPrivacy(include_state=True),
)
```

State and raw response are independent opt-ins. Avoid `include_raw=True` unless
there is a specific need to retain the provider payload. For example, include it
only when its diagnostic value justifies persisting the full response:

```python
privacy = RecordPrivacy(include_state=True, include_raw=True)
write_records("records/diagnostic.jsonl", [record], privacy=privacy)
```

For schema 2 decisions, prefer passing the `ResolvedDecision` returned by
`resolve_named_decision` to `DecisionRecord.from_result`. This keeps contract,
binding, and policy identities aligned with execution. Direct callers may instead
supply the normalized `state_schema` and `state_include` values. The example above
uses schema 1.

## Privacy and credentials

`RecordPrivacy()` is the default for `to_dict`, `to_json`, `write_records`,
`append_record`, and `JSONLRecorder`. It excludes state and raw response.
`RecordPrivacy(include_state=True)` includes only state;
`RecordPrivacy(include_raw=True)` includes only raw response. These opt-ins never
persist API credentials: credential-bearing fields are removed and inline
credential assignments are redacted unconditionally, including when state or raw
response is explicitly included.

State and raw values can contain personal, confidential, or provider-specific
data. They are written as ordinary JSON, not encrypted. `write_records` uses
owner-only file permissions where supported, but this does not protect copies,
backups, or access by the same user. Store sensitive records only in an
appropriately protected location and review them before sharing. The record
object can retain state and raw values in memory even when their serialized
fields are omitted.

## Record from the CLI

`decide --record PATH` appends one record after a successful decision. The default omits input state and raw provider data. Add `--record-state` only when later re-evaluation is intended; `--record-raw` explicitly retains sanitized provider data. Both options require `--record`, and credentials remain redacted:

```bash
pyjev decide ticket-route --state-file ticket.json \
  --record records/ticket-route.jsonl --record-state
```

Repeated runs append to the existing log. The CLI does not silently replace event history. Treat opted-in state and raw data as sensitive, unencrypted JSON and protect the file accordingly.

## Replay a local policy

Replay reconstructs the typed result from a record and applies a caller-supplied
local policy. It does not construct an engine, resolve credentials, or call a
provider. State is not required for replay:

```python
from pyjev import ConfidencePolicy, replay_records

for replay in replay_records("records/ticket-route.jsonl", ConfidencePolicy(0.8)):
    print(replay.record_id, replay.passed)
```

Use `ProbabilityPolicy(at_least=...)` or `ProbabilityPolicy(at_most=...)` for a
Noul probability gate. `replay_record(record, policy)` handles one record;
`replay_records(path, policy)` returns results in JSONL order. Bundle outcomes
contain a pass result for each answer. Replay calculates the outcome again from
the stored result values and reports the policy identity used for that replay.

The CLI accepts either the named policy configured for the decision or an explicit `--policy`. It also supports `--record-id`, `--json`, and `--markdown`:

```bash
pyjev decision replay records/ticket-route.jsonl \
  --config .pyjev.toml --policy production --json
```

Replay makes zero provider calls and performs no credential lookup. A rejected local policy exits with code `3` for caller-owned review.

## Explicitly re-evaluate a record

Re-evaluation is different from replay. It requires a record whose serialized
form includes state, loads the named decision from the supplied configuration,
and sends the recorded state to the explicitly selected engine. A record without
opted-in state is rejected before a provider request:

```python
from pyjev import DecisionEngine, load_records, reevaluate_record, write_records

record = load_records("records/for-reevaluation.jsonl")[0]
with DecisionEngine(provider="typesafe") as engine:
    new_record = reevaluate_record(record, engine, config=".pyjev.toml")
write_records("records/reevaluated.jsonl", [new_record])
```

The Python API uses the recorded returned model unless `model=` is supplied. CLI re-evaluation prefers the recorded requested model and falls back to the returned model; `--model` overrides either. The CLI uses the recorded provider unless `--provider` overrides it. Choose a provider and model valid for the current decision; provider failures do not trigger fallback. Re-evaluation performs a new live request and may incur cost.
The returned record has a new record ID. Writing it with the default privacy policy
again omits state and raw response, even though the in-memory result can retain
them for another explicitly requested serialization.
The CLI can select a single `--record-id`, resolve the provider recorded with the decision or override it with `--provider`, and write a separate append-only output log with `--out`:

```bash
pyjev decision reevaluate records/for-reevaluation.jsonl \
  --config .pyjev.toml --provider liquid \
  --out records/reevaluated.jsonl --json
```

Re-evaluation validates recorded state against the current named contract before constructing a provider. Without `--out`, the comparison is printed but no new record is written. `--out` must be separate from the source log and appends rather than replacing an existing output log. The new record has a new binding identity when the selected provider or model changes.

## Authentication boundary

Records never replace credential management. Do not put keys in decision state,
metadata, result labels, source files, or logs. PyJev removes or redacts
credential-shaped fields during record serialization, but that is a safeguard,
not a reason to pass secrets as state. Follow [Authentication](authentication.md)
for provider-scoped environment variables, keyrings, and local credential files.
