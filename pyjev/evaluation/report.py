"""Deterministic, privacy-safe evaluation report values and renderers."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from ..batch import BatchError
from ..output import format_json

REPORT_FORMAT = "pyjev.evaluation.report"
REPORT_SCHEMA_VERSION = 1


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("evaluation reports cannot contain non-finite numbers")
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_value(child) for key, child in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple)):
        return [_json_value(child) for child in value]
    raise TypeError(f"evaluation report values must be JSON-compatible, got {type(value).__name__}")


def _display(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (Mapping, list, tuple)):
        return format_json(_json_value(value), indent=None)
    return str(value)


def _flatten(value: Any, prefix: str = "") -> list[tuple[str, Any]]:
    if isinstance(value, Mapping) and value:
        flattened: list[tuple[str, Any]] = []
        for key, child in sorted(value.items(), key=lambda item: str(item[0])):
            name = f"{prefix}.{key}" if prefix else str(key)
            flattened.extend(_flatten(child, name))
        return flattened
    return [(prefix, value)]


def _markdown_cell(value: Any) -> str:
    return _display(value).replace("|", "\\|").replace("\n", " ")


@dataclass(frozen=True, slots=True)
class EvaluationCaseResult:
    id: str
    expected: Any
    prediction: Any
    confidence: Any = None
    probability: Any = None
    probabilities: Any = None
    correct: Any = None
    policy_passed: Any = None
    metric_details: dict[str, Any] = field(default_factory=dict)
    error: BatchError | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "expected": _json_value(self.expected),
            "prediction": _json_value(self.prediction),
            "confidence": _json_value(self.confidence),
            "probability": _json_value(self.probability),
            "probabilities": _json_value(self.probabilities),
            "correct": _json_value(self.correct),
            "policy_passed": _json_value(self.policy_passed),
            "metric_details": _json_value(self.metric_details),
            "error": self.error.to_dict() if self.error is not None else None,
        }


@dataclass(frozen=True, slots=True)
class EvaluationReport:
    decision_name: str
    contract_hash: str
    provider: str
    model: str | None
    binding_hash: str
    dataset_hash: str
    policy_hash: str | None
    case_count: int
    usage: dict[str, int]
    metrics: dict[str, Any]
    case_results: tuple[EvaluationCaseResult, ...]
    requested_model: str | None = None

    def to_dict(self, *, include_cases: bool = True) -> dict[str, Any]:
        """Return a versioned, JSON-compatible report without state or raw data."""
        data: dict[str, Any] = {
            "format": REPORT_FORMAT,
            "schema_version": REPORT_SCHEMA_VERSION,
            "decision_name": self.decision_name,
            "contract_hash": self.contract_hash,
            "provider": self.provider,
            "model": self.model,
            "requested_model": self.requested_model,
            "binding_hash": self.binding_hash,
            "dataset_hash": self.dataset_hash,
            "policy_hash": self.policy_hash,
            "case_count": self.case_count,
            "usage": _json_value(self.usage),
            "metrics": _json_value(self.metrics),
        }
        if include_cases:
            data["case_results"] = [case.to_dict() for case in self.case_results]
        return data

    def to_json(self, *, include_cases: bool = True, indent: int | None = 2) -> str:
        """Serialize stable, sorted JSON suitable for fixtures and persisted reports."""
        return format_json(self.to_dict(include_cases=include_cases), indent=indent)

    def to_human(self, *, include_cases: bool = False) -> str:
        """Render a concise human-readable summary, with case details only when requested."""
        lines = [
            f"Decision: {self.decision_name}",
            f"Cases: {self.case_count}",
            f"Provider: {self.provider}",
            f"Model: {_display(self.model)}",
            f"Contract: {self.contract_hash}",
            f"Binding: {self.binding_hash}",
            f"Dataset: {self.dataset_hash}",
            f"Policy: {_display(self.policy_hash)}",
            "Usage: " + ", ".join(f"{key}={_display(value)}" for key, value in sorted(self.usage.items())),
            "Metrics:",
        ]
        lines.extend(f"  {name}: {_display(value)}" for name, value in _flatten(self.metrics))
        if include_cases:
            lines.append("Cases:")
            for case in self.case_results:
                status = (
                    f"error ({case.error.exception_type or 'unknown'})"
                    if case.error is not None
                    else _display(case.correct)
                )
                lines.append(
                    f"  {case.id}: expected={_display(case.expected)}, "
                    f"prediction={_display(case.prediction)}, correct={status}, "
                    f"policy_passed={_display(case.policy_passed)}"
                )
        return "\n".join(lines)

    def to_markdown(self, *, include_cases: bool = False) -> str:
        """Render reproducibility metadata, metrics, and optional case details as Markdown."""
        fields = (
            ("Decision", self.decision_name),
            ("Cases", self.case_count),
            ("Provider", self.provider),
            ("Model", self.model),
            ("Contract", self.contract_hash),
            ("Binding", self.binding_hash),
            ("Dataset", self.dataset_hash),
            ("Policy", self.policy_hash),
            ("Usage", self.usage),
        )
        lines = [
            f"# Evaluation report: {self.decision_name}",
            "",
            "## Reproducibility",
            "",
            "| Field | Value |",
            "| --- | --- |",
        ]
        lines.extend(f"| {_markdown_cell(name)} | {_markdown_cell(value)} |" for name, value in fields)
        lines.extend(["", "## Metrics", "", "| Metric | Value |", "| --- | --- |"])
        lines.extend(f"| {_markdown_cell(name)} | {_markdown_cell(value)} |" for name, value in _flatten(self.metrics))
        if include_cases:
            lines.extend(
                [
                    "",
                    "## Cases",
                    "",
                    "| ID | Expected | Prediction | Confidence | Probability | "
                    "Correct | Policy passed | Metric details | Error |",
                    "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
                ]
            )
            for case in self.case_results:
                error = case.error.to_dict() if case.error is not None else None
                values = (
                    case.id,
                    case.expected,
                    case.prediction,
                    case.confidence,
                    case.probability,
                    case.correct,
                    case.policy_passed,
                    case.metric_details,
                    error,
                )
                lines.append("| " + " | ".join(_markdown_cell(value) for value in values) + " |")
        return "\n".join(lines)

    def render(
        self,
        format: Literal["human", "json", "markdown"] = "human",
        *,
        include_cases: bool = False,
    ) -> str:
        return render_evaluation_report(self, format=format, include_cases=include_cases)


def render_evaluation_report(
    report: EvaluationReport,
    *,
    format: Literal["human", "json", "markdown"] = "human",
    include_cases: bool = False,
) -> str:
    """Format an evaluation report as human-readable text, JSON, or Markdown."""
    if not isinstance(report, EvaluationReport):
        raise TypeError("report must be an EvaluationReport")
    if format == "json":
        return report.to_json(include_cases=include_cases)
    if format == "markdown":
        return report.to_markdown(include_cases=include_cases)
    if format == "human":
        return report.to_human(include_cases=include_cases)
    raise ValueError("format must be 'human', 'json', or 'markdown'")
