"""Read-only named decision declarations stored in ``.pyjev.toml``."""

from __future__ import annotations

import hashlib
import json
import math
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeAlias

from .content import Entry
from .paths import PathSyntaxError, parse_path
from .providers.profiles import (
    BUILTIN_PROVIDER_PROFILES,
    SYSTEM_ONE_CAPABILITIES,
    TYPESAFE_CAPABILITIES,
    ProviderConfigError,
    ProviderProfile,
)


class DecisionConfigError(ValueError):
    """A named-decision configuration is missing or invalid."""


class DecisionConfigNotFound(DecisionConfigError):
    """No decision configuration could be found."""


@dataclass(frozen=True, slots=True)
class NoulDecision:
    """A named yes/no probability declaration."""

    name: str
    question: Entry
    true: Entry = None
    false: Entry = None
    model: str | None = None


@dataclass(frozen=True, slots=True)
class ChoiceDecision:
    """A named closed-set Choice declaration."""

    name: str
    question: Entry
    options: dict[str, Entry]
    model: str | None = None


@dataclass(frozen=True, slots=True)
class ScoreDecision:
    """A named ordered Score declaration."""

    name: str
    question: Entry
    levels: tuple[Entry, ...]
    model: str | None = None


@dataclass(frozen=True, slots=True)
class BoxDecision:
    """A named image localization declaration."""

    name: str
    question: Entry
    model: str | None = None


PrimitiveDecision: TypeAlias = NoulDecision | ChoiceDecision | ScoreDecision | BoxDecision


@dataclass(frozen=True, slots=True)
class BundleDecision:
    """A named set of independent primitive questions sharing one state and model."""

    name: str
    questions: dict[str, PrimitiveDecision]
    model: str | None = None


Decision: TypeAlias = PrimitiveDecision | BundleDecision


@dataclass(frozen=True, slots=True)
class StateContract:
    state_schema: Path | dict[str, Any] | bool | None = None
    state_include: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class ExecutionBinding:
    provider: str | None = None
    model: str | None = None
    policy: str | None = None


@dataclass(frozen=True, slots=True)
class NamedPolicy:
    type: str
    minimum: float | None = None
    at_least: float | None = None
    at_most: float | None = None


@dataclass(frozen=True, slots=True)
class DecisionConfig:
    """Validated decision configuration and its effective schema version."""

    path: Path
    schema: int
    decisions: dict[str, Decision]
    providers: dict[str, ProviderProfile] = field(default_factory=dict)
    default_provider: str | None = None
    execution_bindings: dict[str, ExecutionBinding] = field(default_factory=dict)
    state_contracts: dict[str, StateContract] = field(default_factory=dict)
    policies: dict[str, NamedPolicy] = field(default_factory=dict)


def find_config(
    config: str | Path | None = None,
    *,
    start: str | Path | None = None,
) -> Path:
    """Resolve an explicit, environment, or nearest-parent config path."""
    if config is not None:
        path = Path(config).expanduser()
        if not path.is_file():
            raise DecisionConfigNotFound(f"Decision config not found: {path}")
        return path.resolve()

    env_config = os.getenv("PYJEV_CONFIG")
    if env_config:
        path = Path(env_config).expanduser()
        if not path.is_file():
            raise DecisionConfigNotFound(f"PYJEV_CONFIG points to missing file: {path}")
        return path.resolve()

    location = Path(start).expanduser() if start is not None else Path.cwd()
    if location.is_file():
        location = location.parent
    location = location.resolve()
    for directory in (location, *location.parents):
        candidate = directory / ".pyjev.toml"
        if candidate.is_file():
            return candidate
    raise DecisionConfigNotFound(
        f"Could not find .pyjev.toml from {location}; pass config=... or use the CLI --config PATH option."
    )


def _error(path: Path, name: str | None, field: str, message: str) -> DecisionConfigError:
    target = f"decision {name!r}" if name is not None else "configuration"
    return DecisionConfigError(f"{path}: {target}: {field}: {message}")


def _is_json_content(value: Any, *, allow_none: bool = False) -> bool:
    if value is None:
        return allow_none
    if not isinstance(value, (str, dict, list)):
        return False
    if isinstance(value, str) and not value.strip():
        return False
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


