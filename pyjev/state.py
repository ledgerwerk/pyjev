"""JSON Schema loading and validation for decision state contracts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for

from .decisions import StateContract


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


def load_state_schema(
    contract: StateContract | None,
    config_path: Path,
    decision_name: str,
) -> dict[str, Any] | bool | None:
    """Load an external schema and verify inline or loaded JSON Schema syntax."""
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
