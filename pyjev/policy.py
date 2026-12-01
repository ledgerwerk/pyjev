"""Explicit, local confidence and probability policies for decision results."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeAlias

from .decisions import DecisionConfigError, NamedPolicy, load_config
from .identity import policy_hash as _policy_hash
from .pipeline import GateOutcome, require_confidence, require_probability
from .results import BundleResult, PrimitiveResult


@dataclass(frozen=True, slots=True)
class ConfidencePolicy:
    minimum: float

    def __post_init__(self) -> None:
        stage = require_confidence(self.minimum)
        object.__setattr__(self, "minimum", stage.minimum)

    def to_dict(self) -> dict[str, float | str]:
        return {"type": "confidence", "minimum": self.minimum}


@dataclass(frozen=True, slots=True)
class ProbabilityPolicy:
    at_least: float | None = None
    at_most: float | None = None

    def __post_init__(self) -> None:
        stage = require_probability(at_least=self.at_least, at_most=self.at_most)
        object.__setattr__(self, "at_least", stage.threshold if stage.comparator == "at_least" else None)
        object.__setattr__(self, "at_most", stage.threshold if stage.comparator == "at_most" else None)

    def to_dict(self) -> dict[str, float | str]:
        result: dict[str, float | str] = {"type": "probability"}
        if self.at_least is not None:
            result["at_least"] = self.at_least
        if self.at_most is not None:
            result["at_most"] = self.at_most
        return result


Policy: TypeAlias = ConfidencePolicy | ProbabilityPolicy


def _from_named_policy(policy: NamedPolicy) -> Policy:
    if policy.type == "confidence" and policy.minimum is not None:
        return ConfidencePolicy(policy.minimum)
    if policy.type == "probability":
        return ProbabilityPolicy(at_least=policy.at_least, at_most=policy.at_most)
    raise DecisionConfigError(f"unsupported named policy type {policy.type!r}")


def load_policy(name: str, config: str | Path | None = None) -> Policy:
    """Load a named schema 2 policy without constructing an engine or client."""
    if not isinstance(name, str) or not name.strip():
        raise DecisionConfigError("Policy name must be a nonempty string.")
    loaded = load_config(config)
    try:
        declaration = loaded.policies[name]
    except KeyError as exc:
        raise DecisionConfigError(f"{loaded.path}: policy {name!r}: not found") from exc
    return _from_named_policy(declaration)


def policy_to_dict(policy: Policy | NamedPolicy) -> dict[str, float | str]:
    """Return the canonical JSON-compatible declaration for a policy."""
    normalized = _from_named_policy(policy) if isinstance(policy, NamedPolicy) else policy
    if not isinstance(normalized, (ConfidencePolicy, ProbabilityPolicy)):
        raise TypeError("policy must be a ConfidencePolicy or ProbabilityPolicy")
    return normalized.to_dict()


def policy_hash(policy: Policy | NamedPolicy | Mapping[str, Any]) -> str:
    """Return the canonical identity hash for a serialized policy declaration."""
    if isinstance(policy, Mapping):
        return _policy_hash(policy)
    return _policy_hash(policy_to_dict(policy))


def apply_policy(
    result: PrimitiveResult | BundleResult,
    policy: Policy | NamedPolicy,
) -> GateOutcome:
    """Apply one local gate to an evaluated result without running any handler."""
    normalized = _from_named_policy(policy) if isinstance(policy, NamedPolicy) else policy
    if isinstance(normalized, ConfidencePolicy):
        return result | require_confidence(normalized.minimum)
    if isinstance(normalized, ProbabilityPolicy):
        return result | require_probability(at_least=normalized.at_least, at_most=normalized.at_most)
    raise TypeError("policy must be a ConfidencePolicy or ProbabilityPolicy")