def _json_content(
    value: Any,
    path: Path,
    name: str,
    field: str,
    *,
    allow_none: bool = False,
) -> Entry:
    if not _is_json_content(value, allow_none=allow_none):
        raise _error(path, name, field, "must be JSON-compatible string, object, or array content")
    return value


def _require_table(value: Any, path: Path, name: str | None, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _error(path, name, field, "expected a TOML table")
    return value


def _question(table: dict[str, Any], path: Path, name: str) -> Entry:
    return _json_content(table.get("question"), path, name, "question", allow_none=True)


def _model(table: dict[str, Any], path: Path, name: str) -> str | None:
    value = table.get("model")
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _error(path, name, "model", "must be a nonempty string")
    return value


def _check_fields(table: dict[str, Any], allowed: set[str], path: Path, name: str) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise _error(path, name, unknown[0], "unknown field")


def _parse_primitive(
    name: str,
    table: dict[str, Any],
    path: Path,
    *,
    allow_model: bool = True,
    schema2: bool = False,
) -> PrimitiveDecision:
    kind = table.get("type")
    if not isinstance(kind, str) or kind not in {"noul", "choice", "score", "box"}:
        raise _error(path, name, "type", "must be exactly noul, choice, score, or box")
    if not allow_model and "model" in table:
        raise _error(path, name, "model", "child model overrides are not allowed in a bundle")
    question = _question(table, path, name)
    model = _model(table, path, name) if allow_model else None
    schema2_fields = {"provider", "policy", "state_schema", "state_include"} if schema2 and allow_model else set()

    if kind == "box":
        allowed = {"type", "question"}
        if allow_model:
            allowed.add("model")
        allowed.update(schema2_fields)
        _check_fields(table, allowed, path, name)
        return BoxDecision(name=name, question=question, model=model)

    if kind == "noul":
        allowed = {"type", "question", "true", "false"}
        if allow_model:
            allowed.add("model")
        allowed.update(schema2_fields)
        _check_fields(table, allowed, path, name)
        true = _json_content(table["true"], path, name, "true", allow_none=True) if "true" in table else None
        false = _json_content(table["false"], path, name, "false", allow_none=True) if "false" in table else None
        return NoulDecision(name=name, question=question, true=true, false=false, model=model)

    if kind == "choice":
        allowed = {"type", "question", "options"}
        if allow_model:
            allowed.add("model")
        allowed.update(schema2_fields)
        _check_fields(table, allowed, path, name)
        options = table.get("options")
        if not isinstance(options, dict):
            raise _error(path, name, "options", "must be a TOML table")
        if not 2 <= len(options) <= 255:
            raise _error(path, name, "options", "must contain between 2 and 255 options")
        parsed_options: dict[str, Entry] = {}
        for label, description in options.items():
            if not isinstance(label, str) or not label.strip():
                raise _error(path, name, "options", "labels must be nonempty strings")
            parsed_options[label] = _json_content(
                description,
                path,
                name,
                f"options.{label}",
                allow_none=True,
            )
        return ChoiceDecision(name=name, question=question, options=parsed_options, model=model)

    allowed = {"type", "question", "levels"}
    if allow_model:
        allowed.add("model")
    allowed.update(schema2_fields)
    _check_fields(table, allowed, path, name)
    levels = table.get("levels")
    if not isinstance(levels, list):
        raise _error(path, name, "levels", "must be an array")
    if not 2 <= len(levels) <= 10:
        raise _error(path, name, "levels", "must contain between 2 and 10 levels")
    parsed_levels = tuple(
        _json_content(level, path, name, f"levels[{index}]", allow_none=True) for index, level in enumerate(levels)
    )
    return ScoreDecision(name=name, question=question, levels=parsed_levels, model=model)


def _parse_decision(name: str, raw: Any, path: Path, *, schema: int = 1) -> Decision:
    if not isinstance(name, str) or not name.strip():
        raise _error(path, name, "name", "must be a nonempty string")
    table = _require_table(raw, path, name, "decision")
    kind = table.get("type")
    schema2_fields = {"provider", "policy", "state_schema", "state_include"} if schema == 2 else set()
    if kind == "bundle":
        allowed = {"type", "questions", "model"} | schema2_fields
        _check_fields(table, allowed, path, name)
        raw_questions = table.get("questions")
        if not isinstance(raw_questions, dict) or not raw_questions:
            raise _error(path, name, "questions", "must be a nonempty TOML table")
        questions: dict[str, PrimitiveDecision] = {}
        for question_name, raw_question in raw_questions.items():
            if not isinstance(question_name, str) or not question_name.strip():
                raise _error(path, name, "questions", "keys must be nonempty strings")
            question_table = _require_table(raw_question, path, f"{name}.{question_name}", "question")
            questions[question_name] = _parse_primitive(
                question_name,
                question_table,
                path,
                allow_model=False,
            )
        return BundleDecision(name=name, questions=questions, model=_model(table, path, name))
    if not isinstance(kind, str) or kind not in {"noul", "choice", "score", "box"}:
        raise _error(path, name, "type", "must be exactly noul, choice, score, box, or bundle")
    return _parse_primitive(name, table, path, schema2=schema == 2)


def _schema(document: dict[str, Any], path: Path) -> tuple[int, str | None]:
    raw_metadata = document.get("pyjev")
    if raw_metadata is None:
        return 1, None
    metadata = _require_table(raw_metadata, path, None, "pyjev")
    value = metadata.get("schema", 1)
    if isinstance(value, bool) or not isinstance(value, int):
        raise _error(path, None, "pyjev.schema", "must be an integer")
    if value not in {1, 2}:
        raise _error(path, None, "pyjev.schema", "unsupported schema; supported schemas: 1, 2")
    allowed = {"schema"} if value == 1 else {"schema", "default_provider"}
    _check_fields(metadata, allowed, path, "pyjev")
    if value == 1:
        return 1, None
    default_provider = metadata.get("default_provider", "typesafe")
    if not isinstance(default_provider, str) or not default_provider.strip():
        raise _error(path, None, "pyjev.default_provider", "must be a nonempty provider name")
    return 2, default_provider


def _section_error(path: Path, section: str, name: str, field_name: str, message: str) -> DecisionConfigError:
    return DecisionConfigError(f"{path}: {section} {name!r}: {field_name}: {message}")


def _optional_config_string(
    value: Any,
    path: Path,
    section: str,
    name: str,
    field_name: str,
) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _section_error(path, section, name, field_name, "must be a nonempty string")
    return value


def _parse_provider(name: str, raw: Any, path: Path) -> ProviderProfile:
    if not isinstance(name, str) or not name.strip():
        raise _section_error(path, "provider", str(name), "name", "must be a nonempty provider name")
    if not isinstance(raw, dict):
        raise _section_error(path, "provider", name, "provider", "expected a TOML table")
    allowed = {"type", "base_url", "api_key_env", "model"}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise _section_error(path, "provider", name, unknown[0], "unknown field")

    provider_type = raw.get("type")
    if not isinstance(provider_type, str) or provider_type not in {"typesafe", "system-one"}:
        raise _section_error(path, "provider", name, "type", "must be exactly typesafe or system-one")
    adapter = "typesafe-sdk" if provider_type == "typesafe" else "system-one-sdk"
    builtins = {profile.name: profile for profile in BUILTIN_PROVIDER_PROFILES}
    existing = builtins.get(name)
    if existing is not None and existing.adapter != adapter:
        existing = None

    base_url = _optional_config_string(
        raw.get("base_url", existing.base_url if existing is not None else None),
        path,
        "provider",
        name,
        "base_url",
    )
    if adapter == "system-one-sdk" and base_url is None:
        raise _section_error(path, "provider", name, "base_url", "is required for a System One provider")
    credential_env = _optional_config_string(
        raw.get("api_key_env", existing.credential_env if existing is not None else None),
        path,
        "provider",
        name,
        "api_key_env",
    )
    model = _optional_config_string(
        raw.get("model", existing.default_model if existing is not None else None),
        path,
        "provider",
        name,
        "model",
    )
    if existing is not None:
        capabilities = existing.capabilities
    else:
        capabilities = TYPESAFE_CAPABILITIES if adapter == "typesafe-sdk" else SYSTEM_ONE_CAPABILITIES
    try:
        return ProviderProfile(
            name=name,
            adapter=adapter,
            base_url=base_url,
            credential_env=credential_env,
            default_model=model,
            capabilities=capabilities,
        )
    except ProviderConfigError as exc:
        raise _section_error(path, "provider", name, "configuration", str(exc)) from exc


def _policy_number(value: Any, path: Path, name: str, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _section_error(path, "policy", name, field_name, "must be a number between 0 and 1")
    number = float(value)
    if not math.isfinite(number) or not 0 <= number <= 1:
        raise _section_error(path, "policy", name, field_name, "must be a finite number between 0 and 1")
    return number


def _parse_policy(name: str, raw: Any, path: Path) -> NamedPolicy:
    if not isinstance(name, str) or not name.strip():
        raise _section_error(path, "policy", str(name), "name", "must be a nonempty policy name")
    if not isinstance(raw, dict):
        raise _section_error(path, "policy", name, "policy", "expected a TOML table")
    policy_type = raw.get("type")
    if policy_type == "confidence":
        unknown = sorted(set(raw) - {"type", "minimum"})
        if unknown:
            raise _section_error(path, "policy", name, unknown[0], "unknown field")
        if "minimum" not in raw:
            raise _section_error(path, "policy", name, "minimum", "is required for a confidence policy")
        return NamedPolicy(type="confidence", minimum=_policy_number(raw["minimum"], path, name, "minimum"))
    if policy_type == "probability":
        unknown = sorted(set(raw) - {"type", "at_least", "at_most"})
        if unknown:
            raise _section_error(path, "policy", name, unknown[0], "unknown field")
        fields = [field_name for field_name in ("at_least", "at_most") if field_name in raw]
        if len(fields) != 1:
            raise _section_error(
                path,
                "policy",
                name,
                "type",
                "probability policy requires exactly one of at_least or at_most",
            )
        field_name = fields[0]
        return NamedPolicy(type="probability", **{field_name: _policy_number(raw[field_name], path, name, field_name)})
    raise _section_error(path, "policy", name, "type", "must be exactly confidence or probability")


def _state_contract(table: dict[str, Any], path: Path, name: str) -> StateContract | None:
    raw_schema = table.get("state_schema")
    state_schema: Path | dict[str, Any] | bool | None = None
    if isinstance(raw_schema, str):
        if not raw_schema.strip():
            raise _error(path, name, "state_schema", "must be a nonempty path or inline schema table")
        schema_path = Path(raw_schema).expanduser()
        if not schema_path.is_absolute():
            schema_path = path.parent / schema_path
        state_schema = schema_path.resolve()
    elif isinstance(raw_schema, bool):
        state_schema = raw_schema
    elif isinstance(raw_schema, dict):
        if not _is_json_content(raw_schema):
            raise _error(path, name, "state_schema", "must be a JSON-compatible inline schema table")
        state_schema = raw_schema
    elif raw_schema is not None:
        raise _error(path, name, "state_schema", "must be a path string or inline schema table")

    raw_include = table.get("state_include")
    state_include: tuple[str, ...] | None = None
    if raw_include is not None:
        if not isinstance(raw_include, list):
            raise _error(path, name, "state_include", "must be an array of nonempty path strings")
        if any(not isinstance(item, str) or not item.strip() for item in raw_include):
            raise _error(path, name, "state_include", "must contain only nonempty path strings")
        if len(raw_include) != len(set(raw_include)):
            raise _error(path, name, "state_include", "must not contain duplicate paths")
        for include_path in raw_include:
            try:
                parse_path(include_path, label="state include path")
            except PathSyntaxError as exc:
                raise _error(path, name, "state_include", str(exc)) from exc
        state_include = tuple(raw_include)

    if state_schema is None and state_include is None:
        return None
    return StateContract(state_schema=state_schema, state_include=state_include)


def load_config(config: str | Path | None = None) -> DecisionConfig:
    """Load and strictly validate a complete decision configuration."""
    path = find_config(config)
    try:
        with path.open("rb") as stream:
            document = tomllib.load(stream)
    except OSError as exc:
        raise DecisionConfigError(f"Could not read decision config {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise DecisionConfigError(f"{path}: invalid TOML: {exc}") from exc
    if not isinstance(document, dict):
        raise DecisionConfigError(f"{path}: expected a TOML document")

    schema, default_provider = _schema(document, path)
    if schema == 2:
        unknown = sorted(set(document) - {"pyjev", "decision", "provider", "policy"})
        if unknown:
            raise DecisionConfigError(f"{path}: {unknown[0]}: unknown schema 2 field")
        providers = {profile.name: profile for profile in BUILTIN_PROVIDER_PROFILES}
        raw_providers = document.get("provider", {})
        if not isinstance(raw_providers, dict):
            raise DecisionConfigError(f"{path}: provider: expected a TOML table")
        for name, raw_provider in raw_providers.items():
            providers[name] = _parse_provider(name, raw_provider, path)
        if default_provider not in providers:
            raise _error(path, None, "pyjev.default_provider", f"unknown provider {default_provider!r}")

        policies: dict[str, NamedPolicy] = {}
        raw_policies = document.get("policy", {})
        if not isinstance(raw_policies, dict):
            raise DecisionConfigError(f"{path}: policy: expected a TOML table")
        for name, raw_policy in raw_policies.items():
            policies[name] = _parse_policy(name, raw_policy, path)
    else:
        providers = {}
        policies = {}

    raw_decisions = document.get("decision")
    if not isinstance(raw_decisions, dict):
        raise DecisionConfigError(f"{path}: decision: expected a TOML table")
    decisions: dict[str, Decision] = {}
    execution_bindings: dict[str, ExecutionBinding] = {}
    state_contracts: dict[str, StateContract] = {}
    for name, raw in raw_decisions.items():
        if name in decisions:
            raise _error(path, name, "name", "duplicate decision name")
        decisions[name] = _parse_decision(name, raw, path, schema=schema)
        if schema == 2:
            table = _require_table(raw, path, name, "decision")
            provider = table.get("provider")
            if provider is not None:
                if not isinstance(provider, str) or not provider.strip():
                    raise _error(path, name, "provider", "must be a nonempty provider name")
                if provider not in providers:
                    raise _error(path, name, "provider", f"unknown provider {provider!r}")
            policy = table.get("policy")
            if policy is not None:
                if not isinstance(policy, str) or not policy.strip():
                    raise _error(path, name, "policy", "must be a nonempty policy name")
                if policy not in policies:
                    raise _error(path, name, "policy", f"unknown policy {policy!r}")
            execution_bindings[name] = ExecutionBinding(provider=provider, model=decisions[name].model, policy=policy)
            if contract := _state_contract(table, path, name):
                state_contracts[name] = contract
    return DecisionConfig(
        path=path,
        schema=schema,
        decisions=decisions,
        providers=providers,
        default_provider=default_provider,
        execution_bindings=execution_bindings,
        state_contracts=state_contracts,
        policies=policies,
    )


def load_decisions(config: str | Path | None = None) -> dict[str, Decision]:
    """Load every named decision after validating the complete configuration."""
    return load_config(config).decisions


def load_decision(name: str, config: str | Path | None = None) -> Decision:
    """Load one named decision after validating the complete configuration."""
    if not isinstance(name, str) or not name.strip():
        raise DecisionConfigError("Decision name must be a nonempty string.")
    loaded = load_config(config)
    try:
        return loaded.decisions[name]
    except KeyError as exc:
        raise DecisionConfigError(f"{loaded.path}: decision {name!r}: not found") from exc


def decision_to_dict(decision: Decision) -> dict[str, Any]:
    """Return a JSON-serializable representation for CLI output."""
    if isinstance(decision, BundleDecision):
        result = {
            "name": decision.name,
            "type": "bundle",
            "questions": {name: decision_to_dict(question) for name, question in decision.questions.items()},
        }
    elif isinstance(decision, NoulDecision):
        result = {"name": decision.name, "type": "noul", "question": decision.question}
        if decision.true is not None:
            result["true"] = decision.true
        if decision.false is not None:
            result["false"] = decision.false
    elif isinstance(decision, ChoiceDecision):
        result = {
            "name": decision.name,
            "type": "choice",
            "question": decision.question,
            "options": decision.options,
        }
    elif isinstance(decision, BoxDecision):
        result = {"name": decision.name, "type": "box", "question": decision.question}
    else:
        result = {
            "name": decision.name,
            "type": "score",
            "question": decision.question,
            "levels": list(decision.levels),
        }
    if decision.model is not None:
        result["model"] = decision.model
    return result


def decision_spec_fingerprint(decision: Decision, *, schema: int = 1) -> str:
    """Return a deterministic SHA-256 fingerprint of a decision declaration.

    The fingerprint covers the validated decision specification and schema, but
    intentionally excludes runtime state, credentials, and configuration paths.
    """
    canonical = json.dumps(
        {"schema": schema, "decision": decision_to_dict(decision)},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
