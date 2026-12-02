"""Provider-neutral synchronous and asynchronous execution contracts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Protocol, TypeAlias, runtime_checkable

from ..questions import PortableQuestion
from ..results import PrimitiveResult
from .capabilities import ProviderCapabilities

ProviderAnswer: TypeAlias = PrimitiveResult


@dataclass(frozen=True, slots=True)
class ProviderRequest:
    state: Any
    questions: Mapping[str, PortableQuestion]
    model: str | None
    assets: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ProviderResponse:
    provider: str
    model: str
    answers: Mapping[str, ProviderAnswer]
    usage: dict[str, Any]
    request_id: str | None
    raw: dict[str, Any] | None
    requested_model: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "answers",
            {
                name: replace(
                    answer,
                    provider=self.provider,
                    requested_model=(
                        self.requested_model if self.requested_model is not None else answer.requested_model
                    ),
                )
                for name, answer in self.answers.items()
            },
        )


@runtime_checkable
class DecisionProvider(Protocol):
    name: str
    capabilities: ProviderCapabilities

    def execute(self, request: ProviderRequest) -> ProviderResponse: ...

    def models(self) -> list[dict[str, Any]]: ...

    def close(self) -> None: ...


@runtime_checkable
class AsyncDecisionProvider(Protocol):
    name: str
    capabilities: ProviderCapabilities

    async def execute(self, request: ProviderRequest) -> ProviderResponse: ...

    async def models(self) -> list[dict[str, Any]]: ...

    async def close(self) -> None: ...
