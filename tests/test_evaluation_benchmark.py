import json

import pytest

from pyjev.batch import BatchError
from pyjev.evaluation import BenchmarkReport, BenchmarkRun, EvaluationCaseResult, EvaluationReport


def _report(provider: str, dataset_hash: str = "dataset-hash", *, failed: bool = False) -> EvaluationReport:
    error = BatchError("worker_error", "RuntimeError", "provider detail must not be serialized") if failed else None
    return EvaluationReport(
        decision_name="route",
        contract_hash="contract-hash",
        provider=provider,
        model=f"{provider}-model",
        binding_hash=f"{provider}-binding",
        requested_model=f"{provider}-requested-model",
        dataset_hash=dataset_hash,
        policy_hash=None,
        case_count=1,
        usage={"input_tokens": 3, "output_tokens": 2, "total_tokens": 5},
        metrics={"accuracy": 1.0},
        case_results=(
            EvaluationCaseResult(
                id="case-1",
                expected="yes",
                prediction=None if failed else "yes",
                correct=None if failed else True,
                error=error,
                metric_details={"sensitive": "not serialized"},
            ),
        ),
    )


def test_benchmark_run_captures_usage_client_latency_and_excludes_case_details() -> None:
    run = BenchmarkRun.from_report(_report("typesafe", failed=True), client_elapsed_seconds=2.0)

    payload = run.to_dict()
    assert payload["requested_model"] == "typesafe-requested-model"
    assert payload["usage"] == {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5}
    assert payload["failed_cases"] == 1
    assert payload["client_observed_latency"] == {
        "scope": "evaluation_end_to_end",
        "elapsed_seconds": 2.0,
        "cases_per_second": 0.5,
    }
    assert "sensitive" not in json.dumps(payload)
    assert "provider detail" not in json.dumps(payload)


def test_benchmark_report_keeps_explicit_provider_order_and_json_metadata() -> None:
    typesafe = BenchmarkRun.from_report(_report("typesafe"), client_elapsed_seconds=0.25)
    liquid = BenchmarkRun.from_report(_report("liquid"), client_elapsed_seconds=0.5)

    report = BenchmarkReport(decision_name="route", dataset_hash="dataset-hash", runs=(typesafe, liquid))

    payload = json.loads(report.to_json())
    assert [run["provider"] for run in payload["runs"]] == ["typesafe", "liquid"]
    assert payload["format"] == "pyjev-benchmark"
    assert payload["runs"][1]["client_observed_latency"]["elapsed_seconds"] == 0.5


def test_benchmark_rejects_invalid_elapsed_time_and_mismatched_runs() -> None:
    with pytest.raises(ValueError, match="client_elapsed_seconds"):
        BenchmarkRun.from_report(_report("typesafe"), client_elapsed_seconds=-0.1)

    run = BenchmarkRun.from_report(_report("typesafe"), client_elapsed_seconds=0.0)
    assert run.cases_per_second is None
    with pytest.raises(ValueError, match="same dataset"):
        BenchmarkReport(
            decision_name="route",
            dataset_hash="dataset-hash",
            runs=(run, BenchmarkRun.from_report(_report("liquid", "other-dataset"), client_elapsed_seconds=1.0)),
        )
