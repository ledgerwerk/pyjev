"""Behavioral comparison of evaluation baselines."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from ..identity import canonical_hash
from ..output import format_json
from .baseline import EvaluationBaseline
from .report import EvaluationCaseResult

DiffStatus = Literal["improved", "regressed", "unchanged", "changed", "mixed"]


class EvaluationDiffError(ValueError):
    """Two evaluation baselines cannot be compared safely."""


class DatasetMismatchError(EvaluationDiffError):
    """Baselines were produced from different evaluation data."""


class CaseIDMismatchError(EvaluationDiffError):
    """Baselines do not contain the same case IDs."""


@dataclass(frozen=True, slots=True)
class CaseDiff:
    """The behavioral transition for one shared evaluation case."""

    id: str
    status: DiffStatus
    before: EvaluationCaseResult
    after: EvaluationCaseResult
    metric_diffs: tuple[MetricDiff, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "before": self.before.to_dict(),
            "after": self.after.to_dict(),
            "metrics": [metric.to_dict() for metric in self.metric_diffs],
        }


@dataclass(frozen=True, slots=True)
class MetricDiff:
    """A numeric metric change with its configured tolerance and direction."""

    name: str
    before: float
    after: float
    delta: float
    tolerance: float
    status: DiffStatus

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "before": self.before,
            "after": self.after,
            "delta": self.delta,
            "tolerance": self.tolerance,
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class EvaluationDiff:
    """A deterministic, case-ID-aligned comparison of two baselines."""

    decision_name: str
    dataset_hash: str
    baseline_identity: dict[str, Any]
    candidate_identity: dict[str, Any]
    tolerance: float
    metric_tolerances: dict[str, float]
    case_diffs: tuple[CaseDiff, ...]
    metric_diffs: tuple[MetricDiff, ...]

    @property
    def improved_count(self) -> int:
        return sum(case.status == "improved" for case in self.case_diffs)

    @property
    def regressed_count(self) -> int:
        return sum(case.status == "regressed" for case in self.case_diffs)

    @property
    def unchanged_count(self) -> int:
        return sum(case.status == "unchanged" for case in self.case_diffs)

    @property
    def changed_count(self) -> int:
        return sum(case.status in {"changed", "mixed"} for case in self.case_diffs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": "pyjev.evaluation.diff",
            "schema_version": 1,
            "decision_name": self.decision_name,
            "dataset_hash": self.dataset_hash,
            "baseline": self.baseline_identity,
            "candidate": self.candidate_identity,
            "tolerance": self.tolerance,
            "metric_tolerances": dict(sorted(self.metric_tolerances.items())),
            "summary": {
                "case_count": len(self.case_diffs),
                "improved": self.improved_count,
                "regressed": self.regressed_count,
                "unchanged": self.unchanged_count,
                "changed": self.changed_count,
            },
            "metrics": [metric.to_dict() for metric in self.metric_diffs],
            "cases": [case.to_dict() for case in self.case_diffs],
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize the comparison as deterministic JSON."""
        return format_json(self.to_dict(), indent=indent)


_METRIC_GOALS = {
    "accuracy": 1,
    "absolute_error": -1,
    "expected_label_probability": 1,
    "iou": 1,
    "accepted_coverage": 1,
    "within_tolerance_rate": 1,
    "fraction_above_min_iou": 1,
    "level_accuracy": 1,
    "mean_iou": 1,
    "median_iou": 1,
    "brier_score": -1,
    "log_loss": -1,
    "mae": -1,
    "rmse": -1,
    "selective_error": -1,
}


def _numeric_metrics(value: Any, prefix: str = "") -> dict[str, float]:
    if isinstance(value, Mapping):
        flattened: dict[str, float] = {}
        for key, child in value.items():
            name = f"{prefix}.{key}" if prefix else str(key)
            flattened.update(_numeric_metrics(child, name))
        return flattened
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return {}
    number = float(value)
    if not math.isfinite(number):
        return {}
    return {prefix: number}


