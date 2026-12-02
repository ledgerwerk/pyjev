"""pyjev public API."""

from __future__ import annotations

from collections.abc import Mapping
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any

from typesafe_sdk import Asset, Content, ContentValue, Image

from .batch import BatchError, BatchRecord, BatchResult, BatchSummary, amap
from .client import AsyncJev, Jev
from .compile import CompiledDecision, compile_decision
from .content import Entry, JSONContent, JSONScalar, JSONValue
from .decisions import (
    BoxDecision,
    BundleDecision,
    ChoiceDecision,
    Decision,
    DecisionConfigNotFound,
    NoulDecision,
    ScoreDecision,
    find_config,
)
from .engine import AsyncDecisionEngine, DecisionEngine, _load_validated_named_decision
from .output import OutputPathError, format_json, format_jsonl, format_markdown, pluck, validate_pluck_path
from .pipeline import Accepted, GateEvidence, Rejected
from .policy import (
    ConfidencePolicy,
    Policy,
    ProbabilityPolicy,
    apply_policy,
    load_policy,
    policy_hash,
    policy_to_dict,
)
from .providers import (
    ProviderCapabilities,
    ProviderCapabilityError,
    ProviderConfigError,
    ProviderNotFoundError,
    ProviderProfile,
    available_provider_profiles,
    get_provider_profile,
    register_provider_profile,
    resolve_model,
    resolve_provider,
    validate_provider_request,
)
from .questions import BoxQuestion, ChoiceQuestion, NoulQuestion, ScoreQuestion
from .recording import (
    DecisionRecord,
    JSONLRecorder,
    RecordError,
    RecordPrivacy,
    ReplayResult,
    append_record,
    iter_records,
    load_records,
    reevaluate_record,
    replay_record,
    replay_records,
    write_records,
)
from .results import BoxCoordinates, BoxResult, BundleResult, ChoiceResult, NoulResult, ScoreResult

try:
    from ._version import __version__
except ImportError:  # source checkout without generated setuptools-scm output
    try:
        __version__ = package_version("pyjev")
    except PackageNotFoundError:
        __version__ = "0.0.0"


def _prevalidate_if_config_found(name: str, state: Any, config: str | Path | None) -> None:
    if config is None:
        try:
            config_path = find_config()
        except DecisionConfigNotFound:
            return
    else:
        config_path = Path(config).expanduser()
        if not config_path.is_file():
            return
    _load_validated_named_decision(name, state, config_path)


def decide(
    name: str,
    state: Any,
    *,
    config: str | Path | None = None,
    model: str | None = None,
    api_key: str | None = None,
    images: bool = False,
    assets: Mapping[str, Asset] | None = None,
) -> NoulResult | ChoiceResult | ScoreResult | BoxResult | BundleResult:
    """Evaluate a named decision using a short-lived convenience client."""
    _prevalidate_if_config_found(name, state, config)
    with Jev(api_key=api_key, model=model, images=images) as jev:
        return jev.decide(name, state=state, config=config, model=model, assets=assets)


__all__ = [
    "BoxCoordinates",
    "BoxDecision",
    "BoxResult",
    "BoxQuestion",
    "ChoiceQuestion",
    "NoulQuestion",
    "ScoreQuestion",
    "Content",
    "ContentValue",
    "Entry",
    "JSONContent",
    "JSONScalar",
    "JSONValue",
    "Accepted",
    "amap",
    "BatchError",
    "BatchRecord",
    "BatchResult",
    "BatchSummary",
    "GateEvidence",
    "Image",
    "Rejected",
    "ConfidencePolicy",
    "Policy",
    "ProbabilityPolicy",
    "apply_policy",
    "load_policy",
    "policy_hash",
    "policy_to_dict",
    "OutputPathError",
    "ProviderCapabilities",
    "ProviderCapabilityError",
    "DecisionEngine",
    "AsyncDecisionEngine",
    "ProviderConfigError",
    "ProviderNotFoundError",
    "ProviderProfile",
    "available_provider_profiles",
    "get_provider_profile",
    "register_provider_profile",
    "resolve_model",
    "resolve_provider",
    "validate_provider_request",
    "format_json",
    "format_jsonl",
    "format_markdown",
    "pluck",
    "validate_pluck_path",
    "BundleResult",
    "BundleDecision",
    "ChoiceDecision",
    "Decision",
    "DecisionRecord",
    "JSONLRecorder",
    "RecordError",
    "RecordPrivacy",
    "ReplayResult",
    "CompiledDecision",
    "AsyncJev",
    "ChoiceResult",
    "Jev",
    "NoulResult",
    "NoulDecision",
    "ScoreResult",
    "ScoreDecision",
    "compile_decision",
    "__version__",
    "decide",
    "append_record",
    "iter_records",
    "load_records",
    "reevaluate_record",
    "replay_record",
    "replay_records",
    "write_records",
]
