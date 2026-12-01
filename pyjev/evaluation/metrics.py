"""Primitive-specific deterministic evaluation metrics."""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from typing import Any

from ..decisions import NamedPolicy
from ..pipeline import Accepted
from ..policy import Policy, apply_policy
from ..results import BoxResult, ChoiceResult, NoulResult, ScoreResult
from .dataset import EvaluationCase

_LOG_EPSILON = 1e-15


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    try:
        is_finite = math.isfinite(value)
    except OverflowError:
        is_finite = False
    if not is_finite:
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def _probability(value: Any, label: str) -> float:
    probability = _finite_number(value, label)
    if not 0 <= probability <= 1:
        raise ValueError(f"{label} must be between 0 and 1")
    return probability


def choice_metrics(
    cases: Sequence[EvaluationCase],
    results: Sequence[ChoiceResult | None],
    *,
    policy: Policy | NamedPolicy | None = None,
) -> dict[str, int | float | None]:
    """Calculate Choice accuracy, confidence, log loss, and optional policy coverage.

    Missing results count as incorrect cases and rejected policy cases. Mean confidence
    and log loss use only successful results, with log loss further limited to cases
    whose expected label has a reported probability. Probabilities of zero are clipped
    at ``1e-15`` so the result remains finite and JSON serializable.
    """
    if len(cases) != len(results):
        raise ValueError("cases and results must have the same length")

    correct = 0
    accepted_count = 0
    accepted_errors = 0
    confidences: list[float] = []
    losses: list[float] = []

    for case, result in zip(cases, results, strict=True):
        expected = case.expected
        if not isinstance(expected, str):
            raise ValueError(f"case {case.id!r} has a non-string Choice expectation")
        if result is None:
            continue
        if not isinstance(result, ChoiceResult):
            raise TypeError(f"case {case.id!r} has a non-Choice result: {type(result).__name__}")

        is_correct = result.value == expected
        correct += is_correct
        confidence = _probability(result.confidence, f"case {case.id!r} confidence")
        confidences.append(confidence)

        if isinstance(result.probabilities, Mapping) and expected in result.probabilities:
            expected_probability = _probability(
                result.probabilities[expected], f"case {case.id!r} expected-label probability"
            )
            losses.append(-math.log(max(expected_probability, _LOG_EPSILON)))

        if policy is not None:
            outcome = apply_policy(result, policy)
            if isinstance(outcome, Accepted):
                accepted_count += 1
                accepted_errors += not is_correct

    case_count = len(cases)
    return {
        "case_count": case_count,
        "accuracy": correct / case_count if case_count else None,
        "mean_confidence": math.fsum(confidences) / len(confidences) if confidences else None,
        "log_loss": math.fsum(losses) / len(losses) if losses else None,
        "log_loss_count": len(losses),
        "accepted_coverage": accepted_count / case_count if policy is not None and case_count else None,
        "selective_error": accepted_errors / accepted_count if accepted_count else None,
    }