def _metric_status(name: str, delta: float, tolerance: float) -> DiffStatus:
    if abs(delta) <= tolerance:
        return "unchanged"
    goal = _METRIC_GOALS.get(name.rsplit(".", maxsplit=1)[-1])
    if goal is None:
        return "changed"
    return "improved" if delta * goal > 0 else "regressed"


def _metric_diffs(
    baseline: EvaluationBaseline,
    candidate: EvaluationBaseline,
    *,
    tolerance: float,
    metric_tolerances: Mapping[str, float],
) -> tuple[MetricDiff, ...]:
    before_values = _numeric_metrics(baseline.metrics)
    after_values = _numeric_metrics(candidate.metrics)
    diffs = []
    for name in sorted(before_values.keys() & after_values.keys()):
        before = before_values[name]
        after = after_values[name]
        metric_tolerance = metric_tolerances.get(name, metric_tolerances.get(name.rsplit(".", 1)[-1], tolerance))
        delta = after - before
        diffs.append(
            MetricDiff(
                name=name,
                before=before,
                after=after,
                delta=delta,
                tolerance=metric_tolerance,
                status=_metric_status(name, delta, metric_tolerance),
            )
        )
    return tuple(diffs)


def _correctness_status(before: Any, after: Any) -> DiffStatus | None:
    if isinstance(before, bool) and isinstance(after, bool):
        if before == after:
            return "unchanged"
        return "improved" if after else "regressed"
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        if set(before) != set(after):
            return "changed"
        statuses = [_correctness_status(before[name], after[name]) for name in before]
        concrete = [status for status in statuses if status is not None]
        if not concrete or all(status == "unchanged" for status in concrete):
            return "unchanged" if len(concrete) == len(statuses) else None
        improved = any(status == "improved" for status in concrete)
        regressed = any(status == "regressed" for status in concrete)
        if improved and regressed:
            return "mixed"
        if improved:
            return "improved"
        if regressed:
            return "regressed"
        return "changed"
    if before is None and after is None:
        return "unchanged"
    return None


def _case_metric_values(value: Any, prefix: str = "") -> dict[str, float]:
    if not isinstance(value, Mapping):
        return {}
    metrics: dict[str, float] = {}
    for key, child in value.items():
        name = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(child, Mapping):
            metrics.update(_case_metric_values(child, name))
        elif key in _METRIC_GOALS and not isinstance(child, bool) and isinstance(child, (int, float)):
            number = float(child)
            if math.isfinite(number):
                metrics[name] = number
    return metrics


def _case_metric_diffs(
    before: EvaluationCaseResult,
    after: EvaluationCaseResult,
    *,
    tolerance: float,
    metric_tolerances: Mapping[str, float],
) -> tuple[MetricDiff, ...]:
    before_values = _case_metric_values(before.metric_details)
    after_values = _case_metric_values(after.metric_details)
    diffs = []
    for name in sorted(before_values.keys() & after_values.keys()):
        before_value = before_values[name]
        after_value = after_values[name]
        metric_tolerance = metric_tolerances.get(name, metric_tolerances.get(name.rsplit(".", 1)[-1], tolerance))
        delta = after_value - before_value
        diffs.append(
            MetricDiff(
                name=name,
                before=before_value,
                after=after_value,
                delta=delta,
                tolerance=metric_tolerance,
                status=_metric_status(name, delta, metric_tolerance),
            )
        )
    return tuple(diffs)


def _case_status(
    before: EvaluationCaseResult,
    after: EvaluationCaseResult,
    metric_diffs: tuple[MetricDiff, ...],
) -> DiffStatus:
    if before.error is not None or after.error is not None:
        if before.error is None:
            return "regressed"
        if after.error is None:
            return "improved"
        return "unchanged" if before.error == after.error else "changed"
    correctness = _correctness_status(before.correct, after.correct)
    if correctness in {"improved", "regressed", "mixed"}:
        return correctness
    if before.to_dict() == after.to_dict():
        return "unchanged"
    if metric_diffs:
        statuses = {metric.status for metric in metric_diffs}
        improved = "improved" in statuses
        regressed = "regressed" in statuses
        if improved and regressed:
            return "mixed"
        if improved:
            return "improved"
        if regressed:
            return "regressed"
        if statuses == {"unchanged"}:
            return "unchanged"
        return "changed"
    return "changed"


