"""Canonical decision records with explicit privacy controls."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeAlias

from .context import ResolvedDecision, resolve_named_decision
from .decisions import (
    BoxDecision,
    BundleDecision,
    ChoiceDecision,
    Decision,
    DecisionConfigError,
    NamedPolicy,
    NoulDecision,
    ScoreDecision,
    load_config,
)
from .engine import DecisionEngine
from .identity import binding_hash as _binding_hash
from .identity import contract_hash as _contract_hash
from .identity import policy_hash as _policy_hash
from .output import format_json
from .pipeline import GateOutcome
from .policy import Policy, apply_policy
from .results import BoxResult, BundleResult, ChoiceResult, NoulResult, PrimitiveResult, ScoreResult

_RECORD_FORMAT = "pyjev-decision-record"
_RECORD_SCHEMA_VERSION = 1
_REDACTED = "[REDACTED]"
_CREDENTIAL_ASSIGNMENT = re.compile(
    r"""(?i)[\"']?(?:api[_ -]?key|authorization|access[_ -]?token|refresh[_ -]?token|"""
    r"""client[_ -]?secret|password|passwd|secret)[\"']?\s*[:=]\s*"""
    r"""(?:bearer\s+)?(?:\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)"""
)


class RecordError(ValueError):
    """A decision record contains unsupported or invalid data."""


@dataclass(frozen=True, slots=True)
class RecordPrivacy:
    """Opt-ins for sensitive record fields. Credentials are always removed."""

    include_state: bool = False
    include_raw: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.include_state, bool) or not isinstance(self.include_raw, bool):
            raise TypeError("record privacy opt-ins must be Boolean")


_DEFAULT_RECORD_PRIVACY = RecordPrivacy()


