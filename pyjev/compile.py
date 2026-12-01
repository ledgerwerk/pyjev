"""Offline compilation of named pyjev decisions."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .content import Entry
from .decisions import (
    BoxDecision,
    BundleDecision,
    ChoiceDecision,
    Decision,
    DecisionConfigError,
    NoulDecision,
    ScoreDecision,
    _is_json_content,
    decision_spec_fingerprint,
    load_config,
)
from .identity import binding_hash as make_binding_hash
from .identity import contract_hash as make_contract_hash
from .questions import BoxQuestion, ChoiceQuestion, NoulQuestion, PortableQuestion, ScoreQuestion
from .state import load_state_schema, project_state, validate_state


def validate_choice_criteria(
    choices: Mapping[str, Entry] | Sequence[str],
) -> dict[str, Entry]:
    """Normalize and validate Choice criteria for portable question content."""
    if isinstance(choices, Mapping):
        criteria = dict(choices)
    else:
        labels = list(choices)
        if len(labels) != len(set(labels)):
            raise ValueError("choice sequence contains duplicate labels")
        criteria = {name: None for name in labels}
    if not 2 <= len(criteria) <= 255:
        raise ValueError("choice requires between 2 and 255 options")
    for label in criteria:
        if not isinstance(label, str) or not label.strip():
            raise ValueError("choice labels must be nonempty strings")
    return criteria


def validate_score_levels(levels: Sequence[Entry]) -> list[Entry]:
    """Normalize and validate ordered Score levels for portable question content."""
    values = list(levels)
    if not 2 <= len(values) <= 10:
        raise ValueError("score requires between 2 and 10 levels")
    return values


def _config_identifier(path: Path) -> str:
    """Return a stable, non-absolute identifier for compiled output."""
    resolved = path.expanduser().resolve()
    try:
        return resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return resolved.name


@dataclass(frozen=True, slots=True)
class CompiledDecision:
    """A credential-free, normalized request preview for a named decision."""

    name: str
    kind: str
    state: Any
    questions: dict[str, PortableQuestion]
    model: str | None
    config_path: Path
    schema: int
    fingerprint: str
    contract_hash: str | None = None
    binding_hash: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the stable, deterministic JSON-compatible preview contract."""
        decision = {
            "name": self.name,
            "type": self.kind,
            "config": _config_identifier(self.config_path),
            "fingerprint": self.fingerprint,
        }
        if self.contract_hash is not None:
            decision["contract_hash"] = self.contract_hash
        if self.binding_hash is not None:
            decision["binding_hash"] = self.binding_hash
        return {
            "schema": self.schema,
            "decision": decision,
            "request": {
                "state": self.state,
                "questions": {name: question.to_dict() for name, question in self.questions.items()},
                "model": self.model,
            },
        }


def _portable_question(
    decision: NoulDecision | ChoiceDecision | ScoreDecision | BoxDecision,
) -> PortableQuestion:
    if isinstance(decision, NoulDecision):
        return NoulQuestion(instructions=decision.question, true=decision.true, false=decision.false)
    if isinstance(decision, ChoiceDecision):
        return ChoiceQuestion(instructions=decision.question, criteria=dict(decision.options))
    if isinstance(decision, ScoreDecision):
        return ScoreQuestion(instructions=decision.question, criteria=tuple(decision.levels))
    if isinstance(decision, BoxDecision):
        return BoxQuestion(instructions=decision.question)
    raise TypeError(f"Unsupported decision type: {type(decision).__name__}")


def _compile_questions(decision: Decision) -> dict[str, PortableQuestion]:
    if isinstance(decision, BundleDecision):
        return {name: _portable_question(child) for name, child in decision.questions.items()}
    return {"answer": _portable_question(decision)}


