from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from pyjev.compile import compile_decision
from pyjev.context import resolve_named_decision
from pyjev.evaluation import EvaluationBaseline
from pyjev.evaluation.dataset import EvaluationCase, EvaluationDataset
from pyjev.evaluation.runner import evaluate_dataset
from pyjev.recording import DecisionRecord, replay_record
from pyjev.results import ChoiceResult


def test_resolved_identities_match_across_compile_evaluation_baseline_and_recording(tmp_path: Path) -> None:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        "[pyjev]\nschema = 2\n\n"
        '[provider.staging]\ntype = "system-one"\n'
        'base_url = "https://staging.example/decisions"\nmodel = "provider-default"\n\n'
        '[decision.route]\ntype = "choice"\nquestion = "Which team?"\n'
        'provider = "staging"\nmodel = "decision-model"\n'
        'state_schema = { type = "object", required = ["subject"] }\n'
        'state_include = ["subject"]\npolicy = "production"\n\n'
        '[decision.route.options]\nbilling = "Payment issue"\nengineering = "Technical issue"\n\n'
        '[policy.production]\ntype = "confidence"\nminimum = 0.85\n',
        encoding="utf-8",
    )
    resolved = resolve_named_decision("route", config=config)
    source_state = {"subject": "ticket", "private": "do not send"}
    compiled = compile_decision("route", state=source_state, config=config)
    result = ChoiceResult(
        value="billing",
        confidence=0.91,
        probabilities={"billing": 0.91, "engineering": 0.09},
        model="returned-model",
        usage={"input_tokens": 2},
        raw={"answer": "billing", "api_key": "must not persist"},
        provider="staging",
        requested_model=resolved.model,
    )

    class EvaluationEngine:
        provider = SimpleNamespace(name="staging")
        _profile = resolved.provider

        def evaluate(self, decision, *, state: Any) -> ChoiceResult:
            assert state == {"subject": "ticket"}
            return result

    case = EvaluationCase(
        id="case-1",
        state={"subject": "ticket"},
        expected="billing",
        source_state=source_state,
    )
    dataset = EvaluationDataset("route", tmp_path / "cases.jsonl", (case,))
    report = evaluate_dataset(
        resolved.decision,
        dataset,
        EvaluationEngine(),  # type: ignore[arg-type]
        policy=resolved.policy,
        resolved=resolved,
    )
    baseline = EvaluationBaseline.from_report(report)
    record = DecisionRecord.from_result(
        resolved.decision,
        result,
        resolved.provider.name,
        policy=resolved.policy,
        state=source_state,
        resolved=resolved,
    )
    replayed = replay_record(record, resolved.policy)

    for artifact in (compiled, report, baseline, record):
        assert artifact.contract_hash == resolved.contract_hash
        assert artifact.binding_hash == resolved.binding_hash
    assert report.policy_hash == baseline.policy_hash == record.policy_hash == resolved.policy_hash
    assert report.requested_model == record.requested_model == resolved.model
    assert report.model == record.model == "returned-model"
    assert compiled.state == {"subject": "ticket"}
    record_data = record.to_dict()
    assert "state" not in record_data
    assert "raw_response" not in record_data
    assert "do not send" not in str(record_data)
    assert "must not persist" not in str(record_data)
    assert replayed.policy_hash == resolved.policy_hash
    assert replayed.passed is True
