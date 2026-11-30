"""Provider capability declarations and pre-request checks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


class ProviderCapabilityError(ValueError):
    """A provider cannot satisfy a request through its configured adapter."""


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    primitives: frozenset[str]
    structured_entries: bool = True
    bundles: bool = True
    assets: bool = False
    images: bool = False
    max_questions: int | None = None
    max_choice_options: int | None = None
    max_score_levels: int | None = None
    model_listing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "primitives": sorted(self.primitives),
            "structured_entries": self.structured_entries,
            "bundles": self.bundles,
            "assets": self.assets,
            "images": self.images,
            "max_questions": self.max_questions,
            "max_choice_options": self.max_choice_options,
            "max_score_levels": self.max_score_levels,
            "model_listing": self.model_listing,
        }


def validate_provider_request(
    provider: str,
    capabilities: ProviderCapabilities,
    *,
    questions: Mapping[str, Any] | None = None,
    assets: Mapping[str, Any] | None = None,
    images: bool = False,
    model_listing: bool = False,
) -> None:
    if model_listing:
        if not capabilities.model_listing:
            raise ProviderCapabilityError(
                f"provider {provider!r} does not support model listing through the configured adapter"
            )
        return

    if questions is None or not questions:
        raise ValueError("a provider request requires at least one question")
    if len(questions) > 1 and not capabilities.bundles:
        raise ProviderCapabilityError(f"provider {provider!r} does not support bundles through the configured adapter")
    if capabilities.max_questions is not None and len(questions) > capabilities.max_questions:
        raise ProviderCapabilityError(
            f"provider {provider!r} supports at most {capabilities.max_questions} questions per request"
        )
    if assets is not None and not capabilities.assets:
        raise ProviderCapabilityError(f"provider {provider!r} does not support assets through the configured adapter")
    if images and not capabilities.images:
        raise ProviderCapabilityError(f"provider {provider!r} does not support images through the configured adapter")

    for question in questions.values():
        payload = _question_payload(question)
        primitive = payload.get("type")
        if primitive not in capabilities.primitives:
            label = {"noul": "Noul", "choice": "Choice", "score": "Score", "box": "Box"}.get(primitive, str(primitive))
            raise ProviderCapabilityError(
                f"provider {provider!r} does not support {label} through the configured adapter"
            )
        if primitive == "box" and not capabilities.images:
            raise ProviderCapabilityError(f"provider {provider!r} does not support Box through the configured adapter")
        if primitive == "box" and not images:
            raise ProviderCapabilityError(f"provider {provider!r} requires images=True for Box requests")
        if not capabilities.structured_entries and _has_structured_entries(payload):
            raise ProviderCapabilityError(
                f"provider {provider!r} does not support structured entries through the configured adapter"
            )
        if primitive == "choice" and capabilities.max_choice_options is not None:
            count = len(payload.get("criteria", {}))
            if count > capabilities.max_choice_options:
                raise ProviderCapabilityError(
                    f"provider {provider!r} supports at most {capabilities.max_choice_options} Choice options"
                )
        if primitive == "score" and capabilities.max_score_levels is not None:
            count = len(payload.get("criteria", []))
            if count > capabilities.max_score_levels:
                raise ProviderCapabilityError(
                    f"provider {provider!r} supports at most {capabilities.max_score_levels} Score levels"
                )


def _question_payload(question: Any) -> Mapping[str, Any]:
    if isinstance(question, Mapping):
        return question
    to_dict = getattr(question, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    model_dump = getattr(question, "model_dump", None)
    if callable(model_dump):
        return model_dump(mode="python")
    raise ProviderCapabilityError("question cannot be inspected for provider capability validation")


def _has_structured_entries(question: Mapping[str, Any]) -> bool:
    instructions = question.get("instructions")
    if isinstance(instructions, (dict, list)):
        return True

    criteria = question.get("criteria")
    if isinstance(criteria, Mapping):
        return any(isinstance(entry, (dict, list)) for entry in criteria.values())
    if isinstance(criteria, list):
        return any(isinstance(entry, (dict, list)) for entry in criteria)
    return False
