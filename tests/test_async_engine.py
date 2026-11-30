from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest
from typesafe_sdk import AsyncTypeSafeClient, Noul

import pyjev.engine as engine_module
import pyjev.providers.typesafe as typesafe_module
from pyjev import (
    AsyncDecisionEngine,
    BundleDecision,
    ChoiceDecision,
    DecisionEngine,
    NoulDecision,
    ProviderCapabilityError,
)
from pyjev.providers import ProviderCapabilities, ProviderConfigError, ProviderRequest, ProviderResponse
from pyjev.providers.typesafe import AsyncTypeSafeAdapter
from pyjev.questions import ChoiceQuestion, NoulQuestion, ScoreQuestion
from pyjev.results import BoxResult, BundleResult, ChoiceResult, NoulResult, PrimitiveResult, ScoreResult


class FakeAsyncProvider:
    name = "async-fake"
    capabilities = ProviderCapabilities(
        primitives=frozenset({"noul", "choice", "score"}),
        bundles=True,
        model_listing=True,
    )

    def __init__(self) -> None:
        self.requests: list[ProviderRequest] = []
        self.models_calls = 0
        self.closed = False
        self.loop: asyncio.AbstractEventLoop | None = None
        self.thread_id: int | None = None

    async def execute(self, request: ProviderRequest) -> ProviderResponse:
        self.loop = asyncio.get_running_loop()
        self.thread_id = threading.get_ident()
        self.requests.append(request)
        answers: dict[str, PrimitiveResult] = {}
        for name, question in request.questions.items():
            if isinstance(question, NoulQuestion):
                answers[name] = NoulResult(0.86, request.model or "async-model", {}, {"noul": 0.86})
            elif isinstance(question, ChoiceQuestion):
                answers[name] = ChoiceResult(
                    "engineering",
                    0.92,
                    {"engineering": 0.92},
                    request.model or "async-model",
                    {},
                    {"choice": "engineering"},
                )
            elif isinstance(question, ScoreQuestion):
                answers[name] = ScoreResult(
                    1.7,
                    0.88,
                    {1: 0.8, 2: 0.2},
                    {1: "low", 2: "high"},
                    request.model or "async-model",
                    {},
                    {"score": 1.7},
                )
            else:
                raise TypeError(type(question).__name__)
        return ProviderResponse(
            provider=self.name,
            model=request.model or "async-model",
            answers=answers,
            usage={"input_tokens": 2},
            request_id="async-fake-request",
            raw={"provider": self.name},
        )

    async def models(self) -> list[dict[str, Any]]:
        self.models_calls += 1
        return [{"name": "async-model"}]

    async def close(self) -> None:
        self.closed = True


def test_async_engine_uses_native_provider_operations_and_preserves_results(tmp_path) -> None:
    async def run() -> None:
        provider = FakeAsyncProvider()
        engine = AsyncDecisionEngine(provider=provider)
        loop = asyncio.get_running_loop()
        thread_id = threading.get_ident()

        noul = await engine.noul("Is this correct?", state="evidence")
        choice = await engine.choice("Choose a team", state="ticket", choices=["engineering", "billing"])
        score = await engine.score("Rate urgency", state="ticket", levels=["low", "high"])
        assert isinstance(noul, NoulResult)
        assert isinstance(score, ScoreResult)
        assert isinstance(choice, ChoiceResult)
        assert provider.loop is loop
        assert provider.thread_id == thread_id

        decision = BundleDecision(
            "triage",
            {
                "urgent": NoulDecision("urgent", "Is this urgent?"),
                "route": ChoiceDecision("route", "Choose a team", {"engineering": None, "billing": None}),
            },
        )
        bundle = await engine.evaluate(decision, state={"ticket": "details"}, model="call-model")
        assert isinstance(bundle, BundleResult)
        assert bundle.model == "call-model"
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
        named = await engine.decide("route", state="ticket", config=config)
        assert isinstance(named, ChoiceResult)

        result = await engine.run(
            state="ticket",
            questions={
                "urgent": NoulQuestion("Is this urgent?"),
                "route": ChoiceQuestion("Route", {"engineering": None, "billing": None}),
            },
        )
        assert isinstance(result, BundleResult)
        assert set(result.answers) == {"urgent", "route"}
        assert (await engine.models())[0]["name"] == "async-model"
        assert provider.models_calls == 1
        await engine.close()
        assert provider.closed is False

    asyncio.run(run())


def test_async_engine_checks_capabilities_before_async_provider_calls() -> None:
    async def run() -> None:
        provider = FakeAsyncProvider()
        provider.capabilities = ProviderCapabilities(primitives=frozenset({"choice"}))
        engine = AsyncDecisionEngine(provider=provider)

        with pytest.raises(ProviderCapabilityError, match="does not support Noul"):
            await engine.noul("Is it urgent?", state="ticket")
        with pytest.raises(ProviderCapabilityError, match="does not support model listing"):
            await engine.models()

        assert provider.requests == []
        assert provider.models_calls == 0

    asyncio.run(run())


def test_async_engine_rejects_construction_options_for_an_injected_provider() -> None:
    for option in (
        {"api_key": "secret"},
        {"model": "pinned"},
        {"timeout": 2.0},
        {"images": True},
        {"base_url": "https://example.com"},
    ):
        with pytest.raises(ProviderConfigError, match="injected provider"):
            AsyncDecisionEngine(provider=FakeAsyncProvider(), **option)


