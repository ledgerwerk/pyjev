from dataclasses import replace

import pytest

from pyjev.evaluation import (
    CaseIDMismatchError,
    DatasetMismatchError,
    EvaluationBaseline,
    EvaluationCaseResult,
    EvaluationDiffError,
    diff_baselines,
)


def case_result(case_id: str, *, correct: bool | None, expected: str = "yes") -> EvaluationCaseResult:
    prediction = expected if correct else "other"
    return EvaluationCaseResult(
        id=case_id,
        expected=expected,
        prediction=prediction,
        correct=correct,
    )


def baseline(
    cases: tuple[EvaluationCaseResult, ...],
    *,
    dataset_hash: str = "dataset-identity",
    decision_name: str = "route",
    metrics: dict | None = None,
) -> EvaluationBaseline:
    return EvaluationBaseline(
        decision_name=decision_name,
        contract_hash="contract-identity",
        provider="typesafe",
        model="model-a",
        binding_hash="binding-identity",
        dataset_hash=dataset_hash,
        policy_hash=None,
        case_count=len(cases),
        usage={"input_tokens": 1, "output_tokens": 2, "total_tokens": 3},
        metrics=metrics or {},
        case_results=cases,
    )


@pytest.mark.parametrize(
    ("before_correct", "after_correct", "expected_status"),
    [
        (False, False, "unchanged"),
        (False, True, "improved"),
        (True, False, "regressed"),
        (True, True, "unchanged"),
    ],
)
def test_diff_classifies_all_correctness_transitions(
    before_correct: bool,
    after_correct: bool,
    expected_status: str,
) -> None:
    before = baseline((case_result("case-1", correct=before_correct),))
    after = baseline((case_result("case-1", correct=after_correct),))

    result = diff_baselines(before, after)

    assert result.case_diffs[0].status == expected_status
    assert result.to_dict()["summary"][expected_status] == 1


def test_diff_aligns_cases_by_id_and_reports_continuous_metric_tolerances() -> None:
    before = baseline(
        (case_result("case-b", correct=True), case_result("case-a", correct=False)),
        metrics={"mae": 0.8, "rmse": 1.0, "box": {"mean_iou": 0.7}},
    )
    after = baseline(
        (case_result("case-a", correct=False), case_result("case-b", correct=True)),
        metrics={"mae": 0.5, "rmse": 1.1, "box": {"mean_iou": 0.8}},
    )

    result = diff_baselines(before, after, tolerance=0.05, metric_tolerances={"rmse": 0.2})

    assert [case.id for case in result.case_diffs] == ["case-a", "case-b"]
    assert [case.status for case in result.case_diffs] == ["unchanged", "unchanged"]
    metric_statuses = {metric.name: metric.status for metric in result.metric_diffs}
    assert metric_statuses == {"box.mean_iou": "improved", "mae": "improved", "rmse": "unchanged"}


def test_diff_reports_continuous_regression_and_tolerates_small_changes() -> None:
    before = baseline((), metrics={"mae": 0.5, "rmse": 1.0})
    after = baseline((), metrics={"mae": 0.8, "rmse": 1.1})

    result = diff_baselines(before, after, metric_tolerances={"mae": 0.05, "rmse": 0.2})

    assert {metric.name: metric.status for metric in result.metric_diffs} == {
        "mae": "regressed",
        "rmse": "unchanged",
    }


@pytest.mark.parametrize(
    ("candidate_error", "expected_status"),
    [(1.0, "improved"), (3.0, "regressed"), (2.05, "unchanged")],
)
def test_diff_classifies_continuous_case_errors_with_tolerance(candidate_error: float, expected_status: str) -> None:
    before_case = EvaluationCaseResult(
        id="score-case",
        expected=10.0,
        prediction=12.0,
        correct=True,
        metric_details={"absolute_error": 2.0},
    )
    after_case = EvaluationCaseResult(
        id="score-case",
        expected=10.0,
        prediction=10.0 + candidate_error,
        correct=True,
        metric_details={"absolute_error": candidate_error},
    )

    result = diff_baselines(baseline((before_case,)), baseline((after_case,)), tolerance=0.1)

    assert result.case_diffs[0].status == expected_status
    assert result.case_diffs[0].metric_diffs[0].status == expected_status


def test_diff_rejects_different_datasets_and_expected_values() -> None:
    before = baseline((case_result("case-1", correct=True),))
    changed_identity = baseline((case_result("case-1", correct=True),), dataset_hash="other-dataset")
    with pytest.raises(DatasetMismatchError, match="different evaluation datasets"):
        diff_baselines(before, changed_identity)

    changed_expected = baseline((case_result("case-1", correct=True, expected="billing"),))
    with pytest.raises(DatasetMismatchError, match="expected value changed"):
        diff_baselines(before, changed_expected)


def test_diff_rejects_missing_case_ids_and_different_decisions() -> None:
    before = baseline((case_result("case-1", correct=True), case_result("case-2", correct=False)))
    after = baseline((case_result("case-1", correct=True),))
    with pytest.raises(CaseIDMismatchError, match="missing from candidate=.*case-2"):
        diff_baselines(before, after)
    with pytest.raises(CaseIDMismatchError, match="missing from baseline=.*case-2"):
        diff_baselines(after, before)

    other_decision = replace(before, decision_name="other")
    with pytest.raises(EvaluationDiffError, match="different decisions"):
        diff_baselines(before, other_decision)


def test_diff_validates_numeric_tolerances() -> None:
    report = baseline(())
    with pytest.raises(ValueError, match="finite nonnegative"):
        diff_baselines(report, report, tolerance=-0.1)
    with pytest.raises(ValueError, match="finite nonnegative"):
        diff_baselines(report, report, metric_tolerances={"mae": float("nan")})
