"""Provider-neutral synchronous execution for named and inline decisions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from inspect import iscoroutinefunction
from pathlib import Path
from types import TracebackType
from typing import Any, cast

from .compile import _compile_questions, validate_choice_criteria, validate_runtime_decision, validate_score_levels
from .content import Entry
from .context import prepare_named_execution, resolve_execution_model, resolve_named_decision
from .decisions import (
    BoxDecision,
    BundleDecision,
    ChoiceDecision,
    Decision,
    NoulDecision,
    ScoreDecision,
)
from .providers import (
    AsyncDecisionProvider,
    DecisionProvider,
    ProviderConfigError,
    ProviderProfile,
    ProviderRequest,
    ProviderResponse,
    resolve_provider,
    validate_provider_request,
)
from .providers.system_one import AsyncSystemOneSDKAdapter, SystemOneSDKAdapter
from .providers.typesafe import AsyncTypeSafeAdapter, TypeSafeAdapter
from .questions import PortableQuestion
from .results import BoxResult, BundleResult, ChoiceResult, NoulResult, PrimitiveResult, ScoreResult


def _has_async_provider_methods(provider: object) -> bool:
    return any(iscoroutinefunction(getattr(provider, method)) for method in ("execute", "models", "close"))


def _has_native_async_provider_methods(provider: object) -> bool:
    return all(iscoroutinefunction(getattr(provider, method)) for method in ("execute", "models", "close"))


def _load_validated_named_decision(
    name: str,
    state: Any,
    config: str | Path | None,
) -> tuple[Decision, Any]:
    resolved = resolve_named_decision(name, config=config)
    prepared = prepare_named_execution(resolved, state)
    return resolved.decision, prepared.state


def _make_sync_provider(
    profile: ProviderProfile,
    *,
    api_key: str | None,
    model: str | None,
    timeout: float | None,
    images: bool,
    base_url: str | None,
) -> DecisionProvider:
    if profile.adapter == "typesafe-sdk":
        return TypeSafeAdapter(api_key=api_key, model=model, timeout=timeout, images=images, base_url=base_url)
    return SystemOneSDKAdapter(
        profile,
        api_key=api_key,
        model=model,
        timeout=timeout,
        images=images,
        base_url=base_url,
    )


def _make_async_provider(
    profile: ProviderProfile,
    *,
    api_key: str | None,
    model: str | None,
    timeout: float | None,
    images: bool,
    base_url: str | None,
) -> AsyncDecisionProvider:
    if profile.adapter == "typesafe-sdk":
        return AsyncTypeSafeAdapter(api_key=api_key, model=model, timeout=timeout, images=images, base_url=base_url)
    return AsyncSystemOneSDKAdapter(
        profile,
        api_key=api_key,
        model=model,
        timeout=timeout,
        images=images,
        base_url=base_url,
    )


class DecisionEngine:
    """Execute provider-neutral decision questions through one configured provider."""

    def __init__(
        self,
        *,
        provider: str | ProviderProfile | DecisionProvider | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        images: bool = False,
        base_url: str | None = None,
    ) -> None:
        self._profile: ProviderProfile | None = None
        self._engine_profile: ProviderProfile | None = None
        self._provider_name: str | None = None
        self._provider: DecisionProvider | None = None
        self._injected_provider = False
        self._owns_provider = False
        self._owned_providers: list[DecisionProvider] = []
        self._api_key = api_key
        self._model_override = model
        self._timeout = timeout
        self._images = images
        self._base_url = base_url

        if isinstance(provider, ProviderProfile):
            self._engine_profile = provider
        elif isinstance(provider, str):
            self._provider_name = provider
            try:
                self._engine_profile = resolve_provider(explicit=provider)
            except ProviderConfigError:
                self._engine_profile = None
        elif provider is not None:
            if any(value is not None for value in (api_key, model, timeout, base_url)) or images:
                raise ProviderConfigError("provider construction options cannot be used with an injected provider")
            if not isinstance(provider, DecisionProvider) or _has_async_provider_methods(provider):
                raise ProviderConfigError("provider must implement the synchronous DecisionProvider protocol")
            self._provider = provider
            self._injected_provider = True
            return

        if self._engine_profile is not None:
            self._provider = _make_sync_provider(
                self._engine_profile,
                api_key=api_key,
                model=model,
                timeout=timeout,
                images=images,
                base_url=base_url,
            )
            self._profile = self._engine_profile
            self._owned_providers.append(self._provider)
            self._owns_provider = True

    def _ensure_provider(self, profile: ProviderProfile | None = None) -> DecisionProvider:
        if self._injected_provider:
            return cast(DecisionProvider, self._provider)
        selected_profile = profile or self._engine_profile or resolve_provider(explicit=self._provider_name)
        if self._provider is not None and self._profile == selected_profile:
            return self._provider
        self._provider = _make_sync_provider(
            selected_profile,
            api_key=self._api_key,
            model=self._model_override,
            timeout=self._timeout,
            images=self._images,
            base_url=self._base_url,
        )
        self._profile = selected_profile
        self._owned_providers.append(self._provider)
        self._owns_provider = True
        return self._provider

    @property
    def provider(self) -> DecisionProvider:
        """Return the active provider adapter, creating the default lazily."""
        return self._ensure_provider()

    @property
    def native_client(self) -> Any | None:
        """Return the adapter's native client when it exposes one."""
        return getattr(self.provider, "client", None)

    def _effective_model(self, explicit: str | None, decision_model: str | None = None) -> str | None:
        profile = self._engine_profile or resolve_provider(explicit=self._provider_name)
        return resolve_execution_model(
            call_model=explicit,
            engine_model=self._model_override,
            decision_model=decision_model,
            provider_default=None if self._injected_provider else profile.default_model,
        )

    def _execute(
        self,
        state: Any,
        questions: Mapping[str, PortableQuestion],
        *,
        model: str | None,
        assets: Mapping[str, Any] | None,
        provider: DecisionProvider | None = None,
    ) -> ProviderResponse:
        selected_provider = provider if provider is not None else self._ensure_provider()
        validate_provider_request(
            selected_provider.name,
            selected_provider.capabilities,
            questions=questions,
            assets=assets,
            images=self._images,
        )
        request = ProviderRequest(state=state, questions=questions, model=model, assets=assets)
        response = selected_provider.execute(request)
        if response.requested_model is None and model is not None:
            response = replace(response, requested_model=model)
        return response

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
            provider=response.provider,
            requested_model=response.requested_model,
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
        provider: str | ProviderProfile | None = None,
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> PrimitiveResult | BundleResult:
        resolved = resolve_named_decision(
            name,
            config=config,
            provider=provider,
            engine_provider=self._engine_profile or self._provider_name,
            model=model,
            engine_model=self._model_override,
        )
        prepared = prepare_named_execution(resolved, state)
        validate_runtime_decision(resolved.decision)
        response = self._execute(
            prepared.state,
            _compile_questions(resolved.decision),
            model=resolved.model,
            assets=assets,
            provider=self._ensure_provider(resolved.provider),
        )
        return self._result(response, resolved.decision)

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
            provider=response.provider,
            requested_model=response.requested_model,
        )

    def models(self) -> list[dict[str, Any]]:
        provider = self.provider
        validate_provider_request(provider.name, provider.capabilities, model_listing=True)
        return provider.models()

    def close(self) -> None:
        """Close provider adapters created by this engine."""
        for provider in self._owned_providers:
            provider.close()
        self._owned_providers.clear()
        self._owns_provider = False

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
        provider: str | ProviderProfile | AsyncDecisionProvider | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        images: bool = False,
        base_url: str | None = None,
    ) -> None:
        self._profile: ProviderProfile | None = None
        self._engine_profile: ProviderProfile | None = None
        self._provider_name: str | None = None
        self._provider: AsyncDecisionProvider | None = None
        self._injected_provider = False
        self._owns_provider = False
        self._owned_providers: list[AsyncDecisionProvider] = []
        self._api_key = api_key
        self._model_override = model
        self._timeout = timeout
        self._images = images
        self._base_url = base_url

        if isinstance(provider, ProviderProfile):
            self._engine_profile = provider
        elif isinstance(provider, str):
            self._provider_name = provider
            try:
                self._engine_profile = resolve_provider(explicit=provider)
            except ProviderConfigError:
                self._engine_profile = None
        elif provider is not None:
            if any(value is not None for value in (api_key, model, timeout, base_url)) or images:
                raise ProviderConfigError("provider construction options cannot be used with an injected provider")
            if not isinstance(provider, AsyncDecisionProvider) or not _has_native_async_provider_methods(provider):
                raise ProviderConfigError("provider must implement the native async AsyncDecisionProvider protocol")
            self._provider = provider
            self._injected_provider = True
            return

        if self._engine_profile is not None:
            self._provider = _make_async_provider(
                self._engine_profile,
                api_key=api_key,
                model=model,
                timeout=timeout,
                images=images,
                base_url=base_url,
            )
            self._profile = self._engine_profile
            self._owned_providers.append(self._provider)
            self._owns_provider = True

    def _ensure_provider(self, profile: ProviderProfile | None = None) -> AsyncDecisionProvider:
        if self._injected_provider:
            return cast(AsyncDecisionProvider, self._provider)
        selected_profile = profile or self._engine_profile or resolve_provider(explicit=self._provider_name)
        if self._provider is not None and self._profile == selected_profile:
            return self._provider
        self._provider = _make_async_provider(
            selected_profile,
            api_key=self._api_key,
            model=self._model_override,
            timeout=self._timeout,
            images=self._images,
            base_url=self._base_url,
        )
        self._profile = selected_profile
        self._owned_providers.append(self._provider)
        self._owns_provider = True
        return self._provider

    @property
    def provider(self) -> AsyncDecisionProvider:
        """Return the active asynchronous provider adapter, creating it lazily."""
        return self._ensure_provider()

    @property
    def native_client(self) -> Any | None:
        """Return the adapter's native async client when exposed."""
        return getattr(self.provider, "client", None)

    def _effective_model(self, explicit: str | None, decision_model: str | None = None) -> str | None:
        profile = self._engine_profile or resolve_provider(explicit=self._provider_name)
        return resolve_execution_model(
            call_model=explicit,
            engine_model=self._model_override,
            decision_model=decision_model,
            provider_default=None if self._injected_provider else profile.default_model,
        )

    async def _execute(
        self,
        state: Any,
        questions: Mapping[str, PortableQuestion],
        *,
        model: str | None,
        assets: Mapping[str, Any] | None,
        provider: AsyncDecisionProvider | None = None,
    ) -> ProviderResponse:
        selected_provider = provider if provider is not None else self._ensure_provider()
        validate_provider_request(
            selected_provider.name,
            selected_provider.capabilities,
            questions=questions,
            assets=assets,
            images=self._images,
        )
        request = ProviderRequest(state=state, questions=questions, model=model, assets=assets)
        response = await selected_provider.execute(request)
        if response.requested_model is None and model is not None:
            response = replace(response, requested_model=model)
        return response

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
            provider=response.provider,
            requested_model=response.requested_model,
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
        provider: str | ProviderProfile | None = None,
        model: str | None = None,
        assets: Mapping[str, Any] | None = None,
    ) -> PrimitiveResult | BundleResult:
        resolved = resolve_named_decision(
            name,
            config=config,
            provider=provider,
            engine_provider=self._engine_profile or self._provider_name,
            model=model,
            engine_model=self._model_override,
        )
        prepared = prepare_named_execution(resolved, state)
        validate_runtime_decision(resolved.decision)
        response = await self._execute(
            prepared.state,
            _compile_questions(resolved.decision),
            model=resolved.model,
            assets=assets,
            provider=self._ensure_provider(resolved.provider),
        )
        return self._result(response, resolved.decision)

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
            provider=response.provider,
            requested_model=response.requested_model,
        )

    async def models(self) -> list[dict[str, Any]]:
        provider = self.provider
        validate_provider_request(provider.name, provider.capabilities, model_listing=True)
        return await provider.models()

    async def close(self) -> None:
        """Close provider adapters created by this engine."""
        for provider in self._owned_providers:
            await provider.close()
        self._owned_providers.clear()
        self._owns_provider = False

    async def __aenter__(self) -> AsyncDecisionEngine:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()
