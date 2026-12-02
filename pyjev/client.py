"""Thin Python convenience API over the provider-neutral decision engines."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
from types import TracebackType
from typing import Any

from typesafe_sdk import Asset, AsyncTypeSafeClient, Content, Image, Question, TypeSafeClient

from .compile import _compile_questions, validate_runtime_decision
from .decisions import BundleDecision, Decision
from .engine import AsyncDecisionEngine, DecisionEngine
from .providers.typesafe import AsyncTypeSafeAdapter, TypeSafeAdapter
from .results import BoxResult, BundleResult, ChoiceResult, NoulResult, ScoreResult


def _contains_sdk_image(value: Any) -> bool:
    if isinstance(value, Image):
        return True
    if isinstance(value, Mapping):
        return any(_contains_sdk_image(key) or _contains_sdk_image(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_contains_sdk_image(item) for item in value)
    if is_dataclass(value):
        return any(_contains_sdk_image(getattr(value, field.name)) for field in fields(value))
    return False


def _replace_sdk_images(value: Any) -> Any:
    if isinstance(value, Image):
        return "<pyjev-image>"
    if isinstance(value, Mapping):
        return {key: _replace_sdk_images(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_replace_sdk_images(item) for item in value]
    return value


def _legacy_content_validator(value: Any) -> bool:
    if value is None or isinstance(value, Image):
        return True
    if isinstance(value, str):
        return bool(value.strip())
    if not isinstance(value, (Mapping, list)):
        return False
    try:
        json.dumps(_replace_sdk_images(value), allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


class Jev(DecisionEngine):
    """Compatibility facade retaining the TypeSafe ``Jev`` interface."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        images: bool = False,
        client: TypeSafeClient | None = None,
    ) -> None:
        adapter = TypeSafeAdapter(api_key=api_key, model=model, timeout=timeout, images=images, client=client)
        super().__init__(provider=adapter)
        self._adapter = adapter
        self._owned_providers.append(adapter)
        self._owns_provider = True
        self._images = images

    def _system_one(
        self,
        *,
        state: Content,
        questions: Mapping[str, Question],
        model: str | None,
        assets: Mapping[str, Asset] | None = None,
    ) -> Any:
        return self._adapter.system_one(state=state, questions=questions, model=model, assets=assets)

    def _require_box_images_enabled(self) -> None:
        self._adapter.require_box_images_enabled("Jev")

    @property
    def client(self) -> TypeSafeClient:
        """Return the underlying TypeSafe SDK client."""
        return self._adapter.client

    def ask(
        self,
        question: Content,
        *,
        state: Content,
        true: Content | None = None,
        false: Content | None = None,
        model: str | None = None,
        assets: Mapping[str, Asset] | None = None,
    ) -> NoulResult:
        """Alias for :meth:`noul`."""
        return self.noul(question, state=state, true=true, false=false, model=model, assets=assets)

    def choice(
        self,
        question: Content,
        *,
        state: Content,
        choices: Mapping[str, Content | None] | Sequence[str],
        model: str | None = None,
        assets: Mapping[str, Asset] | None = None,
    ) -> ChoiceResult:
        criteria = dict(choices) if isinstance(choices, Mapping) else {label: None for label in choices}
        return super().choice(question, state=state, choices=criteria, model=model, assets=assets)

    def evaluate(
        self,
        decision: Decision,
        *,
        state: Content,
        model: str | None = None,
        assets: Mapping[str, Asset] | None = None,
    ) -> NoulResult | ChoiceResult | ScoreResult | BoxResult | BundleResult:
        self._adapter.require_decision_images(decision, "Jev")
        if not _contains_sdk_image(decision):
            return super().evaluate(decision, state=state, model=model, assets=assets)
        validate_runtime_decision(decision, content_validator=_legacy_content_validator)
        response = self._execute(
            state,
            _compile_questions(decision),
            model=self._effective_model(model, decision.model),
            assets=assets,
        )
        return self._result(response, decision)

    def _bundle(
        self,
        decision: BundleDecision,
        *,
        state: Content,
        model: str | None,
        assets: Mapping[str, Asset] | None = None,
    ) -> BundleResult:
        result = self.evaluate(decision, state=state, model=model, assets=assets)
        assert isinstance(result, BundleResult)
        return result

    def run(
        self,
        *,
        state: Content,
        questions: Mapping[str, Question],
        model: str | None = None,
        assets: Mapping[str, Asset] | None = None,
    ) -> dict[str, Any]:
        """Evaluate SDK questions while preserving the historical raw response."""
        self._adapter.require_question_images(questions, "Jev")
        response = self._system_one(state=state, questions=questions, model=model, assets=assets)
        return self._adapter.dump_response(response)

    def auth_test(self) -> NoulResult:
        """Perform one minimal official-SDK request to verify authentication."""
        return self.noul("Is this an authentication test?", state="authentication test")

    def close(self) -> None:
        """Close only a TypeSafe client created by this instance."""
        super().close()

    def __enter__(self) -> Jev:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


