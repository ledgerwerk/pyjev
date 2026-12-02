import json

import pytest

from pyjev.evaluation import (
    CalibrationError,
    EvaluationCaseResult,
    EvaluationReport,
    calibrate_confidence,
    calibrate_noul_probability,
)
from pyjev.policy import ConfidencePolicy, ProbabilityPolicy


def _report(case_results: tuple[EvaluationCaseResult, ...]) -> EvaluationReport:
    return EvaluationReport(
        decision_name="route",
        contract_hash="contract-hash",
        provider="typesafe",
        model="calibration-model",
        binding_hash="binding-hash",
        requested_model="calibration-requested-model",
        dataset_hash="dataset-hash",
        policy_hash=None,
        case_count=len(case_results),
        usage={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
        metrics={},
        case_results=case_results,
    )


def _confidence_report(observations: tuple[tuple[float | None, bool | None], ...]) -> EvaluationReport:
    return _report(
        tuple(
            EvaluationCaseResult(
                id=f"case-{index}",
                expected=True,
                prediction=None,
                confidence=confidence,
                correct=correct,
                metric_details={"private_detail": "not serialized"},
            )
            for index, (confidence, correct) in enumerate(observations)
        )
    )


def _noul_report(observations: tuple[tuple[float, bool], ...]) -> EvaluationReport:
    return _report(
        tuple(
            EvaluationCaseResult(
                id=f"case-{index}",
                expected=expected,
                prediction=probability >= 0.5,
                probability=probability,
                correct=(probability >= 0.5) == expected,
            )
            for index, (probability, expected) in enumerate(observations)
        )
    )


def test_confidence_calibration_selects_deterministic_threshold_and_reports_ties() -> None:
    report = _confidence_report(((0.9, True), (0.9, True), (0.7, False), (0.5, True)))

    calibrated = calibrate_confidence(report, 0.0, min_accepted=1)
    repeated = calibrate_confidence(report, 0.0, min_accepted=1)

    assert calibrated == repeated
    assert calibrated.status == "selected"
    assert calibrated.selected_threshold == 0.9
    assert calibrated.accepted_count == 2
    assert calibrated.error_count == 0
    assert calibrated.empirical_error == 0
    assert calibrated.policy == ConfidencePolicy(0.9)
    assert [(row.threshold, row.accepted_count) for row in calibrated.threshold_table] == [
        (0.0, 4),
        (0.5, 4),
        (0.7, 3),
        (0.9, 2),
        (1.0, 0),
    ]
    assert calibrated.threshold_table[-1].empirical_error is None
    assert "private_detail" not in calibrated.to_json()
    assert calibrated.to_dict()["format"] == "pyjev-calibration"
    assert calibrated.to_dict()["schema_version"] == 1
    assert calibrated.to_dict()["requested_model"] == "calibration-requested-model"
    assert "no statistical guarantee" in calibrated.to_dict()["error_basis"]


def test_confidence_threshold_does_not_split_equal_confidence_ties() -> None:
    calibrated = calibrate_confidence(_confidence_report(((0.8, True), (0.8, False), (0.6, True))), 0.5, min_accepted=2)

    tied = next(row for row in calibrated.threshold_table if row.threshold == 0.8)
    assert tied.accepted_count == 2
    assert tied.error_count == 1
    assert calibrated.selected_threshold == 0.6
    assert calibrated.accepted_count == 3


def test_calibration_handles_zero_accepted_cases_without_division_by_zero() -> None:
    calibrated = calibrate_confidence(_confidence_report(((None, None),)), 0.1, min_accepted=1)

    assert calibrated.status == "no_valid_samples"
    assert calibrated.eligible_count == 0
    assert calibrated.selected_threshold is None
    assert calibrated.policy is None
    assert [(row.accepted_count, row.empirical_error) for row in calibrated.threshold_table] == [(0, None), (0, None)]


def test_calibration_reports_impossible_targets_and_minimum_sample_constraints() -> None:
    report = _confidence_report(((0.9, False), (0.8, False)))

    impossible = calibrate_confidence(report, 0.0, min_accepted=1)
    undersampled = calibrate_confidence(_confidence_report(((0.9, True),)), 0.0, min_accepted=2)

    assert impossible.status == "target_error_unattainable"
    assert impossible.policy is None
    assert {row.empirical_error for row in impossible.threshold_table if row.accepted_count} == {1.0}
    assert undersampled.status == "minimum_accepted_not_met"
    assert undersampled.policy is None


def test_noul_probability_calibration_supports_both_inclusive_gates() -> None:
    report = _noul_report(((0.9, True), (0.8, False), (0.2, True), (0.1, False)))

    positive = calibrate_noul_probability(report, 0.0, comparator="at_least", min_accepted=1)
    negative = calibrate_noul_probability(report, 0.0, comparator="at_most", min_accepted=1)

    assert positive.selected_threshold == 0.9
    assert positive.accepted_count == 1
    assert positive.error_count == 0
    assert positive.policy == ProbabilityPolicy(at_least=0.9)
    assert negative.selected_threshold == 0.1
    assert negative.accepted_count == 1
    assert negative.error_count == 0
    assert negative.policy == ProbabilityPolicy(at_most=0.1)
    assert json.loads(positive.to_json())["policy"] == {"type": "probability", "at_least": 0.9}


def test_calibration_rejects_invalid_targets_counts_and_comparators() -> None:
    report = _confidence_report(((0.5, True),))

    with pytest.raises(CalibrationError, match="target_error_rate"):
        calibrate_confidence(report, True)
    with pytest.raises(CalibrationError, match="min_accepted"):
        calibrate_confidence(report, 0.1, min_accepted=0)
    with pytest.raises(CalibrationError, match="comparator"):
        calibrate_noul_probability(_noul_report(((0.5, True),)), 0.1, comparator="equal")  # type: ignore[arg-type]
