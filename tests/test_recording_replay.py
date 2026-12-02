import pytest

from pyjev.decisions import BoxDecision, BundleDecision, ChoiceDecision, NoulDecision, ScoreDecision
from pyjev.pipeline import Accepted, Rejected
from pyjev.policy import ConfidencePolicy, ProbabilityPolicy
from pyjev.recording import DecisionRecord, RecordError, replay_record, replay_records, write_records
from pyjev.results import BoxResult, BundleResult, ChoiceResult, NoulResult, ScoreResult


def _record() -> DecisionRecord:
    decision = ChoiceDecision(name="route", question="Choose", options={"yes": "Yes", "no": "No"})
    result = ChoiceResult(
        value="yes",
        confidence=0.8,
        probabilities={"yes": 0.8, "no": 0.2},
        model="model-1",
        usage={"input_tokens": 2},
        raw={"secret": "not needed for replay"},
    )
    return DecisionRecord.from_result(
        decision,
        result,
        "typesafe",
        state={"ticket": "private"},
        record_id="record-1",
    )


def test_replay_recalculates_policy_without_provider_calls(monkeypatch, tmp_path) -> None:
    def fail_if_provider_called(*args, **kwargs):
        raise AssertionError("replay must not call a provider")

    monkeypatch.setattr("pyjev.engine.resolve_provider", fail_if_provider_called)
    record = _record()
    path = tmp_path / "records.jsonl"
    write_records(path, [record])

    rejected = replay_records(path, ConfidencePolicy(0.9))[0]
    accepted = replay_record(record, ConfidencePolicy(0.7))

    assert rejected.record_id == "record-1"
    assert isinstance(rejected.outcome, Rejected)
    assert rejected.outcome.gate.threshold == 0.9
    assert rejected.passed is False
    assert isinstance(accepted.outcome, Accepted)
    assert accepted.outcome.value == "yes"
    assert accepted.passed is True
    assert accepted.policy_hash != rejected.policy_hash


def test_replay_validates_recorded_result_before_policy_application() -> None:
    record = _record().to_dict()
    record["result"]["confidence"] = "high"

    with pytest.raises(RecordError, match="choice confidence must be a finite number"):
        replay_record(record, ConfidencePolicy(0.5))


def test_replay_reconstructs_noul_and_score_results() -> None:
    noul_decision = NoulDecision(name="purchase", question="Will they buy?")
    noul = NoulResult(value=0.6, model="model-1", usage={}, raw={})
    noul_record = DecisionRecord.from_result(noul_decision, noul, "typesafe")
    noul_replay = replay_record(noul_record.to_dict(), ProbabilityPolicy(at_least=0.5))

    score_decision = ScoreDecision(name="priority", question="Priority", levels=("Low", "High"))
    score = ScoreResult(
        value=1.5,
        confidence=0.8,
        probabilities={0: 0.1, 1: 0.9},
        legend={0: "Low", 1: "High"},
        model="model-1",
        usage={},
        raw={},
    )
    score_record = DecisionRecord.from_result(score_decision, score, "typesafe")
    score_replay = replay_record(score_record.to_dict(), ConfidencePolicy(0.75))

    assert isinstance(noul_replay.outcome, Accepted)
    assert isinstance(score_replay.outcome, Accepted)
    assert score_replay.outcome.result.probabilities == {0: 0.1, 1: 0.9}
    assert score_replay.outcome.result.value == 1.5
    assert score_replay.outcome.result.provider == "typesafe"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "1.5", True])
def test_score_replay_rejects_non_finite_or_non_numeric_values(value) -> None:
    decision = ScoreDecision(name="priority", question="Priority", levels=("Low", "High"))
    score = ScoreResult(0.75, 0.8, {0: 0.1, 1: 0.9}, {0: "Low", 1: "High"}, "model-1", {}, {})
    payload = DecisionRecord.from_result(decision, score, "typesafe").to_dict()
    payload["result"]["value"] = value

    with pytest.raises(RecordError):
        replay_record(payload, ConfidencePolicy(0.5))


def test_replay_applies_policy_to_each_bundle_answer() -> None:
    decision = BundleDecision(
        name="routing",
        questions={
            "first": ChoiceDecision(name="first", question="First?", options={"yes": "Yes"}),
            "second": ChoiceDecision(name="second", question="Second?", options={"yes": "Yes"}),
        },
    )
    bundle = BundleResult(
        answers={
            "first": ChoiceResult("yes", 0.9, {"yes": 0.9}, "model-1", {}, {}),
            "second": ChoiceResult("yes", 0.4, {"yes": 0.4}, "model-1", {}, {}),
        },
        model="model-1",
        usage={},
        raw={},
    )
    record = DecisionRecord.from_result(decision, bundle, "typesafe")

    replay = replay_record(record.to_dict(), ConfidencePolicy(0.8))

    assert replay.passed == {"first": True, "second": False}
    assert isinstance(replay.outcome, dict)
    assert isinstance(replay.outcome["first"], Accepted)
    assert isinstance(replay.outcome["second"], Rejected)


def test_replay_reconstructs_box_result() -> None:
    decision = BoxDecision(name="target", question="Where is the target?")
    result = BoxResult(
        value={"top": 0.1, "bottom": 0.8, "left": 0.2, "right": 0.9},
        confidence=0.85,
        model="model-1",
        usage={},
        raw={},
    )
    record = DecisionRecord.from_result(decision, result, "typesafe")

    replay = replay_record(record.to_dict(), ConfidencePolicy(0.8))

    assert isinstance(replay.outcome, Accepted)
    assert replay.outcome.result.value == result.value
