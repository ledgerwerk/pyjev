from __future__ import annotations

import hashlib
import math
from dataclasses import replace

import pytest

from pyjev.decisions import ChoiceDecision, ExecutionBinding, NamedPolicy
from pyjev.identity import (
    ExecutionBindingIdentity,
    binding_hash,
    canonical_hash,
    contract_hash,
    dataset_hash,
    execution_hash,
    policy_hash,
)
from pyjev.providers import get_provider_profile


def test_canonical_hash_uses_sorted_compact_utf8_json() -> None:
    value = {"é": [1, 2], "a": {"second": True, "first": None}}
    canonical = '{"a":{"first":null,"second":true},"é":[1,2]}'

    assert canonical_hash(value) == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert canonical_hash({"a": 1, "b": 2}) == canonical_hash({"b": 2, "a": 1})


def test_canonical_hash_preserves_array_order_and_rejects_non_finite_numbers() -> None:
    assert canonical_hash(["first", "second"]) != canonical_hash(["second", "first"])
    for value in (math.nan, math.inf, -math.inf, {"nested": [math.nan]}):
        with pytest.raises(ValueError):
            canonical_hash(value)


def test_contract_hash_tracks_semantics_but_excludes_execution_binding_fields() -> None:
    decision = ChoiceDecision(
        name="ticket-route",
        question="Which team should handle this?",
        options={"billing": "Payment issue", "engineering": "Technical issue"},
        model="decision-model-a",
    )
    runtime_variant = {
        "name": "ticket-route",
        "type": "choice",
        "question": "Which team should handle this?",
        "options": {"engineering": "Technical issue", "billing": "Payment issue"},
        "provider": "liquid",
        "model": "decision-model-b",
        "policy": "production",
    }

    assert contract_hash(decision) == contract_hash(runtime_variant)
    assert contract_hash(decision) != contract_hash(
        ChoiceDecision(
            name="ticket-route",
            question="Which team should handle this?",
            options={"billing": "Payment issue", "engineering": "Different behavior"},
        )
    )
    assert contract_hash(decision, state_schema={"type": "object"}) != contract_hash(
        decision,
        state_schema={"type": "object", "required": ["subject"]},
    )
    assert contract_hash(decision, state_include=["subject", "body"]) != contract_hash(
        decision,
        state_include=["body", "subject"],
    )


def test_binding_policy_execution_and_dataset_hashes_cover_their_own_domains() -> None:
    liquid = get_provider_profile("liquid")
    typesafe = get_provider_profile("typesafe")
    liquid_binding = binding_hash("liquid", "d1.2")

    assert liquid_binding == binding_hash(ExecutionBinding(provider="liquid", model="d1.2"))
    assert liquid_binding != binding_hash("typesafe", "d1.2")
    assert liquid_binding != binding_hash("liquid", "another-model")
    assert binding_hash(liquid, "d1.2") != binding_hash(typesafe, "d1.2")
    identity = ExecutionBindingIdentity(
        provider="liquid",
        adapter=liquid.adapter,
        model="d1.2",
        base_url=liquid.base_url,
    )
    credential_variant = replace(
        liquid,
        credential_env="OTHER_API_KEY",
        capabilities=replace(liquid.capabilities, images=not liquid.capabilities.images),
    )
    assert binding_hash(identity) == liquid_binding
    assert binding_hash(credential_variant, "d1.2") == liquid_binding
    assert binding_hash(replace(liquid, base_url="https://api.liquid.ai/other"), "d1.2") != liquid_binding

    production = NamedPolicy(type="confidence", minimum=0.86)
    assert policy_hash(production) == policy_hash({"type": "confidence", "minimum": 0.86})
    assert policy_hash(production) != policy_hash(NamedPolicy(type="confidence", minimum=0.9))

    base_execution = execution_hash("contract-hash", liquid_binding, policy_hash(production))
    assert base_execution != execution_hash("other-contract-hash", liquid_binding, policy_hash(production))
    assert base_execution != execution_hash("contract-hash", binding_hash(typesafe, "d1.2"), policy_hash(production))
    assert base_execution != execution_hash("contract-hash", liquid_binding, None)

    assert dataset_hash({"cases": [1, 2]}) == dataset_hash({"cases": [1, 2]})
    assert dataset_hash({"cases": [1, 2]}) != dataset_hash({"cases": [2, 1]})