class AsyncJev(AsyncDecisionEngine):
    """Native async compatibility facade retaining the ``AsyncJev`` interface."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        images: bool = False,
        client: AsyncTypeSafeClient | None = None,
    ) -> None:
        adapter = AsyncTypeSafeAdapter(api_key=api_key, model=model, timeout=timeout, images=images, client=client)
        super().__init__(provider=adapter)
        self._adapter = adapter
        self._owned_providers.append(adapter)
        self._owns_provider = True
        self._images = images

    async def _system_one(
        self,
        *,
        state: Content,
        questions: Mapping[str, Question],
        model: str | None,
        assets: Mapping[str, Asset] | None = None,
    ) -> Any:
        return await self._adapter.system_one(state=state, questions=questions, model=model, assets=assets)

    def _require_box_images_enabled(self) -> None:
        self._adapter.require_box_images_enabled("AsyncJev")

    @property
    def client(self) -> AsyncTypeSafeClient:
        """Return the underlying native async SDK client."""
        return self._adapter.client

    async def ask(
        self,
        question: Content,
        *,
        state: Content,
        true: Content | None = None,
        false: Content | None = None,
        model: str | None = None,
        assets: Mapping[str, Asset] | None = None,
    ) -> NoulResult:
        """Async alias for :meth:`noul`."""
        return await self.noul(question, state=state, true=true, false=false, model=model, assets=assets)

    async def choice(
        self,
        question: Content,
        *,
        state: Content,
        choices: Mapping[str, Content | None] | Sequence[str],
        model: str | None = None,
        assets: Mapping[str, Asset] | None = None,
    ) -> ChoiceResult:
        criteria = dict(choices) if isinstance(choices, Mapping) else {label: None for label in choices}
        return await super().choice(question, state=state, choices=criteria, model=model, assets=assets)

    async def evaluate(
        self,
        decision: Decision,
        *,
        state: Content,
        model: str | None = None,
        assets: Mapping[str, Asset] | None = None,
    ) -> NoulResult | ChoiceResult | ScoreResult | BoxResult | BundleResult:
        self._adapter.require_decision_images(decision, "AsyncJev")
        if not _contains_sdk_image(decision):
            return await super().evaluate(decision, state=state, model=model, assets=assets)
        validate_runtime_decision(decision, content_validator=_legacy_content_validator)
        response = await self._execute(
            state,
            _compile_questions(decision),
            model=self._effective_model(model, decision.model),
            assets=assets,
        )
        return self._result(response, decision)

    async def _bundle(
        self,
        decision: BundleDecision,
        *,
        state: Content,
        model: str | None,
        assets: Mapping[str, Asset] | None = None,
    ) -> BundleResult:
        result = await self.evaluate(decision, state=state, model=model, assets=assets)
        assert isinstance(result, BundleResult)
        return result

    async def run(
        self,
        *,
        state: Content,
        questions: Mapping[str, Question],
        model: str | None = None,
        assets: Mapping[str, Asset] | None = None,
    ) -> dict[str, Any]:
        """Evaluate SDK questions asynchronously with the historical raw response."""
        self._adapter.require_question_images(questions, "AsyncJev")
        response = await self._system_one(state=state, questions=questions, model=model, assets=assets)
        return self._adapter.dump_response(response)

    async def auth_test(self) -> NoulResult:
        """Perform one minimal async SDK request to verify authentication."""
        return await self.noul("Is this an authentication test?", state="authentication test")

    async def close(self) -> None:
        """Close only an async TypeSafe client created by this instance."""
        await super().close()

    async def __aenter__(self) -> AsyncJev:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()
