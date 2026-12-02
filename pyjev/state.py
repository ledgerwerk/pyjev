"""JSON Schema loading and validation for decision state contracts."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for

from .decisions import StateContract
from .paths import PathSyntaxError, PathToken, parse_path


class StateContractError(ValueError):
    """A configured state schema cannot be loaded or validated."""


class StateValidationError(StateContractError):
    """A state value does not satisfy its configured JSON Schema."""


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"{value} is not valid JSON")


def _validator_class(schema: dict[str, Any] | bool) -> Any:
    if isinstance(schema, dict):
        return validator_for(schema)
    return Draft202012Validator


def _normalize_schema(schema: Any, config_path: Path, decision_name: str) -> Any:
    try:
        return json.loads(
            json.dumps(schema, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise StateContractError(
            f"{config_path}: decision {decision_name!r}: state schema must be JSON-compatible"
        ) from exc


def load_state_schema(
    contract: StateContract | None,
    config_path: Path,
    decision_name: str,
) -> dict[str, Any] | bool | None:
    """Load external schema contents and verify normalized JSON Schema syntax."""
    if contract is None or contract.state_schema is None:
        return None

    source = contract.state_schema
    if isinstance(source, Path):
        try:
            schema = json.loads(source.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)
        except OSError as exc:
            raise StateContractError(
                f"{config_path}: decision {decision_name!r}: cannot read state schema {source}"
            ) from exc
        except ValueError as exc:
            raise StateContractError(
                f"{config_path}: decision {decision_name!r}: state schema is not valid JSON"
            ) from exc
    else:
        schema = source

    if not isinstance(schema, (dict, bool)):
        raise StateContractError(
            f"{config_path}: decision {decision_name!r}: state schema must be a JSON Schema object or boolean"
        )
    schema = _normalize_schema(schema, config_path, decision_name)
    try:
        _validator_class(schema).check_schema(schema)
    except SchemaError as exc:
        raise StateContractError(
            f"{config_path}: decision {decision_name!r}: state schema is not a valid JSON Schema"
        ) from exc
    return schema


def validate_state(
    state: Any,
    schema: dict[str, Any] | bool | None,
    config_path: Path,
    decision_name: str,
) -> None:
    """Validate state without including its contents in error messages."""
    if schema is None:
        return
    validator = _validator_class(schema)(schema)
    errors = sorted(
        validator.iter_errors(state),
        key=lambda error: (
            tuple(str(part) for part in error.absolute_path),
            str(error.validator),
            error.message,
        ),
    )
    if errors:
        keyword = errors[0].validator
        detail = f" ({keyword})" if isinstance(keyword, str) else ""
        raise StateValidationError(
            f"{config_path}: decision {decision_name!r}: state does not satisfy the configured JSON Schema{detail}"
        )


class StateProjectionError(StateContractError):
    """Configured state include paths cannot be projected safely."""


def _projection_error(config_path: Path, decision_name: str, message: str) -> StateProjectionError:
    return StateProjectionError(f"{config_path}: decision {decision_name!r}: {message}")


def _validate_projection_paths(
    paths: list[tuple[str, tuple[PathToken, ...]]],
    config_path: Path,
    decision_name: str,
) -> None:
    for index, (left_path, left_tokens) in enumerate(paths):
        for right_path, right_tokens in paths[index + 1 :]:
            common = 0
            while common < min(len(left_tokens), len(right_tokens)) and left_tokens[common] == right_tokens[common]:
                common += 1
            if common == min(len(left_tokens), len(right_tokens)):
                raise _projection_error(
                    config_path,
                    decision_name,
                    f"conflicting state include paths {left_path!r} and {right_path!r}",
                )
            if isinstance(left_tokens[common], int) != isinstance(right_tokens[common], int):
                raise _projection_error(
                    config_path,
                    decision_name,
                    f"conflicting state include paths {left_path!r} and {right_path!r}",
                )

    indexes_by_parent: dict[tuple[PathToken, ...], set[int]] = {}
    for _, tokens in paths:
        for position, token in enumerate(tokens):
            if isinstance(token, int):
                indexes_by_parent.setdefault(tokens[:position], set()).add(token)
    if any(indexes != set(range(max(indexes) + 1)) for indexes in indexes_by_parent.values()):
        raise _projection_error(
            config_path,
            decision_name,
            "state include paths cannot reconstruct sparse arrays",
        )


def _project_value(
    value: Any,
    paths: list[tuple[str, tuple[PathToken, ...]]],
    config_path: Path,
    decision_name: str,
) -> Any:
    if not paths:
        return {}
    first_tokens = paths[0][1]
    if isinstance(first_tokens[0], str):
        if not isinstance(value, Mapping):
            raise _projection_error(
                config_path,
                decision_name,
                f"state include path {paths[0][0]!r} cannot be projected from this state",
            )
        groups: dict[str, list[tuple[str, tuple[PathToken, ...]]]] = {}
        for raw_path, tokens in paths:
            groups.setdefault(tokens[0], []).append((raw_path, tokens[1:]))
        projected: dict[str, Any] = {}
        for key, group in groups.items():
            if key not in value:
                raise _projection_error(
                    config_path,
                    decision_name,
                    f"state include path {group[0][0]!r} is missing",
                )
            if not group[0][1]:
                projected[key] = value[key]
            else:
                projected[key] = _project_value(value[key], group, config_path, decision_name)
        return projected

    if not isinstance(value, (list, tuple)):
        raise _projection_error(
            config_path,
            decision_name,
            f"state include path {paths[0][0]!r} cannot be projected from this state",
        )
    groups_by_index: dict[int, list[tuple[str, tuple[PathToken, ...]]]] = {}
    for raw_path, tokens in paths:
        groups_by_index.setdefault(tokens[0], []).append((raw_path, tokens[1:]))
    projected_list: list[Any] = []
    for index, group in sorted(groups_by_index.items()):
        if index >= len(value):
            raise _projection_error(
                config_path,
                decision_name,
                f"state include path {group[0][0]!r} is missing",
            )
        if not group[0][1]:
            projected_list.append(value[index])
        else:
            projected_list.append(_project_value(value[index], group, config_path, decision_name))
    return projected_list


def project_state(
    state: Any,
    include_paths: Sequence[str] | None,
    config_path: Path,
    decision_name: str,
) -> Any:
    """Return only selected state fields, failing closed when projection is unsafe."""
    if include_paths is None:
        return state
    parsed: list[tuple[str, tuple[PathToken, ...]]] = []
    for path in include_paths:
        try:
            parsed.append((path, tuple(parse_path(path, label="state include path"))))
        except PathSyntaxError as exc:
            raise _projection_error(config_path, decision_name, str(exc)) from exc
    _validate_projection_paths(parsed, config_path, decision_name)
    return _project_value(state, parsed, config_path, decision_name)