def test_async_engine_forwards_options_and_closes_only_owned_provider(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class CaptureAsyncAdapter(FakeAsyncProvider):
        name = "typesafe"

        def __init__(self, **kwargs: Any) -> None:
            super().__init__()
            captured.update(kwargs)

    monkeypatch.setattr(engine_module, "AsyncTypeSafeAdapter", CaptureAsyncAdapter)

    async def run() -> None:
        engine = AsyncDecisionEngine(
            api_key="offline-key",
            model="pinned-model",
            timeout=3.0,
            images=True,
            base_url="https://example.com/api",
        )
        assert captured == {
            "api_key": "offline-key",
            "model": "pinned-model",
            "timeout": 3.0,
            "images": True,
            "base_url": "https://example.com/api",
        }
        provider = engine.provider
        await engine.close()
        assert provider.closed is True

    asyncio.run(run())


def test_async_typesafe_adapter_contract_uses_native_async_client() -> None:
    class Dumpable(SimpleNamespace):
        def model_dump(self, mode: str = "python") -> dict[str, Any]:
            del mode
            return dict(self.__dict__)

    class FakeResponse:
        model = "typesafe-async-test"
        request_id = "async-request-id"
        usage = Dumpable(input_tokens=4, output_tokens=1)
        nouls = {"answer": Dumpable(type="noul", noul=0.89)}
        choices: dict[str, Any] = {}
        scores: dict[str, Any] = {}

        def model_dump(self, mode: str = "python") -> dict[str, Any]:
            del mode
            return {"model": self.model, "answers": {"answer": {"noul": 0.89}}}

    class FakeModels:
        async def list(self) -> Any:
            return SimpleNamespace(models=(Dumpable(name="typesafe-async-test"),))

    class FakeClient:
        def __init__(self) -> None:
            self.models = FakeModels()
            self.calls: list[dict[str, Any]] = []
            self.closed = False

        async def system_one(self, **kwargs: Any) -> FakeResponse:
            self.calls.append(kwargs)
            return FakeResponse()

        async def aclose(self) -> None:
            self.closed = True

    async def run() -> None:
        client = FakeClient()
        adapter = AsyncTypeSafeAdapter(client=cast(AsyncTypeSafeClient, client))
        engine = AsyncDecisionEngine(provider=adapter)

        result = await engine.noul("Is this true?", state="evidence")

        assert isinstance(result, NoulResult)
        assert result.value == 0.89
        assert result.request_id == "async-request-id"
        assert isinstance(client.calls[0]["questions"]["answer"], Noul)
        assert engine.native_client is client
        assert (await engine.models())[0]["name"] == "typesafe-async-test"
        await engine.close()
        assert client.closed is False

    asyncio.run(run())


def test_async_typesafe_adapter_forwards_explicit_base_url(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class FakeSdkClient:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(typesafe_module, "get_api_key", lambda explicit=None: explicit)
    monkeypatch.setattr(typesafe_module, "AsyncTypeSafeClient", FakeSdkClient)
    adapter = AsyncTypeSafeAdapter(api_key="offline-key", base_url="https://endpoint.example.com")

    assert captured == {
        "api_key": "offline-key",
        "model": None,
        "timeout": None,
        "base_url": "https://endpoint.example.com",
    }
    asyncio.run(adapter.close())


def test_sync_and_async_engines_reject_the_other_provider_protocol() -> None:
    with pytest.raises(ProviderConfigError, match="synchronous DecisionProvider"):
        DecisionEngine(provider=FakeAsyncProvider())

    class SyncProvider:
        name = "sync"
        capabilities = ProviderCapabilities(primitives=frozenset({"noul"}))

        def execute(self, request: ProviderRequest) -> ProviderResponse:
            raise AssertionError("sync provider must be rejected")

        def models(self) -> list[dict[str, Any]]:
            return []

        def close(self) -> None:
            pass

    with pytest.raises(ProviderConfigError, match="native async AsyncDecisionProvider"):
        AsyncDecisionEngine(provider=SyncProvider())


def test_async_engine_box_opt_in_uses_owned_native_type_safe_client(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class Dumpable(SimpleNamespace):
        def model_dump(self, mode: str = "python") -> dict[str, Any]:
            del mode
            return dict(self.__dict__)

    class FakeResponse:
        model = "typesafe-box-model"
        request_id = "typesafe-box-request"
        usage = Dumpable(input_tokens=5, output_tokens=2)
        boxes = {
            "answer": Dumpable(
                type="box",
                box=Dumpable(top=0.1, bottom=0.8, left=0.05, right=0.25),
                confidence=None,
            )
        }

        def model_dump(self, mode: str = "python") -> dict[str, Any]:
            del mode
            return {"model": self.model, "answers": {"answer": {"box": {}}}}

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            captured["init"] = kwargs
            self.closed = False

        async def system_one(self, **kwargs: Any) -> FakeResponse:
            captured["request"] = kwargs
            return FakeResponse()

        async def aclose(self) -> None:
            self.closed = True

    monkeypatch.setattr(typesafe_module, "get_api_key", lambda explicit=None: explicit)
    monkeypatch.setattr(typesafe_module, "AsyncTypeSafeClient", FakeClient)

    async def run() -> None:
        async with AsyncDecisionEngine(api_key="offline-key", images=True) as engine:
            client = engine.native_client
            result = await engine.box({"target": "mug"}, state={"photo": "image"})
            assert isinstance(result, BoxResult)
            assert result.confidence is None
            assert captured["request"]["extra_headers"] == {"TypeSafe-Danger-Zone-Images": "true"}
        assert client.closed is True

    asyncio.run(run())
