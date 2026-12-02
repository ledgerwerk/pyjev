"""Deterministic empirical threshold calibration for evaluation reports."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from ..output import format_json
from ..policy import ConfidencePolicy, Policy, ProbabilityPolicy, policy_to_dict
from .report import EvaluationReport

CalibrationSignal = Literal["confidence", "noul_probability"]
Comparator = Literal["at_least", "at_most"]
CalibrationStatus = Literal["selected", "no_valid_samples", "minimum_accepted_not_met", "target_error_unattainable"]


class CalibrationError(ValueError):
    """Calibration input is invalid or does not meet the requested constraints."""


@dataclass(frozen=True, slots=True)
class CalibrationThreshold:
    """Observed empirical outcomes for one inclusive threshold candidate."""

    threshold: float
    accepted_count: int
    error_count: int
    empirical_error: float | None
    meets_target: bool
    meets_minimum_accepted: bool

    def to_dict(self) -> dict[str, float | int | bool | None]:
        return {
            "threshold": self.threshold,
            "accepted_count": self.accepted_count,
            "error_count": self.error_count,
            "empirical_error": self.empirical_error,
            "meets_target": self.meets_target,
            "meets_minimum_accepted": self.meets_minimum_accepted,
        }


@dataclass(frozen=True, slots=True)
class CalibrationResult:
    """A threshold table and optional policy selected from empirical observations."""

    decision_name: str
    contract_hash: str
    provider: str
    model: str | None
    binding_hash: str
    dataset_hash: str
    signal: CalibrationSignal
    comparator: Comparator
    target_error_rate: float
    min_accepted: int
    case_count: int
    eligible_count: int
    status: CalibrationStatus
    threshold_table: tuple[CalibrationThreshold, ...]
    selected_threshold: float | None
    accepted_count: int | None
    error_count: int | None
    empirical_error: float | None
    policy: Policy | None

    requested_model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return reproducible calibration evidence without state or raw provider data."""
        return {
            "format": "pyjev-calibration",
            "schema_version": 1,
            "decision_name": self.decision_name,
            "contract_hash": self.contract_hash,
            "provider": self.provider,
            "model": self.model,
            "requested_model": self.requested_model,
            "binding_hash": self.binding_hash,
            "dataset_hash": self.dataset_hash,
            "signal": self.signal,
            "comparator": self.comparator,
            "target_error_rate": self.target_error_rate,
            "min_accepted": self.min_accepted,
            "case_count": self.case_count,
            "eligible_count": self.eligible_count,
            "excluded_count": self.case_count - self.eligible_count,
            "status": self.status,
            "selected_threshold": self.selected_threshold,
            "accepted_count": self.accepted_count,
            "error_count": self.error_count,
            "empirical_error": self.empirical_error,
            "error_basis": "Observed errors are empirical for accepted cases only; no statistical guarantee.",
            "policy": policy_to_dict(self.policy) if self.policy is not None else None,
            "threshold_table": [row.to_dict() for row in self.threshold_table],
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize stable JSON calibration evidence."""
        return format_json(self.to_dict(), indent=indent)


def _unit_interval(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CalibrationError(f"{label} must be a finite number between 0 and 1")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite or not 0 <= value <= 1:
        raise CalibrationError(f"{label} must be a finite number between 0 and 1")
    return float(value)


def _validate_inputs(report: EvaluationReport, target_error_rate: float, min_accepted: int) -> float:
    if not isinstance(report, EvaluationReport):
        raise TypeError("report must be an EvaluationReport")
    if report.case_count != len(report.case_results):
        raise CalibrationError("report case_count must match its case results")
    target = _unit_interval(target_error_rate, "target_error_rate")
    if isinstance(min_accepted, bool) or not isinstance(min_accepted, int) or min_accepted < 1:
        raise CalibrationError("min_accepted must be a positive integer")
    return target


def _threshold_table(
    observations: Sequence[tuple[float, bool]],
    *,
    comparator: Comparator,
    target_error_rate: float,
    min_accepted: int,
) -> tuple[CalibrationThreshold, ...]:
    candidates = sorted({0.0, 1.0, *(score for score, _ in observations)})
    rows = []
    for threshold in candidates:
        if comparator == "at_least":
            accepted_errors = [is_error for score, is_error in observations if score >= threshold]
        else:
            accepted_errors = [is_error for score, is_error in observations if score <= threshold]
        accepted_count = len(accepted_errors)
        error_count = sum(accepted_errors)
        empirical_error = error_count / accepted_count if accepted_count else None
        rows.append(
            CalibrationThreshold(
                threshold=threshold,
                accepted_count=accepted_count,
                error_count=error_count,
                empirical_error=empirical_error,
                meets_target=empirical_error is not None and empirical_error <= target_error_rate,
                meets_minimum_accepted=accepted_count >= min_accepted,
            )
        )
    return tuple(rows)


def _calibrate(
    report: EvaluationReport,
    *,
    signal: CalibrationSignal,
    comparator: Comparator,
    target_error_rate: float,
    min_accepted: int,
    observations: Sequence[tuple[float, bool]],
    policy_factory: Callable[[float], Policy],
) -> CalibrationResult:
    table = _threshold_table(
        observations,
        comparator=comparator,
        target_error_rate=target_error_rate,
        min_accepted=min_accepted,
    )
    feasible = [row for row in table if row.meets_target and row.meets_minimum_accepted]
    if feasible:
        tie_threshold = (lambda row: row.threshold) if comparator == "at_least" else (lambda row: -row.threshold)
        selected = max(feasible, key=lambda row: (row.accepted_count, tie_threshold(row)))
        status: CalibrationStatus = "selected"
        policy = policy_factory(selected.threshold)
    else:
        selected = None
        policy = None
        if not observations:
            status = "no_valid_samples"
        elif not any(row.meets_minimum_accepted for row in table):
            status = "minimum_accepted_not_met"
        else:
            status = "target_error_unattainable"
    return CalibrationResult(
        decision_name=report.decision_name,
        contract_hash=report.contract_hash,
        provider=report.provider,
        model=report.model,
        requested_model=report.requested_model,
        binding_hash=report.binding_hash,
        dataset_hash=report.dataset_hash,
        signal=signal,
        comparator=comparator,
        target_error_rate=target_error_rate,
        min_accepted=min_accepted,
        case_count=report.case_count,
        eligible_count=len(observations),
        status=status,
        threshold_table=table,
        selected_threshold=selected.threshold if selected is not None else None,
        accepted_count=selected.accepted_count if selected is not None else None,
        error_count=selected.error_count if selected is not None else None,
        empirical_error=selected.empirical_error if selected is not None else None,
        policy=policy,
    )


def calibrate_confidence(
    report: EvaluationReport,
    target_error_rate: float,
    *,
    min_accepted: int = 1,
) -> CalibrationResult:
    """Select an inclusive confidence floor from observed correctness and error rates.

    The selected policy maximizes accepted calibration cases under the empirical error
    target and minimum accepted count. Equal-score cases are always accepted together.
    """
    target = _validate_inputs(report, target_error_rate, min_accepted)
    observations = []
    for case in report.case_results:
        if case.error is not None or case.correct is None or case.confidence is None:
            continue
        if not isinstance(case.correct, bool):
            raise CalibrationError(f"case {case.id!r} correctness must be Boolean or null")
        observations.append((_unit_interval(case.confidence, f"case {case.id!r} confidence"), not case.correct))
    return _calibrate(
        report,
        signal="confidence",
        comparator="at_least",
        target_error_rate=target,
        min_accepted=min_accepted,
        observations=observations,
        policy_factory=ConfidencePolicy,
    )


def calibrate_noul_probability(
    report: EvaluationReport,
    target_error_rate: float,
    *,
    comparator: Comparator = "at_least",
    min_accepted: int = 1,
) -> CalibrationResult:
    """Select a Noul probability gate using empirical false-acceptance error.

    ``at_least`` accepts positive predictions and counts observed negative labels as
    errors. ``at_most`` accepts negative predictions and counts observed positive labels
    as errors. Threshold comparisons are inclusive, so probability ties stay together.
    """
    target = _validate_inputs(report, target_error_rate, min_accepted)
    if comparator not in ("at_least", "at_most"):
        raise CalibrationError("comparator must be 'at_least' or 'at_most'")
    observations = []
    for case in report.case_results:
        if case.error is not None or case.probability is None:
            continue
        if not isinstance(case.expected, bool):
            raise CalibrationError(f"case {case.id!r} expected value must be Boolean")
        probability = _unit_interval(case.probability, f"case {case.id!r} probability")
        is_error = not case.expected if comparator == "at_least" else case.expected
        observations.append((probability, is_error))

    def make_policy(threshold: float) -> Policy:
        if comparator == "at_least":
            return ProbabilityPolicy(at_least=threshold)
        return ProbabilityPolicy(at_most=threshold)

    return _calibrate(
        report,
        signal="noul_probability",
        comparator=comparator,
        target_error_rate=target,
        min_accepted=min_accepted,
        observations=observations,
        policy_factory=make_policy,
    )
