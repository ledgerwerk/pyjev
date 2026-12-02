"""JSONL evaluation datasets and their pre-execution validation."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from typesafe_sdk import Image

from ..decisions import (
    BoxDecision,
    BundleDecision,
    ChoiceDecision,
    Decision,
    DecisionConfigError,
    NoulDecision,
    ScoreDecision,
    load_decision,
)


class DatasetError(ValueError):
    """An evaluation dataset is malformed or incompatible with its decision."""


@dataclass(frozen=True, slots=True)
class DatasetAsset:
    path: str
    sha256: str
    runtime_value: Any = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class EvaluationCase:
    id: str
    state: Any
    expected: Any
    source_state: Any = field(repr=False, compare=False)
    metadata: dict[str, Any] | None = None
    tags: tuple[str, ...] | None = None
    tolerance: float | None = None
    min_iou: float | None = None
    asset_identities: dict[str, DatasetAsset] = field(default_factory=dict, repr=False, compare=False)

    def to_dict(self) -> dict[str, Any]:
        """Return the JSONL case without materialized asset objects."""
        record: dict[str, Any] = {"id": self.id, "state": self.source_state, "expected": self.expected}
        if self.metadata is not None:
            record["metadata"] = self.metadata
        if self.tags is not None:
            record["tags"] = list(self.tags)
        if self.tolerance is not None:
            record["tolerance"] = self.tolerance
        if self.min_iou is not None:
            record["min_iou"] = self.min_iou
        return record

    def identity_dict(self) -> dict[str, Any]:
        """Return a dataset identity representation with content-addressed assets."""
        record = self.to_dict()
        record["state"] = _identity_value(self.source_state, self.asset_identities)
        return record


@dataclass(frozen=True, slots=True)
class EvaluationDataset:
    decision_name: str
    source_path: Path
    cases: tuple[EvaluationCase, ...]

    def to_dict(self) -> dict[str, Any]:
        """Return the dataset content, excluding its local file path."""
        return {"cases": [case.to_dict() for case in self.cases]}

    def identity_dict(self) -> dict[str, Any]:
        """Return canonical dataset content with assets represented by path and digest."""
        return {"cases": [case.identity_dict() for case in self.cases]}


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"{value} is not valid JSON")


def _line_error(path: Path, line_number: int, message: str, case_id: str | None = None) -> DatasetError:
    case_label = f" case {case_id!r}" if case_id is not None else ""
    return DatasetError(f"{path}:{line_number}:{case_label} {message}")


def _expected_error(path: Path, line_number: int, case_id: str, message: str) -> DatasetError:
    return _line_error(path, line_number, message, case_id)


def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _validate_expected(expected: Any, decision: Decision, path: Path, line_number: int, case_id: str) -> None:
    if isinstance(decision, BundleDecision):
        if not isinstance(expected, dict) or not expected:
            raise _expected_error(path, line_number, case_id, "expected must be a nonempty object for a bundle")
        unknown = sorted(set(expected) - set(decision.questions))
        if unknown:
            raise _expected_error(path, line_number, case_id, f"expected contains unknown bundle answer {unknown[0]!r}")
        for name, child_expected in expected.items():
            _validate_expected(child_expected, decision.questions[name], path, line_number, case_id)
        return

    if isinstance(decision, ChoiceDecision):
        if not isinstance(expected, str) or expected not in decision.options:
            raise _expected_error(path, line_number, case_id, "expected must name one of the decision's Choice options")
        return

    if isinstance(decision, NoulDecision):
        if not isinstance(expected, bool):
            raise _expected_error(path, line_number, case_id, "expected must be a JSON boolean for a Noul decision")
        return

    if isinstance(decision, ScoreDecision):
        if not _is_number(expected) or not 0 <= expected <= len(decision.levels) - 1:
            raise _expected_error(
                path,
                line_number,
                case_id,
                f"expected must be a finite score between 0 and {len(decision.levels) - 1}",
            )
        return

    if isinstance(decision, BoxDecision):
        required = {"top", "bottom", "left", "right"}
        if not isinstance(expected, dict) or set(expected) != required:
            raise _expected_error(
                path, line_number, case_id, "expected must contain exactly top, bottom, left, and right"
            )
        if any(not _is_number(expected[key]) or not 0 <= expected[key] <= 1 for key in required):
            raise _expected_error(
                path, line_number, case_id, "expected box coordinates must be finite values between 0 and 1"
            )
        if expected["top"] >= expected["bottom"] or expected["left"] >= expected["right"]:
            raise _expected_error(path, line_number, case_id, "expected box coordinates must have positive area")
        return

    raise _expected_error(path, line_number, case_id, f"unsupported decision type {type(decision).__name__}")


def _validate_case_options(
    record: dict[str, Any],
    decision: Decision,
    path: Path,
    line_number: int,
    case_id: str,
) -> tuple[float | None, float | None]:
    tolerance = record.get("tolerance")
    if "tolerance" in record:
        if not isinstance(decision, ScoreDecision):
            raise _expected_error(path, line_number, case_id, "tolerance is only valid for a Score decision")
        if not _is_number(tolerance) or tolerance < 0:
            raise _expected_error(path, line_number, case_id, "tolerance must be a finite nonnegative number")
        tolerance = float(tolerance)

    min_iou = record.get("min_iou")
    if "min_iou" in record:
        if not isinstance(decision, BoxDecision):
            raise _expected_error(path, line_number, case_id, "min_iou is only valid for a Box decision")
        if not _is_number(min_iou) or not 0 <= min_iou <= 1:
            raise _expected_error(path, line_number, case_id, "min_iou must be a finite number between 0 and 1")
        min_iou = float(min_iou)
    return tolerance, min_iou


def _identity_value(value: Any, asset_identities: dict[str, DatasetAsset]) -> Any:
    if isinstance(value, dict):
        if set(value) == {"asset"} and isinstance(value["asset"], str):
            identity = asset_identities.get(value["asset"])
            if identity is not None:
                return {"asset": identity.path, "sha256": identity.sha256}
        return {key: _identity_value(child, asset_identities) for key, child in value.items()}
    if isinstance(value, list):
        return [_identity_value(child, asset_identities) for child in value]
    return value


def _asset_identity_path(asset_path: str, file_path: Path, dataset_dir: Path) -> str:
    reference = Path(asset_path)
    if reference.is_absolute():
        try:
            return file_path.resolve().relative_to(dataset_dir.resolve()).as_posix()
        except ValueError:
            return file_path.name
    return reference.as_posix()


def _materialize_assets(
    value: Any,
    dataset_dir: Path,
    path: Path,
    line_number: int,
    case_id: str,
    asset_identities: dict[str, DatasetAsset],
) -> Any:
    if isinstance(value, dict):
        if "asset" in value:
            asset_path = value["asset"]
            if set(value) != {"asset"} or not isinstance(asset_path, str) or not asset_path.strip():
                raise _expected_error(
                    path, line_number, case_id, "asset references must be objects with one nonempty path string"
                )
            file_path = Path(asset_path)
            if not file_path.is_absolute():
                file_path = dataset_dir / file_path
            try:
                image_data = file_path.read_bytes()
            except OSError as exc:
                raise _expected_error(
                    path, line_number, case_id, f"cannot read referenced asset {asset_path!r}"
                ) from exc
            if not image_data:
                raise _expected_error(path, line_number, case_id, f"referenced asset {asset_path!r} is empty")
            dataset_asset = DatasetAsset(
                path=_asset_identity_path(asset_path, file_path, dataset_dir),
                sha256=hashlib.sha256(image_data).hexdigest(),
                runtime_value=Image(image_data),
            )
            asset_identities[asset_path] = dataset_asset
            return dataset_asset.runtime_value
        return {
            key: _materialize_assets(child, dataset_dir, path, line_number, case_id, asset_identities)
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [
            _materialize_assets(child, dataset_dir, path, line_number, case_id, asset_identities) for child in value
        ]
    return value


def _parse_case(
    record: Any,
    decision: Decision,
    path: Path,
    line_number: int,
    dataset_dir: Path,
) -> EvaluationCase:
    if not isinstance(record, dict):
        raise _line_error(path, line_number, "record must be a JSON object")
    allowed = {"id", "state", "expected", "metadata", "tags", "tolerance", "min_iou"}
    unknown = sorted(set(record) - allowed)
    if unknown:
        raise _line_error(path, line_number, f"unknown field {unknown[0]!r}")
    for required in ("id", "state", "expected"):
        if required not in record:
            raise _line_error(path, line_number, f"missing required field {required!r}")

    case_id = record["id"]
    if not isinstance(case_id, str) or not case_id.strip():
        raise _line_error(path, line_number, "id must be a nonempty string")
    _validate_expected(record["expected"], decision, path, line_number, case_id)
    tolerance, min_iou = _validate_case_options(record, decision, path, line_number, case_id)

    metadata = record.get("metadata")
    if "metadata" in record and not isinstance(metadata, dict):
        raise _expected_error(path, line_number, case_id, "metadata must be a JSON object")
    tags = record.get("tags")
    if "tags" in record:
        if not isinstance(tags, list) or any(not isinstance(tag, str) or not tag.strip() for tag in tags):
            raise _expected_error(path, line_number, case_id, "tags must be an array of nonempty strings")
        tags = tuple(tags)

    source_state = record["state"]
    asset_identities: dict[str, DatasetAsset] = {}
    state = _materialize_assets(source_state, dataset_dir, path, line_number, case_id, asset_identities)
    return EvaluationCase(
        id=case_id,
        state=state,
        expected=record["expected"],
        source_state=source_state,
        metadata=metadata,
        tags=tags,
        tolerance=tolerance,
        min_iou=min_iou,
        asset_identities=asset_identities,
    )


def load_dataset(
    path: str | Path,
    decision: Decision | str,
    *,
    config: str | Path | None = None,
) -> EvaluationDataset:
    """Load and validate JSONL cases before any engine or provider is constructed."""
    dataset_path = Path(path).expanduser().resolve()
    if isinstance(decision, str):
        decision = load_decision(decision, config)
    if not isinstance(decision, (NoulDecision, ChoiceDecision, ScoreDecision, BoxDecision, BundleDecision)):
        raise DecisionConfigError(f"unsupported decision declaration {type(decision).__name__}")

    cases: list[EvaluationCase] = []
    identifiers: set[str] = set()
    try:
        with dataset_path.open(encoding="utf-8") as source:
            for line_number, line in enumerate(source, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line, parse_constant=_reject_json_constant)
                except ValueError as exc:
                    raise _line_error(dataset_path, line_number, "invalid JSONL record") from exc
                case = _parse_case(record, decision, dataset_path, line_number, dataset_path.parent)
                if case.id in identifiers:
                    raise _line_error(dataset_path, line_number, f"duplicate id {case.id!r}")
                identifiers.add(case.id)
                cases.append(case)
    except (OSError, UnicodeError) as exc:
        raise DatasetError(f"cannot read dataset {dataset_path}") from exc

    if not cases:
        raise DatasetError(f"dataset {dataset_path} contains no cases")
    return EvaluationDataset(decision_name=decision.name, source_path=dataset_path, cases=tuple(cases))
