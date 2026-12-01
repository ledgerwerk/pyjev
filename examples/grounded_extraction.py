"""Select an invoice ID only from literal candidates found by Python."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pyjev import DecisionEngine
from pyjev.recipes import ExtractPlan, ExtractResult, build_extract, execute_extract, regex_field

SAMPLE_DOCUMENT = (
    "Please refund invoice INV-1042. The earlier invoice INV-1039 is unrelated; "
    "the request repeats INV-1042 for clarity."
)
MAX_CANDIDATES = 4
MIN_CONFIDENCE = 0.85


def build_invoice_plan(document: str, *, model: str | None = None) -> ExtractPlan:
    """Find bounded literal invoice IDs, then ask Jev to select one or none."""
    invoice = regex_field(
        name="invoice",
        pattern=r"\bINV-\d{4}\b",
        description="the invoice ID to refund",
        normalizer=lambda value: int(value.removeprefix("INV-")),
        max_candidates=MAX_CANDIDATES,
    )
    return build_extract(document, [invoice], min_confidence=MIN_CONFIDENCE, model=model)


def run_invoice_plan(evaluator: Any, plan: ExtractPlan) -> ExtractResult:
    """Execute a previously inspected plan through the caller's evaluator."""
    return execute_extract(evaluator, plan)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--document", type=Path, help="Read source text from this UTF-8 file.")
    parser.add_argument("--show-candidates", action="store_true", help="Print literal candidates in the local preview.")
    parser.add_argument("--send", action="store_true", help="Send the full document and candidates to the provider.")
    parser.add_argument("--provider", choices=("typesafe", "liquid"), default="typesafe")
    parser.add_argument("--model", help="Provider model; required for Liquid.")
    args = parser.parse_args(argv)

    document = args.document.read_text(encoding="utf-8") if args.document is not None else SAMPLE_DOCUMENT
    plan = build_invoice_plan(document, model=args.model)
    invoice_plan = plan.fields[0]
    print(f"Invoice candidates discovered locally: {len(invoice_plan.candidates)} (maximum {MAX_CANDIDATES}).")
    if args.show_candidates:
        print("Candidates: " + json.dumps(invoice_plan.candidates))
    if not args.send:
        print(
            "No provider request was made. Review the input, then pass --send to send the full document and candidates."
        )
        return
    if plan.decision is None:
        print("No invoice candidates were found, so no provider request was made.")
        return
    if args.provider == "liquid" and not args.model:
        parser.error("--model is required when --provider liquid is selected.")

    with DecisionEngine(provider=args.provider, model=args.model) as engine:
        result = run_invoice_plan(engine, plan)
    field = result.fields["invoice"]
    answer = field.decision
    print(
        json.dumps(
            {
                "action": field.action,
                "selected_literal": field.source_value,
                "normalized_value": field.normalized_value,
                "confidence": answer.confidence if answer is not None else None,
                "probabilities": answer.probabilities if answer is not None else None,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