def _credential_key(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return (
        any(part in normalized for part in ("apikey", "authorization", "password", "passwd", "secret", "credential"))
        or normalized in {"auth", "token", "accesstoken", "refreshtoken", "idtoken", "bearertoken"}
        or normalized.endswith("token")
        or normalized in {"privatekey", "signingkey"}
    )


def _sanitize(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return _CREDENTIAL_ASSIGNMENT.sub(_REDACTED, value) if isinstance(value, str) else value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise RecordError("decision records cannot contain non-finite numbers")
        return value
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for key, child in value.items():
            if not isinstance(key, str):
                raise RecordError("decision record object keys must be strings")
            if _credential_key(key):
                continue
            sanitized[key] = _sanitize(child)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [_sanitize(child) for child in value]
    raise RecordError(f"decision record values must be JSON-compatible, got {type(value).__name__}")


def _result_payload(result: PrimitiveResult | BundleResult) -> dict[str, Any]:
    if isinstance(result, NoulResult):
        return {"type": "noul", "value": result.value}
    if isinstance(result, ChoiceResult):
        return {
            "type": "choice",
            "value": result.value,
            "confidence": result.confidence,
            "probabilities": result.probabilities,
        }
    if isinstance(result, ScoreResult):
        return {
            "type": "score",
            "value": result.value,
            "confidence": result.confidence,
            "probabilities": {str(key): value for key, value in result.probabilities.items()},
            "legend": {str(key): value for key, value in result.legend.items()},
        }
    if isinstance(result, BoxResult):
        return {"type": "box", "value": result.value, "confidence": result.confidence}
    if isinstance(result, BundleResult):
        return {
            "type": "bundle",
            "answers": {name: _result_payload(answer) for name, answer in result.answers.items()},
        }
    raise TypeError(f"unsupported decision result {type(result).__name__}")


def _raw_payload(result: PrimitiveResult | BundleResult) -> Any:
    if isinstance(result, BundleResult):
        return result.raw
    return result.raw


def _record_timestamp(value: datetime | None) -> str:
    if value is None:
        value = datetime.now(UTC)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise RecordError("record timestamp must be timezone-aware")
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _record_string(value: Any, label: str) -> str:
    sanitized = _sanitize(value)
    if not isinstance(sanitized, str) or not sanitized.strip():
        raise RecordError(f"{label} must be a nonempty string")
    return sanitized


def _record_object(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise RecordError(f"{label} must be an object with string keys")
    return value


def _record_result(value: Any, *, allow_bundle: bool = True) -> dict[str, Any]:
    result = _record_object(value, "result")
    result_type = result.get("type")
    fields = {
        "noul": {"type", "value"},
        "choice": {"type", "value", "confidence", "probabilities"},
        "score": {"type", "value", "confidence", "probabilities", "legend"},
        "box": {"type", "value", "confidence"},
        "bundle": {"type", "answers"},
    }
    expected_fields = fields.get(result_type) if isinstance(result_type, str) else None
    if expected_fields is None or (result_type == "bundle" and not allow_bundle):
        raise RecordError(f"unsupported decision result type {result_type!r}")
    if set(result) != expected_fields:
        raise RecordError(f"{result_type} result must contain exactly {sorted(expected_fields)}")
    if result_type == "bundle":
        answers = _record_object(result["answers"], "bundle answers")
        for name, answer in answers.items():
            if not name:
                raise RecordError("bundle answer names must be nonempty strings")
            _record_result(answer, allow_bundle=False)
    sanitized = _sanitize(dict(result))
    if not isinstance(sanitized, dict):
        raise RecordError("result must be an object")
    return sanitized


def _validate_timestamp(value: Any) -> str:
    if not isinstance(value, str):
        raise RecordError("timestamp must be a canonical UTC string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RecordError("timestamp must be a canonical UTC string") from exc
    if _record_timestamp(parsed) != value:
        raise RecordError("timestamp must be a canonical UTC string")
    return value


_MISSING = object()


@dataclass(frozen=True, slots=True)
class DecisionRecord:
    """A state-free, raw-free record of a completed decision by default."""

    record_id: str
    timestamp: str
    decision_name: str
    contract_hash: str
    provider: str
    model: str
    binding_hash: str
    policy_hash: str | None
    result: dict[str, Any] = field(repr=False)
    usage: dict[str, Any] = field(repr=False)
    request_id: str | None
    requested_model: str | None = None
    _state: Any = field(default=None, repr=False)
    _has_state: bool = field(default=False, repr=False)
    _raw_response: Any = field(default=None, repr=False)

    @classmethod
    def from_result(
        cls,
        decision: Decision,
        result: PrimitiveResult | BundleResult,
        provider: str | None = None,
        *,
        policy: Policy | NamedPolicy | Mapping[str, Any] | None = None,
        state: Any = _MISSING,
        record_id: str | None = None,
        timestamp: datetime | None = None,
        state_schema: Any = None,
        state_include: Sequence[str] | None = None,
        resolved: ResolvedDecision | None = None,
    ) -> DecisionRecord:
        """Create a record from a typed decision result without serializing raw data."""
        if not isinstance(
            decision,
            (NoulDecision, ChoiceDecision, ScoreDecision, BoxDecision, BundleDecision),
        ):
            raise TypeError("decision must be a decision declaration")
        if not isinstance(decision.name, str) or not decision.name.strip():
            raise RecordError("decision name must be a nonempty string")
        if not isinstance(result, (NoulResult, ChoiceResult, ScoreResult, BoxResult, BundleResult)):
            raise TypeError("result must be a supported decision result")
        if provider is not None and (not isinstance(provider, str) or not provider.strip()):
            raise RecordError("provider must be a nonempty string")
        if provider is not None and result.provider is not None and provider != result.provider:
            raise RecordError("provider does not match the result provider")
        provider_name = provider if provider is not None else result.provider
        if not isinstance(provider_name, str) or not provider_name.strip():
            raise RecordError("provider must be supplied or present on the result")
        model = result.model
        if not isinstance(model, str) or not model:
            raise RecordError("result model must be a nonempty string")
        if record_id is None:
            record_id = uuid.uuid4().hex
        if not isinstance(record_id, str) or not record_id.strip():
            raise RecordError("record_id must be a nonempty string")
        if resolved is not None and not isinstance(resolved, ResolvedDecision):
            raise TypeError("resolved must be a ResolvedDecision")
        if resolved is not None and resolved.name != decision.name:
            raise RecordError("resolved context targets a different decision")
        requested_model = result.requested_model
        if requested_model is None and resolved is not None:
            requested_model = resolved.model
        if requested_model is not None and (not isinstance(requested_model, str) or not requested_model.strip()):
            raise RecordError("requested_model must be a nonempty string or null")
        contract_identity = (
            resolved.contract_hash
            if resolved is not None
            else _contract_hash(decision, state_schema=state_schema, state_include=state_include)
        )
        binding_identity = resolved.binding_hash if resolved is not None else _binding_hash(provider_name, model)
        policy_identity = _policy_hash(policy) if policy is not None else None
        if resolved is not None and policy is None:
            policy_identity = resolved.policy_hash
        return cls(
            record_id=record_id,
            timestamp=_record_timestamp(timestamp),
            decision_name=decision.name,
            contract_hash=contract_identity,
            provider=provider_name,
            model=model,
            binding_hash=binding_identity,
            policy_hash=policy_identity,
            result=_result_payload(result),
            usage=dict(result.usage),
            request_id=result.request_id,
            requested_model=requested_model,
            _state=None if state is _MISSING else state,
            _has_state=state is not _MISSING,
            _raw_response=_raw_payload(result),
        )

    @classmethod
    def from_dict(cls, value: Any) -> DecisionRecord:
        """Parse one strict record object, independently of neighboring JSONL lines."""
        data = _record_object(value, "decision record")
        required_fields = {
            "format",
            "schema_version",
            "record_id",
            "timestamp",
            "decision",
            "execution",
            "result",
            "usage",
            "request_id",
        }
        allowed_fields = required_fields | {"state", "raw_response"}
        missing = sorted(required_fields - data.keys())
        unknown = sorted(data.keys() - allowed_fields)
        if missing or unknown:
            raise RecordError(f"record fields do not match schema; missing={missing}, unknown={unknown}")
        if data["format"] != _RECORD_FORMAT:
            raise RecordError("record format is not supported")
        if type(data["schema_version"]) is not int or data["schema_version"] != _RECORD_SCHEMA_VERSION:
            raise RecordError("record schema version is not supported")
        decision = _record_object(data["decision"], "decision")
        if set(decision) != {"name", "contract_hash"}:
            raise RecordError("decision must contain exactly name and contract_hash")
        execution = _record_object(data["execution"], "execution")
        required_execution_fields = {"provider", "model", "binding_hash", "policy_hash"}
        allowed_execution_fields = required_execution_fields | {"requested_model"}
        if not required_execution_fields.issubset(execution) or set(execution) - allowed_execution_fields:
            raise RecordError("execution must contain provider, model, binding_hash, and policy_hash")
        policy_hash = execution["policy_hash"]
        if policy_hash is not None:
            policy_hash = _record_string(policy_hash, "policy_hash")
        requested_model = execution.get("requested_model")
        if requested_model is not None:
            requested_model = _record_string(requested_model, "requested_model")
        request_id = data["request_id"]
        if request_id is not None:
            request_id = _sanitize(request_id)
            if not isinstance(request_id, str):
                raise RecordError("request_id must be a string or null")
        usage = _sanitize(dict(_record_object(data["usage"], "usage")))
        if not isinstance(usage, dict):
            raise RecordError("usage must be an object")
        state = _sanitize(data["state"]) if "state" in data else _MISSING
        raw_response = _sanitize(data["raw_response"]) if "raw_response" in data else None
        return cls(
            record_id=_record_string(data["record_id"], "record_id"),
            timestamp=_validate_timestamp(data["timestamp"]),
            decision_name=_record_string(decision["name"], "decision name"),
            contract_hash=_record_string(decision["contract_hash"], "contract_hash"),
            provider=_record_string(execution["provider"], "provider"),
            model=_record_string(execution["model"], "model"),
            binding_hash=_record_string(execution["binding_hash"], "binding_hash"),
            policy_hash=policy_hash,
            result=_record_result(data["result"]),
            usage=usage,
            request_id=request_id,
            requested_model=requested_model,
            _state=None if state is _MISSING else state,
            _has_state=state is not _MISSING,
            _raw_response=raw_response,
        )

    def to_dict(self, *, privacy: RecordPrivacy = _DEFAULT_RECORD_PRIVACY) -> dict[str, Any]:
        """Return the canonical record with explicit state/raw opt-ins and credential removal."""
        if not isinstance(privacy, RecordPrivacy):
            raise TypeError("privacy must be a RecordPrivacy value")
        execution = {
            "provider": self.provider,
            "model": self.model,
            "binding_hash": self.binding_hash,
            "policy_hash": self.policy_hash,
        }
        if self.requested_model is not None:
            execution["requested_model"] = self.requested_model
        record: dict[str, Any] = {
            "format": _RECORD_FORMAT,
            "schema_version": _RECORD_SCHEMA_VERSION,
            "record_id": self.record_id,
            "timestamp": self.timestamp,
            "decision": {"name": self.decision_name, "contract_hash": self.contract_hash},
            "execution": execution,
            "result": self.result,
            "usage": self.usage,
            "request_id": self.request_id,
        }
        if privacy.include_state and self._has_state:
            record["state"] = self._state
        if privacy.include_raw and self._raw_response is not None:
            record["raw_response"] = self._raw_response
        return _sanitize(record)

    def to_json(self, *, privacy: RecordPrivacy = _DEFAULT_RECORD_PRIVACY) -> str:
        """Serialize one compact, canonical JSON line."""
        return format_json(self.to_dict(privacy=privacy), indent=None)


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = {}
    for key, child in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key {key!r}")
        value[key] = child
    return value


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON value {value!r} is not supported")


def iter_records(path: str | Path) -> Iterator[DecisionRecord]:
    """Yield independently validated records from JSONL with file and line errors."""
    record_path = Path(path).expanduser()
    try:
        with record_path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(
                        line,
                        object_pairs_hook=_unique_json_object,
                        parse_constant=_reject_json_constant,
                    )
                    yield DecisionRecord.from_dict(value)
                except (json.JSONDecodeError, RecordError, TypeError, ValueError) as exc:
                    raise RecordError(f"{record_path}:{line_number}: invalid decision record: {exc}") from exc
    except (OSError, UnicodeError) as exc:
        raise RecordError(f"Could not read decision records from {record_path}") from exc


def load_records(path: str | Path) -> tuple[DecisionRecord, ...]:
    """Load every record from a JSONL file, preserving line order."""
    return tuple(iter_records(path))


def write_records(
    path: str | Path,
    records: Iterable[DecisionRecord],
    *,
    privacy: RecordPrivacy = _DEFAULT_RECORD_PRIVACY,
) -> int:
    """Atomically write compact JSONL records with owner-only permissions where supported."""
    if not isinstance(privacy, RecordPrivacy):
        raise TypeError("privacy must be a RecordPrivacy value")
    record_path = Path(path).expanduser()
    temporary_path = None
    temporary_fd = None
    try:
        record_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_fd, temporary_name = tempfile.mkstemp(
            prefix=f".{record_path.name}.", suffix=".tmp", dir=record_path.parent
        )
        temporary_path = Path(temporary_name)
        if os.name != "nt":
            os.chmod(temporary_path, 0o600)
        count = 0
        with os.fdopen(temporary_fd, "w", encoding="utf-8", newline="\n") as stream:
            temporary_fd = None
            for record in records:
                if not isinstance(record, DecisionRecord):
                    raise TypeError("records must contain DecisionRecord values")
                stream.write(record.to_json(privacy=privacy) + "\n")
                count += 1
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, record_path)
        temporary_path = None
        return count
    except OSError as exc:
        raise RecordError(f"Could not write decision records to {record_path}") from exc
    finally:
        if temporary_fd is not None:
            os.close(temporary_fd)
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def append_record(
    path: str | Path,
    record: DecisionRecord,
    *,
    privacy: RecordPrivacy = _DEFAULT_RECORD_PRIVACY,
) -> Path:
    """Append one complete, sanitized record without replacing the existing history."""
    if not isinstance(record, DecisionRecord):
        raise TypeError("record must be a DecisionRecord")
    if not isinstance(privacy, RecordPrivacy):
        raise TypeError("privacy must be a RecordPrivacy value")

    record_path = Path(path).expanduser()
    line = (record.to_json(privacy=privacy) + "\n").encode("utf-8")
    descriptor = None
    try:
        record_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(record_path, os.O_APPEND | os.O_CREAT | os.O_RDWR, 0o600)
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        prefix = b""
        if os.fstat(descriptor).st_size:
            os.lseek(descriptor, -1, os.SEEK_END)
            if os.read(descriptor, 1) != b"\n":
                prefix = b"\n"
        payload = prefix + line
        written = 0
        while written < len(payload):
            written += os.write(descriptor, payload[written:])
        os.fsync(descriptor)
        return record_path
    except OSError as exc:
        raise RecordError(f"Could not append decision record to {record_path}") from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)


@dataclass(frozen=True, slots=True)
class JSONLRecorder:
    """Append records to one JSONL file with explicit privacy settings."""

    path: str | Path
    privacy: RecordPrivacy = _DEFAULT_RECORD_PRIVACY

    def record(self, record: DecisionRecord) -> Path:
        """Append one record and return the log path."""
        return append_record(self.path, record, privacy=self.privacy)


def _replay_unit(value: Any, label: str, *, allow_none: bool = False) -> float | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise RecordError(f"{label} must be a finite number")
    number = float(value)
    if not 0 <= number <= 1:
        raise RecordError(f"{label} must be between 0 and 1")
    return number


def _replay_required_unit(value: Any, label: str) -> float:
    number = _replay_unit(value, label)
    if number is None:
        raise RecordError(f"{label} must be a finite number")
    return number


def _replay_finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RecordError(f"{label} must be a finite number")
    try:
        if not math.isfinite(value):
            raise RecordError(f"{label} must be a finite number")
    except OverflowError as exc:
        raise RecordError(f"{label} must be a finite number") from exc
    return float(value)


def _replay_probability_map(value: Any, label: str) -> dict[str, float]:
    probabilities = _record_object(value, label)
    return {key: _replay_required_unit(probability, f"{label}.{key}") for key, probability in probabilities.items()}


def _replay_score_map(value: Any, label: str, *, probabilities: bool) -> dict[int, Any]:
    values = _record_object(value, label)
    result = {}
    for key, item in values.items():
        if not re.fullmatch(r"-?(?:0|[1-9][0-9]*)", key):
            raise RecordError(f"{label} keys must be canonical integer strings")
        level = int(key)
        result[level] = _replay_required_unit(item, f"{label}.{key}") if probabilities else item
    return result


def _typed_result(record: DecisionRecord, payload: Any, *, allow_bundle: bool = True) -> PrimitiveResult | BundleResult:
    result = _record_result(payload, allow_bundle=allow_bundle)
    result_type = result["type"]
    common = {
        "model": record.model,
        "usage": dict(record.usage),
        "raw": {},
        "request_id": record.request_id,
        "provider": record.provider,
        "requested_model": record.requested_model,
    }
    if result_type == "noul":
        return NoulResult(value=_replay_required_unit(result["value"], "noul value"), **common)
    if result_type == "choice":
        value = result["value"]
        if not isinstance(value, str):
            raise RecordError("choice value must be a string")
        confidence = _replay_unit(result["confidence"], "choice confidence", allow_none=True)
        return ChoiceResult(
            value=value,
            confidence=confidence,
            probabilities=_replay_probability_map(result["probabilities"], "choice probabilities"),
            **common,
        )
    if result_type == "score":
        confidence = _replay_unit(result["confidence"], "score confidence", allow_none=True)
        return ScoreResult(
            value=_replay_finite_number(result["value"], "score value"),
            confidence=confidence,
            probabilities=_replay_score_map(result["probabilities"], "score probabilities", probabilities=True),
            legend=_replay_score_map(result["legend"], "score legend", probabilities=False),
            **common,
        )
    if result_type == "box":
        box = _record_object(result["value"], "box value")
        coordinates = ("top", "bottom", "left", "right")
        if set(box) != set(coordinates):
            raise RecordError("box value must contain top, bottom, left, and right")
        confidence = _replay_unit(result["confidence"], "box confidence", allow_none=True)
        return BoxResult(
            value={name: _replay_required_unit(box[name], f"box value.{name}") for name in coordinates},
            confidence=confidence,
            **common,
        )
    if result_type == "bundle":
        answers = _record_object(result["answers"], "bundle answers")
        return BundleResult(
            answers={name: _typed_result(record, answer, allow_bundle=False) for name, answer in answers.items()},
            **common,
        )
    raise RecordError(f"unsupported decision result type {result_type!r}")


ReplayOutcome: TypeAlias = GateOutcome | dict[str, GateOutcome]


@dataclass(frozen=True, slots=True)
class ReplayResult:
    """The local policy outcome recalculated from one validated record."""

    record_id: str
    decision_name: str
    policy_hash: str
    outcome: ReplayOutcome

    @property
    def passed(self) -> bool | dict[str, bool]:
        if isinstance(self.outcome, dict):
            return {name: outcome.passed for name, outcome in self.outcome.items()}
        return self.outcome.passed


def replay_record(record: DecisionRecord | Mapping[str, Any], policy: Policy | NamedPolicy) -> ReplayResult:
    """Validate and reapply a local policy to recorded values without provider execution."""
    if isinstance(record, DecisionRecord):
        validated = DecisionRecord.from_dict(record.to_dict())
    elif isinstance(record, Mapping):
        validated = DecisionRecord.from_dict(record)
    else:
        raise TypeError("record must be a DecisionRecord or record object")
    result = _typed_result(validated, validated.result)
    if isinstance(result, BundleResult):
        outcome: ReplayOutcome = {name: apply_policy(answer, policy) for name, answer in result.answers.items()}
    else:
        outcome = apply_policy(result, policy)
    return ReplayResult(
        record_id=validated.record_id,
        decision_name=validated.decision_name,
        policy_hash=_policy_hash(policy),
        outcome=outcome,
    )


def replay_records(path: str | Path, policy: Policy | NamedPolicy) -> tuple[ReplayResult, ...]:
    """Replay every validated JSONL record in file order without provider execution."""
    return tuple(replay_record(record, policy) for record in iter_records(path))


def _record_for_reevaluation(value: DecisionRecord | Mapping[str, Any]) -> DecisionRecord:
    if isinstance(value, DecisionRecord):
        data = value.to_dict(privacy=RecordPrivacy(include_state=True))
    elif isinstance(value, Mapping):
        data = value
    else:
        raise TypeError("record must be a DecisionRecord or record object")
    record = DecisionRecord.from_dict(data)
    if not record._has_state:
        raise RecordError("record does not contain state; state must be opted in when recorded")
    return record


def reevaluate_record(
    record: DecisionRecord | Mapping[str, Any],
    engine: DecisionEngine,
    *,
    config: str | Path | None = None,
    model: str | None = None,
    assets: Mapping[str, Any] | None = None,
    policy: Policy | NamedPolicy | None = None,
) -> DecisionRecord:
    """Explicitly execute a recorded named decision again using its recorded state."""
    validated = _record_for_reevaluation(record)
    if not isinstance(engine, DecisionEngine):
        raise TypeError("engine must be a synchronous DecisionEngine")
    loaded = load_config(config)
    if validated.decision_name not in loaded.decisions:
        raise RecordError(f"decision {validated.decision_name!r} is not present in the re-evaluation config")
    selected_model = validated.model if model is None else model
    try:
        resolved = resolve_named_decision(
            validated.decision_name,
            loaded_config=loaded,
            engine_provider=engine._engine_profile or engine._provider_name,
            model=selected_model,
            engine_model=engine._model_override,
        )
    except DecisionConfigError as exc:
        raise RecordError(f"could not resolve decision {validated.decision_name!r} for re-evaluation") from exc
    decision = resolved.decision
    if policy is None:
        policy = resolved.policy
    elif _policy_hash(policy) != resolved.policy_hash:
        resolved = replace(resolved, policy_name=None, policy=None, policy_hash=_policy_hash(policy))
    result = engine.decide(
        validated.decision_name,
        state=validated._state,
        config=loaded.path,
        provider=resolved.provider,
        model=resolved.model,
        assets=assets,
    )
    if engine._injected_provider:
        resolved = replace(resolved, binding_hash=_binding_hash(engine.provider, resolved.model))
    return DecisionRecord.from_result(
        decision,
        result,
        engine.provider.name,
        policy=policy,
        state=validated._state,
        resolved=resolved,
    )
