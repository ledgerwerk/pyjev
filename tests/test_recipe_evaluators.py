import asyncio

from pyjev.engine import AsyncDecisionEngine, DecisionEngine
from pyjev.providers import ProviderCapabilities, ProviderRequest, ProviderResponse
from pyjev.recipes import AsyncEvaluator, SyncEvaluator
from pyjev.recipes.match import amatch, match
from pyjev.results import ChoiceResult


class SyncProvider:
    name = "recipe-sync"
    capabilities = ProviderCapabilities(primitives=frozenset({"choice"}))

    def __init__(self) -> None:
        self.requests: list[ProviderRequest] = []

    def execute(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        model = request.model or "recipe-model"
        return ProviderResponse(
            provider=self.name,
            model=model,
            answers={"answer": ChoiceResult("same", 0.9, {"same": 0.9}, model, {}, {})},
            usage={},
            request_id="sync-recipe-request",
            raw={},
        )

    def models(self) -> list[dict[str, str]]:
        return []

    def close(self) -> None:
        pass


class AsyncProvider:
    name = "recipe-async"
    capabilities = ProviderCapabilities(primitives=frozenset({"choice"}))

    def __init__(self) -> None:
        self.requests: list[ProviderRequest] = []

    async def execute(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        model = request.model or "recipe-model"
        return ProviderResponse(
            provider=self.name,
            model=model,
            answers={"answer": ChoiceResult("different", 0.9, {"different": 0.9}, model, {}, {})},
            usage={},
            request_id="async-recipe-request",
            raw={},
        )

    async def models(self) -> list[dict[str, str]]:
        return []

    async def close(self) -> None:
        pass


def test_recipe_evaluator_protocols_accept_sync_and_async_engines() -> None:
    sync_provider = SyncProvider()
    sync_engine = DecisionEngine(provider=sync_provider)
    sync_evaluator: SyncEvaluator = sync_engine
    sync_result = match(sync_evaluator, "source", "candidate", min_confidence=0.8)

    async_provider = AsyncProvider()
    async_engine = AsyncDecisionEngine(provider=async_provider)
    async_evaluator: AsyncEvaluator = async_engine
    async_result = asyncio.run(amatch(async_evaluator, "source", "candidate", min_confidence=0.8))

    assert sync_result.action == "auto_match"
    assert isinstance(sync_result.decision, ChoiceResult)
    assert sync_provider.requests[0].state == {
        "left": "source",
        "right": "candidate",
        "task": "Determine whether the two records refer to the same entity.",
    }
    assert async_result.action == "auto_different"
    assert isinstance(async_result.decision, ChoiceResult)
    assert async_provider.requests[0].state == sync_provider.requests[0].state
