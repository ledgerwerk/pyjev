"""Deterministic resolution for named decision contracts and executions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .decisions import (
    Decision,
    DecisionConfig,
    DecisionConfigError,
    ExecutionBinding,
    NamedPolicy,
    load_config,
)
from .identity import binding_hash, contract_hash, execution_hash, policy_hash
from .providers import (
    ProviderConfigError,
    ProviderProfile,
    resolve_provider,
    validate_provider_request,
)
from .state import load_state_schema, project_state, validate_state


@dataclass(frozen=True, slots=True)
class ResolvedDecision:
    """Configuration and execution semantics resolved for one named decision."""

    name: str
    decision: Decision
    config_path: Path
    schema_version: int
    provider: ProviderProfile
    model: str | None
    policy_name: str | None
    policy: NamedPolicy | None
    state_schema: Any
    state_include: tuple[str, ...] | None
    contract_hash: str
    binding_hash: str
    policy_hash: str | None

    @property
    def execution_hash(self) -> str:
        return execution_hash(self.contract_hash, self.binding_hash, self.policy_hash)


@dataclass(frozen=True, slots=True)
class ResolvedExecution:
    """A resolved decision together with validated, projected runtime state."""

    contract: ResolvedDecision
    state: Any
    execution_hash: str


def resolve_execution_model(
    *,
    call_model: str | None = None,
    engine_model: str | None = None,
    binding_model: str | None = None,
    decision_model: str | None = None,
    provider_default: str | None = None,
) -> str | None:
    """Resolve model overrides from most to least specific."""
    for model in (call_model, engine_model, binding_model, decision_model, provider_default):
        if model is not None:
            if not isinstance(model, str) or not model.strip():
                raise ProviderConfigError("model must be a nonempty string")
            return model
    return None


def _profile(name: str | ProviderProfile, loaded: DecisionConfig) -> ProviderProfile:
    if isinstance(name, ProviderProfile):
        return name
    if name in loaded.providers:
        return loaded.providers[name]
    try:
        return resolve_provider(explicit=name)
    except ProviderConfigError as exc:
        raise DecisionConfigError(f"{loaded.path}: provider {name!r}: {exc}") from exc


def resolve_named_decision(
    name: str,
    *,
    config: str | Path | None = None,
    provider: str | ProviderProfile | None = None,
    engine_provider: str | ProviderProfile | None = None,
    model: str | None = None,
    engine_model: str | None = None,
    policy: str | None = None,
    loaded_config: DecisionConfig | None = None,
) -> ResolvedDecision:
    """Resolve the named decision, its provider, model, state contract, policy, and identities."""
    if not isinstance(name, str) or not name.strip():
        raise DecisionConfigError("Decision name must be a nonempty string.")
    loaded = loaded_config or load_config(config)
    try:
        decision = loaded.decisions[name]
    except KeyError as exc:
        raise DecisionConfigError(f"{loaded.path}: decision {name!r}: not found") from exc

    binding = loaded.execution_bindings.get(name, ExecutionBinding())
    provider_name: str | ProviderProfile = (
        provider
        if provider is not None
        else engine_provider
        if engine_provider is not None
        else binding.provider or loaded.default_provider or "typesafe"
    )
    profile = _profile(provider_name, loaded)
    resolved_model = resolve_execution_model(
        call_model=model,
        engine_model=engine_model,
        binding_model=binding.model,
        decision_model=decision.model,
        provider_default=profile.default_model,
    )

    policy_name = policy if policy is not None else binding.policy
    if policy_name is not None and policy_name not in loaded.policies:
        raise DecisionConfigError(f"{loaded.path}: decision {name!r}: unknown policy {policy_name!r}")
    named_policy = loaded.policies.get(policy_name) if policy_name is not None else None

    state_contract = loaded.state_contracts.get(name)
    state_schema = load_state_schema(state_contract, loaded.path, name)
    state_include = state_contract.state_include if state_contract is not None else None
    resolved_contract_hash = contract_hash(
        decision,
        state_schema=state_schema,
        state_include=state_include,
    )
    resolved_binding_hash = binding_hash(profile, resolved_model)
    resolved_policy_hash = policy_hash(named_policy) if named_policy is not None else None

    return ResolvedDecision(
        name=name,
        decision=decision,
        config_path=loaded.path,
        schema_version=loaded.schema,
        provider=profile,
        model=resolved_model,
        policy_name=policy_name,
        policy=named_policy,
        state_schema=state_schema,
        state_include=state_include,
        contract_hash=resolved_contract_hash,
        binding_hash=resolved_binding_hash,
        policy_hash=resolved_policy_hash,
    )


def prepare_named_execution(resolved: ResolvedDecision, state: Any) -> ResolvedExecution:
    """Validate state and apply the resolved projection before provider execution."""
    validate_state(state, resolved.state_schema, resolved.config_path, resolved.name)
    projected_state = project_state(
        state,
        resolved.state_include,
        resolved.config_path,
        resolved.name,
    )
    return ResolvedExecution(
        contract=resolved,
        state=projected_state,
        execution_hash=resolved.execution_hash,
    )


def validate_resolved_provider_capabilities(
    resolved: ResolvedDecision,
    questions: Mapping[str, Any],
    *,
    assets: Mapping[str, Any] | None = None,
    images: bool = False,
) -> None:
    """Check a resolved request against adapter capabilities without creating a client."""
    validate_provider_request(
        resolved.provider.name,
        resolved.provider.capabilities,
        questions=questions,
        assets=assets,
        images=images,
    )
