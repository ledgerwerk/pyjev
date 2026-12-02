"""Privacy-safe evaluation baseline persistence."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..batch import BatchError
from ..output import format_json
from .report import EvaluationCaseResult, EvaluationReport

BASELINE_FORMAT = "pyjev.evaluation.baseline"
BASELINE_SCHEMA_VERSION = 1


class BaselineError(ValueError):
    """An evaluation baseline is invalid or cannot be read or written."""


@dataclass(frozen=True, slots=True)
class EvaluationBaseline:
    """A reproducible, state-free snapshot of an evaluation report."""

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

    def __post_init__(self) -> None:
        for field_name in ("decision_name", "contract_hash", "provider", "binding_hash", "dataset_hash"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value:
                raise BaselineError(f"{field_name} must be a nonempty string")
        if self.model is not None and (not isinstance(self.model, str) or not self.model):
            raise BaselineError("model must be a nonempty string or null")
        if self.requested_model is not None and (not isinstance(self.requested_model, str) or not self.requested_model):
            raise BaselineError("requested_model must be a nonempty string or null")
        if self.policy_hash is not None and (not isinstance(self.policy_hash, str) or not self.policy_hash):
            raise BaselineError("policy_hash must be a nonempty string or null")
        if isinstance(self.case_count, bool) or not isinstance(self.case_count, int) or self.case_count < 0:
            raise BaselineError("case_count must be a nonnegative integer")
        if not isinstance(self.usage, Mapping) or any(
            not isinstance(key, str) or isinstance(value, bool) or not isinstance(value, int) or value < 0
            for key, value in self.usage.items()
        ):
            raise BaselineError("usage must contain nonnegative integer values")
        if not isinstance(self.metrics, Mapping):
            raise BaselineError("metrics must be an object")
        cases = tuple(self.case_results)
        if any(not isinstance(case, EvaluationCaseResult) for case in cases):
            raise BaselineError("case_results must contain EvaluationCaseResult values")
        if len(cases) != self.case_count:
            raise BaselineError("case_count must match the number of case_results")
        case_ids = [case.id for case in cases]
        if any(not isinstance(case_id, str) or not case_id for case_id in case_ids):
            raise BaselineError("case result IDs must be nonempty strings")
        if len(set(case_ids)) != len(case_ids):
            raise BaselineError("case result IDs must be unique")
        object.__setattr__(self, "case_results", cases)

    @classmethod
    def from_report(cls, report: EvaluationReport) -> EvaluationBaseline:
        """Create a baseline from a report, excluding state and raw provider payloads."""
        if not isinstance(report, EvaluationReport):
            raise TypeError("report must be an EvaluationReport")
        report.to_dict(include_cases=True)
        return cls(
            decision_name=report.decision_name,
            contract_hash=report.contract_hash,
            provider=report.provider,
            model=report.model,
            requested_model=report.requested_model,
            binding_hash=report.binding_hash,
            dataset_hash=report.dataset_hash,
            policy_hash=report.policy_hash,
            case_count=report.case_count,
            usage=dict(report.usage),
            metrics=dict(report.metrics),
            case_results=report.case_results,
        )

    @classmethod
    def from_dict(cls, data: Any) -> EvaluationBaseline:
        """Parse the strict versioned baseline representation."""
        fields = {
            "format",
            "schema_version",
            "decision_name",
            "contract_hash",
            "provider",
            "model",
            "binding_hash",
            "dataset_hash",
            "policy_hash",
            "case_count",
            "usage",
            "metrics",
            "case_results",
        }
        if not isinstance(data, Mapping) or not fields.issubset(data) or set(data) - fields - {"requested_model"}:
            raise BaselineError("baseline must contain exactly the supported fields")
        if data["format"] != BASELINE_FORMAT:
            raise BaselineError("baseline format is not supported")
        version = data["schema_version"]
        if type(version) is not int or version != BASELINE_SCHEMA_VERSION:
            raise BaselineError("baseline schema version is not supported")
        if not isinstance(data["usage"], Mapping) or not isinstance(data["metrics"], Mapping):
            raise BaselineError("baseline usage and metrics must be objects")
        if not isinstance(data["case_results"], list):
            raise BaselineError("baseline case_results must be an array")
        baseline = cls(
            decision_name=data["decision_name"],
            contract_hash=data["contract_hash"],
            provider=data["provider"],
            model=data["model"],
            binding_hash=data["binding_hash"],
            dataset_hash=data["dataset_hash"],
            policy_hash=data["policy_hash"],
            case_count=data["case_count"],
            usage=dict(data["usage"]),
            metrics=dict(data["metrics"]),
            case_results=tuple(_case_result_from_dict(case) for case in data["case_results"]),
            requested_model=data.get("requested_model"),
        )
        try:
            baseline.to_dict()
        except (TypeError, ValueError) as exc:
            raise BaselineError("baseline contains invalid JSON values") from exc
        return baseline

    def _report(self) -> EvaluationReport:
        return EvaluationReport(
            decision_name=self.decision_name,
            contract_hash=self.contract_hash,
            provider=self.provider,
            model=self.model,
            requested_model=self.requested_model,
            binding_hash=self.binding_hash,
            dataset_hash=self.dataset_hash,
            policy_hash=self.policy_hash,
            case_count=self.case_count,
            usage=self.usage,
            metrics=self.metrics,
            case_results=self.case_results,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return canonical report data with an explicit baseline schema marker."""
        """Serialize the baseline with its own format marker and schema version."""
        return {
            **self._report().to_dict(include_cases=True),
            "format": BASELINE_FORMAT,
            "schema_version": BASELINE_SCHEMA_VERSION,
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize the baseline as deterministic JSON."""
        return format_json(self.to_dict(), indent=indent)


def _case_result_from_dict(data: Any) -> EvaluationCaseResult:
    fields = {
        "id",
        "expected",
        "prediction",
        "confidence",
        "probability",
        "probabilities",
        "correct",
        "policy_passed",
        "metric_details",
        "error",
    }
    if not isinstance(data, Mapping) or set(data) != fields:
        raise BaselineError("case result must contain exactly the supported fields")
    if not isinstance(data["metric_details"], Mapping):
        raise BaselineError("case metric_details must be an object")
    error_data = data["error"]
    error = None
    if error_data is not None:
        if not isinstance(error_data, Mapping) or set(error_data) != {"kind", "exception_type", "message"}:
            raise BaselineError("case error is invalid")
        kind = error_data["kind"]
        exception_type = error_data["exception_type"]
        message = error_data["message"]
        if not isinstance(kind, str) or kind not in {"worker_error", "not_started"}:
            raise BaselineError("case error kind is invalid")
        if exception_type is not None and not isinstance(exception_type, str):
            raise BaselineError("case error exception_type must be a string or null")
        if not isinstance(message, str):
            raise BaselineError("case error message must be a string")
        error = BatchError(kind=kind, exception_type=exception_type, message=message)
    result = EvaluationCaseResult(
        id=data["id"],
        expected=data["expected"],
        prediction=data["prediction"],
        confidence=data["confidence"],
        probability=data["probability"],
        probabilities=data["probabilities"],
        correct=data["correct"],
        policy_passed=data["policy_passed"],
        metric_details=dict(data["metric_details"]),
        error=error,
    )
    return result


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise BaselineError("baseline JSON contains a duplicate object key")
        result[key] = value
    return result


def save_baseline(path: str | Path, value: EvaluationReport | EvaluationBaseline) -> Path:
    """Atomically save a report or baseline with owner-only permissions where supported."""
    if isinstance(value, EvaluationReport):
        baseline = EvaluationBaseline.from_report(value)
    elif isinstance(value, EvaluationBaseline):
        baseline = value
    else:
        raise TypeError("value must be an EvaluationReport or EvaluationBaseline")
    destination = Path(path)
    temporary_path: Path | None = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            if os.name != "nt":
                temporary_path.chmod(0o600)
            temporary.write(baseline.to_json())
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, destination)
        temporary_path = None
    except OSError as exc:
        raise BaselineError("could not save evaluation baseline") from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink()
            except OSError:
                pass
    return destination


def load_baseline(path: str | Path) -> EvaluationBaseline:
    """Load and validate a baseline without accepting state or raw payload fields."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise BaselineError("could not read evaluation baseline") from exc
    try:
        data = json.loads(text, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise BaselineError("evaluation baseline is not valid UTF-8 JSON") from exc
    return EvaluationBaseline.from_dict(data)
