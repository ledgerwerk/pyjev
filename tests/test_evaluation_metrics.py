from __future__ import annotations

import math

import pytest

from pyjev.evaluation.dataset import EvaluationCase
from pyjev.evaluation.metrics import box_metrics, choice_metrics, noul_metrics, score_metrics
from pyjev.policy import ConfidencePolicy
from pyjev.results import BoxResult, ChoiceResult, NoulResult, ScoreResult


def _case(case_id: str, expected: str) -> EvaluationCase:
    return EvaluationCase(id=case_id, state={}, expected=expected, source_state={})


def _result(value: str, confidence: float, probabilities: dict[str, float]) -> ChoiceResult:
    return ChoiceResult(
        value=value,
        confidence=confidence,
        probabilities=probabilities,
        model="offline",
        usage={},
        raw={},
    )


def test_choice_metrics_calculate_accuracy_confidence_log_loss_and_coverage() -> None:
    cases = [_case("one", "alpha"), _case("two", "beta"), _case("three", "beta")]
    results = [
        _result("alpha", 0.9, {"alpha": 0.8, "beta": 0.2}),
        _result("alpha", 0.6, {"alpha": 0.3, "beta": 0.7}),
        _result("alpha", 0.95, {"alpha": 1.0}),
    ]

    metrics = choice_metrics(cases, results, policy=ConfidencePolicy(minimum=0.8))

    assert metrics["case_count"] == 3
    assert metrics["accuracy"] == pytest.approx(1 / 3)
    assert metrics["mean_confidence"] == pytest.approx((0.9 + 0.6 + 0.95) / 3)
    assert metrics["log_loss"] == pytest.approx((-math.log(0.8) - math.log(0.7)) / 2)
    assert metrics["log_loss_count"] == 2
    assert metrics["accepted_coverage"] == pytest.approx(2 / 3)
    assert metrics["selective_error"] == pytest.approx(1 / 2)


def test_choice_log_loss_is_omitted_when_expected_probabilities_are_missing() -> None:
    cases = [_case("one", "alpha"), _case("two", "beta")]
    results = [
        _result("alpha", 0.8, {}),
        _result("beta", 0.9, {"alpha": 0.1}),
    ]

    metrics = choice_metrics(cases, results)

    assert metrics["log_loss"] is None
    assert metrics["log_loss_count"] == 0
    assert metrics["accepted_coverage"] is None
    assert metrics["selective_error"] is None


def test_choice_metrics_count_missing_results_as_incorrect_and_rejected() -> None:
    cases = [_case("one", "alpha"), _case("two", "beta")]
    results = [_result("alpha", 0.9, {"alpha": 0.9}), None]

    metrics = choice_metrics(cases, results, policy=ConfidencePolicy(minimum=0.5))

    assert metrics["accuracy"] == 0.5
    assert metrics["mean_confidence"] == 0.9
    assert metrics["accepted_coverage"] == 0.5
    assert metrics["selective_error"] == 0.0


def test_choice_metrics_clip_zero_expected_probability_and_handle_no_accepts() -> None:
    cases = [_case("one", "alpha")]
    result = _result("other", 0.4, {"alpha": 0.0})

    metrics = choice_metrics(cases, [result], policy=ConfidencePolicy(minimum=0.8))

    assert metrics["log_loss"] == pytest.approx(-math.log(1e-15))
    assert metrics["accepted_coverage"] == 0.0
    assert metrics["selective_error"] is None


def test_choice_metrics_reject_invalid_confidence_and_label_probabilities() -> None:
    case = _case("one", "alpha")
    for confidence in [float("nan"), 10**1000]:
        with pytest.raises(ValueError, match="finite number"):
            choice_metrics([case], [_result("alpha", confidence, {})])

    with pytest.raises(ValueError, match="expected-label probability"):
        choice_metrics([case], [_result("alpha", 0.8, {"alpha": 1.1})])


def test_choice_metrics_require_aligned_case_and_result_sequences() -> None:
    with pytest.raises(ValueError, match="same length"):
        choice_metrics([_case("one", "alpha")], [])


def _noul_result(value: float) -> NoulResult:
    return NoulResult(value=value, model="offline", usage={}, raw={})


