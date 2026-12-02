import json
import os
import stat
from pathlib import Path

import pytest

from pyjev.batch import BatchError
from pyjev.evaluation import (
    BaselineError,
    EvaluationBaseline,
    EvaluationCaseResult,
    EvaluationReport,
    load_baseline,
    save_baseline,
)


def evaluation_report() -> EvaluationReport:
    return EvaluationReport(
        decision_name="support-route",
        contract_hash="contract-identity",
        provider="typesafe",
        model="decision-model",
        requested_model="decision-requested-model",
        binding_hash="binding-identity",
        dataset_hash="dataset-identity",
        policy_hash="policy-identity",
        case_count=2,
        usage={"input_tokens": 12, "output_tokens": 7, "total_tokens": 19},
        metrics={"accuracy": 0.5, "counts": {"billing": 1, "technical": 1}},
        case_results=(
            EvaluationCaseResult(
                id="z-case",
                expected={"team": "billing"},
                prediction={"team": "billing"},
                confidence=0.91,
                probabilities={"billing": 0.91, "technical": 0.09},
                correct=True,
                policy_passed=True,
                metric_details={"expected_label_probability": 0.91},
            ),
            EvaluationCaseResult(
                id="a-case",
                expected={"team": "technical"},
                prediction=None,
                error=BatchError("worker_error", "RuntimeError", "Worker failed; exception details are omitted."),
            ),
        ),
    )


def test_baseline_save_and_load_round_trip_without_state_or_raw_payload(tmp_path: Path) -> None:
    report = evaluation_report()
    expected = EvaluationBaseline.from_report(report)
    destination = save_baseline(tmp_path / "nested" / "baseline.json", report)

    loaded = load_baseline(destination)
    data = json.loads(destination.read_text(encoding="utf-8"))

    assert loaded == expected
    assert loaded.to_dict() == expected.to_dict()
    assert [case.id for case in loaded.case_results] == ["z-case", "a-case"]
    assert loaded.case_results[1].error == report.case_results[1].error
    assert data["format"] == "pyjev.evaluation.baseline"
    assert data["schema_version"] == 1
    assert data["requested_model"] == "decision-requested-model"
    assert data["contract_hash"] == report.contract_hash
    assert data["binding_hash"] == report.binding_hash
    assert data["dataset_hash"] == report.dataset_hash
    assert data["policy_hash"] == report.policy_hash
    assert data["metrics"] == report.metrics
    assert data["usage"] == report.usage
    assert "state" not in data and "raw" not in data
    assert all("state" not in case and "raw" not in case for case in data["case_results"])
    if os.name != "nt":
        assert stat.S_IMODE(destination.stat().st_mode) == 0o600

    original = destination.read_text(encoding="utf-8")
    save_baseline(destination, loaded)
    assert destination.read_text(encoding="utf-8") == original


def test_baseline_accepts_schema_one_artifacts_without_requested_model() -> None:
    data = EvaluationBaseline.from_report(evaluation_report()).to_dict()
    del data["requested_model"]

    loaded = EvaluationBaseline.from_dict(data)

    assert loaded.requested_model is None


def test_baseline_rejects_state_and_unknown_fields(tmp_path: Path) -> None:
    baseline = EvaluationBaseline.from_report(evaluation_report())
    data = baseline.to_dict()
    data["state"] = {"secret": "case-state"}
    with pytest.raises(BaselineError, match="exactly the supported fields"):
        EvaluationBaseline.from_dict(data)

    data = baseline.to_dict()
    data["case_results"][0]["state"] = {"secret": "case-state"}
    with pytest.raises(BaselineError, match="exactly the supported fields"):
        EvaluationBaseline.from_dict(data)


def test_baseline_rejects_invalid_versions_duplicate_case_ids_and_duplicate_json_keys(tmp_path: Path) -> None:
    data = EvaluationBaseline.from_report(evaluation_report()).to_dict()
    data["schema_version"] = 2
    with pytest.raises(BaselineError, match="schema version"):
        EvaluationBaseline.from_dict(data)

    data = EvaluationBaseline.from_report(evaluation_report()).to_dict()
    data["case_results"][1]["id"] = "z-case"
    with pytest.raises(BaselineError, match="unique"):
        EvaluationBaseline.from_dict(data)

    path = tmp_path / "duplicate.json"
    path.write_text('{"format":"pyjev.evaluation.baseline","format":"other"}', encoding="utf-8")
    with pytest.raises(BaselineError, match="duplicate object key"):
        load_baseline(path)


def test_baseline_load_rejects_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "invalid.json"
    path.write_text("{not-json", encoding="utf-8")

    with pytest.raises(BaselineError, match="valid UTF-8 JSON"):
        load_baseline(path)
