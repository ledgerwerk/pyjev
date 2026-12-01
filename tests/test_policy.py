from __future__ import annotations

from pathlib import Path

import pytest

import pyjev
from pyjev import (
    Accepted,
    ConfidencePolicy,
    ProbabilityPolicy,
    Rejected,
    apply_policy,
    load_policy,
    policy_hash,
    policy_to_dict,
)
from pyjev.decisions import DecisionConfigError
from pyjev.results import ChoiceResult, NoulResult


def policy_config(tmp_path: Path) -> Path:
    path = tmp_path / ".pyjev.toml"
    path.write_text(
        """[pyjev]
schema = 2
default_provider = "typesafe"

[decision.route]
type = "choice"
question = "Which team?"
policy = "production"

[decision.route.options]
billing = "Payment issue"
technical = "Product issue"

[policy.production]
type = "confidence"
minimum = 0.85

[policy.strong-positive]
type = "probability"
at_least = 0.95

[policy.strong-negative]
type = "probability"
at_most = 0.05
""",
        encoding="utf-8",
    )
    return path


def choice_result(confidence: float) -> ChoiceResult:
    return ChoiceResult(
        value="billing",
        confidence=confidence,
        probabilities={"billing": confidence, "technical": 1 - confidence},
        model="test-model",
        usage={},
        raw={"choice": "billing"},
    )


def noul_result(value: float) -> NoulResult:
    return NoulResult(value=value, model="test-model", usage={}, raw={"noul": value})


def test_load_policy_returns_typed_canonical_policy_and_hash(tmp_path: Path) -> None:
    config = policy_config(tmp_path)
    policy = load_policy("production", config)

    assert isinstance(policy, ConfidencePolicy)
    assert policy_to_dict(policy) == {"type": "confidence", "minimum": 0.85}
    assert policy_hash(policy) == policy_hash(policy_to_dict(policy))

    positive = load_policy("strong-positive", config)
    negative = load_policy("strong-negative", config)
    assert isinstance(positive, ProbabilityPolicy)
    assert isinstance(negative, ProbabilityPolicy)
    assert policy_to_dict(positive) == {"type": "probability", "at_least": 0.95}
    assert policy_to_dict(negative) == {"type": "probability", "at_most": 0.05}


def test_load_policy_reports_unknown_names(tmp_path: Path) -> None:
    with pytest.raises(DecisionConfigError, match="policy 'missing': not found"):
        load_policy("missing", policy_config(tmp_path))


def test_confidence_policy_uses_existing_result_gate() -> None:
    result = choice_result(0.90)
    outcome = apply_policy(result, ConfidencePolicy(0.85))

    assert isinstance(outcome, Accepted)
    assert outcome.value == "billing"
    assert outcome.result is result
    assert outcome.gate.signal == "confidence"
    assert outcome.gate.threshold == 0.85

    rejected = apply_policy(choice_result(0.70), ConfidencePolicy(0.85))
    assert isinstance(rejected, Rejected)
    assert rejected.gate.observed == 0.70


def test_probability_policies_use_existing_result_gate() -> None:
    positive = apply_policy(noul_result(0.97), ProbabilityPolicy(at_least=0.95))
    negative = apply_policy(noul_result(0.03), ProbabilityPolicy(at_most=0.05))

    assert isinstance(positive, Accepted)
    assert positive.gate.comparator == "at_least"
    assert isinstance(negative, Accepted)
    assert negative.gate.comparator == "at_most"
    assert isinstance(apply_policy(noul_result(0.50), ProbabilityPolicy(at_least=0.95)), Rejected)


def test_policy_application_does_not_construct_or_invoke_a_client(tmp_path: Path, monkeypatch) -> None:
    def unexpected_client(**kwargs):
        raise AssertionError(f"policy application must remain local: {kwargs}")

    monkeypatch.setattr(pyjev, "Jev", unexpected_client)
    result = apply_policy(choice_result(0.90), load_policy("production", policy_config(tmp_path)))
    assert isinstance(result, Accepted)


def test_policy_thresholds_are_validated_at_construction() -> None:
    with pytest.raises(ValueError, match="between 0 and 1"):
        ConfidencePolicy(1.1)
    with pytest.raises(ValueError, match="exactly one"):
        ProbabilityPolicy()
    with pytest.raises(ValueError, match="exactly one"):
        ProbabilityPolicy(at_least=0.8, at_most=0.2)
