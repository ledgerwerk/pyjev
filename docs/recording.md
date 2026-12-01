# Decision records, replay, and re-evaluation

Decision recording is a Python API. There are no `pyjev record`, `pyjev replay`,
or `pyjev reevaluate` CLI commands. Records use a versioned JSONL format; they
are separate from evaluation baselines. See [Evaluation workflows](evaluation.md)
for test datasets and CI baselines.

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
and atomically replaces the destination. It does not append. Use `iter_records`
to stream records or `load_records` to load them all. Invalid lines report their
file and line number.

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

For schema 2 decisions, pass the matching `state_schema` and `state_include`
values to `DecisionRecord.from_result` when computing the record's contract
identity. The example above uses schema 1.

## Privacy and credentials

`RecordPrivacy()` is the default for `to_dict`, `to_json`, and `write_records`.
It excludes state and raw response. `RecordPrivacy(include_state=True)` includes
only state; `RecordPrivacy(include_raw=True)` includes only raw response. These
opt-ins do not persist API credentials: credential-bearing fields are removed
and inline credential assignments are redacted unconditionally, including when
state or raw response is explicitly included.

State and raw values can contain personal, confidential, or provider-specific
data. They are written as ordinary JSON, not encrypted. `write_records` uses
owner-only file permissions where supported, but this does not protect copies,
backups, or access by the same user. Store sensitive records only in an
appropriately protected location and review them before sharing. The record
object can retain state and raw values in memory even when their serialized
fields are omitted.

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

The recorded model is used unless `model=` is supplied. Choose a provider and
model that are valid for the current decision; provider failures do not trigger
fallback. Re-evaluation performs a new live request and may incur cost. The
returned record has a new record ID. Writing it with the default privacy policy
again omits state and raw response, even though the in-memory result can retain
them for another explicitly requested serialization.

## Authentication boundary

Records never replace credential management. Do not put keys in decision state,
metadata, result labels, source files, or logs. PyJev removes or redacts
credential-shaped fields during record serialization, but that is a safeguard,
not a reason to pass secrets as state. Follow [Authentication](authentication.md)
for provider-scoped environment variables, keyrings, and local credential files.