def noul_metrics(
    cases: Sequence[EvaluationCase],
    results: Sequence[NoulResult | None],
    *,
    threshold: float = 0.5,
    calibration_bins: int = 10,
) -> dict[str, Any]:
    """Calculate Boolean accuracy, Brier score, clipped log loss, and calibration buckets."""
    if len(cases) != len(results):
        raise ValueError("cases and results must have the same length")
    threshold = _probability(threshold, "classification threshold")
    if isinstance(calibration_bins, bool) or not isinstance(calibration_bins, int) or calibration_bins < 1:
        raise ValueError("calibration_bins must be a positive integer")

    correct = 0
    probabilities: list[float] = []
    brier_scores: list[float] = []
    losses: list[float] = []
    bucket_probabilities: list[list[float]] = [[] for _ in range(calibration_bins)]
    bucket_outcomes: list[list[bool]] = [[] for _ in range(calibration_bins)]

    for case, result in zip(cases, results, strict=True):
        expected = case.expected
        if not isinstance(expected, bool):
            raise ValueError(f"case {case.id!r} has a non-Boolean Noul expectation")
        if result is None:
            continue
        if not isinstance(result, NoulResult):
            raise TypeError(f"case {case.id!r} has a non-Noul result: {type(result).__name__}")

        probability = _probability(result.value, f"case {case.id!r} probability")
        probabilities.append(probability)
        correct += (probability >= threshold) == expected
        target = float(expected)
        brier_scores.append((probability - target) ** 2)
        clipped = min(max(probability, _LOG_EPSILON), 1 - _LOG_EPSILON)
        losses.append(-(target * math.log(clipped) + (1 - target) * math.log1p(-clipped)))

        bucket_index = min(int(probability * calibration_bins), calibration_bins - 1)
        bucket_probabilities[bucket_index].append(probability)
        bucket_outcomes[bucket_index].append(expected)

    calibration = []
    for index, (bucket_values, bucket_labels) in enumerate(zip(bucket_probabilities, bucket_outcomes, strict=True)):
        count = len(bucket_values)
        calibration.append(
            {
                "lower": index / calibration_bins,
                "upper": (index + 1) / calibration_bins,
                "count": count,
                "mean_probability": math.fsum(bucket_values) / count if count else None,
                "observed_rate": sum(bucket_labels) / count if count else None,
            }
        )

    case_count = len(cases)
    result_count = len(probabilities)
    return {
        "case_count": case_count,
        "threshold": threshold,
        "calibration_bins": calibration_bins,
        "accuracy": correct / case_count if case_count else None,
        "brier_score": math.fsum(brier_scores) / result_count if result_count else None,
        "log_loss": math.fsum(losses) / result_count if result_count else None,
        "mean_probability": math.fsum(probabilities) / result_count if result_count else None,
        "calibration_buckets": calibration,
    }


def score_metrics(
    cases: Sequence[EvaluationCase],
    results: Sequence[ScoreResult | None],
) -> dict[str, int | float | None]:
    """Calculate Score error, tolerance, confidence, and optional discrete-level metrics."""
    if len(cases) != len(results):
        raise ValueError("cases and results must have the same length")

    errors: list[float] = []
    confidences: list[float] = []
    within_tolerance_count = 0
    level_correct = 0
    level_count = 0

    for case, result in zip(cases, results, strict=True):
        expected = _finite_number(case.expected, f"case {case.id!r} expected score")
        tolerance = 0.0 if case.tolerance is None else _finite_number(case.tolerance, f"case {case.id!r} tolerance")
        if tolerance < 0:
            raise ValueError(f"case {case.id!r} tolerance must be nonnegative")
        if result is None:
            continue
        if not isinstance(result, ScoreResult):
            raise TypeError(f"case {case.id!r} has a non-Score result: {type(result).__name__}")

        prediction = _finite_number(result.value, f"case {case.id!r} predicted score")
        confidence = _probability(result.confidence, f"case {case.id!r} confidence")
        error = prediction - expected
        errors.append(error)
        confidences.append(confidence)
        within_tolerance_count += abs(error) <= tolerance

        expected_level = int(expected) if expected.is_integer() else None
        if expected_level is not None and isinstance(result.probabilities, Mapping) and result.probabilities:
            level_probabilities: dict[int, float] = {}
            for level, probability in result.probabilities.items():
                if isinstance(level, bool) or not isinstance(level, int) or level < 0:
                    raise ValueError(f"case {case.id!r} probability levels must be nonnegative integers")
                level_probabilities[level] = _probability(probability, f"case {case.id!r} level probability")
            predicted_level = min(level_probabilities, key=lambda level: (-level_probabilities[level], level))
            level_count += 1
            level_correct += predicted_level == expected_level

    case_count = len(cases)
    result_count = len(errors)
    absolute_errors = [abs(error) for error in errors]
    return {
        "case_count": case_count,
        "mae": math.fsum(absolute_errors) / result_count if result_count else None,
        "rmse": math.sqrt(math.fsum(error**2 for error in errors) / result_count) if result_count else None,
        "within_tolerance_rate": within_tolerance_count / case_count if case_count else None,
        "mean_confidence": math.fsum(confidences) / len(confidences) if confidences else None,
        "level_accuracy": level_correct / level_count if level_count else None,
        "level_accuracy_count": level_count,
    }