def validate_runtime_decision(
    decision: Decision,
    *,
    content_validator: Callable[[Any], bool] | None = None,
) -> Decision:
    """Validate an in-memory decision without creating a client or making a request.

    Dynamic declarations share the same JSON-content and cardinality validation as
    named contracts, but bundle children cannot define their own model override.
    """
    validate_content = content_validator or (lambda value: _is_json_content(value, allow_none=True))
    if isinstance(decision, BundleDecision):
        if not isinstance(decision.name, str) or not decision.name.strip():
            raise ValueError("bundle decision name must be a nonempty string")
        if not isinstance(decision.questions, Mapping) or not decision.questions:
            raise ValueError("bundle decision requires at least one question")
        if decision.model is not None and (not isinstance(decision.model, str) or not decision.model.strip()):
            raise ValueError("decision model must be a nonempty string or None")
        for name, child in decision.questions.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("bundle question names must be nonempty strings")
            if not isinstance(child, (NoulDecision, ChoiceDecision, ScoreDecision, BoxDecision)):
                raise TypeError(f"unsupported decision type for bundle question {name!r}")
            if child.name != name:
                raise ValueError(f"bundle question key {name!r} must match child decision name {child.name!r}")
            if child.model is not None:
                raise ValueError("child model overrides are not allowed in a bundle")
            _validate_runtime_primitive(child, validate_content)
        return decision
    if not isinstance(decision, (NoulDecision, ChoiceDecision, ScoreDecision, BoxDecision)):
        raise TypeError(f"unsupported decision type: {type(decision).__name__}")
    _validate_runtime_primitive(decision, validate_content)
    return decision


def _validate_runtime_primitive(
    decision: NoulDecision | ChoiceDecision | ScoreDecision | BoxDecision,
    content_validator: Callable[[Any], bool],
) -> None:
    if not isinstance(decision.name, str) or not decision.name.strip():
        raise ValueError("decision name must be a nonempty string")
    if not content_validator(decision.question):
        raise ValueError("decision question must be JSON-compatible string, object, array content, or None")
    if decision.model is not None and (not isinstance(decision.model, str) or not decision.model.strip()):
        raise ValueError("decision model must be a nonempty string or None")
    if isinstance(decision, NoulDecision):
        if not content_validator(decision.true):
            raise ValueError("decision true criterion must be JSON-compatible content or None")
        if not content_validator(decision.false):
            raise ValueError("decision false criterion must be JSON-compatible content or None")
    elif isinstance(decision, ChoiceDecision):
        validate_choice_criteria(decision.options)
        for description in decision.options.values():
            if not content_validator(description):
                raise ValueError("decision option descriptions must be JSON-compatible content or None")
    elif isinstance(decision, ScoreDecision):
        validate_score_levels(decision.levels)
        for level in decision.levels:
            if not content_validator(level):
                raise ValueError("decision score levels must be JSON-compatible content or None")


def compile_decision(
    name: str,
    *,
    state: Any,
    config: str | Path | None = None,
    model: str | None = None,
) -> CompiledDecision:
    """Compile a named decision without constructing a client or calling an API.

    Parameters
    ----------
    name:
        Name declared in `.pyjev.toml`.
    state:
        State that would be sent to Jev.
    config:
        Optional explicit decision configuration path.
    model:
        Optional model override. It wins over the declaration's model.

    Returns
    -------
    CompiledDecision
        Immutable normalized request preview.
    """
    if not isinstance(name, str) or not name.strip():
        raise DecisionConfigError("Decision name must be a nonempty string.")
    loaded = load_config(config)
    try:
        decision = loaded.decisions[name]
    except KeyError as exc:
        raise DecisionConfigError(f"{loaded.path}: decision {name!r}: not found") from exc

    provider_profile = None
    provider_identity: Any = "typesafe"
    if loaded.schema == 2:
        binding = loaded.execution_bindings[name]
        provider_name = binding.provider or loaded.default_provider
        provider_profile = loaded.providers[provider_name]
        provider_identity = provider_profile
    default_model = provider_profile.default_model if provider_profile is not None else None
    effective_model = model if model is not None else decision.model
    if effective_model is None:
        effective_model = default_model

    state_contract = loaded.state_contracts.get(name)
    state_schema = load_state_schema(state_contract, loaded.path, name)
    validate_state(state, state_schema, loaded.path, name)
    state_include = state_contract.state_include if state_contract is not None else None
    state = project_state(state, state_include, loaded.path, name)
    return CompiledDecision(
        name=name,
        kind=type(decision).__name__.removesuffix("Decision").lower(),
        state=state,
        questions=_compile_questions(decision),
        model=effective_model,
        config_path=loaded.path,
        schema=loaded.schema,
        fingerprint=decision_spec_fingerprint(decision, schema=loaded.schema),
        contract_hash=make_contract_hash(
            decision,
            state_schema=state_schema,
            state_include=state_include,
        ),
        binding_hash=make_binding_hash(provider_identity, effective_model),
    )
