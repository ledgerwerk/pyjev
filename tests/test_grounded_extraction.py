from __future__ import annotations

from typing import Any

import pytest

from examples import grounded_extraction as example
from pyjev import BundleResult, ChoiceResult


class FakeEvaluator:
    provider = object()

    def __init__(self, selection: str, confidence: float = 0.9) -> None:
        self.selection = selection
        self.confidence = confidence
        self.calls: list[tuple[Any, dict[str, Any]]] = []

    def evaluate(self, decision: Any, *, state: dict[str, Any]) -> BundleResult:
        self.calls.append((decision, state))
        answer = ChoiceResult(
            value=self.selection,
            confidence=self.confidence,
            probabilities={self.selection: self.confidence, "__none__": 1 - self.confidence},
            model="fake-model",
            usage={},
            raw={"private": "not included in example output"},
        )
        return BundleResult({"invoice": answer}, "fake-model", {}, {}, "fake-request")


def test_plan_limits_selection_to_deduplicated_source_literals() -> None:
    document = "Refund INV-1042, not INV-1039; INV-1042 appears again."
    plan = example.build_invoice_plan(document)

    invoice = plan.fields[0]
    assert invoice.candidates == ("INV-1042", "INV-1039")
    assert invoice.candidate_ids == ("candidate-0000", "candidate-0001")
    assert plan.decision is not None
    assert plan.decision.questions["invoice"].options == {
        "candidate-0000": "INV-1042",
        "candidate-0001": "INV-1039",
        "__none__": "None of these literals is the invoice ID to refund.",
    }
    assert plan.state["document"] == document
    assert "customer" not in plan.state


def test_selection_uses_literal_and_caller_confidence_policy() -> None:
    plan = example.build_invoice_plan("Refund INV-1042; earlier invoice INV-1039.")
    evaluator = FakeEvaluator("candidate-0001")

    result = example.run_invoice_plan(evaluator, plan)
    field = result.fields["invoice"]

    assert len(evaluator.calls) == 1
    assert evaluator.calls[0][1] == plan.state
    assert field.source_value == "INV-1039"
    assert field.normalized_value == 1039
    assert field.action == "auto"

    low_confidence = example.run_invoice_plan(FakeEvaluator("candidate-0001", 0.84), plan).fields["invoice"]
    assert low_confidence.source_value == "INV-1039"
    assert low_confidence.action == "review"


def test_candidate_overflow_fails_locally_before_evaluation() -> None:
    document = "INV-1001 INV-1002 INV-1003 INV-1004 INV-1005"
    with pytest.raises(ValueError, match="over max_candidates=4"):
        example.build_invoice_plan(document)


def test_empty_candidate_plan_does_not_call_evaluator() -> None:
    plan = example.build_invoice_plan("There is no invoice identifier here.")
    evaluator = FakeEvaluator("candidate-0000")

    result = example.run_invoice_plan(evaluator, plan)

    assert evaluator.calls == []
    assert result.fields["invoice"].action == "no_candidates"


def test_preview_does_not_construct_provider_or_print_source_text(tmp_path, monkeypatch, capsys) -> None:
    document = "Private customer note INV-2024"
    path = tmp_path / "document.txt"
    path.write_text(document, encoding="utf-8")
    monkeypatch.setattr(example, "DecisionEngine", lambda **kwargs: pytest.fail("preview must not construct an engine"))

    example.main(["--document", str(path)])

    output = capsys.readouterr().out
    assert "Private customer note" not in output
    assert "No provider request was made" in output


def test_evaluator_cannot_return_a_value_outside_declared_candidates() -> None:
    plan = example.build_invoice_plan("Refund INV-1042.")

    with pytest.raises(ValueError, match="unknown candidate ID"):
        example.run_invoice_plan(FakeEvaluator("INV-9999"), plan)