def _box_coordinates(value: Any, label: str) -> dict[str, float]:
    required = {"top", "bottom", "left", "right"}
    if not isinstance(value, Mapping) or set(value) != required:
        raise ValueError(f"{label} must contain exactly top, bottom, left, and right")
    coordinates = {key: _probability(value[key], f"{label} {key}") for key in required}
    if coordinates["top"] >= coordinates["bottom"] or coordinates["left"] >= coordinates["right"]:
        raise ValueError(f"{label} must have positive area")
    return coordinates


def _intersection_over_union(first: Mapping[str, float], second: Mapping[str, float]) -> float:
    intersection_top = max(first["top"], second["top"])
    intersection_bottom = min(first["bottom"], second["bottom"])
    intersection_left = max(first["left"], second["left"])
    intersection_right = min(first["right"], second["right"])
    intersection = max(0.0, intersection_bottom - intersection_top) * max(0.0, intersection_right - intersection_left)
    first_area = (first["bottom"] - first["top"]) * (first["right"] - first["left"])
    second_area = (second["bottom"] - second["top"]) * (second["right"] - second["left"])
    return intersection / (first_area + second_area - intersection)


def box_metrics(
    cases: Sequence[EvaluationCase],
    results: Sequence[BoxResult | None],
    *,
    required_min_iou: float | None = None,
) -> dict[str, Any]:
    """Calculate Box IoU summaries and pass rate for available per-case thresholds.

    A case's ``min_iou`` overrides the function threshold. Cases without either
    threshold are excluded from the pass-rate denominator, while missing results
    count as failures for cases that do have a threshold.
    """
    if len(cases) != len(results):
        raise ValueError("cases and results must have the same length")
    if required_min_iou is not None:
        required_min_iou = _probability(required_min_iou, "required minimum IoU")

    ious: list[float] = []
    confidences: list[float] = []
    thresholds: list[float | None] = []
    thresholded_count = 0
    threshold_pass_count = 0

    for case, result in zip(cases, results, strict=True):
        expected = _box_coordinates(case.expected, f"case {case.id!r} expected box")
        threshold = (
            _probability(case.min_iou, f"case {case.id!r} minimum IoU")
            if case.min_iou is not None
            else required_min_iou
        )
        thresholds.append(threshold)
        if threshold is not None:
            thresholded_count += 1
        if result is None:
            continue
        if not isinstance(result, BoxResult):
            raise TypeError(f"case {case.id!r} has a non-Box result: {type(result).__name__}")

        prediction = _box_coordinates(result.value, f"case {case.id!r} predicted box")
        iou = _intersection_over_union(expected, prediction)
        ious.append(iou)
        if result.confidence is not None:
            confidences.append(_probability(result.confidence, f"case {case.id!r} confidence"))
        if threshold is not None and iou >= threshold:
            threshold_pass_count += 1

    case_count = len(cases)
    return {
        "case_count": case_count,
        "mean_iou": math.fsum(ious) / len(ious) if ious else None,
        "median_iou": statistics.median(ious) if ious else None,
        "fraction_above_min_iou": threshold_pass_count / thresholded_count if thresholded_count else None,
        "required_min_iou": required_min_iou,
        "min_iou_thresholds": thresholds,
        "thresholded_case_count": thresholded_count,
        "mean_confidence": math.fsum(confidences) / len(confidences) if confidences else None,
    }
