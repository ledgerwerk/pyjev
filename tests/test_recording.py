import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyjev.context import ResolvedDecision
from pyjev.decisions import ChoiceDecision
from pyjev.policy import ConfidencePolicy
from pyjev.recording import DecisionRecord, RecordError, RecordPrivacy
from pyjev.results import ChoiceResult


def _record() -> DecisionRecord:
    decision = ChoiceDecision(name="route", question="Choose a route", options={"yes": "Yes", "no": "No"})
    result = ChoiceResult(
        value="yes",
        confidence=0.9,
        probabilities={"yes": 0.9, "no": 0.1},
        model="model-1",
        usage={
            "input_tokens": 5,
            "output_tokens": 2,
            "api_key": "usage-key-secret",
            "Authorization": "Bearer usage-header-secret",
        },
        raw={
            "answer": "yes",
            "api_key": "raw-key-secret",
            "Authorization": "Bearer raw-header-secret",
            "metadata": {"secret": "raw-secret-value", "safe": "retained"},
            "message": "API_KEY=inline-key-secret; Authorization: Bearer inline-header-secret",
            "json_echo": '{"api_key":"json-inline-secret"}',
        },
        request_id="request-1",
        provider="liquid",
        requested_model="requested-model",
    )
    return DecisionRecord.from_result(
        decision,
        result,
        "liquid",
        policy=ConfidencePolicy(0.7),
        state={"ticket": "state-value", "nested": {"password": "state-password-secret"}},
        record_id="record-1",
        timestamp=datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC),
    )


def test_decision_record_defaults_exclude_state_and_raw_and_have_canonical_schema() -> None:
    record = _record()
    payload = record.to_dict()
    serialized = record.to_json()

    assert payload["format"] == "pyjev-decision-record"
    assert payload["schema_version"] == 1
    assert payload["record_id"] == "record-1"
    assert payload["timestamp"] == "2025-01-02T03:04:05.000000Z"
    assert payload["decision"]["name"] == "route"
    assert payload["execution"]["provider"] == "liquid"
    assert payload["execution"]["requested_model"] == "requested-model"
    legacy_payload = json.loads(serialized)
    legacy_payload["execution"].pop("requested_model")
    assert DecisionRecord.from_dict(legacy_payload).requested_model is None
    assert payload["result"] == {
        "type": "choice",
        "value": "yes",
        "confidence": 0.9,
        "probabilities": {"yes": 0.9, "no": 0.1},
    }
    assert payload["usage"]["input_tokens"] == 5
    assert payload["request_id"] == "request-1"
    assert "state" not in payload
    assert "raw_response" not in payload
    assert "\n" not in serialized
    assert "usage-key-secret" not in repr(record)
    assert "state-value" not in repr(record)
    assert json.loads(serialized) == payload
    for secret in (
        "usage-key-secret",
        "usage-header-secret",
        "raw-key-secret",
        "raw-header-secret",
        "raw-secret-value",
        "inline-key-secret",
        "inline-header-secret",
        "json-inline-secret",
        "state-value",
        "state-password-secret",
    ):
        assert secret not in serialized


def test_explicit_state_and_raw_opt_ins_still_remove_credentials() -> None:
    payload = _record().to_dict(privacy=RecordPrivacy(include_state=True, include_raw=True))
    serialized = json.dumps(payload)

    assert payload["state"]["ticket"] == "state-value"
    assert payload["state"]["nested"] == {}
    assert payload["raw_response"]["answer"] == "yes"
    assert payload["raw_response"]["metadata"] == {"safe": "retained"}
    assert "api_key" not in payload["raw_response"]
    assert "Authorization" not in payload["raw_response"]
    assert "api_key" not in payload["usage"]
    assert "Authorization" not in payload["usage"]
    for secret in (
        "usage-key-secret",
        "usage-header-secret",
        "raw-key-secret",
        "raw-header-secret",
        "raw-secret-value",
        "inline-key-secret",
        "inline-header-secret",
        "json-inline-secret",
        "state-password-secret",
    ):
        assert secret not in serialized


def test_record_privacy_requires_boolean_opt_ins_and_timestamp_timezone() -> None:
    with pytest.raises(TypeError, match="Boolean"):
        RecordPrivacy(include_state=1)  # type: ignore[arg-type]
    with pytest.raises(RecordError, match="timezone-aware"):
        DecisionRecord.from_result(
            ChoiceDecision(name="route", question="Choose", options={"yes": "Yes", "no": "No"}),
            ChoiceResult("yes", 0.9, {"yes": 0.9}, "model-1", {}, {}),
            "typesafe",
            timestamp=datetime(2025, 1, 2),
        )


def test_from_result_uses_resolved_context_identities() -> None:
    decision = ChoiceDecision(name="route", question="Choose a route", options={"yes": "Yes", "no": "No"})
    result = ChoiceResult("yes", 0.9, {"yes": 0.9}, "returned-model", {}, {})
    resolved = ResolvedDecision(
        name="route",
        decision=decision,
        config_path=Path(".pyjev.toml"),
        schema_version=2,
        provider=SimpleNamespace(name="liquid", adapter="system-one-sdk", base_url="https://api.liquid.ai/decisions"),
        model="requested-model",
        policy_name=None,
        policy=None,
        state_schema={"type": "object"},
        state_include=("ticket",),
        contract_hash="resolved-contract-hash",
        binding_hash="resolved-binding-hash",
        policy_hash=None,
    )

    record = DecisionRecord.from_result(decision, result, "liquid", resolved=resolved)

    assert record.contract_hash == "resolved-contract-hash"
    assert record.binding_hash == "resolved-binding-hash"
    assert record.model == "returned-model"
    assert record.requested_model == "requested-model"
