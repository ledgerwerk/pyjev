"""Small result wrappers around TypeSafe answer objects."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypeAlias, TypedDict


def _canonical_metadata(result: Any) -> dict[str, Any]:
    return {
        "provider": result.provider,
        "model": result.model,
        "requested_model": result.requested_model,
        "usage": result.usage,
        "request_id": result.request_id,
    }


@dataclass(frozen=True, slots=True)
class NoulResult:
    """A Noul probability and response metadata."""

    value: float
    model: str
    usage: dict[str, Any]
    raw: dict[str, Any]
    request_id: str | None = None
    provider: str | None = None
    requested_model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the raw answer with shared response metadata."""
        return {**self.raw, "model": self.model, "usage": self.usage, "request_id": self.request_id}

    def to_canonical_dict(self) -> dict[str, Any]:
        """Return PyJev-owned result data without the provider's raw response."""
        return {"type": "noul", "value": self.value, **_canonical_metadata(self)}


@dataclass(frozen=True, slots=True)
class ChoiceResult:
    """A selected Choice label, confidence, distribution, and metadata."""

    value: str
    confidence: float
    probabilities: dict[str, float]
    model: str
    usage: dict[str, Any]
    raw: dict[str, Any]
    request_id: str | None = None
    provider: str | None = None
    requested_model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the raw answer with shared response metadata."""
        return {**self.raw, "model": self.model, "usage": self.usage, "request_id": self.request_id}

    def to_canonical_dict(self) -> dict[str, Any]:
        """Return PyJev-owned result data without the provider's raw response."""
        return {
            "type": "choice",
            "value": self.value,
            "confidence": self.confidence,
            "probabilities": dict(self.probabilities),
            **_canonical_metadata(self),
        }


@dataclass(frozen=True, slots=True)
class ScoreResult:
    """A fractional Score, confidence, distribution, legend, and metadata."""

    value: float
    confidence: float
    probabilities: dict[int, float]
    legend: dict[int, Any]
    model: str
    usage: dict[str, Any]
    raw: dict[str, Any]
    request_id: str | None = None
    provider: str | None = None
    requested_model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the raw answer with shared response metadata."""
        return {**self.raw, "model": self.model, "usage": self.usage, "request_id": self.request_id}

    def to_canonical_dict(self) -> dict[str, Any]:
        """Return PyJev-owned result data without the provider's raw response."""
        return {
            "type": "score",
            "value": self.value,
            "confidence": self.confidence,
            "probabilities": {str(key): value for key, value in self.probabilities.items()},
            "legend": {str(key): value for key, value in self.legend.items()},
            **_canonical_metadata(self),
        }


class BoxCoordinates(TypedDict):
    """Normalized top, bottom, left, and right image coordinates."""

    top: float
    bottom: float
    left: float
    right: float


@dataclass(frozen=True, slots=True)
class BoxResult:
    """A normalized image box, confidence, and response metadata."""

    value: BoxCoordinates
    confidence: float | None
    model: str
    usage: dict[str, Any]
    raw: dict[str, Any]
    request_id: str | None = None
    provider: str | None = None
    requested_model: str | None = None

    @property
    def box(self) -> BoxCoordinates:
        """Return the normalized box coordinates."""
        return self.value

    def to_dict(self) -> dict[str, Any]:
        """Return the raw answer with shared response metadata."""
        return {**self.raw, "model": self.model, "usage": self.usage, "request_id": self.request_id}

    def to_canonical_dict(self) -> dict[str, Any]:
        """Return PyJev-owned result data without the provider's raw response."""
        return {"type": "box", "value": dict(self.value), "confidence": self.confidence, **_canonical_metadata(self)}


PrimitiveResult: TypeAlias = NoulResult | ChoiceResult | ScoreResult | BoxResult


@dataclass(frozen=True, slots=True)
class BundleResult:
    """Uncertainty-preserving results for several typed questions in one request."""

    answers: dict[str, PrimitiveResult]
    model: str
    usage: dict[str, Any]
    raw: dict[str, Any]
    request_id: str | None = None
    provider: str | None = None
    requested_model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a stable JSON-compatible bundle envelope."""
        return {
            "answers": {name: answer.to_dict() for name, answer in self.answers.items()},
            "model": self.model,
            "usage": self.usage,
            "raw": self.raw,
            "request_id": self.request_id,
        }

    def to_canonical_dict(self) -> dict[str, Any]:
        """Return a canonical bundle and recursively canonical primitive results."""
        return {
            "type": "bundle",
            "answers": {name: answer.to_canonical_dict() for name, answer in self.answers.items()},
            **_canonical_metadata(self),
        }