def test_noul_metrics_exact_accuracy_brier_log_loss_and_calibration_buckets() -> None:
    cases = [
        _case("true-boundary", True),
        _case("false-boundary", False),
        _case("true-high", True),
        _case("false-low", False),
    ]
    results = [_noul_result(0.5), _noul_result(0.499), _noul_result(0.8), _noul_result(0.2)]

    metrics = noul_metrics(cases, results)

    assert metrics["case_count"] == 4
    assert metrics["threshold"] == 0.5
    assert metrics["accuracy"] == 1.0
    assert metrics["brier_score"] == pytest.approx((0.25 + 0.499**2 + 0.2**2 + 0.2**2) / 4)
    expected_log_loss = (-math.log(0.5) - math.log1p(-0.499) - math.log(0.8) - math.log1p(-0.2)) / 4
    assert metrics["log_loss"] == pytest.approx(expected_log_loss)
    assert metrics["mean_probability"] == pytest.approx(0.49975)

    buckets = metrics["calibration_buckets"]
    assert len(buckets) == 10
    assert buckets[4] == {
        "lower": 0.4,
        "upper": 0.5,
        "count": 1,
        "mean_probability": 0.499,
        "observed_rate": 0.0,
    }
    assert buckets[5] == {
        "lower": 0.5,
        "upper": 0.6,
        "count": 1,
        "mean_probability": 0.5,
        "observed_rate": 1.0,
    }


def test_noul_metrics_clip_extreme_probabilities_and_allow_custom_threshold() -> None:
    cases = [_case("zero", True), _case("one", False)]
    results = [_noul_result(0.0), _noul_result(1.0)]

    metrics = noul_metrics(cases, results)

    expected_log_loss = (-math.log(1e-15) - math.log1p(-(1 - 1e-15))) / 2
    assert metrics["accuracy"] == 0.0
    assert metrics["brier_score"] == 1.0
    assert metrics["log_loss"] == pytest.approx(expected_log_loss)
    assert metrics["mean_probability"] == 0.5
    assert metrics["calibration_buckets"][0]["count"] == 1
    assert metrics["calibration_buckets"][-1]["count"] == 1

    custom = noul_metrics([_case("threshold", False)], [_noul_result(0.55)], threshold=0.6, calibration_bins=2)
    assert custom["threshold"] == 0.6
    assert custom["calibration_bins"] == 2
    assert custom["accuracy"] == 1.0
    assert custom["calibration_buckets"][1]["observed_rate"] == 0.0


def test_noul_metrics_validate_types_and_exclude_missing_results_from_probability_means() -> None:
    cases = [_case("one", True), _case("two", False)]
    metrics = noul_metrics(cases, [None, _noul_result(0.4)])

    assert metrics["accuracy"] == 0.5
    assert metrics["brier_score"] == pytest.approx(0.16)
    assert metrics["mean_probability"] == 0.4
    assert sum(bucket["count"] for bucket in metrics["calibration_buckets"]) == 1

    with pytest.raises(ValueError, match="non-Boolean"):
        noul_metrics([_case("invalid", 1)], [_noul_result(0.5)])
    with pytest.raises(ValueError, match="classification threshold"):
        noul_metrics([_case("one", True)], [_noul_result(0.5)], threshold=1.1)
    with pytest.raises(ValueError, match="positive integer"):
        noul_metrics([_case("one", True)], [_noul_result(0.5)], calibration_bins=0)


def _score_case(case_id: str, expected: int | float, tolerance: float | None = None) -> EvaluationCase:
    return EvaluationCase(id=case_id, state={}, expected=expected, source_state={}, tolerance=tolerance)


def _score_result(value: float, confidence: float, probabilities: dict[int, float]) -> ScoreResult:
    return ScoreResult(
        value=value,
        confidence=confidence,
        probabilities=probabilities,
        legend={},
        model="offline",
        usage={},
        raw={},
    )


def test_score_metrics_calculate_errors_tolerance_confidence_and_level_accuracy() -> None:
    cases = [
        _score_case("level-four", 4, 0.5),
        _score_case("level-three", 3.0, 0.4),
        _score_case("fractional", 2.5, 0.5),
    ]
    results = [
        _score_result(4.5, 0.9, {4: 0.6, 3: 0.4}),
        _score_result(2.6, 0.8, {2: 0.8, 3: 0.2}),
        _score_result(2.0, 0.7, {2: 0.5, 3: 0.5}),
    ]

    metrics = score_metrics(cases, results)

    assert metrics["case_count"] == 3
    assert metrics["mae"] == pytest.approx((0.5 + 0.4 + 0.5) / 3)
    assert metrics["rmse"] == pytest.approx(math.sqrt(0.22))
    assert metrics["within_tolerance_rate"] == 1.0
    assert metrics["mean_confidence"] == pytest.approx(0.8)
    assert metrics["level_accuracy"] == 0.5
    assert metrics["level_accuracy_count"] == 2


def test_score_metrics_use_exact_match_without_case_tolerance_and_skip_missing_levels() -> None:
    cases = [_score_case("exact", 2), _score_case("fractional", 2.5)]
    results = [_score_result(2.0, 0.7, {}), _score_result(2.0, 0.8, {})]

    metrics = score_metrics(cases, results)

    assert metrics["within_tolerance_rate"] == 0.5
    assert metrics["level_accuracy"] is None
    assert metrics["level_accuracy_count"] == 0


