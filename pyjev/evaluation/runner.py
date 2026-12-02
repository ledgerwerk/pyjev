"""Bounded synchronous and asynchronous evaluation over validated datasets."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from ..batch import BatchResult, amap
from ..context import ResolvedDecision
from ..decisions import (
    BoxDecision,
    BundleDecision,
    ChoiceDecision,
    Decision,
    NamedPolicy,
    NoulDecision,
    PrimitiveDecision,
    ScoreDecision,
)
from ..engine import AsyncDecisionEngine, DecisionEngine
from ..identity import binding_hash, contract_hash, dataset_hash
from ..pipeline import Accepted
from ..policy import ConfidencePolicy, Policy, ProbabilityPolicy, apply_policy, policy_hash
from ..results import (
    BoxResult,
    BundleResult,
    ChoiceResult,
    NoulResult,
    PrimitiveResult,
    ScoreResult,
)
from .dataset import EvaluationCase, EvaluationDataset
from .metrics import box_metrics, choice_metrics, noul_metrics, score_metrics
from .report import EvaluationCaseResult, EvaluationReport


@dataclass(frozen=True, slots=True)
class _EvaluatedCase:
    result: PrimitiveResult | BundleResult
    case_result: EvaluationCaseResult

    @property
    def usage(self) -> dict[str, Any]:
        return self.result.usage

    @property
    def model(self) -> str:
        return self.result.model


def _validate_decision_dataset(decision: Decision, dataset: EvaluationDataset) -> None:
    if not isinstance(decision, (NoulDecision, ChoiceDecision, ScoreDecision, BoxDecision, BundleDecision)):
        raise TypeError("decision must be a named primitive or bundle declaration")
    if decision.name != dataset.decision_name:
        raise ValueError(f"dataset targets decision {dataset.decision_name!r}, not {decision.name!r}")


def _primitive_kind(decision: PrimitiveDecision) -> str:
    if isinstance(decision, NoulDecision):
        return "probability"
    return "confidence"


def _validate_policy(decision: Decision, policy: Policy | NamedPolicy | None) -> None:
    if policy is None:
        return
    if isinstance(policy, ConfidencePolicy):
        policy_type = "confidence"
    elif isinstance(policy, ProbabilityPolicy):
        policy_type = "probability"
    elif isinstance(policy, NamedPolicy) and policy.type in {"confidence", "probability"}:
        policy_type = policy.type
    else:
        raise TypeError("policy must be a ConfidencePolicy, ProbabilityPolicy, or NamedPolicy")

    questions = decision.questions.values() if isinstance(decision, BundleDecision) else (decision,)
    for question in questions:
        if _primitive_kind(question) != policy_type:
            raise ValueError(f"{policy_type} policy is not compatible with {type(question).__name__}")


def _result_matches(decision: PrimitiveDecision, result: Any) -> bool:
    if isinstance(decision, NoulDecision):
        return isinstance(result, NoulResult)
    if isinstance(decision, ChoiceDecision):
        return isinstance(result, ChoiceResult)
    if isinstance(decision, ScoreDecision):
        return isinstance(result, ScoreResult)
    if isinstance(decision, BoxDecision):
        return isinstance(result, BoxResult)
    return False


def _validate_result(decision: Decision, result: Any) -> None:
    if isinstance(decision, BundleDecision):
        if not isinstance(result, BundleResult):
            raise TypeError(f"expected BundleResult, got {type(result).__name__}")
        if set(result.answers) != set(decision.questions):
            raise ValueError("bundle result answers do not match the decision questions")
        for name, child in decision.questions.items():
            if not _result_matches(child, result.answers[name]):
                raise TypeError(f"bundle answer {name!r} has an unexpected result type")
        return
    if not _result_matches(decision, result):
        raise TypeError(f"expected a result for {type(decision).__name__}, got {type(result).__name__}")


def _primitive_metrics(
    decision: PrimitiveDecision,
    cases: Sequence[EvaluationCase],
    results: Sequence[PrimitiveResult | None],
    policy: Policy | NamedPolicy | None,
) -> dict[str, Any]:
    if isinstance(decision, ChoiceDecision):
        return choice_metrics(cases, results, policy=policy)
    if isinstance(decision, NoulDecision):
        return noul_metrics(cases, results)
    if isinstance(decision, ScoreDecision):
        return score_metrics(cases, results)
    if isinstance(decision, BoxDecision):
        return box_metrics(cases, results)
    raise TypeError(f"unsupported primitive decision {type(decision).__name__}")


def _one_case_result(
    decision: PrimitiveDecision,
    case: EvaluationCase,
    expected: Any,
    result: PrimitiveResult | None,
    policy: Policy | NamedPolicy | None,
    *,
    has_expected: bool,
) -> EvaluationCaseResult:
    if result is None:
        return EvaluationCaseResult(id=case.id, expected=expected, prediction=None)

    _validate_result(decision, result)
    case_for_metrics = replace(case, expected=expected)
    metrics = _primitive_metrics(decision, [case_for_metrics], [result], policy) if has_expected else {}
    policy_passed = None
    if policy is not None:
        policy_passed = isinstance(apply_policy(result, policy), Accepted)

    if isinstance(result, ChoiceResult):
        expected_probability = result.probabilities.get(expected) if isinstance(expected, str) else None
        return EvaluationCaseResult(
            id=case.id,
            expected=expected,
            prediction=result.value,
            confidence=result.confidence,
            probabilities=result.probabilities,
            correct=bool(metrics["accuracy"]) if has_expected else None,
            policy_passed=policy_passed,
            metric_details={"expected_label_probability": expected_probability} if has_expected else {},
        )

    if isinstance(result, NoulResult):
        prediction = result.value >= 0.5
        return EvaluationCaseResult(
            id=case.id,
            expected=expected,
            prediction=prediction,
            probability=result.value,
            correct=prediction == expected if has_expected else None,
            policy_passed=policy_passed,
            metric_details={
                "threshold": metrics["threshold"],
                "brier_score": metrics["brier_score"],
                "log_loss": metrics["log_loss"],
            }
            if has_expected
            else {},
        )

    if isinstance(result, ScoreResult):
        error = result.value - expected if has_expected else None
        correct = bool(metrics["within_tolerance_rate"]) if has_expected else None
        details = (
            {
                "absolute_error": abs(error),
                "within_tolerance": correct,
                "level_accuracy": metrics["level_accuracy"],
            }
            if has_expected
            else {}
        )
        return EvaluationCaseResult(
            id=case.id,
            expected=expected,
            prediction=result.value,
            confidence=result.confidence,
            probabilities=result.probabilities,
            correct=correct,
            policy_passed=policy_passed,
            metric_details=details,
        )

    if isinstance(result, BoxResult):
        iou = metrics["mean_iou"] if has_expected else None
        threshold = case.min_iou
        correct = bool(metrics["fraction_above_min_iou"]) if has_expected and threshold is not None else None
        return EvaluationCaseResult(
            id=case.id,
            expected=expected,
            prediction=result.value,
            confidence=result.confidence,
            correct=correct,
            policy_passed=policy_passed,
            metric_details={"iou": iou, "required_min_iou": threshold} if has_expected else {},
        )

    raise TypeError(f"unsupported result {type(result).__name__}")


def _case_result(
    decision: Decision,
    case: EvaluationCase,
    result: PrimitiveResult | BundleResult,
    policy: Policy | NamedPolicy | None,
) -> EvaluationCaseResult:
    if not isinstance(decision, BundleDecision):
        return _one_case_result(decision, case, case.expected, result, policy, has_expected=True)

    if not isinstance(result, BundleResult):
        raise TypeError(f"expected BundleResult, got {type(result).__name__}")
    child_results: dict[str, EvaluationCaseResult] = {}
    for name, child_decision in decision.questions.items():
        has_expected = name in case.expected
        child_results[name] = _one_case_result(
            child_decision,
            case,
            case.expected[name] if has_expected else None,
            result.answers[name],
            policy,
            has_expected=has_expected,
        )
    return EvaluationCaseResult(
        id=case.id,
        expected=case.expected,
        prediction={name: value.prediction for name, value in child_results.items()},
        confidence={name: value.confidence for name, value in child_results.items()},
        probability={name: value.probability for name, value in child_results.items()},
        probabilities={name: value.probabilities for name, value in child_results.items()},
        correct={name: value.correct for name, value in child_results.items()},
        policy_passed=(
            {name: value.policy_passed for name, value in child_results.items()} if policy is not None else None
        ),
        metric_details={name: value.metric_details for name, value in child_results.items()},
    )


def _aggregate_metrics(
    decision: Decision,
    dataset: EvaluationDataset,
    batch: BatchResult[_EvaluatedCase],
    policy: Policy | NamedPolicy | None,
) -> dict[str, Any]:
    if not isinstance(decision, BundleDecision):
        results = [
            record.result.result if record.ok and record.result is not None else None for record in batch.records
        ]
        return _primitive_metrics(decision, dataset.cases, results, policy)

    metrics: dict[str, Any] = {}
    for name, child_decision in decision.questions.items():
        selected_cases: list[EvaluationCase] = []
        selected_results: list[PrimitiveResult | None] = []
        for case, record in zip(dataset.cases, batch.records, strict=True):
            if name not in case.expected:
                continue
            selected_cases.append(replace(case, expected=case.expected[name]))
            if not record.ok or record.result is None:
                selected_results.append(None)
            else:
                selected_results.append(record.result.result.answers[name])
        metrics[name] = _primitive_metrics(child_decision, selected_cases, selected_results, policy)
    return metrics


def _report(
    decision: Decision,
    dataset: EvaluationDataset,
    provider: str,
    model: str | None,
    requested_model: str | None,
    contract_identity: str,
    binding_identity: str,
    policy_identity: str | None,
    policy: Policy | NamedPolicy | None,
    batch: BatchResult[_EvaluatedCase],
) -> EvaluationReport:
    usage = {
        "input_tokens": batch.summary.input_tokens,
        "output_tokens": batch.summary.output_tokens,
        "total_tokens": batch.summary.input_tokens + batch.summary.output_tokens,
    }
    case_results = tuple(
        record.result.case_result
        if record.ok and record.result is not None
        else EvaluationCaseResult(id=record.id, expected=case.expected, prediction=None, error=record.error)
        for case, record in zip(dataset.cases, batch.records, strict=True)
    )
    return EvaluationReport(
        decision_name=decision.name,
        contract_hash=contract_identity,
        provider=provider,
        model=model,
        requested_model=requested_model,
        binding_hash=binding_identity,
        dataset_hash=dataset_hash(dataset),
        policy_hash=policy_identity,
        case_count=len(dataset.cases),
        usage=usage,
        metrics=_aggregate_metrics(decision, dataset, batch, policy),
        case_results=case_results,
    )


def _provider_name(engine: Any) -> str:
    name = getattr(getattr(engine, "provider", None), "name", None)
    if not isinstance(name, str) or not name:
        raise TypeError("evaluation engine must expose a provider with a nonempty name")
    return name


def _provider_binding_source(engine: Any) -> Any:
    return getattr(engine, "_profile", None) or getattr(engine, "_engine_profile", None) or engine.provider


def _validate_resolved_identity(
    decision: Decision,
    provider: str,
    policy: Policy | NamedPolicy | None,
    resolved: ResolvedDecision | None,
) -> None:
    if resolved is None:
        return
    if not isinstance(resolved, ResolvedDecision):
        raise TypeError("resolved must be a ResolvedDecision")
    if resolved.name != decision.name:
        raise ValueError(f"resolved context targets {resolved.name!r}, not {decision.name!r}")
    if resolved.provider.name != provider:
        raise ValueError("resolved provider does not match the evaluation engine")
    selected_policy_hash = policy_hash(policy) if policy is not None else None
    if resolved.policy_hash != selected_policy_hash:
        raise ValueError("resolved policy does not match the evaluation policy")


def _report_model(
    decision: Decision,
    batch: BatchResult[_EvaluatedCase],
    resolved: ResolvedDecision | None,
) -> str | None:
    models = {record.result.model for record in batch.records if record.ok and record.result is not None}
    if len(models) == 1:
        return next(iter(models))
    if models:
        return None
    return resolved.model if resolved is not None else decision.model


def _report_requested_model(
    decision: Decision,
    batch: BatchResult[_EvaluatedCase],
    resolved: ResolvedDecision | None,
) -> str | None:
    requested_models = {
        record.result.result.requested_model
        for record in batch.records
        if record.ok and record.result is not None and record.result.result.requested_model is not None
    }
    if len(requested_models) == 1:
        return next(iter(requested_models))
    if requested_models:
        return None
    return resolved.model if resolved is not None else decision.model


def _report_identities(
    decision: Decision,
    policy: Policy | NamedPolicy | None,
    binding_provider: Any,
    model: str | None,
    resolved: ResolvedDecision | None,
) -> tuple[str, str, str | None]:
    if resolved is not None:
        return resolved.contract_hash, resolved.binding_hash, resolved.policy_hash
    return (
        contract_hash(decision),
        binding_hash(binding_provider, model),
        policy_hash(policy) if policy is not None else None,
    )


def evaluate_dataset(
    decision: Decision,
    dataset: EvaluationDataset,
    engine: DecisionEngine,
    *,
    policy: Policy | NamedPolicy | None = None,
    concurrency: int = 1,
    fail_fast: bool = False,
    resolved: ResolvedDecision | None = None,
) -> EvaluationReport:
    """Evaluate cases with a synchronous engine on the caller thread.

    Synchronous calls are serialized. Use ``aevaluate_dataset`` with an async engine
    to realize concurrent provider requests. Both paths use ``amap`` for ordered,
    redacted per-case errors, fail-fast handling, and usage aggregation.
    """
    _validate_decision_dataset(decision, dataset)
    _validate_policy(decision, policy)
    provider = _provider_name(engine)
    _validate_resolved_identity(decision, provider, policy, resolved)
    binding_provider = _provider_binding_source(engine)
    evaluate = engine.evaluate
    if inspect.iscoroutinefunction(evaluate):
        raise TypeError("evaluate_dataset requires a synchronous engine; use aevaluate_dataset")
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("evaluate_dataset cannot run inside an event loop; use aevaluate_dataset")

    async def worker(case: EvaluationCase) -> _EvaluatedCase:
        result = evaluate(decision, state=case.state)
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise TypeError("synchronous engine evaluate returned an awaitable")
        _validate_result(decision, result)
        return _EvaluatedCase(result=result, case_result=_case_result(decision, case, result, policy))

    async def run() -> BatchResult[_EvaluatedCase]:
        return await amap(
            dataset.cases,
            worker,
            concurrency=concurrency,
            ids=[case.id for case in dataset.cases],
            fail_fast=fail_fast,
        )

    batch = asyncio.run(run())
    model = _report_model(decision, batch, resolved)
    identities = _report_identities(decision, policy, binding_provider, model, resolved)
    requested_model = _report_requested_model(decision, batch, resolved)
    return _report(
        decision,
        dataset,
        provider,
        model,
        requested_model,
        identities[0],
        identities[1],
        identities[2],
        policy,
        batch,
    )


async def aevaluate_dataset(
    decision: Decision,
    dataset: EvaluationDataset,
    engine: AsyncDecisionEngine,
    *,
    policy: Policy | NamedPolicy | None = None,
    concurrency: int = 4,
    fail_fast: bool = False,
    resolved: ResolvedDecision | None = None,
) -> EvaluationReport:
    """Evaluate cases through a native async engine with bounded concurrency."""
    _validate_decision_dataset(decision, dataset)
    _validate_policy(decision, policy)
    provider = _provider_name(engine)
    _validate_resolved_identity(decision, provider, policy, resolved)
    binding_provider = _provider_binding_source(engine)
    evaluate = engine.evaluate
    if not inspect.iscoroutinefunction(evaluate):
        raise TypeError("aevaluate_dataset requires a native async engine")

    async def worker(case: EvaluationCase) -> _EvaluatedCase:
        result = await evaluate(decision, state=case.state)
        _validate_result(decision, result)
        return _EvaluatedCase(result=result, case_result=_case_result(decision, case, result, policy))

    batch = await amap(
        dataset.cases,
        worker,
        concurrency=concurrency,
        ids=[case.id for case in dataset.cases],
        fail_fast=fail_fast,
    )
    model = _report_model(decision, batch, resolved)
    identities = _report_identities(decision, policy, binding_provider, model, resolved)
    requested_model = _report_requested_model(decision, batch, resolved)
    return _report(
        decision,
        dataset,
        provider,
        model,
        requested_model,
        identities[0],
        identities[1],
        identities[2],
        policy,
        batch,
    )
