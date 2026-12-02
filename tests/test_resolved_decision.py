from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from pyjev.context import prepare_named_execution, resolve_execution_model, resolve_named_decision
from pyjev.engine import AsyncDecisionEngine, DecisionEngine
from pyjev.providers import ProviderRequest, ProviderResponse
from pyjev.results import ChoiceResult


def write_config(
    tmp_path: Path,
    *,
    decision_provider: str | None = "staging",
    model: str | None = "decision-model",
) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    provider_line = f'provider = "{decision_provider}"\n' if decision_provider is not None else ""
    model_line = f'model = "{model}"\n' if model is not None else ""
    path = tmp_path / ".pyjev.toml"
    path.write_text(
        f"""[pyjev]
 schema = 2
 default_provider = "liquid"

[provider.liquid]
type = "system-one"
base_url = "https://liquid.example/decisions"
model = "liquid-default"

[provider.staging]
type = "system-one"
base_url = "https://staging.example/decisions"
model = "staging-default"

[decision.route]
type = "choice"
question = "Which team?"
{provider_line}{model_line}state_schema = {{ type = "object", required = ["subject"] }}
state_include = ["subject"]
policy = "production"

[decision.route.options]
billing = "Payment issue"
engineering = "Technical issue"

[policy.production]
type = "confidence"
minimum = 0.85
""".replace("\n schema", "\nschema"),
        encoding="utf-8",
    )
    return path


def test_resolved_decision_applies_provider_and_policy_precedence(tmp_path: Path) -> None:
    config = write_config(tmp_path)

    defaulted = resolve_named_decision("route", config=config, provider=None)
    assert defaulted.provider.name == "staging"
    assert defaulted.policy_name == "production"
    assert defaulted.policy.minimum == 0.85

    configured_default = resolve_named_decision(
        "route",
        config=write_config(tmp_path / "default", decision_provider=None),
    )
    assert configured_default.provider.name == "liquid"

    engine_override = resolve_named_decision("route", config=config, engine_provider="liquid")
    assert engine_override.provider.name == "liquid"

    call_override = resolve_named_decision("route", config=config, engine_provider="liquid", provider="staging")
    assert call_override.provider.name == "staging"


def test_resolved_decision_projects_and_validates_state(tmp_path: Path) -> None:
    resolved = resolve_named_decision("route", config=write_config(tmp_path))
    prepared = prepare_named_execution(
        resolved,
        {"subject": "Duplicate charge", "private": "must not be sent"},
    )

    assert prepared.state == {"subject": "Duplicate charge"}
    assert prepared.execution_hash == resolved.execution_hash
    with pytest.raises(ValueError, match="state does not satisfy"):
        prepare_named_execution(resolved, {"private": "missing required field"})


def test_model_precedence_is_shared_and_keeps_provider_default_last() -> None:
    resolve = resolve_execution_model
    assert resolve(provider_default="provider") == "provider"
    assert resolve(decision_model="decision", provider_default="provider") == "decision"
    assert resolve(binding_model="binding", decision_model="decision", provider_default="provider") == "binding"
    assert resolve(engine_model="engine", binding_model="binding", decision_model="decision") == "engine"
    assert resolve(call_model="call", engine_model="engine") == "call"
    assert resolve() is None


class CapturingSyncAdapter:
    instances: list[CapturingSyncAdapter] = []

    def __init__(self, profile: Any, **kwargs: Any) -> None:
        self.profile = profile
        self.kwargs = kwargs
        self.requests: list[ProviderRequest] = []
        self.closed = False
        self.__class__.instances.append(self)

    @property
    def name(self) -> str:
        return self.profile.name

    @property
    def capabilities(self) -> Any:
        return self.profile.capabilities

    def execute(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        model = request.model or "returned-model"
        answer = ChoiceResult("billing", 0.91, {"billing": 0.91}, model, {}, {})
        return ProviderResponse(self.name, model, {"answer": answer}, {}, "request", {})

    def models(self) -> list[dict[str, Any]]:
        return []

    def close(self) -> None:
        self.closed = True


class CapturingAsyncAdapter:
    instances: list[CapturingAsyncAdapter] = []

    def __init__(self, profile: Any, **kwargs: Any) -> None:
        self.profile = profile
        self.kwargs = kwargs
        self.requests: list[ProviderRequest] = []
        self.closed = False
        self.__class__.instances.append(self)

    @property
    def name(self) -> str:
        return self.profile.name

    @property
    def capabilities(self) -> Any:
        return self.profile.capabilities

    async def execute(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        model = request.model or "returned-model"
        answer = ChoiceResult("billing", 0.91, {"billing": 0.91}, model, {}, {})
        return ProviderResponse(self.name, model, {"answer": answer}, {}, "request", {})

    async def models(self) -> list[dict[str, Any]]:
        return []

    async def close(self) -> None:
        self.closed = True


def test_sync_engine_uses_config_profile_and_model_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import pyjev.engine as engine_module

    CapturingSyncAdapter.instances.clear()
    monkeypatch.setattr(engine_module, "SystemOneSDKAdapter", CapturingSyncAdapter)
    config = write_config(tmp_path)

    with DecisionEngine(model="engine-model") as engine:
        engine.decide("route", state={"subject": "ticket", "private": "secret"}, config=config)
        first = CapturingSyncAdapter.instances[-1]
        assert first.profile.name == "staging"
        assert first.requests[-1].model == "engine-model"
        assert first.requests[-1].state == {"subject": "ticket"}

        engine.decide(
            "route",
            state={"subject": "ticket"},
            config=config,
            model="call-model",
        )
        assert CapturingSyncAdapter.instances[-1].requests[-1].model == "call-model"


def test_explicit_engine_provider_overrides_named_binding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import pyjev.engine as engine_module

    CapturingSyncAdapter.instances.clear()
    monkeypatch.setattr(engine_module, "SystemOneSDKAdapter", CapturingSyncAdapter)
    config = write_config(tmp_path, decision_provider="liquid")

    with DecisionEngine(provider="staging") as engine:
        engine.decide("route", state={"subject": "ticket"}, config=config)

    assert CapturingSyncAdapter.instances[-1].profile.name == "staging"


def test_async_engine_uses_config_profile_and_call_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import pyjev.engine as engine_module

    CapturingAsyncAdapter.instances.clear()
    monkeypatch.setattr(engine_module, "AsyncSystemOneSDKAdapter", CapturingAsyncAdapter)
    config = write_config(tmp_path)

    async def run() -> None:
        async with AsyncDecisionEngine() as engine:
            await engine.decide("route", state={"subject": "ticket"}, config=config, model="call-model")

    asyncio.run(run())
    adapter = CapturingAsyncAdapter.instances[-1]
    assert adapter.profile.name == "staging"
    assert adapter.requests[-1].model == "call-model"
    assert adapter.requests[-1].state == {"subject": "ticket"}
