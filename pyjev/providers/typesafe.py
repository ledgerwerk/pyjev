"""TypeSafe SDK adaptation for PyJev decisions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from typesafe_sdk import (
    Asset,
    AsyncTypeSafeClient,
    Box,
    Choice,
    Content,
    Noul,
    NoulCriteria,
    Question,
    Score,
    TypeSafeClient,
)

from ..compile import validate_choice_criteria, validate_score_levels
from ..credentials import get_api_key
from ..decisions import (
    BoxDecision,
    BundleDecision,
    ChoiceDecision,
    Decision,
    NoulDecision,
    PrimitiveDecision,
    ScoreDecision,
)
from ..questions import BoxQuestion, ChoiceQuestion, NoulQuestion, PortableQuestion, ScoreQuestion
from ..results import BoxResult, BundleResult, ChoiceResult, NoulResult, PrimitiveResult, ScoreResult
from .base import ProviderRequest, ProviderResponse
from .capabilities import validate_provider_request
from .profiles import TYPESAFE_CAPABILITIES

_IMAGE_HEADERS = {"TypeSafe-Danger-Zone-Images": "true"}


def build_noul(
    question: Content | None,
    *,
    true: Content | None = None,
    false: Content | None = None,
) -> Noul:
    criteria: NoulCriteria | None = None
    if true is not None or false is not None:
        criteria = {"true": true, "false": false}
    return Noul(instructions=question, criteria=criteria)


def build_choice(
    question: Content | None,
    choices: Mapping[str, Content | None] | Sequence[str],
) -> Choice:
    return Choice(instructions=question, criteria=validate_choice_criteria(choices))


def build_score(question: Content | None, levels: Sequence[Content]) -> Score:
    criteria = validate_score_levels(levels)
    if any(level is None for level in criteria):
        return Score.model_construct(instructions=question, criteria=criteria)
    return Score(instructions=question, criteria=criteria)


def build_box(question: Content | None) -> Box:
    return Box(instructions=question)


def build_question(decision: Decision) -> Question:
    if isinstance(decision, NoulDecision):
        return build_noul(decision.question, true=decision.true, false=decision.false)
    if isinstance(decision, ChoiceDecision):
        return build_choice(decision.question, decision.options)
    if isinstance(decision, ScoreDecision):
        return build_score(decision.question, decision.levels)
    if isinstance(decision, BoxDecision):
        return build_box(decision.question)
    raise TypeError(f"Unsupported decision type: {type(decision).__name__}")


def _build_portable_question(question: PortableQuestion) -> Question:
    if isinstance(question, NoulQuestion):
        return build_noul(question.instructions, true=question.true, false=question.false)
    if isinstance(question, ChoiceQuestion):
        return build_choice(question.instructions, question.criteria)
    if isinstance(question, ScoreQuestion):
        return build_score(question.instructions, question.criteria)
    if isinstance(question, BoxQuestion):
        return build_box(question.instructions)
    raise TypeError(f"Unsupported portable question type: {type(question).__name__}")


def build_decision_questions(decision: Decision) -> dict[str, Question]:
    if isinstance(decision, BundleDecision):
        return {name: build_question(child) for name, child in decision.questions.items()}
    return {"answer": build_question(decision)}


def _request_id(response: Any) -> str | None:
    try:
        value = response.request_id
    except Exception:
        return None
    return value if isinstance(value, str) else None


def _usage(response: Any) -> dict[str, Any]:
    return response.usage.model_dump(mode="json")


def _uses_box(decision: Decision) -> bool:
    if isinstance(decision, BoxDecision):
        return True
    if isinstance(decision, BundleDecision):
        return any(isinstance(child, BoxDecision) for child in decision.questions.values())
    return False


def _is_box_question(question: Question) -> bool:
    return isinstance(question, Box) or (isinstance(question, Mapping) and question.get("type") == "box")


def _primitive_result(
    response: Any,
    name: str,
    decision: PrimitiveDecision | str,
    *,
    provider: str | None = None,
    requested_model: str | None = None,
) -> PrimitiveResult:
    request_id = _request_id(response)
    kind = decision if isinstance(decision, str) else type(decision)
    if kind in ("noul", NoulDecision):
        answer = response.nouls[name]
        return NoulResult(
            value=answer.noul,
            model=response.model,
            usage=_usage(response),
            raw=answer.model_dump(mode="json"),
            request_id=request_id,
            provider=provider,
            requested_model=requested_model,
        )
    if kind in ("choice", ChoiceDecision):
        answer = response.choices[name]
        return ChoiceResult(
            value=answer.choice,
            confidence=answer.confidence,
            probabilities=dict(answer.probabilities),
            model=response.model,
            usage=_usage(response),
            raw=answer.model_dump(mode="json"),
            request_id=request_id,
            provider=provider,
            requested_model=requested_model,
        )
    if kind in ("box", BoxDecision):
        answer = response.boxes[name]
        return BoxResult(
            value={
                "top": answer.box.top,
                "bottom": answer.box.bottom,
                "left": answer.box.left,
                "right": answer.box.right,
            },
            confidence=answer.confidence,
            model=response.model,
            usage=_usage(response),
            raw=answer.model_dump(mode="json"),
            request_id=request_id,
            provider=provider,
            requested_model=requested_model,
        )
    answer = response.scores[name]
    return ScoreResult(
        value=answer.score,
        confidence=answer.confidence,
        probabilities=dict(answer.probabilities),
        legend=dict(answer.legend),
        model=response.model,
        usage=_usage(response),
        raw=answer.model_dump(mode="json"),
        request_id=request_id,
        provider=provider,
        requested_model=requested_model,
    )


def _decision_result(
    response: Any,
    decision: Decision,
    *,
    provider: str | None = None,
    requested_model: str | None = None,
) -> PrimitiveResult | BundleResult:
    if not isinstance(decision, BundleDecision):
        return _primitive_result(response, "answer", decision, provider=provider, requested_model=requested_model)
    answers = {
        name: _primitive_result(response, name, child, provider=provider, requested_model=requested_model)
        for name, child in decision.questions.items()
    }
    return BundleResult(
        answers=answers,
        model=response.model,
        usage=_usage(response),
        raw=response.model_dump(mode="json"),
        request_id=_request_id(response),
        provider=provider,
        requested_model=requested_model,
    )


class TypeSafeAdapter:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        base_url: str | None = None,
        images: bool = False,
        client: TypeSafeClient | None = None,
    ) -> None:
        if client is not None and any(value is not None for value in (api_key, model, timeout, base_url)):
            raise ValueError("api_key, model, timeout, and base_url cannot be used with an injected client")
        self.name = "typesafe"
        self._model = model
        self.capabilities = TYPESAFE_CAPABILITIES
        self._owns_client = client is None
        self._images = images
        if client is not None:
            self._client = client
        else:
            client_kwargs: dict[str, Any] = {
                "api_key": get_api_key(api_key),
                "model": model,
                "timeout": timeout,
            }
            if base_url is not None:
                client_kwargs["base_url"] = base_url
            self._client = TypeSafeClient(**client_kwargs)

    @property
    def client(self) -> TypeSafeClient:
        return self._client

    def system_one(
        self,
        *,
        state: Content,
        questions: Mapping[str, Question],
        model: str | None,
        assets: Mapping[str, Asset] | None = None,
    ) -> Any:
        validate_provider_request(
            self.name,
            self.capabilities,
            questions=questions,
            assets=assets,
            images=self._images,
        )
        kwargs: dict[str, Any] = {"state": state, "questions": questions, "model": model}
        if assets is not None:
            kwargs["assets"] = assets
        if self._images:
            kwargs["extra_headers"] = _IMAGE_HEADERS
        return self._client.system_one(**kwargs)

    def execute(self, request: ProviderRequest) -> ProviderResponse:
        questions = {name: _build_portable_question(question) for name, question in request.questions.items()}
        response = self.system_one(
            state=request.state,
            questions=questions,
            model=request.model,
            assets=request.assets,
        )
        answers: dict[str, PrimitiveResult] = {}
        for name, question in request.questions.items():
            if isinstance(question, NoulQuestion):
                kind = "noul"
            elif isinstance(question, ChoiceQuestion):
                kind = "choice"
            elif isinstance(question, ScoreQuestion):
                kind = "score"
            elif isinstance(question, BoxQuestion):
                kind = "box"
            else:
                raise TypeError(f"Unsupported portable question type: {type(question).__name__}")
            answers[name] = _primitive_result(response, name, kind)
        return ProviderResponse(
            provider=self.name,
            model=response.model,
            answers=answers,
            usage=_usage(response),
            request_id=_request_id(response),
            raw=self.dump_response(response),
            requested_model=request.model if request.model is not None else self._model,
        )

    def require_box_images_enabled(self, client_name: str) -> None:
        if not self._images:
            raise ValueError(f"Box questions require {client_name}(images=True).")

    def require_decision_images(self, decision: Decision, client_name: str) -> None:
        if _uses_box(decision):
            self.require_box_images_enabled(client_name)

    def require_question_images(self, questions: Mapping[str, Question], client_name: str) -> None:
        if any(_is_box_question(question) for question in questions.values()):
            self.require_box_images_enabled(client_name)

    def normalize_primitive(self, response: Any, name: str, decision: PrimitiveDecision | str) -> PrimitiveResult:
        return _primitive_result(response, name, decision, provider=self.name, requested_model=self._model)

    def normalize_decision(self, response: Any, decision: Decision) -> PrimitiveResult | BundleResult:
        return _decision_result(response, decision, provider=self.name, requested_model=self._model)

    def dump_response(self, response: Any) -> dict[str, Any]:
        return response.model_dump(mode="json")

    def models(self) -> list[dict[str, Any]]:
        validate_provider_request(self.name, self.capabilities, model_listing=True)
        response = self._client.models.list()
        return [model.model_dump(mode="json") for model in response.models]

    def close(self) -> None:
        if self._owns_client:
            self._client.close()


class AsyncTypeSafeAdapter:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        base_url: str | None = None,
        images: bool = False,
        client: AsyncTypeSafeClient | None = None,
    ) -> None:
        if client is not None and any(value is not None for value in (api_key, model, timeout, base_url)):
            raise ValueError("api_key, model, timeout, and base_url cannot be used with an injected client")
        self.name = "typesafe"
        self._model = model
        self.capabilities = TYPESAFE_CAPABILITIES
        self._owns_client = client is None
        self._images = images
        if client is not None:
            self._client = client
        else:
            client_kwargs: dict[str, Any] = {
                "api_key": get_api_key(api_key),
                "model": model,
                "timeout": timeout,
            }
            if base_url is not None:
                client_kwargs["base_url"] = base_url
            self._client = AsyncTypeSafeClient(**client_kwargs)

    @property
    def client(self) -> AsyncTypeSafeClient:
        return self._client

    async def system_one(
        self,
        *,
        state: Content,
        questions: Mapping[str, Question],
        model: str | None,
        assets: Mapping[str, Asset] | None = None,
    ) -> Any:
        validate_provider_request(
            self.name,
            self.capabilities,
            questions=questions,
            assets=assets,
            images=self._images,
        )
        kwargs: dict[str, Any] = {"state": state, "questions": questions, "model": model}
        if assets is not None:
            kwargs["assets"] = assets
        if self._images:
            kwargs["extra_headers"] = _IMAGE_HEADERS
        return await self._client.system_one(**kwargs)

    async def execute(self, request: ProviderRequest) -> ProviderResponse:
        questions = {name: _build_portable_question(question) for name, question in request.questions.items()}
        response = await self.system_one(
            state=request.state,
            questions=questions,
            model=request.model,
            assets=request.assets,
        )
        answers: dict[str, PrimitiveResult] = {}
        for name, question in request.questions.items():
            if isinstance(question, NoulQuestion):
                kind = "noul"
            elif isinstance(question, ChoiceQuestion):
                kind = "choice"
            elif isinstance(question, ScoreQuestion):
                kind = "score"
            elif isinstance(question, BoxQuestion):
                kind = "box"
            else:
                raise TypeError(f"Unsupported portable question type: {type(question).__name__}")
            answers[name] = _primitive_result(response, name, kind)
        return ProviderResponse(
            provider=self.name,
            model=response.model,
            answers=answers,
            usage=_usage(response),
            request_id=_request_id(response),
            raw=self.dump_response(response),
            requested_model=request.model if request.model is not None else self._model,
        )

    def require_box_images_enabled(self, client_name: str) -> None:
        if not self._images:
            raise ValueError(f"Box questions require {client_name}(images=True).")

    def require_decision_images(self, decision: Decision, client_name: str) -> None:
        if _uses_box(decision):
            self.require_box_images_enabled(client_name)

    def require_question_images(self, questions: Mapping[str, Question], client_name: str) -> None:
        if any(_is_box_question(question) for question in questions.values()):
            self.require_box_images_enabled(client_name)

    def normalize_primitive(self, response: Any, name: str, decision: PrimitiveDecision | str) -> PrimitiveResult:
        return _primitive_result(response, name, decision, provider=self.name, requested_model=self._model)

    def normalize_decision(self, response: Any, decision: Decision) -> PrimitiveResult | BundleResult:
        return _decision_result(response, decision, provider=self.name, requested_model=self._model)

    def dump_response(self, response: Any) -> dict[str, Any]:
        return response.model_dump(mode="json")

    async def models(self) -> list[dict[str, Any]]:
        validate_provider_request(self.name, self.capabilities, model_listing=True)
        response = await self._client.models.list()
        return [model.model_dump(mode="json") for model in response.models]

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
