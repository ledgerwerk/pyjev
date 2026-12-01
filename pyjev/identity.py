"""Canonical identity hashes for decision contracts and execution inputs."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from typing import Any

from .decisions import (
    BoxDecision,
    BundleDecision,
    ChoiceDecision,
    ExecutionBinding,
    NamedPolicy,
    NoulDecision,
    ScoreDecision,
    decision_to_dict,
)

_DECISION_TYPES = (NoulDecision, ChoiceDecision, ScoreDecision, BoxDecision, BundleDecision)
_RUNTIME_FIELDS = {"provider", "model", "policy"}


def canonical_hash(value: Any) -> str:
    """Return a SHA-256 hash of canonical, compact UTF-8 JSON."""
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _decision_value(decision: Any) -> dict[str, Any]:
    if isinstance(decision, _DECISION_TYPES):
        return decision_to_dict(decision)
    if isinstance(decision, Mapping):
        return dict(decision)
    raise TypeError("decision must be a decision declaration or mapping")


def _semantic_declaration(declaration: Mapping[str, Any]) -> dict[str, Any]:
    semantic = {key: value for key, value in declaration.items() if key not in _RUNTIME_FIELDS}
    questions = semantic.get("questions")
    if isinstance(questions, Mapping):
        semantic["questions"] = {
            name: _semantic_declaration(question) if isinstance(question, Mapping) else question
            for name, question in questions.items()
        }
    return semantic


def contract_hash(
    decision: Any,
    *,
    state_schema: Any = None,
    state_include: Sequence[str] | None = None,
) -> str:
    """Hash semantic decision behavior and optional state contract fields.

    Provider, model, and policy settings belong to separate identity domains and
    are excluded from the contract declaration.
    """
    contract = _semantic_declaration(_decision_value(decision))
    if state_schema is not None:
        contract["state_schema"] = state_schema
    if state_include is not None:
        contract["state_include"] = list(state_include)
    return canonical_hash({"contract": contract})


def _provider_value(provider: Any) -> Any:
    if hasattr(provider, "to_dict") and callable(provider.to_dict):
        return provider.to_dict()
    if is_dataclass(provider) and not isinstance(provider, type):
        return asdict(provider)
    return provider


def binding_hash(provider: Any, model: str | None = None) -> str:
    """Hash a provider/model binding, accepting a profile or binding object."""
    if isinstance(provider, ExecutionBinding):
        model = model if model is not None else provider.model
        provider = provider.provider
    elif isinstance(provider, Mapping) and "provider" in provider:
        model = model if model is not None else provider.get("model")
        provider = provider["provider"]
    return canonical_hash({"binding": {"provider": _provider_value(provider), "model": model}})


def _policy_value(policy: Any) -> Any:
    if isinstance(policy, NamedPolicy):
        if policy.type == "confidence":
            return {"type": policy.type, "minimum": policy.minimum}
        if policy.type == "probability":
            result: dict[str, Any] = {"type": policy.type}
            if policy.at_least is not None:
                result["at_least"] = policy.at_least
            if policy.at_most is not None:
                result["at_most"] = policy.at_most
            return result
    if hasattr(policy, "to_dict") and callable(policy.to_dict):
        return policy.to_dict()
    if is_dataclass(policy) and not isinstance(policy, type):
        return asdict(policy)
    return policy


def policy_hash(policy: Any) -> str:
    """Hash a named policy declaration without including its runtime result."""
    return canonical_hash({"policy": _policy_value(policy)})


def execution_hash(contract: str, binding: str, policy: str | None = None) -> str:
    """Hash the identities that jointly describe one decision execution."""
    return canonical_hash({"execution": {"contract": contract, "binding": binding, "policy": policy}})


def dataset_hash(dataset: Any) -> str:
    """Hash a dataset's canonical JSON representation."""
    if hasattr(dataset, "to_dict") and callable(dataset.to_dict):
        dataset = dataset.to_dict()
    elif is_dataclass(dataset) and not isinstance(dataset, type):
        dataset = asdict(dataset)
    return canonical_hash({"dataset": dataset})
