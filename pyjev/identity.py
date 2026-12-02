"""Canonical identity hashes for decision contracts and execution inputs."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, is_dataclass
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
from .providers.profiles import ProviderProfile
from .providers.registry import ProviderNotFoundError, get_provider_profile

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


@dataclass(frozen=True, slots=True)
class ExecutionBindingIdentity:
    provider: str
    adapter: str
    model: str | None
    base_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "adapter": self.adapter,
            "base_url": self.base_url,
            "model": self.model,
        }


def execution_binding_identity(provider: Any, model: str | None = None) -> ExecutionBindingIdentity:
    """Normalize provider inputs to execution-relevant binding fields."""
    adapter_override = None
    base_url_override = None
    override_base_url = False
    if isinstance(provider, ExecutionBindingIdentity):
        if model is None:
            return provider
        return ExecutionBindingIdentity(provider.provider, provider.adapter, model, provider.base_url)
    if isinstance(provider, ExecutionBinding):
        model = model if model is not None else provider.model
        provider = provider.provider or "typesafe"
    elif isinstance(provider, Mapping) and "provider" in provider:
        model = model if model is not None else provider.get("model")
        adapter_override = provider.get("adapter")
        override_base_url = "base_url" in provider
        base_url_override = provider.get("base_url")
        provider = provider["provider"] or "typesafe"

    if isinstance(provider, ProviderProfile):
        name = provider.name
        adapter = provider.adapter
        base_url = provider.base_url
    elif isinstance(provider, str):
        name = provider
        try:
            profile = get_provider_profile(provider)
        except ProviderNotFoundError:
            adapter = "unresolved"
            base_url = None
        else:
            adapter = profile.adapter
            base_url = profile.base_url
    else:
        name = getattr(provider, "name", None)
        if not isinstance(name, str) or not name:
            raise TypeError("provider must expose a nonempty name")
        adapter = getattr(provider, "adapter", None)
        if not isinstance(adapter, str) or not adapter:
            provider_type = type(provider)
            adapter = f"{provider_type.__module__}.{provider_type.__qualname__}"
        base_url = getattr(provider, "base_url", None)

    if not isinstance(name, str) or not name.strip():
        raise ValueError("provider name must be nonempty")
    if isinstance(adapter_override, str) and adapter_override:
        adapter = adapter_override
    if override_base_url:
        base_url = base_url_override
    return ExecutionBindingIdentity(name, adapter, model, base_url)


def binding_hash(provider: Any, model: str | None = None) -> str:
    """Hash the normalized provider, adapter, model, and base URL binding."""
    identity = execution_binding_identity(provider, model)
    return canonical_hash({"binding": identity.to_dict()})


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
    if hasattr(dataset, "identity_dict") and callable(dataset.identity_dict):
        dataset = dataset.identity_dict()
    elif hasattr(dataset, "to_dict") and callable(dataset.to_dict):
        dataset = dataset.to_dict()
    elif is_dataclass(dataset) and not isinstance(dataset, type):
        dataset = asdict(dataset)
    return canonical_hash({"dataset": dataset})
