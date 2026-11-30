from __future__ import annotations

import asyncio

import pytest

from pyjev import ChoiceQuestion
from pyjev.providers.capabilities import ProviderCapabilities, ProviderCapabilityError, validate_provider_request
from pyjev.providers.typesafe import AsyncTypeSafeAdapter, TypeSafeAdapter


def _capabilities(**overrides) -> ProviderCapabilities:
    values = {
        "primitives": frozenset({"noul", "choice", "score", "box"}),
        "structured_entries": True,
        "bundles": True,
        "assets": True,
        "images": True,
        "max_questions": 4,
        "max_choice_options": 8,
        "max_score_levels": 6,
        "model_listing": True,
    }
    values.update(overrides)
    return ProviderCapabilities(**values)


@pytest.mark.parametrize(
    ("capabilities", "kwargs", "message"),
    [
        (
            _capabilities(primitives=frozenset({"noul"})),
            {"questions": {"answer": {"type": "box"}}},
            "does not support Box",
        ),
        (
            _capabilities(structured_entries=False),
            {"questions": {"answer": {"type": "noul", "instructions": {"task": "check"}}}},
            "structured entries",
        ),
        (
            _capabilities(bundles=False),
            {"questions": {"one": {"type": "noul"}, "two": {"type": "noul"}}},
            "does not support bundles",
        ),
        (
            _capabilities(assets=False),
            {"questions": {"answer": {"type": "noul"}}, "assets": {"photo": object()}},
            "does not support assets",
        ),
        (
            _capabilities(images=False),
            {"questions": {"answer": {"type": "noul"}}, "images": True},
            "does not support images",
        ),
        (
            _capabilities(max_questions=1),
            {"questions": {"one": {"type": "noul"}, "two": {"type": "noul"}}},
            "at most 1 questions",
        ),
        (
            _capabilities(max_choice_options=1),
            {"questions": {"answer": {"type": "choice", "criteria": {"a": None, "b": None}}}},
            "at most 1 Choice options",
        ),
        (
            _capabilities(max_score_levels=1),
            {"questions": {"answer": {"type": "score", "criteria": ["low", "high"]}}},
            "at most 1 Score levels",
        ),
        (
            _capabilities(model_listing=False),
            {"model_listing": True},
            "does not support model listing",
        ),
    ],
)
def test_provider_capability_checks_reject_unsupported_requests(capabilities, kwargs, message) -> None:
    with pytest.raises(ProviderCapabilityError, match=message):
        validate_provider_request("fake", capabilities, **kwargs)


def test_box_requires_provider_image_support_and_image_opt_in() -> None:
    question = {"answer": {"type": "box", "instructions": "find the mug"}}

    with pytest.raises(ProviderCapabilityError, match="does not support Box"):
        validate_provider_request("fake", _capabilities(images=False), questions=question)
    with pytest.raises(ProviderCapabilityError, match="requires images=True"):
        validate_provider_request("fake", _capabilities(), questions=question)


def test_provider_capabilities_accept_supported_structured_requests() -> None:
    capabilities = _capabilities()
    question = ChoiceQuestion(
        instructions={"task": "route"},
        criteria={"billing": {"covers": ["refund"]}, "engineering": "bugs"},
    )

    validate_provider_request(
        "fake",
        capabilities,
        questions={"answer": question},
        assets={"reference": object()},
        images=True,
    )
    assert capabilities.to_dict() == {
        "primitives": ["box", "choice", "noul", "score"],
        "structured_entries": True,
        "bundles": True,
        "assets": True,
        "images": True,
        "max_questions": 4,
        "max_choice_options": 8,
        "max_score_levels": 6,
        "model_listing": True,
    }


class FakeModels:
    def __init__(self) -> None:
        self.calls = 0

    def list(self):
        self.calls += 1
        return object()


class FakeSyncClient:
    def __init__(self) -> None:
        self.calls = []
        self.models = FakeModels()

    def system_one(self, **kwargs):
        self.calls.append(kwargs)


class FakeAsyncClient(FakeSyncClient):
    async def system_one(self, **kwargs):
        self.calls.append(kwargs)


def test_sync_adapter_rejects_before_system_one_or_model_listing() -> None:
    client = FakeSyncClient()
    adapter = TypeSafeAdapter(client=client)
    adapter.capabilities = _capabilities(primitives=frozenset({"noul"}), model_listing=False)

    with pytest.raises(ProviderCapabilityError, match="does not support Choice"):
        adapter.system_one(
            state="ticket",
            questions={"answer": {"type": "choice", "criteria": {"a": None, "b": None}}},
            model=None,
        )
    with pytest.raises(ProviderCapabilityError, match="does not support model listing"):
        adapter.models()
    assert client.calls == []
    assert client.models.calls == 0


def test_async_adapter_rejects_before_system_one_or_model_listing() -> None:
    async def run() -> None:
        client = FakeAsyncClient()
        adapter = AsyncTypeSafeAdapter(client=client)
        adapter.capabilities = _capabilities(primitives=frozenset({"noul"}), model_listing=False)

        with pytest.raises(ProviderCapabilityError, match="does not support Choice"):
            await adapter.system_one(
                state="ticket",
                questions={"answer": {"type": "choice", "criteria": {"a": None, "b": None}}},
                model=None,
            )
        with pytest.raises(ProviderCapabilityError, match="does not support model listing"):
            await adapter.models()
        assert client.calls == []
        assert client.models.calls == 0

    asyncio.run(run())
