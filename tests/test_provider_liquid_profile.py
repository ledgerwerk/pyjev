from __future__ import annotations

import asyncio
from typing import Any

import pytest

import pyjev.providers.system_one as system_one_module
from pyjev import (
    AsyncDecisionEngine,
    ChoiceResult,
    DecisionEngine,
    NoulResult,
    ProviderCapabilityError,
    ScoreResult,
    credentials,
)
from pyjev.providers import ProviderConfigError
from pyjev.providers.profiles import LIQUID_CAPABILITIES


@pytest.fixture(autouse=True)
def isolate_provider_credentials(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(credentials.keyring, "get_password", lambda *args: None)


class _Dumpable:
    def __init__(self, **values: Any) -> None:
        self.__dict__.update(values)

    def model_dump(self, mode: str = "json") -> dict[str, Any]:
        del mode
        return dict(self.__dict__)


class _Response:
    model = "liquid-response-model"
    request_id = "liquid-request"
    usage = _Dumpable(input_tokens=4, output_tokens=2)
    nouls = {"answer": _Dumpable(noul=0.9)}
    choices = {"answer": _Dumpable(choice="billing", confidence=0.92, probabilities={"billing": 0.92})}
    scores = {
        "answer": _Dumpable(
            score=1.5,
            confidence=0.88,
            probabilities={1: 0.2, 2: 0.8},
            legend={1: "low", 2: "high"},
        )
    }

    def model_dump(self, mode: str = "json") -> dict[str, Any]:
        del mode
        return {"model": self.model, "request_id": self.request_id}


class _SyncClient:
    instances: list[_SyncClient] = []

    def __init__(self, **kwargs: Any) -> None:
        self.options = kwargs
        self.calls: list[dict[str, Any]] = []
        self.closed = False
        self.__class__.instances.append(self)

    def system_one(self, **kwargs: Any) -> _Response:
        self.calls.append(kwargs)
        return _Response()

    def close(self) -> None:
        self.closed = True


class _AsyncClient(_SyncClient):
    instances: list[_AsyncClient] = []

    async def system_one(self, **kwargs: Any) -> _Response:
        self.calls.append(kwargs)
        return _Response()

    async def aclose(self) -> None:
        self.closed = True


def test_liquid_sync_profile_uses_liquid_credentials_model_and_verified_primitives(monkeypatch) -> None:
    _SyncClient.instances.clear()
    monkeypatch.setattr(system_one_module, "TypeSafeClient", _SyncClient)
    monkeypatch.setenv("LIQUID_API_KEY", "  liquid-key  ")
    monkeypatch.setenv("TYPESAFE_API_KEY", "wrong-provider-key")
    monkeypatch.setenv("TYPESAFE_DEFAULT_MODEL", "wrong-provider-model")

    engine = DecisionEngine(provider="liquid", model="d1.2")
    client = engine.native_client

    assert isinstance(client, _SyncClient)
    assert client.options == {
        "api_key": "liquid-key",
        "model": "d1.2",
        "timeout": None,
        "base_url": "https://api.liquid.ai/decisions",
    }
    assert engine.provider.name == "liquid"
    assert engine.provider.capabilities == LIQUID_CAPABILITIES

    noul = engine.noul("Is this billing?", state="duplicate charge", model="d1.2-mini")
    choice = engine.choice("Which team?", state="duplicate charge", choices={"billing": None, "support": None})
    score = engine.score("Rate urgency", state="duplicate charge", levels=["low", "high"])

    assert isinstance(noul, NoulResult)
    assert isinstance(choice, ChoiceResult)
    assert isinstance(score, ScoreResult)
    assert [call["model"] for call in client.calls] == ["d1.2-mini", "d1.2", "d1.2"]
    question_types = [
        question.model_dump(mode="python")["type"] for call in client.calls for question in call["questions"].values()
    ]
    assert question_types == [
        "noul",
        "choice",
        "score",
    ]

    with pytest.raises(ProviderCapabilityError, match="does not support Box"):
        engine.box("Locate the mug", state="photo")
    with pytest.raises(ProviderCapabilityError, match="does not support model listing"):
        engine.models()
    assert len(client.calls) == 3

    engine.close()
    assert client.closed is True


def test_liquid_profile_does_not_fall_back_to_typesafe_credentials_or_model(monkeypatch) -> None:
    _SyncClient.instances.clear()
    monkeypatch.setattr(system_one_module, "TypeSafeClient", _SyncClient)
    monkeypatch.delenv("LIQUID_API_KEY", raising=False)
    monkeypatch.setenv("TYPESAFE_API_KEY", "wrong-provider-key")
    monkeypatch.setenv("TYPESAFE_DEFAULT_MODEL", "wrong-provider-model")

    with pytest.raises(ProviderConfigError, match="LIQUID_API_KEY"):
        DecisionEngine(provider="liquid")
    assert _SyncClient.instances == []

    monkeypatch.setenv("LIQUID_API_KEY", "liquid-key")
    engine = DecisionEngine(provider="liquid")
    client = engine.native_client
    assert isinstance(client, _SyncClient)
    assert client.options["model"] == ""
    with pytest.raises(ProviderConfigError, match="explicit model or a profile default"):
        engine.noul("Is this true?", state="evidence")
    assert client.calls == []
    engine.close()


def test_liquid_async_profile_uses_async_sdk_client_and_capability_prechecks(monkeypatch) -> None:
    async def run() -> None:
        _AsyncClient.instances.clear()
        monkeypatch.setattr(system_one_module, "AsyncTypeSafeClient", _AsyncClient)
        monkeypatch.setenv("LIQUID_API_KEY", "liquid-async-key")
        monkeypatch.setenv("TYPESAFE_API_KEY", "wrong-provider-key")

        engine = AsyncDecisionEngine(provider="liquid", model="d1.2")
        client = engine.native_client

        assert isinstance(client, _AsyncClient)
        assert client.options == {
            "api_key": "liquid-async-key",
            "model": "d1.2",
            "timeout": None,
            "base_url": "https://api.liquid.ai/decisions",
        }
        result = await engine.noul("Is this billing?", state="duplicate charge")
        assert isinstance(result, NoulResult)
        assert client.calls[0]["model"] == "d1.2"

        with pytest.raises(ProviderCapabilityError, match="does not support Box"):
            await engine.box("Locate the mug", state="photo")
        assert len(client.calls) == 1

        await engine.close()
        assert client.closed is True

    asyncio.run(run())
