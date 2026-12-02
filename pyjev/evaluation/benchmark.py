"""Client-observed provider benchmark evidence."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ..output import format_json
from .report import EvaluationReport


@dataclass(frozen=True, slots=True)
class BenchmarkRun:
    """One provider's evaluation result and client-observed elapsed time."""

    decision_name: str
    provider: str
    model: str | None
    contract_hash: str
    binding_hash: str
    dataset_hash: str
    policy_hash: str | None
    case_count: int
    failed_cases: int
    usage: dict[str, int]
    metrics: dict[str, Any]
    client_elapsed_seconds: float

    requested_model: str | None = None

    @classmethod
    def from_report(cls, report: EvaluationReport, *, client_elapsed_seconds: float) -> BenchmarkRun:
        """Capture usage and end-to-end client time without retaining case payloads."""
        if not isinstance(report, EvaluationReport):
            raise TypeError("report must be an EvaluationReport")
        if (
            isinstance(client_elapsed_seconds, bool)
            or not isinstance(client_elapsed_seconds, (int, float))
            or not math.isfinite(client_elapsed_seconds)
            or client_elapsed_seconds < 0
        ):
            raise ValueError("client_elapsed_seconds must be finite and nonnegative")
        report.to_dict(include_cases=False)
        return cls(
            decision_name=report.decision_name,
            provider=report.provider,
            model=report.model,
            requested_model=report.requested_model,
            contract_hash=report.contract_hash,
            binding_hash=report.binding_hash,
            dataset_hash=report.dataset_hash,
            policy_hash=report.policy_hash,
            case_count=report.case_count,
            failed_cases=sum(case.error is not None for case in report.case_results),
            usage=dict(report.usage),
            metrics=dict(report.metrics),
            client_elapsed_seconds=float(client_elapsed_seconds),
        )

    @property
    def cases_per_second(self) -> float | None:
        if self.client_elapsed_seconds == 0:
            return None
        return self.case_count / self.client_elapsed_seconds

    def to_dict(self) -> dict[str, Any]:
        """Return reproducible usage and latency data without per-case details."""
        return {
            "decision_name": self.decision_name,
            "provider": self.provider,
            "model": self.model,
            "requested_model": self.requested_model,
            "contract_hash": self.contract_hash,
            "binding_hash": self.binding_hash,
            "dataset_hash": self.dataset_hash,
            "policy_hash": self.policy_hash,
            "case_count": self.case_count,
            "failed_cases": self.failed_cases,
            "usage": dict(self.usage),
            "metrics": dict(self.metrics),
            "client_observed_latency": {
                "scope": "evaluation_end_to_end",
                "elapsed_seconds": self.client_elapsed_seconds,
                "cases_per_second": self.cases_per_second,
            },
        }


@dataclass(frozen=True, slots=True)
class BenchmarkReport:
    """Ordered results from explicitly selected provider benchmark runs."""

    decision_name: str
    dataset_hash: str
    runs: tuple[BenchmarkRun, ...]

    def __post_init__(self) -> None:
        runs = tuple(self.runs)
        if not runs:
            raise ValueError("benchmark report must contain at least one run")
        if any(not isinstance(run, BenchmarkRun) for run in runs):
            raise TypeError("runs must contain BenchmarkRun values")
        if any(run.decision_name != self.decision_name for run in runs):
            raise ValueError("all benchmark runs must target the same decision")
        if any(run.dataset_hash != self.dataset_hash for run in runs):
            raise ValueError("all benchmark runs must use the same dataset")
        object.__setattr__(self, "runs", runs)

    def to_dict(self) -> dict[str, Any]:
        """Return deterministic benchmark metadata, usage, metrics, and elapsed time."""
        return {
            "format": "pyjev-benchmark",
            "schema_version": 1,
            "decision_name": self.decision_name,
            "dataset_hash": self.dataset_hash,
            "runs": [run.to_dict() for run in self.runs],
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize stable JSON benchmark evidence."""
        return format_json(self.to_dict(), indent=indent)
