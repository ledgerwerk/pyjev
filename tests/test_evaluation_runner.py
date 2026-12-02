from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from pyjev.decisions import BundleDecision, ChoiceDecision, NoulDecision
from pyjev.evaluation import (
    EvaluationCase,
    EvaluationDataset,
    aevaluate_dataset,
    evaluate_dataset,
    render_evaluation_report,
)
from pyjev.identity import contract_hash, dataset_hash
from pyjev.policy import ConfidencePolicy
from pyjev.results import BundleResult, ChoiceResult, NoulResult

DECISION = ChoiceDecision("route", "Choose a route", {"yes": None, "no": None})


def make_dataset() -> EvaluationDataset:
    values = (
        ("case-1", "yes", "yes"),
        ("case-2", "yes", "no"),
        ("case-3", "no", "no"),
        ("case-4", "yes", "yes"),
    )
    cases = tuple(
        EvaluationCase(
            id=case_id,
            state={"case_id": case_id, "prediction": prediction, "private_state": "not in report"},
            expected=expected,
            source_state={"case_id": case_id, "prediction": prediction, "private_state": "not in report"},
        )
        for case_id, prediction, expected in values
    )
    return EvaluationDataset(decision_name=DECISION.name, source_path=Path("cases.jsonl"), cases=cases)


def choice_result(value: str) -> ChoiceResult:
    return ChoiceResult(
        value=value,
        confidence=0.9,
        probabilities={"yes": 0.9 if value == "yes" else 0.1, "no": 0.9 if value == "no" else 0.1},
        model="fake-model",
        usage={"input_tokens": 1, "output_tokens": 2},
        raw={"private_response": "not in report"},
    )


class AsyncFakeEngine:
    provider = SimpleNamespace(name="selected-provider")

    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0
        self.calls: list[str] = []

    async def evaluate(self, decision: ChoiceDecision, *, state: dict[str, Any]) -> ChoiceResult:
        case_id = state["case_id"]
        self.calls.append(case_id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0.02 if case_id == "case-1" else 0.005)
            if case_id == "case-2":
                raise RuntimeError("sensitive response text")
            return choice_result(state["prediction"])
        finally:
            self.active -= 1


class SyncFakeEngine:
    provider = SimpleNamespace(name="selected-provider")

    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0
        self.calls: list[str] = []

    def evaluate(self, decision: ChoiceDecision, *, state: dict[str, Any]) -> ChoiceResult:
        self.calls.append(state["case_id"])
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            return choice_result(state["prediction"])
        finally:
            self.active -= 1


def test_async_evaluation_is_bounded_ordered_and_aggregates_safe_results() -> None:
    dataset = make_dataset()
    engine = AsyncFakeEngine()
    report = asyncio.run(
        aevaluate_dataset(
            DECISION,
            dataset,
            engine=engine,  # type: ignore[arg-type]
            concurrency=2,
            policy=ConfidencePolicy(0.8),
        )
    )

    assert engine.max_active == 2
    assert sorted(engine.calls) == ["case-1", "case-2", "case-3", "case-4"]
    assert [case.id for case in report.case_results] == ["case-1", "case-2", "case-3", "case-4"]
    assert report.case_results[1].error is not None
    assert report.case_results[1].error.kind == "worker_error"
    assert "sensitive response text" not in report.case_results[1].error.message
    assert report.case_results[0].policy_passed is True
    assert report.provider == "selected-provider"
    assert report.model == "fake-model"
    assert report.contract_hash == contract_hash(DECISION)
    assert report.dataset_hash == dataset_hash(dataset)
    assert report.usage == {"input_tokens": 3, "output_tokens": 6, "total_tokens": 9}
    assert report.metrics["case_count"] == 4
    assert report.metrics["accuracy"] == 0.75
    assert report.metrics["accepted_coverage"] == 0.75
    assert all(not hasattr(case, "state") for case in report.case_results)
    assert "private_state" not in repr(report)
    assert "private_response" not in repr(report)
    assert len(engine.calls) == 4


def test_async_fail_fast_marks_unscheduled_cases_without_retry() -> None:
    dataset = make_dataset()
    engine = AsyncFakeEngine()
    report = asyncio.run(
        aevaluate_dataset(
            DECISION,
            dataset,
            engine=engine,  # type: ignore[arg-type]
            concurrency=1,
            fail_fast=True,
        )
    )

    assert engine.calls == ["case-1", "case-2"]
    assert report.case_results[1].error is not None
    assert report.case_results[1].error.kind == "worker_error"
    not_started = [case.error.kind for case in report.case_results[2:] if case.error is not None]
    assert not_started == ["not_started", "not_started"]
    assert report.usage == {"input_tokens": 1, "output_tokens": 2, "total_tokens": 3}


