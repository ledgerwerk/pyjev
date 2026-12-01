"""Evaluation datasets, metrics, and execution helpers."""

from .baseline import BaselineError, EvaluationBaseline, load_baseline, save_baseline
from .benchmark import BenchmarkReport, BenchmarkRun
from .calibration import (
    CalibrationError,
    CalibrationResult,
    CalibrationThreshold,
    calibrate_confidence,
    calibrate_noul_probability,
)
from .dataset import DatasetError, EvaluationCase, EvaluationDataset, load_dataset
from .diff import (
    CaseDiff,
    CaseIDMismatchError,
    DatasetMismatchError,
    EvaluationDiff,
    EvaluationDiffError,
    MetricDiff,
    diff_baselines,
)
from .metrics import box_metrics, choice_metrics, noul_metrics, score_metrics
from .report import EvaluationCaseResult, EvaluationReport, render_evaluation_report
from .runner import aevaluate_dataset, evaluate_dataset

__all__ = [
    "BaselineError",
    "BenchmarkReport",
    "BenchmarkRun",
    "CalibrationError",
    "CalibrationResult",
    "CalibrationThreshold",
    "CaseDiff",
    "CaseIDMismatchError",
    "DatasetError",
    "DatasetMismatchError",
    "EvaluationBaseline",
    "EvaluationCase",
    "EvaluationCaseResult",
    "EvaluationDataset",
    "EvaluationDiff",
    "EvaluationDiffError",
    "EvaluationReport",
    "MetricDiff",
    "aevaluate_dataset",
    "box_metrics",
    "calibrate_confidence",
    "calibrate_noul_probability",
    "choice_metrics",
    "diff_baselines",
    "evaluate_dataset",
    "load_baseline",
    "load_dataset",
    "noul_metrics",
    "render_evaluation_report",
    "save_baseline",
    "score_metrics",
]
