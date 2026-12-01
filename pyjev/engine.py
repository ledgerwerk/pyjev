"""Provider-neutral synchronous execution for named and inline decisions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from inspect import iscoroutinefunction
from pathlib import Path
from types import TracebackType
from typing import Any, cast

from .compile import _compile_questions, validate_choice_criteria, validate_runtime_decision, validate_score_levels
from .content import Entry
from .decisions import (
    BoxDecision,
    BundleDecision,
    ChoiceDecision,
    Decision,
    DecisionConfigError,
    NoulDecision,
    ScoreDecision,
    load_config,
)
from .providers import (
    AsyncDecisionProvider,
    DecisionProvider,
    ProviderConfigError,
    ProviderProfile,
    ProviderRequest,
    ProviderResponse,
    resolve_model,
    resolve_provider,
    validate_provider_request,
)
from .providers.system_one import AsyncSystemOneSDKAdapter, SystemOneSDKAdapter
from .providers.typesafe import AsyncTypeSafeAdapter, TypeSafeAdapter
from .questions import PortableQuestion
from .results import BoxResult, BundleResult, ChoiceResult, NoulResult, PrimitiveResult, ScoreResult
from .state import load_state_schema, project_state, validate_state


def _has_async_provider_methods(provider: object) -> bool:
    return any(iscoroutinefunction(getattr(provider, method)) for method in ("execute", "models", "close"))


def _has_native_async_provider_methods(provider: object) -> bool:
    return all(iscoroutinefunction(getattr(provider, method)) for method in ("execute", "models", "close"))


def _load_validated_named_decision(
    name: str,
    state: Any,
    config: str | Path | None,
) -> tuple[Decision, Any]:
    if not isinstance(name, str) or not name.strip():
        raise DecisionConfigError("Decision name must be a nonempty string.")
    loaded = load_config(config)
    try:
        decision = loaded.decisions[name]
    except KeyError as exc:
        raise DecisionConfigError(f"{loaded.path}: decision {name!r}: not found") from exc
    state_contract = loaded.state_contracts.get(name)
    state_schema = load_state_schema(state_contract, loaded.path, name)
    validate_state(state, state_schema, loaded.path, name)
    include_paths = state_contract.state_include if state_contract is not None else None
    return decision, project_state(state, include_paths, loaded.path, name)


class DecisionEngine:
    """Execute provider-neutral decision questions through one configured provider."""

    def __init__(
        self,
        *,
        provider: str | DecisionProvider = "typesafe",
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        images: bool = False,
        base_url: str | None = None,
    ) -> None:
        self._profile: ProviderProfile | None = None
        self._model: str | None = None
        self._images = images

        if not isinstance(provider, str):
            if any(value is not None for value in (api_key, model, timeout, base_url)) or images:
                raise ProviderConfigError("provider construction options cannot be used with an injected provider")
            if not isinstance(provider, DecisionProvider) or _has_async_provider_methods(provider):
                raise ProviderConfigError("provider must implement the synchronous DecisionProvider protocol")
            self._provider = provider
            self._owns_provider = False
            return

        profile = resolve_provider(explicit=provider)
        self._profile = profile
        self._model = resolve_model(profile, explicit=model)
        if profile.adapter == "typesafe-sdk":
            self._provider = TypeSafeAdapter(
                api_key=api_key,
                model=self._model,
                timeout=timeout,
                images=images,
                base_url=base_url,
            )
        else:
            self._provider = SystemOneSDKAdapter(
                profile,
                api_key=api_key,
                model=self._model,
                timeout=timeout,
                images=images,
                base_url=base_url,
            )
        self._owns_provider = True

    @property
    def provider(self) -> DecisionProvider:
        """Return the configured provider adapter."""
        return self._provider

    @property
    def native_client(self) -> Any | None:
        """Return the adapter's native client when it exposes one."""
        return getattr(self._provider, "client", None)

    def _effective_model(self, explicit: str | None, decision_model: str | None = None) -> str | None:
        if self._profile is None:
            return explicit if explicit is not None else decision_model
        configured_model = explicit if explicit is not None else self._model
        return resolve_model(self._profile, explicit=configured_model, decision_model=decision_model)

    def _execute(
        self,
        state: Any,
        questions: Mapping[str, PortableQuestion],
        *,
        model: str | None,
        assets: Mapping[str, Any] | None,
    ) -> ProviderResponse:
        validate_provider_request(
            self._provider.name,
            self._provider.capabilities,
            questions=questions,
            assets=assets,
            images=self._images,
        )
        return self._provider.execute(ProviderRequest(state=state, questions=questions, model=model, assets=assets))

    @staticmethod
    def _result(response: ProviderResponse, decision: Decision) -> PrimitiveResult | BundleResult:
        if not isinstance(decision, BundleDecision):
            return response.answers["answer"]
        return BundleResult(
            answers=dict(response.answers),
            model=response.model,
            usage=response.usage,
            raw=response.raw or {},
            request_id=response.request_id,
        )

    def noul(
        self,
        question: Entry,
        *,
        state: Any,
        true: Entry = None,
        false: Entry = None,
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> NoulResult:
        decision = NoulDecision(name="answer", question=question, true=true, false=false)
        return cast(NoulResult, self.evaluate(decision, state=state, model=model, assets=assets))

    def choice(
        self,
        question: Entry,
        *,
        state: Any,
        choices: Mapping[str, Entry] | Sequence[str],
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> ChoiceResult:
        decision = ChoiceDecision(
            name="answer",
            question=question,
            options=validate_choice_criteria(choices),
        )
        return cast(ChoiceResult, self.evaluate(decision, state=state, model=model, assets=assets))

    def score(
        self,
        question: Entry,
        *,
        state: Any,
        levels: Sequence[Entry],
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> ScoreResult:
        decision = ScoreDecision(
            name="answer",
            question=question,
            levels=tuple(validate_score_levels(levels)),
        )
        return cast(ScoreResult, self.evaluate(decision, state=state, model=model, assets=assets))

    def box(
        self,
        question: Entry,
        *,
        state: Any,
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> BoxResult:
        decision = BoxDecision(name="answer", question=question)
        return cast(BoxResult, self.evaluate(decision, state=state, model=model, assets=assets))

    def evaluate(
        self,
        decision: Decision,
        *,
        state: Any,
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> PrimitiveResult | BundleResult:
        validate_runtime_decision(decision)
        questions = _compile_questions(decision)
        response = self._execute(
            state,
            questions,
            model=self._effective_model(model, decision.model),
            assets=assets,
        )
        return self._result(response, decision)

    def decide(
        self,
        name: str,
        *,
        state: Any,
        config: str | Path | None = None,
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> PrimitiveResult | BundleResult:
        decision, projected_state = _load_validated_named_decision(name, state, config)
        return self.evaluate(decision, state=projected_state, model=model, assets=assets)

    def run(
        self,
        *,
        state: Any,
        questions: Mapping[str, PortableQuestion],
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> BundleResult:
        response = self._execute(
            state,
            questions,
            model=self._effective_model(model),
            assets=assets,
        )
        return BundleResult(
            answers=dict(response.answers),
            model=response.model,
            usage=response.usage,
            raw=response.raw or {},
            request_id=response.request_id,
        )

    def models(self) -> list[dict[str, Any]]:
        validate_provider_request(self._provider.name, self._provider.capabilities, model_listing=True)
        return self._provider.models()

    def close(self) -> None:
        """Close the provider adapter only when this engine created it."""
        if self._owns_provider:
            self._provider.close()

    def __enter__(self) -> DecisionEngine:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


class AsyncDecisionEngine:
    """Execute decisions through a provider's native asynchronous operations."""

    def __init__(
        self,
        *,
        provider: str | AsyncDecisionProvider = "typesafe",
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        images: bool = False,
        base_url: str | None = None,
    ) -> None:
        self._profile: ProviderProfile | None = None
        self._model: str | None = None
        self._images = images

        if not isinstance(provider, str):
            if any(value is not None for value in (api_key, model, timeout, base_url)) or images:
                raise ProviderConfigError("provider construction options cannot be used with an injected provider")
            if not isinstance(provider, AsyncDecisionProvider) or not _has_native_async_provider_methods(provider):
                raise ProviderConfigError("provider must implement the native async AsyncDecisionProvider protocol")
            self._provider = provider
            self._owns_provider = False
            return

        profile = resolve_provider(explicit=provider)
        self._profile = profile
        self._model = resolve_model(profile, explicit=model)
        if profile.adapter == "typesafe-sdk":
            self._provider = AsyncTypeSafeAdapter(
                api_key=api_key,
                model=self._model,
                timeout=timeout,
                images=images,
                base_url=base_url,
            )
        else:
            self._provider = AsyncSystemOneSDKAdapter(
                profile,
                api_key=api_key,
                model=self._model,
                timeout=timeout,
                images=images,
                base_url=base_url,
            )
        self._owns_provider = True

    @property
    def provider(self) -> AsyncDecisionProvider:
        """Return the configured asynchronous provider adapter."""
        return self._provider

    @property
    def native_client(self) -> Any | None:
        """Return the adapter's native async client when exposed."""
        return getattr(self._provider, "client", None)

    def _effective_model(self, explicit: str | None, decision_model: str | None = None) -> str | None:
        if self._profile is None:
            return explicit if explicit is not None else decision_model
        configured_model = explicit if explicit is not None else self._model
        return resolve_model(self._profile, explicit=configured_model, decision_model=decision_model)

    async def _execute(
        self,
        state: Any,
        questions: Mapping[str, PortableQuestion],
        *,
        model: str | None,
        assets: Mapping[str, Any] | None,
    ) -> ProviderResponse:
        validate_provider_request(
            self._provider.name,
            self._provider.capabilities,
            questions=questions,
            assets=assets,
            images=self._images,
        )
        request = ProviderRequest(state=state, questions=questions, model=model, assets=assets)
        return await self._provider.execute(request)

    @staticmethod
    def _result(response: ProviderResponse, decision: Decision) -> PrimitiveResult | BundleResult:
        if not isinstance(decision, BundleDecision):
            return response.answers["answer"]
        return BundleResult(
            answers=dict(response.answers),
            model=response.model,
            usage=response.usage,
            raw=response.raw or {},
            request_id=response.request_id,
        )

    async def noul(
        self,
        question: Entry,
        *,
        state: Any,
        true: Entry = None,
        false: Entry = None,
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> NoulResult:
        decision = NoulDecision(name="answer", question=question, true=true, false=false)
        return cast(NoulResult, await self.evaluate(decision, state=state, model=model, assets=assets))

    async def choice(
        self,
        question: Entry,
        *,
        state: Any,
        choices: Mapping[str, Entry] | Sequence[str],
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> ChoiceResult:
        decision = ChoiceDecision(
            name="answer",
            question=question,
            options=validate_choice_criteria(choices),
        )
        return cast(ChoiceResult, await self.evaluate(decision, state=state, model=model, assets=assets))

    async def score(
        self,
        question: Entry,
        *,
        state: Any,
        levels: Sequence[Entry],
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> ScoreResult:
        decision = ScoreDecision(
            name="answer",
            question=question,
            levels=tuple(validate_score_levels(levels)),
        )
        return cast(ScoreResult, await self.evaluate(decision, state=state, model=model, assets=assets))

    async def box(
        self,
        question: Entry,
        *,
        state: Any,
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> BoxResult:
        decision = BoxDecision(name="answer", question=question)
        return cast(BoxResult, await self.evaluate(decision, state=state, model=model, assets=assets))

    async def evaluate(
        self,
        decision: Decision,
        *,
        state: Any,
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> PrimitiveResult | BundleResult:
        validate_runtime_decision(decision)
        questions = _compile_questions(decision)
        response = await self._execute(
            state,
            questions,
            model=self._effective_model(model, decision.model),
            assets=assets,
        )
        return self._result(response, decision)

    async def decide(
        self,
        name: str,
        *,
        state: Any,
        config: str | Path | None = None,
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> PrimitiveResult | BundleResult:
        decision, projected_state = _load_validated_named_decision(name, state, config)
        return await self.evaluate(decision, state=projected_state, model=model, assets=assets)

    async def run(
        self,
        *,
        state: Any,
        questions: Mapping[str, PortableQuestion],
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> BundleResult:
        response = await self._execute(
            state,
            questions,
            model=self._effective_model(model),
            assets=assets,
        )
        return BundleResult(
            answers=dict(response.answers),
            model=response.model,
            usage=response.usage,
            raw=response.raw or {},
            request_id=response.request_id,
        )

    async def models(self) -> list[dict[str, Any]]:
        validate_provider_request(self._provider.name, self._provider.capabilities, model_listing=True)
        return await self._provider.models()

    async def close(self) -> None:
        """Close the provider adapter only when this engine created it."""
        if self._owns_provider:
            await self._provider.close()

    async def __aenter__(self) -> AsyncDecisionEngine:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()