def test_bundle_evaluation_reports_metrics_per_child() -> None:
    decision = BundleDecision(
        "triage",
        {
            "route": ChoiceDecision("route", "Choose a route", {"yes": None, "no": None}),
            "urgent": NoulDecision("urgent", "Is this urgent?"),
        },
    )
    cases = (
        EvaluationCase(
            id="one",
            state={"id": "one"},
            expected={"route": "yes", "urgent": True},
            source_state={"id": "one"},
        ),
        EvaluationCase(
            id="two",
            state={"id": "two"},
            expected={"route": "no", "urgent": False},
            source_state={"id": "two"},
        ),
    )
    dataset = EvaluationDataset(decision_name="triage", source_path=Path("bundle.jsonl"), cases=cases)

    class BundleEngine:
        provider = SimpleNamespace(name="selected-provider")

        def evaluate(self, decision: BundleDecision, *, state: dict[str, str]) -> BundleResult:
            route = "yes" if state["id"] == "one" else "no"
            probability = 0.9 if route == "yes" else 0.1
            return BundleResult(
                answers={
                    "route": choice_result(route),
                    "urgent": NoulResult(probability, "fake-model", {"input_tokens": 1}, {}),
                },
                model="fake-model",
                usage={"input_tokens": 1, "output_tokens": 2},
                raw={},
            )

    report = evaluate_dataset(decision, dataset, BundleEngine())  # type: ignore[arg-type]

    assert report.metrics["route"]["accuracy"] == 1.0
    assert report.metrics["urgent"]["accuracy"] == 1.0
    assert report.case_results[0].correct == {"route": True, "urgent": True}
    assert report.case_results[1].correct == {"route": True, "urgent": True}
    assert report.usage == {"input_tokens": 2, "output_tokens": 4, "total_tokens": 6}


def test_sync_evaluation_preserves_order_and_does_not_spawn_provider_threads() -> None:
    dataset = make_dataset()
    engine = SyncFakeEngine()

    report = evaluate_dataset(DECISION, dataset, engine=engine, concurrency=4)  # type: ignore[arg-type]

    assert engine.max_active == 1
    assert engine.calls == ["case-1", "case-2", "case-3", "case-4"]
    assert [case.id for case in report.case_results] == engine.calls
    assert report.usage == {"input_tokens": 4, "output_tokens": 8, "total_tokens": 12}
    assert report.provider == "selected-provider"
    assert report.metrics["accuracy"] == 0.75


def test_report_formats_round_trip_deterministically_without_private_state_or_raw_data() -> None:
    report = evaluate_dataset(DECISION, make_dataset(), SyncFakeEngine())  # type: ignore[arg-type]

    report_data = report.to_dict()
    encoded = report.to_json()
    human = report.to_human()
    markdown = report.to_markdown()

    assert json.loads(encoded) == report_data
    assert report_data["format"] == "pyjev.evaluation.report"
    assert report_data["schema_version"] == 1
    assert report_data["requested_model"] is None
    assert report.to_json() == encoded
    assert [case["id"] for case in report_data["case_results"]] == ["case-1", "case-2", "case-3", "case-4"]
    assert report_data["metrics"] == report.metrics
    assert "case_results" not in report.to_dict(include_cases=False)
    assert "private_state" not in encoded
    assert "private_response" not in encoded
    assert "case-1" not in human
    assert "case-1" not in markdown
    assert "Contract:" in human
    assert "## Metrics" in markdown

    markdown_with_cases = render_evaluation_report(report, format="markdown", include_cases=True)
    assert "case-1" in markdown_with_cases
    assert "private_state" not in markdown_with_cases
    assert render_evaluation_report(report, format="json", include_cases=True) == encoded


def test_evaluation_report_uses_resolved_contract_and_binding_identities(monkeypatch) -> None:
    from pyjev.evaluation import runner

    resolved = runner.ResolvedDecision(
        name=DECISION.name,
        decision=DECISION,
        config_path=Path(".pyjev.toml"),
        schema_version=2,
        provider=SimpleNamespace(name="selected-provider"),
        model="requested-model",
        policy_name=None,
        policy=None,
        state_schema={"type": "object"},
        state_include=("case_id",),
        contract_hash="resolved-contract-hash",
        binding_hash="resolved-binding-hash",
        policy_hash=None,
    )

    def unexpected_identity(*args, **kwargs):
        raise AssertionError("the report must use resolved identities")

    monkeypatch.setattr(runner, "contract_hash", unexpected_identity)
    monkeypatch.setattr(runner, "binding_hash", unexpected_identity)
    report = evaluate_dataset(DECISION, make_dataset(), SyncFakeEngine(), resolved=resolved)  # type: ignore[arg-type]

    assert report.contract_hash == "resolved-contract-hash"
    assert report.requested_model == "requested-model"
    assert report.binding_hash == "resolved-binding-hash"