def _validate_tolerance(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"tolerance for {name!r} must be a finite nonnegative number")
    return float(value)


def _identity(baseline: EvaluationBaseline) -> dict[str, Any]:
    return {
        "contract_hash": baseline.contract_hash,
        "provider": baseline.provider,
        "model": baseline.model,
        "binding_hash": baseline.binding_hash,
        "dataset_hash": baseline.dataset_hash,
        "policy_hash": baseline.policy_hash,
    }


def diff_baselines(
    baseline: EvaluationBaseline,
    candidate: EvaluationBaseline,
    *,
    tolerance: float = 0.0,
    metric_tolerances: Mapping[str, float] | None = None,
) -> EvaluationDiff:
    """Compare reports by case ID and classify regressions with numeric tolerances.

    The decision and dataset must match. Provider, model, contract, binding, and policy
    identities are retained in the diff but may differ between the two baselines.
    """
    if not isinstance(baseline, EvaluationBaseline) or not isinstance(candidate, EvaluationBaseline):
        raise TypeError("baseline and candidate must be EvaluationBaseline values")
    tolerance = _validate_tolerance("default", tolerance)
    normalized_tolerances: dict[str, float] = {}
    for name, value in (metric_tolerances or {}).items():
        if not isinstance(name, str) or not name:
            raise ValueError("metric tolerance names must be nonempty strings")
        normalized_tolerances[name] = _validate_tolerance(name, value)
    if baseline.decision_name != candidate.decision_name:
        raise EvaluationDiffError("baselines target different decisions")

    before_cases = {case.id: case for case in baseline.case_results}
    after_cases = {case.id: case for case in candidate.case_results}
    missing_from_candidate = sorted(before_cases.keys() - after_cases.keys())
    missing_from_baseline = sorted(after_cases.keys() - before_cases.keys())
    if missing_from_candidate or missing_from_baseline:
        raise CaseIDMismatchError(
            "baseline case IDs differ: "
            f"missing from candidate={missing_from_candidate}, missing from baseline={missing_from_baseline}"
        )
    if baseline.dataset_hash != candidate.dataset_hash:
        raise DatasetMismatchError("baselines were produced from different evaluation datasets")
    for case_id in before_cases:
        if canonical_hash(before_cases[case_id].expected) != canonical_hash(after_cases[case_id].expected):
            raise DatasetMismatchError(f"expected value changed for case {case_id!r}")

    case_diffs = []
    for case_id in sorted(before_cases):
        before_case = before_cases[case_id]
        after_case = after_cases[case_id]
        case_metric_diffs = _case_metric_diffs(
            before_case,
            after_case,
            tolerance=tolerance,
            metric_tolerances=normalized_tolerances,
        )
        case_diffs.append(
            CaseDiff(
                id=case_id,
                status=_case_status(before_case, after_case, case_metric_diffs),
                before=before_case,
                after=after_case,
                metric_diffs=case_metric_diffs,
            )
        )
    case_diffs = tuple(case_diffs)
    return EvaluationDiff(
        decision_name=baseline.decision_name,
        dataset_hash=baseline.dataset_hash,
        baseline_identity=_identity(baseline),
        candidate_identity=_identity(candidate),
        tolerance=tolerance,
        metric_tolerances=normalized_tolerances,
        case_diffs=case_diffs,
        metric_diffs=_metric_diffs(
            baseline,
            candidate,
            tolerance=tolerance,
            metric_tolerances=normalized_tolerances,
        ),
    )