def test_score_metrics_count_missing_results_outside_tolerance() -> None:
    cases = [_score_case("missing", 1), _score_case("available", 2)]
    results = [None, _score_result(2.0, 0.8, {})]

    metrics = score_metrics(cases, results)

    assert metrics["mae"] == 0.0
    assert metrics["rmse"] == 0.0
    assert metrics["within_tolerance_rate"] == 0.5
    assert metrics["mean_confidence"] == 0.8


def test_score_metrics_validate_tolerance_and_use_lowest_level_for_probability_ties() -> None:
    case = _score_case("tied", 2)
    result = _score_result(2.0, 0.8, {3: 0.5, 2: 0.5})
    assert score_metrics([case], [result])["level_accuracy"] == 1.0

    with pytest.raises(ValueError, match="tolerance must be nonnegative"):
        score_metrics([_score_case("invalid", 2, -0.1)], [result])


def _box_case(case_id: str, expected: dict[str, float], min_iou: float | None = None) -> EvaluationCase:
    return EvaluationCase(id=case_id, state={}, expected=expected, source_state={}, min_iou=min_iou)


def _box_result(value: dict[str, float], confidence: float | None = None) -> BoxResult:
    return BoxResult(value=value, confidence=confidence, model="offline", usage={}, raw={})


def test_box_metrics_calculate_identical_disjoint_partial_iou_and_required_threshold() -> None:
    small = {"top": 0.0, "bottom": 0.5, "left": 0.0, "right": 0.5}
    disjoint = {"top": 0.5, "bottom": 1.0, "left": 0.5, "right": 1.0}
    full = {"top": 0.0, "bottom": 1.0, "left": 0.0, "right": 1.0}
    quarter = {"top": 0.5, "bottom": 1.0, "left": 0.5, "right": 1.0}
    cases = [_box_case("identical", small), _box_case("disjoint", small), _box_case("partial", full)]
    results = [_box_result(small, 0.8), _box_result(disjoint, 0.6), _box_result(quarter)]

    metrics = box_metrics(cases, results, required_min_iou=0.5)
    assert box_metrics([cases[0]], [results[0]])["mean_iou"] == 1.0
    assert box_metrics([cases[1]], [results[1]])["mean_iou"] == 0.0
    assert box_metrics([cases[2]], [results[2]])["mean_iou"] == 0.25

    assert metrics["case_count"] == 3
    assert metrics["mean_iou"] == pytest.approx(5 / 12)
    assert metrics["median_iou"] == 0.25
    assert metrics["fraction_above_min_iou"] == pytest.approx(1 / 3)
    assert metrics["required_min_iou"] == 0.5
    assert metrics["min_iou_thresholds"] == [0.5, 0.5, 0.5]
    assert metrics["thresholded_case_count"] == 3
    assert metrics["mean_confidence"] == 0.7


def test_box_metrics_use_case_threshold_overrides_and_count_missing_results_as_failures() -> None:
    full = {"top": 0.0, "bottom": 1.0, "left": 0.0, "right": 1.0}
    quarter = {"top": 0.5, "bottom": 1.0, "left": 0.5, "right": 1.0}

    overridden = box_metrics(
        [_box_case("partial", full, min_iou=0.25)],
        [_box_result(quarter, 0.8)],
        required_min_iou=0.9,
    )
    assert overridden["fraction_above_min_iou"] == 1.0
    assert overridden["min_iou_thresholds"] == [0.25]

    missing = box_metrics([_box_case("missing", full)], [None], required_min_iou=0.5)
    assert missing["fraction_above_min_iou"] == 0.0
    assert missing["mean_iou"] is None
    assert missing["mean_confidence"] is None

    without_threshold = box_metrics([_box_case("unthresholded", full)], [_box_result(full)])
    assert without_threshold["fraction_above_min_iou"] is None
    assert without_threshold["thresholded_case_count"] == 0


def test_box_metrics_reject_invalid_coordinates_and_thresholds() -> None:
    valid = {"top": 0.0, "bottom": 1.0, "left": 0.0, "right": 1.0}
    zero_area = {"top": 0.5, "bottom": 0.5, "left": 0.0, "right": 1.0}
    outside = {**valid, "right": 1.1}

    with pytest.raises(ValueError, match="positive area"):
        box_metrics([_box_case("invalid-expected", zero_area)], [_box_result(valid)])
    with pytest.raises(ValueError, match="between 0 and 1"):
        box_metrics([_box_case("invalid-result", valid)], [_box_result(outside)])
    with pytest.raises(ValueError, match="required minimum IoU"):
        box_metrics([_box_case("invalid-threshold", valid)], [_box_result(valid)], required_min_iou=1.1)
