from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from typesafe_sdk import Noul, TypeSafeClient

import pyjev.engine as engine_module
import pyjev.providers.typesafe as typesafe_module
from pyjev import (
    BundleDecision,
    ChoiceDecision,
    DecisionEngine,
    NoulDecision,
    ProviderCapabilityError,
)
from pyjev.providers import (
    ProviderCapabilities,
    ProviderConfigError,
    ProviderRequest,
    ProviderResponse,
)
from pyjev.providers.typesafe import TypeSafeAdapter
from pyjev.questions import BoxQuestion, ChoiceQuestion, NoulQuestion, PortableQuestion, ScoreQuestion
from pyjev.results import BoxResult, BundleResult, ChoiceResult, NoulResult, PrimitiveResult, ScoreResult


class FakeProvider:
    name = "fake"
    capabilities = ProviderCapabilities(
        primitives=frozenset({"noul", "choice", "score", "box"}),
        bundles=True,
        assets=True,
        images=True,
        model_listing=True,
    )

    def __init__(self) -> None:
        self.requests: list[ProviderRequest] = []
        self.models_calls = 0
        self.closed = False

    def execute(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        answers: dict[str, PrimitiveResult] = {}
        for name, question in request.questions.items():
            answers[name] = _answer(question, request.model or "fake-model")
        return ProviderResponse(
            provider=self.name,
            model=request.model or "fake-model",
            answers=answers,
            usage={"input_tokens": 3},
            request_id="fake-request",
            raw={"provider": self.name},
        )

    def models(self) -> list[dict[str, Any]]:
        self.models_calls += 1
        return [{"name": "fake-model"}]

    def close(self) -> None:
        self.closed = True


def _answer(question: PortableQuestion, model: str) -> PrimitiveResult:
    if isinstance(question, NoulQuestion):
        return NoulResult(0.91, model, {"input_tokens": 3}, {"noul": 0.91}, "fake-request")
    if isinstance(question, ChoiceQuestion):
        return ChoiceResult("engineering", 0.93, {"engineering": 0.93}, model, {}, {"choice": "engineering"})
    if isinstance(question, ScoreQuestion):
        return ScoreResult(1.7, 0.88, {1: 0.8, 2: 0.2}, {1: "low", 2: "high"}, model, {}, {"score": 1.7})
    if isinstance(question, BoxQuestion):
        return BoxResult(
            {"top": 0.1, "bottom": 0.8, "left": 0.05, "right": 0.25},
            0.9,
            model,
            {},
            {"box": {}},
        )
    raise TypeError(type(question).__name__)


def test_engine_primitive_methods_send_portable_questions_and_preserve_results() -> None:
    provider = FakeProvider()
    engine = DecisionEngine(provider=provider)

    noul = engine.noul({"task": "check"}, state={"ticket": "details"}, true={"yes": True})
    choice = engine.choice("Route it", state="ticket", choices={"engineering": {"covers": "bugs"}, "billing": None})
    score = engine.score("Rate urgency", state="ticket", levels=[{"label": "low"}, {"label": "high"}])

    assert isinstance(noul, NoulResult)
    assert isinstance(choice, ChoiceResult)
    assert choice.provider == "fake"
    assert choice.requested_model is None
    assert choice.to_canonical_dict()["type"] == "choice"
    assert "raw" not in choice.to_canonical_dict()
    assert isinstance(score, ScoreResult)
    assert [type(next(iter(request.questions.values()))) for request in provider.requests] == [
        NoulQuestion,
        ChoiceQuestion,
        ScoreQuestion,
    ]
    assert provider.requests[0].state == {"ticket": "details"}
    assert provider.requests[1].questions["answer"].criteria["engineering"] == {"covers": "bugs"}
    assert provider.requests[2].questions["answer"].criteria == ({"label": "low"}, {"label": "high"})
    engine.close()
    assert provider.closed is False


def test_engine_evaluate_decide_and_run_return_typed_results(tmp_path) -> None:
    provider = FakeProvider()
    engine = DecisionEngine(provider=provider)
    decision = BundleDecision(
        "triage",
        {
            "route": ChoiceDecision("route", "Choose a team", {"engineering": None, "billing": None}),
            "urgent": NoulDecision("urgent", "Is this urgent?"),
        },
    )

    result = engine.evaluate(decision, state={"ticket": "details"}, model="call-model")
    assert isinstance(result, BundleResult)
    assert result.model == "call-model"
    assert result.provider == "fake"
    assert result.requested_model == "call-model"
    assert result.answers["route"].provider == "fake"
    assert result.answers["route"].requested_model == "call-model"
    canonical = result.to_canonical_dict()
    assert canonical["type"] == "bundle"
    assert canonical["provider"] == "fake"
    assert canonical["requested_model"] == "call-model"
    assert "raw" not in canonical
    assert set(result.answers) == {"route", "urgent"}
    assert provider.requests[-1].model == "call-model"

    config = tmp_path / ".pyjev.toml"
    config.write_text(
        "[decision.route]\n"
        "type='choice'\n"
        "question='Choose'\n"
        "\n"
        "[decision.route.options]\n"
        "engineering='Engineering'\n"
        "billing='Billing'\n",
        encoding="utf-8",
    )
    named = engine.decide("route", state="ticket", config=config)
    assert isinstance(named, ChoiceResult)

    bundle = engine.run(
        state="ticket",
        questions={
            "is-urgent": NoulQuestion("Is this urgent?"),
            "team": ChoiceQuestion("Route", {"engineering": None, "billing": None}),
        },
    )
    assert isinstance(bundle, BundleResult)
    assert set(bundle.answers) == {"is-urgent", "team"}
    assert len(provider.requests) == 3


def test_engine_rejects_unsupported_request_before_provider_call() -> None:
    provider = FakeProvider()
    provider.capabilities = ProviderCapabilities(primitives=frozenset({"choice"}))
    engine = DecisionEngine(provider=provider)

    with pytest.raises(ProviderCapabilityError, match="does not support Noul"):
        engine.noul("Is it urgent?", state="ticket")
    with pytest.raises(ProviderCapabilityError, match="does not support model listing"):
        engine.models()

    assert provider.requests == []
    assert provider.models_calls == 0


def test_engine_box_requires_images_opt_in_before_provider_call() -> None:
    provider = FakeProvider()
    engine = DecisionEngine(provider=provider)

    with pytest.raises(ProviderCapabilityError, match="requires images=True"):
        engine.box("Locate the mug", state={"image": "photo"})

    assert provider.requests == []


def test_engine_rejects_provider_construction_options_with_injected_provider() -> None:
    for option in (
        {"api_key": "secret"},
        {"model": "pinned"},
        {"timeout": 2.0},
        {"images": True},
        {"base_url": "https://example.com"},
    ):
        with pytest.raises(ProviderConfigError, match="injected provider"):
            DecisionEngine(provider=FakeProvider(), **option)


def test_engine_forwards_construction_options_to_the_typesafe_adapter(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class CaptureAdapter(FakeProvider):
        name = "typesafe"

        def __init__(self, **kwargs: Any) -> None:
            super().__init__()
            captured.update(kwargs)

    monkeypatch.setattr(engine_module, "TypeSafeAdapter", CaptureAdapter)
    engine = DecisionEngine(
        api_key="offline-test-key",
        model="pinned-model",
        timeout=4.0,
        images=True,
        base_url="https://example.com/api",
    )
    assert isinstance(engine.provider, FakeProvider)

    assert captured == {
        "api_key": "offline-test-key",
        "model": "pinned-model",
        "timeout": 4.0,
        "images": True,
        "base_url": "https://example.com/api",
    }
    assert engine.provider is not None
    box_result = engine.box("Locate the mug", state={"image": "photo"})
    assert isinstance(box_result, BoxResult)
    engine.close()
    assert engine.provider.closed is True


def test_engine_provider_owns_typed_adapter_contract_without_closing_injected_client() -> None:
    class Dumpable(SimpleNamespace):
        def model_dump(self, mode: str = "python") -> dict[str, Any]:
            del mode
            return dict(self.__dict__)

    class FakeResponse:
        model = "typesafe-test"
        request_id = "typesafe-request"
        usage = Dumpable(input_tokens=4, output_tokens=1)
        nouls = {"answer": Dumpable(type="noul", noul=0.87)}
        choices: dict[str, Any] = {}
        scores: dict[str, Any] = {}

        def model_dump(self, mode: str = "python") -> dict[str, Any]:
            del mode
            return {"model": self.model, "answers": {"answer": {"noul": 0.87}}}

    class FakeModels:
        def list(self) -> Any:
            return SimpleNamespace(models=(Dumpable(name="typesafe-test"),))

    class FakeClient:
        def __init__(self) -> None:
            self.models = FakeModels()
            self.calls: list[dict[str, Any]] = []
            self.closed = False

        def system_one(self, **kwargs: Any) -> FakeResponse:
            self.calls.append(kwargs)
            return FakeResponse()

        def close(self) -> None:
            self.closed = True

    client = FakeClient()
    adapter = TypeSafeAdapter(client=cast(TypeSafeClient, client))
    engine = DecisionEngine(provider=adapter)

    result = engine.noul("Is this true?", state="evidence")

    assert isinstance(result, NoulResult)
    assert result.value == 0.87
    assert result.request_id == "typesafe-request"
    assert isinstance(client.calls[0]["questions"]["answer"], Noul)
    assert engine.native_client is client
    assert engine.models()[0]["name"] == "typesafe-test"
    engine.close()
    assert client.closed is False


def test_typesafe_adapter_forwards_explicit_base_url(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class FakeSdkClient:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

        def close(self) -> None:
            pass

    monkeypatch.setattr(typesafe_module, "get_api_key", lambda explicit=None: explicit)
    monkeypatch.setattr(typesafe_module, "TypeSafeClient", FakeSdkClient)
    adapter = TypeSafeAdapter(api_key="offline-key", base_url="https://endpoint.example.com")

    assert captured == {
        "api_key": "offline-key",
        "model": None,
        "timeout": None,
        "base_url": "https://endpoint.example.com",
    }
    adapter.close()
