"""Command-line interface for pyjev."""

from __future__ import annotations

import asyncio
import json
import math
import os
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

import typer
from typesafe_sdk import (
    TypeSafeAPIConnectionError,
    TypeSafeAPIError,
    TypeSafeAPITimeoutError,
    TypeSafeAuthenticationError,
    TypeSafeError,
)

from . import __version__
from .client import Jev
from .compile import compile_decision
from .credentials import (
    CredentialError,
    credential_file_path,
    credential_source,
    delete_api_key,
    get_api_key,
    set_api_key,
    set_file_api_key,
)
from .decisions import (
    BoxDecision,
    BundleDecision,
    ChoiceDecision,
    Decision,
    DecisionConfigError,
    NoulDecision,
    ScoreDecision,
    decision_to_dict,
    load_config,
    load_decision,
    load_decisions,
)
from .engine import AsyncDecisionEngine, DecisionEngine
from .evaluation import (
    BaselineError,
    BenchmarkReport,
    BenchmarkRun,
    CalibrationResult,
    EvaluationBaseline,
    EvaluationDataset,
    EvaluationDiff,
    EvaluationDiffError,
    aevaluate_dataset,
    calibrate_confidence,
    calibrate_noul_probability,
    diff_baselines,
    load_baseline,
    load_dataset,
)
from .evaluation.dataset import DatasetError
from .evaluation.report import EvaluationReport
from .identity import canonical_hash, dataset_hash
from .output import OutputPathError, format_json, validate_pluck_path
from .output import pluck as pluck_value
from .policy import ConfidencePolicy, Policy, ProbabilityPolicy, load_policy
from .providers.capabilities import ProviderCapabilityError
from .providers.profiles import ProviderConfigError, ProviderProfile
from .providers.registry import available_provider_profiles, get_provider_profile, resolve_model
from .providers.system_one import AsyncSystemOneSDKAdapter
from .providers.typesafe import AsyncTypeSafeAdapter
from .results import BoxResult, BundleResult, ChoiceResult, NoulResult, ScoreResult
from .state import StateContractError, load_state_schema, project_state, validate_state

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_USAGE = 2
EXIT_CONFIDENCE = 3
EXIT_QUALITY = 4

T = TypeVar("T")
Result = BundleResult | NoulResult | ChoiceResult | ScoreResult | BoxResult

app = typer.Typer(
    no_args_is_help=True,
    help="Reusable, confidence-aware Jev decisions from the shell.",
)
auth_app = typer.Typer(no_args_is_help=True, help="Manage the TypeSafe API key.")
decision_app = typer.Typer(no_args_is_help=True, help="Inspect read-only named decisions.")
provider_app = typer.Typer(no_args_is_help=True, help="Inspect configured provider profiles and capabilities.")
app.add_typer(auth_app, name="auth")
app.add_typer(decision_app, name="decision")
app.add_typer(provider_app, name="provider")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the pyjev version and exit.",
    ),
) -> None:
    del version


@provider_app.command("list")
def provider_list(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    profiles = available_provider_profiles()
    if json_output:
        _print_json([profile.to_dict() for profile in profiles])
        return
    for profile in profiles:
        primitives = ",".join(sorted(profile.capabilities.primitives))
        features = [
            name for name, enabled in profile.capabilities.to_dict().items() if name != "primitives" and enabled is True
        ]
        typer.echo(f"{profile.name}\t{profile.adapter}\tprimitives={primitives}\tfeatures={','.join(features)}")


@provider_app.command("show")
def provider_show(
    name: str = typer.Argument(..., help="Provider profile name."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    try:
        profile = get_provider_profile(name)
    except ProviderConfigError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if json_output:
        _print_json(profile.to_dict())
        return
    typer.echo(f"name: {profile.name}")
    typer.echo(f"adapter: {profile.adapter}")
    typer.echo(f"base_url: {profile.base_url or ''}")
    typer.echo(f"credential_env: {profile.credential_env or ''}")
    typer.echo(f"default_model: {profile.default_model or ''}")
    for key, value in profile.capabilities.to_dict().items():
        typer.echo(f"capabilities.{key}: {value}")


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise typer.BadParameter(f"Could not read {path}: {exc}") from exc


def _state_value(state: str | None, state_file: Path | None, state_json: bool) -> Any:
    if state is not None and state_file is not None:
        raise typer.BadParameter("Use either --state or --state-file, not both.")

    if state_file is not None:
        text = _read_text(state_file)
    elif state is not None:
        text = state
    elif not sys.stdin.isatty():
        text = sys.stdin.read()
    else:
        raise typer.BadParameter("Provide --state, --state-file, or pipe state on stdin.")

    if not state_json:
        return text
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"State is not valid JSON: {exc}") from exc


def _validate_output_options(*, json_output: bool, value_only: bool, pluck: str | None = None) -> None:
    selected = sum((json_output, value_only, pluck is not None))
    if selected > 1:
        typer.echo(
            "Error: Use either --json or --value, or use --pluck instead; output modes are mutually exclusive.",
            err=True,
        )
        raise typer.Exit(code=EXIT_USAGE)
    if pluck is not None and not pluck.strip():
        raise typer.BadParameter("--pluck path must be nonempty.")
    if pluck is not None:
        try:
            validate_pluck_path(pluck)
        except OutputPathError as exc:
            raise typer.BadParameter(str(exc)) from exc


def _validate_min_confidence(value: float | None) -> None:
    if value is not None and not 0 <= value <= 1:
        raise typer.BadParameter("--min-confidence must be between 0 and 1.")


def _print_json(data: Any) -> None:
    typer.echo(format_json(data))


def _emit_plucked_value(data: Any, path: str) -> None:
    try:
        selected = pluck_value(data, path)
    except OutputPathError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(selected if isinstance(selected, str) else format_json(selected, indent=None))


def _emit_result(
    result: Result,
    *,
    json_output: bool,
    value_only: bool,
    pluck: str | None = None,
) -> None:
    _validate_output_options(json_output=json_output, value_only=value_only, pluck=pluck)
    if pluck is not None:
        _emit_plucked_value(result.to_dict(), pluck)
        return
    if json_output:
        _print_json(result.to_dict())
        return
    if isinstance(result, BundleResult):
        if value_only:
            raise typer.BadParameter("--value is not valid for bundle decisions.")
        for name, answer in result.answers.items():
            typer.echo(f"[{name}]")
            _emit_result(answer, json_output=False, value_only=False)
        return
    if value_only:
        typer.echo(result.value)
        return

    if isinstance(result, NoulResult):
        typer.echo(f"noul={result.value:.6f}")
    elif isinstance(result, ChoiceResult):
        typer.echo(f"choice={result.value} confidence={result.confidence:.6f}")
    else:
        typer.echo(f"score={result.value:.6f} confidence={result.confidence:.6f}")


def _gate_failed(confidence: float, minimum: float | None) -> bool:
    return minimum is not None and confidence < minimum


def _emit_gate_failure(
    result: ChoiceResult | ScoreResult,
    *,
    minimum: float,
    json_output: bool,
    pluck: str | None = None,
) -> None:
    if pluck is not None:
        typer.echo("Error: --pluck is unavailable because the confidence gate failed.", err=True)
        raise typer.Exit(code=EXIT_CONFIDENCE)
    if json_output:
        _print_json(
            {
                "gate": {
                    "passed": False,
                    "minimum_confidence": minimum,
                    "confidence": result.confidence,
                },
                "result": result.to_dict(),
            }
        )
    else:
        typer.echo(
            f"Confidence {result.confidence:.2f} is below required {minimum:.2f}.",
            err=True,
        )
    raise typer.Exit(code=EXIT_CONFIDENCE)


def _emit_gated_result(
    result: Result,
    *,
    json_output: bool,
    value_only: bool,
    minimum: float | None,
    pluck: str | None = None,
) -> None:
    if isinstance(result, NoulResult):
        _emit_result(result, json_output=json_output, value_only=value_only, pluck=pluck)
        return
    if isinstance(result, BundleResult):
        _emit_result(result, json_output=json_output, value_only=value_only, pluck=pluck)
        return
    if minimum is not None and _gate_failed(result.confidence, minimum):
        _emit_gate_failure(result, minimum=minimum, json_output=json_output, pluck=pluck)
    _emit_result(result, json_output=json_output, value_only=value_only, pluck=pluck)


def _parse_options(options: list[str]) -> dict[str, str | None]:
    parsed: dict[str, str | None] = {}
    for item in options:
        label, separator, description = item.partition("=")
        label = label.strip()
        if not label:
            raise typer.BadParameter("Choice labels cannot be empty.")
        if label in parsed:
            raise typer.BadParameter(f"Duplicate choice label: {label}")
        parsed[label] = description if separator else None
    if len(parsed) < 2:
        raise typer.BadParameter("Provide at least two --option values.")
    if len(parsed) > 255:
        raise typer.BadParameter("Provide no more than 255 --option values.")
    return parsed


def _parse_decision_error(exc: DecisionConfigError) -> typer.BadParameter:
    return typer.BadParameter(str(exc))


def _run_api(
    action: Callable[[Any], T],
    *,
    model: str | None = None,
    provider: str | None = None,
) -> T:
    selected_provider = provider or "typesafe"
    try:
        if provider is None:
            with Jev(model=model) as jev:
                return action(jev)
        with DecisionEngine(provider=provider, model=model) as engine:
            return action(engine)
    except (ProviderConfigError, ProviderCapabilityError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    except TypeSafeAuthenticationError as exc:
        if selected_provider == "typesafe":
            typer.echo(
                "Error: TypeSafe authentication failed.\nSet TYPESAFE_API_KEY or run `pyjev auth set`.",
                err=True,
            )
        else:
            profile = get_provider_profile(selected_provider)
            credential_hint = f" Set {profile.credential_env}." if profile.credential_env else ""
            typer.echo(
                f"Error: Authentication failed for provider {selected_provider!r}.{credential_hint}",
                err=True,
            )
        raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
    except (TypeSafeAPITimeoutError, TypeSafeAPIConnectionError) as exc:
        message = (
            f"Could not reach TypeSafe: {exc}"
            if selected_provider == "typesafe"
            else f"Could not reach provider {selected_provider!r}."
        )
        typer.echo(f"Error: {message}", err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
    except TypeSafeAPIError as exc:
        message = (
            f"TypeSafe API request failed: {exc}"
            if selected_provider == "typesafe"
            else f"Provider {selected_provider!r} request failed."
        )
        typer.echo(f"Error: {message}", err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
    except TypeSafeError as exc:
        message = str(exc)
        if selected_provider == "typesafe" and "No API key" in message:
            message = "TypeSafe authentication failed. Set TYPESAFE_API_KEY or run `pyjev auth set`."
        elif selected_provider != "typesafe":
            message = f"Provider {selected_provider!r} request failed."
        typer.echo(f"Error: {message}", err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
    except CredentialError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc


def _run_noul(
    question: str,
    state: str | None,
    state_file: Path | None,
    state_json: bool,
    true: str | None,
    false: str | None,
    model: str | None,
    provider: str | None,
    json_output: bool,
    value_only: bool,
    pluck: str | None,
) -> None:
    _validate_output_options(json_output=json_output, value_only=value_only, pluck=pluck)
    value = _state_value(state, state_file, state_json)
    result = _run_api(
        lambda jev: jev.noul(question, state=value, true=true, false=false),
        model=model,
        provider=provider,
    )
    _emit_result(result, json_output=json_output, value_only=value_only, pluck=pluck)


@app.command("ask")
def ask(
    question: str = typer.Argument(..., help="Yes/no question or statement."),
    state: str | None = typer.Option(None, "--state", "-s", help="State text."),
    state_file: Path | None = typer.Option(None, "--state-file", help="Read state from a file."),
    state_json: bool = typer.Option(False, "--state-json", help="Decode the state as JSON."),
    true: str | None = typer.Option(None, "--true", help="Description of the yes/true outcome."),
    false: str | None = typer.Option(None, "--false", help="Description of the no/false outcome."),
    model: str | None = typer.Option(None, "--model", help="Override the selected provider model."),
    provider: str | None = typer.Option(None, "--provider", help="Select a provider profile."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON."),
    value_only: bool = typer.Option(False, "--value", help="Emit only the numeric Noul value."),
    pluck: str | None = typer.Option(None, "--pluck", help="Select a dotted key/index path from the result."),
) -> None:
    _run_noul(
        question,
        state,
        state_file,
        state_json,
        true,
        false,
        model,
        provider,
        json_output,
        value_only,
        pluck,
    )


@app.command("noul")
def noul(
    question: str = typer.Argument(..., help="Yes/no question or statement."),
    state: str | None = typer.Option(None, "--state", "-s", help="State text."),
    state_file: Path | None = typer.Option(None, "--state-file", help="Read state from a file."),
    state_json: bool = typer.Option(False, "--state-json", help="Decode the state as JSON."),
    true: str | None = typer.Option(None, "--true", help="Description of the yes/true outcome."),
    false: str | None = typer.Option(None, "--false", help="Description of the no/false outcome."),
    model: str | None = typer.Option(None, "--model", help="Override the selected provider model."),
    provider: str | None = typer.Option(None, "--provider", help="Select a provider profile."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON."),
    value_only: bool = typer.Option(False, "--value", help="Emit only the numeric Noul value."),
    pluck: str | None = typer.Option(None, "--pluck", help="Select a dotted key/index path from the result."),
) -> None:
    _run_noul(
        question,
        state,
        state_file,
        state_json,
        true,
        false,
        model,
        provider,
        json_output,
        value_only,
        pluck,
    )


@app.command("choice")
def choice(
    question: str = typer.Argument(..., help="Question to decide."),
    option: list[str] = typer.Option(
        ...,
        "--option",
        "-o",
        help="Choice as LABEL or LABEL=DESCRIPTION. Repeat for each option.",
    ),
    state: str | None = typer.Option(None, "--state", "-s", help="State text."),
    state_file: Path | None = typer.Option(None, "--state-file", help="Read state from a file."),
    state_json: bool = typer.Option(False, "--state-json", help="Decode the state as JSON."),
    model: str | None = typer.Option(None, "--model", help="Override the TypeSafe model."),
    provider: str | None = typer.Option(None, "--provider", help="Select a provider profile."),
    min_confidence: float | None = typer.Option(None, "--min-confidence", help="Exit 3 below this confidence."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON."),
    value_only: bool = typer.Option(False, "--value", help="Emit only the selected label."),
    pluck: str | None = typer.Option(None, "--pluck", help="Select a dotted key/index path from the result."),
) -> None:
    _validate_output_options(json_output=json_output, value_only=value_only, pluck=pluck)
    _validate_min_confidence(min_confidence)
    value = _state_value(state, state_file, state_json)
    choices = _parse_options(option)
    result = _run_api(lambda jev: jev.choice(question, state=value, choices=choices), model=model, provider=provider)
    _emit_gated_result(
        result,
        json_output=json_output,
        value_only=value_only,
        pluck=pluck,
        minimum=min_confidence,
    )


@app.command("score")
def score(
    question: str = typer.Argument(..., help="Question to score."),
    level: list[str] = typer.Option(
        ...,
        "--level",
        "-l",
        help="Ordered score-level description. Repeat from score 0 upward.",
    ),
    state: str | None = typer.Option(None, "--state", "-s", help="State text."),
    state_file: Path | None = typer.Option(None, "--state-file", help="Read state from a file."),
    state_json: bool = typer.Option(False, "--state-json", help="Decode the state as JSON."),
    model: str | None = typer.Option(None, "--model", help="Override the TypeSafe model."),
    provider: str | None = typer.Option(None, "--provider", help="Select a provider profile."),
    min_confidence: float | None = typer.Option(None, "--min-confidence", help="Exit 3 below this confidence."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON."),
    value_only: bool = typer.Option(False, "--value", help="Emit only the expected score."),
    pluck: str | None = typer.Option(None, "--pluck", help="Select a dotted key/index path from the result."),
) -> None:
    _validate_output_options(json_output=json_output, value_only=value_only, pluck=pluck)
    _validate_min_confidence(min_confidence)
    if not 2 <= len(level) <= 10:
        raise typer.BadParameter("Provide between 2 and 10 --level values.")
    value = _state_value(state, state_file, state_json)
    result = _run_api(lambda jev: jev.score(question, state=value, levels=level), model=model, provider=provider)
    _emit_gated_result(
        result,
        json_output=json_output,
        value_only=value_only,
        pluck=pluck,
        minimum=min_confidence,
    )


def _named_decision_result(
    name: str,
    *,
    state: Any,
    config: str | None,
    model: str | None,
    provider: str | None,
) -> Result:
    selected_provider = provider
    if selected_provider is None:
        try:
            loaded = load_config(config)
        except DecisionConfigError as exc:
            raise _parse_decision_error(exc) from exc
        binding = loaded.execution_bindings.get(name)
        selected_provider = (binding.provider if binding is not None else None) or loaded.default_provider
    return _run_api(
        lambda jev: jev.decide(name, state=state, config=config, model=model),
        model=model,
        provider=selected_provider,
    )


@app.command("decide")
def decide(
    name: str = typer.Argument(..., help="Name declared in .pyjev.toml."),
    state: str | None = typer.Option(None, "--state", "-s", help="State text."),
    state_file: Path | None = typer.Option(None, "--state-file", help="Read state from a file."),
    state_json: bool = typer.Option(False, "--state-json", help="Decode the state as JSON."),
    model: str | None = typer.Option(None, "--model", help="Override the decision's model."),
    provider: str | None = typer.Option(None, "--provider", help="Override the configured provider."),
    config: Path | None = typer.Option(None, "--config", help="Path to a .pyjev.toml file."),
    min_confidence: float | None = typer.Option(None, "--min-confidence", help="Exit 3 below this confidence."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON."),
    value_only: bool = typer.Option(False, "--value", help="Emit only the selected value."),
    pluck: str | None = typer.Option(None, "--pluck", help="Select a dotted key/index path from the result."),
) -> None:
    _validate_output_options(json_output=json_output, value_only=value_only, pluck=pluck)
    _validate_min_confidence(min_confidence)
    try:
        declaration = load_decision(name, config)
    except DecisionConfigError as exc:
        raise _parse_decision_error(exc) from exc
    if isinstance(declaration, BoxDecision) or (
        isinstance(declaration, BundleDecision)
        and any(isinstance(child, BoxDecision) for child in declaration.questions.values())
    ):
        raise typer.BadParameter(
            "Box decisions require image input and the experimental image opt-in.\n"
            "Execute this decision through the Python API with Jev(images=True)."
        )
    if isinstance(declaration, (NoulDecision, BundleDecision)) and min_confidence is not None:
        if isinstance(declaration, BundleDecision):
            raise typer.BadParameter("--min-confidence is not valid for bundle decisions.")
        raise typer.BadParameter("--min-confidence is only valid for named Choice and Score decisions.")
    if isinstance(declaration, BundleDecision) and value_only:
        raise typer.BadParameter("--value is not valid for bundle decisions.")
    value = _state_value(state, state_file, state_json)
    result = _named_decision_result(
        name, state=value, config=str(config) if config else None, model=model, provider=provider
    )
    _emit_gated_result(
        result,
        json_output=json_output,
        value_only=value_only,
        pluck=pluck,
        minimum=min_confidence,
    )


class CredentialStorage(StrEnum):
    auto = "auto"
    keyring = "keyring"
    file = "file"


def _auth_provider_profile(provider: str) -> ProviderProfile:
    try:
        return get_provider_profile(provider)
    except ProviderConfigError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _auth_provider_label(provider: str) -> str:
    return "TypeSafe" if provider == "typesafe" else provider.capitalize()


def _auth_credential_source(provider: str, profile: ProviderProfile) -> str:
    if provider == "typesafe":
        return credential_source()
    return credential_source(provider, env_name=profile.credential_env)


def _auth_credential_file_path(provider: str) -> Path:
    return credential_file_path() if provider == "typesafe" else credential_file_path(provider)


def _auth_set_file_key(api_key: str, provider: str) -> Path:
    if provider == "typesafe":
        return set_file_api_key(api_key)
    return set_file_api_key(api_key, provider=provider)


def _auth_set_keyring_key(api_key: str, provider: str) -> None:
    if provider == "typesafe":
        set_api_key(api_key)
    else:
        set_api_key(api_key, provider=provider)


def _auth_delete_key(provider: str) -> bool:
    return delete_api_key() if provider == "typesafe" else delete_api_key(provider)


def _auth_test_failure(
    source: str,
    exc: Exception,
    *,
    provider: str,
    json_output: bool,
) -> None:
    """Emit a secret-free authentication-test failure and exit."""
    is_typesafe = provider == "typesafe"
    if isinstance(exc, (CredentialError, ProviderConfigError)):
        status = "local_error"
        message = (
            "Could not resolve the configured credential."
            if is_typesafe
            else f"Could not resolve the credential for provider {provider!r}."
        )
    elif isinstance(exc, TypeSafeAuthenticationError):
        status = "rejected"
        message = (
            "TypeSafe authentication failed." if is_typesafe else f"Authentication failed for provider {provider!r}."
        )
    elif isinstance(exc, TypeSafeAPITimeoutError):
        status = "unavailable"
        message = "The TypeSafe request timed out." if is_typesafe else f"The {provider} request timed out."
    elif isinstance(exc, TypeSafeAPIConnectionError):
        status = "unavailable"
        message = "Could not reach TypeSafe." if is_typesafe else f"Could not reach provider {provider!r}."
    elif isinstance(exc, TypeSafeAPIError):
        status = "api_error"
        message = (
            "The TypeSafe API rejected the authentication test."
            if is_typesafe
            else f"Provider {provider!r} rejected the authentication test."
        )
    elif isinstance(exc, TypeSafeError):
        status = "error"
        message = (
            "The TypeSafe authentication test failed."
            if is_typesafe
            else f"Provider {provider!r} authentication test failed."
        )
    else:
        status = "error"
        message = (
            "The authentication test failed unexpectedly."
            if is_typesafe
            else f"The authentication test for provider {provider!r} failed unexpectedly."
        )
    payload = {"ok": False, "credential_source": source, "status": status, "error": message}
    if not is_typesafe:
        payload["provider"] = provider
    if json_output:
        _print_json(payload)
    else:
        if not is_typesafe:
            typer.echo(f"provider: {provider}", err=True)
        typer.echo(f"credential: {source}", err=True)
        typer.echo(f"status: {status}", err=True)
        typer.echo(f"error: {message}", err=True)
    raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc


@auth_app.command("test")
def auth_test(
    json_output: bool = typer.Option(False, "--json", help="Emit JSON."),
    provider: str = typer.Option("typesafe", "--provider", help="Provider profile to test."),
    model: str | None = typer.Option(None, "--model", help="Model to use for the minimal authentication request."),
) -> None:
    """Verify the selected provider credential with one minimal SDK request."""
    profile = _auth_provider_profile(provider)
    if provider != "typesafe" and model is None and profile.default_model is None:
        raise typer.BadParameter(f"Provider {provider!r} requires --model for authentication test.")
    try:
        source = _auth_credential_source(provider, profile)
    except CredentialError as exc:
        _auth_test_failure("unknown", exc, provider=provider, json_output=json_output)
    if source == "missing":
        _auth_test_failure(
            source,
            CredentialError("No provider API key found."),
            provider=provider,
            json_output=json_output,
        )
    try:
        if provider == "typesafe":
            jev = Jev(model=model) if model is not None else Jev()
            with jev:
                result = jev.auth_test()
        else:
            with DecisionEngine(provider=provider, model=model) as engine:
                result = engine.noul("Is this an authentication test?", state="authentication test")
    except (
        CredentialError,
        ProviderConfigError,
        TypeSafeAuthenticationError,
        TypeSafeAPITimeoutError,
        TypeSafeAPIConnectionError,
        TypeSafeAPIError,
        TypeSafeError,
    ) as exc:
        _auth_test_failure(source, exc, provider=provider, json_output=json_output)
    payload = {"ok": True, "credential_source": source, "model": result.model}
    if provider != "typesafe":
        payload["provider"] = provider
    if json_output:
        _print_json(payload)
    else:
        if provider != "typesafe":
            typer.echo(f"provider: {provider}")
        typer.echo(f"credential: {source}")
        typer.echo("status: valid")
        typer.echo(f"model: {result.model}")


def _file_warning(path: Path) -> None:
    typer.echo(
        f"Warning: {path} stores the API key as plaintext readable by your user account.",
        err=True,
    )


def _auth_storage_hint(profile: ProviderProfile) -> str:
    environment = (
        f"Set {profile.credential_env}"
        if profile.credential_env
        else f"Configure provider {profile.name!r} credentials"
    )
    return environment


@auth_app.command("set")
def auth_set(
    api_key: str | None = typer.Option(
        None,
        "--api-key",
        help="API key (unsafe: may leak through shell history/process listings). Omit to enter it interactively.",
    ),
    storage: CredentialStorage = typer.Option(
        CredentialStorage.auto,
        "--storage",
        help="Credential storage: auto, keyring, or file.",
    ),
    provider: str = typer.Option("typesafe", "--provider", help="Provider profile for this credential."),
) -> None:
    profile = _auth_provider_profile(provider)
    label = _auth_provider_label(provider)
    interactive_key = api_key is None
    if api_key is None:
        api_key = typer.prompt(f"{label} API key", hide_input=True)

    if storage == CredentialStorage.file:
        path = _auth_credential_file_path(provider)
        _file_warning(path)
        try:
            _auth_set_file_key(api_key, provider)
        except CredentialError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
        typer.echo(f"Stored {label} API key in {path}.")
        return

    try:
        _auth_set_keyring_key(api_key, provider)
    except CredentialError as exc:
        typer.echo(str(exc), err=True)
        if storage == CredentialStorage.keyring:
            raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
        if not interactive_key:
            typer.echo(
                f"{_auth_storage_hint(profile)} or use --storage file to store the key in a user-level plaintext file.",
                err=True,
            )
            raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc

        path = _auth_credential_file_path(provider)
        _file_warning(path)
        if not typer.confirm("Store the API key there?", default=False):
            typer.echo(
                f"API key was not stored. {_auth_storage_hint(profile)} or configure an OS keyring.",
                err=True,
            )
            raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
        try:
            _auth_set_file_key(api_key, provider)
        except CredentialError as file_exc:
            typer.echo(str(file_exc), err=True)
            raise typer.Exit(code=EXIT_RUNTIME_ERROR) from file_exc
        typer.echo(f"Stored {label} API key in {path}.")
        return
    typer.echo(f"Stored {label} API key in the OS keyring.")


@auth_app.command("status")
def auth_status(
    provider: str = typer.Option("typesafe", "--provider", help="Provider profile to inspect."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    profile = _auth_provider_profile(provider)
    label = _auth_provider_label(provider)
    try:
        source = _auth_credential_source(provider, profile)
    except CredentialError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
    payload = {"credential_source": source, "ok": source != "missing"}
    if provider != "typesafe":
        payload["provider"] = provider
    if json_output:
        _print_json(payload)
    elif source == "environment":
        prefix = "" if provider == "typesafe" else f"{label} "
        typer.echo(f"{prefix}API key available from {profile.credential_env}.")
    elif source == "keyring":
        prefix = "" if provider == "typesafe" else f"{label} "
        typer.echo(f"{prefix}API key stored in the OS keyring.")
    elif source == "file":
        prefix = "" if provider == "typesafe" else f"{label} "
        typer.echo(f"{prefix}API key stored in {_auth_credential_file_path(provider)} (plaintext file).")
    else:
        prefix = "" if provider == "typesafe" else f"{label} "
        typer.echo(f"No {prefix}API key found.")
    if source == "missing":
        raise typer.Exit(code=EXIT_RUNTIME_ERROR)


@auth_app.command("delete")
def auth_delete(
    provider: str = typer.Option("typesafe", "--provider", help="Provider profile credential to delete."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    profile = _auth_provider_profile(provider)
    try:
        removed = _auth_delete_key(provider)
    except CredentialError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
    environment_active = profile.credential_env is not None and os.getenv(profile.credential_env) is not None
    payload = {"removed": removed, "environment_credential_active": environment_active}
    if provider != "typesafe":
        payload["provider"] = provider
    if json_output:
        _print_json(payload)
    else:
        typer.echo("Deleted stored API key." if removed else "No stored API key found.")
        if environment_active:
            typer.echo(f"{profile.credential_env} is still set and remains the active credential.")


@decision_app.command("list")
def decision_list(
    config: Path | None = typer.Option(None, "--config", help="Path to a .pyjev.toml file."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON."),
) -> None:
    try:
        decisions = load_decisions(config)
    except DecisionConfigError as exc:
        raise _parse_decision_error(exc) from exc
    if json_output:
        _print_json([decision_to_dict(decision) for decision in decisions.values()])
        return
    for decision in decisions.values():
        typer.echo(f"{decision.name}\t{type(decision).__name__.removesuffix('Decision').lower()}")


@decision_app.command("show")
def decision_show(
    name: str = typer.Argument(..., help="Decision name."),
    config: Path | None = typer.Option(None, "--config", help="Path to a .pyjev.toml file."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON."),
) -> None:
    try:
        decision = load_decision(name, config)
    except DecisionConfigError as exc:
        raise _parse_decision_error(exc) from exc
    if json_output:
        _print_json(decision_to_dict(decision))
    else:
        typer.echo(f"name={decision.name}")
        typer.echo(f"type={type(decision).__name__.removesuffix('Decision').lower()}")
        if isinstance(decision, BundleDecision):
            typer.echo(f"questions={','.join(decision.questions)}")
        else:
            if isinstance(decision.question, str):
                typer.echo(f"question={decision.question}")
            else:
                typer.echo("question=" + format_json(decision.question, indent=None))


@decision_app.command("validate")
def decision_validate(
    config: Path | None = typer.Option(None, "--config", help="Path to a .pyjev.toml file."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON."),
) -> None:
    try:
        loaded = load_config(config)
    except DecisionConfigError as exc:
        raise _parse_decision_error(exc) from exc
    if json_output:
        _print_json(
            {
                "config": str(loaded.path),
                "schema": loaded.schema,
                "decisions": [decision_to_dict(decision) for decision in loaded.decisions.values()],
            }
        )
        return
    typer.echo(f"Valid {loaded.path}: schema {loaded.schema}; {len(loaded.decisions)} decisions")


@decision_app.command("compile")
def decision_compile(
    name: str = typer.Argument(..., help="Name declared in .pyjev.toml."),
    state: str | None = typer.Option(None, "--state", "-s", help="State text."),
    state_file: Path | None = typer.Option(None, "--state-file", help="Read state from a file."),
    state_json: bool = typer.Option(False, "--state-json", help="Decode the state as JSON."),
    model: str | None = typer.Option(None, "--model", help="Override the decision's model."),
    config: Path | None = typer.Option(None, "--config", help="Path to a .pyjev.toml file."),
) -> None:
    value = _state_value(state, state_file, state_json)
    try:
        compiled = compile_decision(name, state=value, config=config, model=model)
    except DecisionConfigError as exc:
        raise _parse_decision_error(exc) from exc
    _print_json(compiled.to_dict())


def _select_evaluation_cases(
    dataset: EvaluationDataset,
    *,
    tags: list[str] | None,
    case_ids: list[str] | None,
) -> EvaluationDataset:
    selected_tags = tuple(dict.fromkeys(tags or ()))
    if any(not tag.strip() for tag in selected_tags):
        raise typer.BadParameter("--tag values must be nonempty.")
    requested_ids = tuple(case_ids or ())
    if any(not case_id.strip() for case_id in requested_ids):
        raise typer.BadParameter("--case values must be nonempty.")
    if len(set(requested_ids)) != len(requested_ids):
        raise typer.BadParameter("--case IDs must be unique.")
    known_ids = {case.id for case in dataset.cases}
    missing_ids = sorted(set(requested_ids) - known_ids)
    if missing_ids:
        raise typer.BadParameter(f"Unknown case ID: {missing_ids[0]!r}.")

    selected_id_set = set(requested_ids)
    cases = tuple(
        case
        for case in dataset.cases
        if (not selected_id_set or case.id in selected_id_set)
        and all(case.tags is not None and tag in case.tags for tag in selected_tags)
    )
    if not cases:
        raise typer.BadParameter("No evaluation cases match the requested filters.")
    return replace(dataset, cases=cases)


def _prepare_evaluation_states(
    decision: Decision,
    dataset: EvaluationDataset,
    loaded: Any,
) -> EvaluationDataset:
    contract = loaded.state_contracts.get(decision.name)
    if contract is None:
        return dataset
    schema = load_state_schema(contract, loaded.path, decision.name)
    cases = []
    for case in dataset.cases:
        validate_state(case.source_state, schema, loaded.path, decision.name)
        state = project_state(case.state, contract.state_include, loaded.path, decision.name)
        cases.append(replace(case, state=state))
    return replace(dataset, cases=tuple(cases))


def _validate_evaluation_policy(decision: Decision, policy: Policy | None) -> None:
    if policy is None:
        return
    if isinstance(policy, ConfidencePolicy):
        policy_kind = "confidence"
    elif isinstance(policy, ProbabilityPolicy):
        policy_kind = "probability"
    else:
        raise typer.BadParameter("Unsupported evaluation policy.")
    questions = decision.questions.values() if isinstance(decision, BundleDecision) else (decision,)
    for question in questions:
        question_kind = "probability" if isinstance(question, NoulDecision) else "confidence"
        if policy_kind != question_kind:
            raise typer.BadParameter(f"The selected policy is not compatible with {type(question).__name__}.")


def _resolve_evaluation_profile(loaded: Any, name: str, explicit_provider: str | None) -> ProviderProfile:
    binding = loaded.execution_bindings.get(name)
    provider_name = (
        explicit_provider
        or (binding.provider if binding is not None else None)
        or loaded.default_provider
        or "typesafe"
    )
    profile = loaded.providers.get(provider_name)
    return profile if profile is not None else get_provider_profile(provider_name)


def _validate_quality_metrics(
    decision: Decision,
    dataset: EvaluationDataset,
    *,
    min_accuracy: float | None,
    max_error_rate: float | None,
) -> None:
    if min_accuracy is None and max_error_rate is None:
        return
    if isinstance(decision, BundleDecision):
        questions = (
            (name, question)
            for name, question in decision.questions.items()
            if any(name in case.expected for case in dataset.cases)
        )
    else:
        questions = ((decision.name, decision),)
    for name, question in questions:
        if isinstance(question, BoxDecision) and (
            isinstance(decision, BundleDecision) or not any(case.min_iou is not None for case in dataset.cases)
        ):
            raise typer.BadParameter(
                f"Accuracy and error-rate assertions for Box decision {name!r} require dataset min_iou thresholds."
            )


def _metric_rate(decision: Decision, metrics: dict[str, Any]) -> tuple[str, float | None]:
    if isinstance(decision, (ChoiceDecision, NoulDecision)):
        return "accuracy", metrics.get("accuracy")
    if isinstance(decision, ScoreDecision):
        return "within_tolerance_rate", metrics.get("within_tolerance_rate")
    if isinstance(decision, BoxDecision):
        return "fraction_above_min_iou", metrics.get("fraction_above_min_iou")
    raise TypeError(f"unsupported decision type {type(decision).__name__}")


def _quality_rates(report: EvaluationReport, decision: Decision) -> list[tuple[str, float | None]]:
    if not isinstance(decision, BundleDecision):
        metric_name, value = _metric_rate(decision, report.metrics)
        return [(metric_name, value)]
    rates = []
    for name, question in decision.questions.items():
        metrics = report.metrics[name]
        if metrics.get("case_count", 0) == 0:
            continue
        metric_name, value = _metric_rate(question, metrics)
        rates.append((f"{name} {metric_name}", value))
    return rates


def _quality_failures(
    report: EvaluationReport,
    decision: Decision,
    *,
    min_accuracy: float | None,
    max_error_rate: float | None,
    max_failed_cases: int | None,
) -> list[str]:
    failures = []
    for label, rate in _quality_rates(report, decision):
        if min_accuracy is not None and (rate is None or rate < min_accuracy):
            value = "unavailable" if rate is None else f"{rate:.3f}"
            failures.append(f"{label} {value} is below required {min_accuracy:.3f}.")
        error_rate = None if rate is None else 1 - rate
        if max_error_rate is not None and (error_rate is None or error_rate > max_error_rate):
            value = "unavailable" if error_rate is None else f"{error_rate:.3f}"
            failures.append(f"{label} error rate {value} exceeds maximum {max_error_rate:.3f}.")
    failed_cases = sum(case.error is not None for case in report.case_results)
    if max_failed_cases is not None and failed_cases > max_failed_cases:
        failures.append(f"failed cases {failed_cases} exceeds maximum {max_failed_cases}.")
    return failures


def _create_async_evaluation_adapter(
    profile: ProviderProfile,
    *,
    model: str | None,
    images: bool,
) -> AsyncTypeSafeAdapter | AsyncSystemOneSDKAdapter:
    if profile.adapter == "typesafe-sdk":
        adapter = AsyncTypeSafeAdapter(
            api_key=get_api_key(provider=profile.name, env_name=profile.credential_env),
            model=model,
            base_url=profile.base_url,
            images=images,
        )
        adapter.name = profile.name
        adapter.capabilities = profile.capabilities
        return adapter
    if profile.adapter == "system-one-sdk":
        return AsyncSystemOneSDKAdapter(profile, model=model, images=images)
    raise ProviderConfigError(f"unsupported provider adapter {profile.adapter!r}")


async def _evaluate_dataset_async(
    decision: Decision,
    dataset: EvaluationDataset,
    profile: ProviderProfile,
    *,
    model: str | None,
    policy: Policy | None,
    concurrency: int,
    fail_fast: bool,
    images: bool,
) -> EvaluationReport:
    adapter = _create_async_evaluation_adapter(profile, model=model, images=images)
    try:
        engine = AsyncDecisionEngine(provider=adapter)
        return await aevaluate_dataset(
            decision,
            dataset,
            engine,
            policy=policy,
            concurrency=concurrency,
            fail_fast=fail_fast,
        )
    finally:
        await adapter.close()


def _prepare_evaluation_request(
    name: str,
    dataset_path: Path,
    config: Path | None,
    *,
    provider: str | None,
    model: str | None,
    policy_name: str | None,
    tags: list[str] | None,
    case_ids: list[str] | None,
    min_accuracy: float | None,
    max_error_rate: float | None,
    images: bool,
) -> tuple[Decision, EvaluationDataset, ProviderProfile, Policy | None, str | None]:
    try:
        loaded = load_config(config)
        try:
            declaration = loaded.decisions[name]
        except KeyError as exc:
            raise DecisionConfigError(f"{loaded.path}: decision {name!r}: not found") from exc
        dataset = load_dataset(dataset_path, declaration)
        dataset = _select_evaluation_cases(dataset, tags=tags, case_ids=case_ids)
        dataset = _prepare_evaluation_states(declaration, dataset, loaded)
        binding = loaded.execution_bindings.get(name)
        selected_policy = policy_name or (binding.policy if binding is not None else None)
        policy = load_policy(selected_policy, config) if selected_policy is not None else None
        _validate_evaluation_policy(declaration, policy)
        profile = _resolve_evaluation_profile(loaded, name, provider)
        _validate_quality_metrics(
            declaration,
            dataset,
            min_accuracy=min_accuracy,
            max_error_rate=max_error_rate,
        )
        decision_model = binding.model if binding is not None and binding.model is not None else declaration.model
        resolved_model = resolve_model(profile, explicit=model, decision_model=decision_model)
        runtime_decision = replace(declaration, model=resolved_model)
        has_box = isinstance(declaration, BoxDecision) or (
            isinstance(declaration, BundleDecision)
            and any(isinstance(question, BoxDecision) for question in declaration.questions.values())
        )
        if has_box and not images:
            raise typer.BadParameter("Box evaluation requires the explicit --images opt-in.")
        if images and not profile.capabilities.images:
            raise typer.BadParameter(f"Provider {profile.name!r} does not support images through this adapter.")
    except (DecisionConfigError, DatasetError, ProviderConfigError, StateContractError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    return runtime_decision, dataset, profile, policy, resolved_model


@decision_app.command("test")
def decision_test(
    name: str = typer.Argument(..., help="Name declared in .pyjev.toml."),
    dataset_path: Path = typer.Option(..., "--dataset", help="JSONL evaluation dataset."),
    config: Path | None = typer.Option(None, "--config", help="Path to a .pyjev.toml file."),
    provider: str | None = typer.Option(None, "--provider", help="Override the configured provider."),
    model: str | None = typer.Option(None, "--model", help="Override the decision or provider model."),
    policy_name: str | None = typer.Option(None, "--policy", help="Named local policy to apply."),
    concurrency: int = typer.Option(4, "--concurrency", help="Maximum concurrent provider requests."),
    fail_fast: bool = typer.Option(False, "--fail-fast", help="Stop scheduling cases after the first failure."),
    json_output: bool = typer.Option(False, "--json", help="Emit a JSON report."),
    markdown_output: bool = typer.Option(False, "--markdown", help="Emit a Markdown report."),
    include_cases: bool = typer.Option(False, "--include-cases", help="Include per-case report details."),
    tags: list[str] | None = typer.Option(
        None, "--tag", help="Require this case tag. Repeat to require multiple tags."
    ),
    case_ids: list[str] | None = typer.Option(
        None, "--case", help="Evaluate only this case ID. Repeat to select multiple cases."
    ),
    images: bool = typer.Option(False, "--images", help="Enable experimental image handling for Box cases."),
    min_accuracy: float | None = typer.Option(None, "--min-accuracy", help="Fail with exit 4 below this accuracy."),
    max_error_rate: float | None = typer.Option(
        None, "--max-error-rate", help="Fail with exit 4 above this error rate."
    ),
    max_failed_cases: int | None = typer.Option(
        None, "--max-failed-cases", help="Fail with exit 4 above this failed-case count."
    ),
) -> None:
    if json_output and markdown_output:
        raise typer.BadParameter("Use either --json or --markdown, not both.")
    if concurrency < 1:
        raise typer.BadParameter("--concurrency must be a positive integer.")
    if max_failed_cases is not None and max_failed_cases < 0:
        raise typer.BadParameter("--max-failed-cases must be nonnegative.")
    for option_name, value in (("--min-accuracy", min_accuracy), ("--max-error-rate", max_error_rate)):
        if value is not None and (not math.isfinite(value) or not 0 <= value <= 1):
            raise typer.BadParameter(f"{option_name} must be finite and between 0 and 1.")
    if provider is not None and not provider.strip():
        raise typer.BadParameter("--provider must be nonempty.")
    if policy_name is not None and not policy_name.strip():
        raise typer.BadParameter("--policy must be nonempty.")

    runtime_decision, dataset, profile, policy, resolved_model = _prepare_evaluation_request(
        name,
        dataset_path,
        config,
        provider=provider,
        model=model,
        policy_name=policy_name,
        tags=tags,
        case_ids=case_ids,
        min_accuracy=min_accuracy,
        max_error_rate=max_error_rate,
        images=images,
    )

    try:
        report = asyncio.run(
            _evaluate_dataset_async(
                runtime_decision,
                dataset,
                profile,
                model=resolved_model,
                policy=policy,
                concurrency=concurrency,
                fail_fast=fail_fast,
                images=images,
            )
        )
    except (CredentialError, ProviderConfigError, TypeSafeError) as exc:
        typer.echo("Error: Evaluation provider could not be initialized.", err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc

    output_format = "json" if json_output else "markdown" if markdown_output else "human"
    typer.echo(report.render(output_format, include_cases=include_cases))
    failures = _quality_failures(
        report,
        runtime_decision,
        min_accuracy=min_accuracy,
        max_error_rate=max_error_rate,
        max_failed_cases=max_failed_cases,
    )
    if failures:
        typer.echo("Quality assertion failed: " + " ".join(failures), err=True)
        raise typer.Exit(code=EXIT_QUALITY)
    failed_cases = sum(case.error is not None for case in report.case_results)
    if failed_cases and max_failed_cases is None:
        typer.echo(f"Error: {failed_cases} evaluation cases failed.", err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR)


def _calibration_report_text(result: CalibrationResult, *, output_format: str) -> str:
    if output_format == "json":
        return result.to_json()
    data = result.to_dict()
    if output_format == "markdown":
        lines = [
            f"# Calibration: {result.decision_name}",
            "",
            f"Signal: `{result.signal}` ({result.comparator})",
            f"Status: **{result.status}**",
            f"Target empirical error: {result.target_error_rate:.3f}",
            f"Minimum accepted: {result.min_accepted}",
            f"Samples: {result.eligible_count} eligible of {result.case_count}",
            f"Selected threshold: {result.selected_threshold if result.selected_threshold is not None else 'none'}",
            f"Accepted: {result.accepted_count if result.accepted_count is not None else 'none'}",
            f"Observed errors: {result.error_count if result.error_count is not None else 'none'}",
            f"Empirical error: {result.empirical_error if result.empirical_error is not None else 'n/a'}",
            f"Evidence: {data['error_basis']}",
            "",
            "| Threshold | Accepted | Errors | Empirical error | Meets target | Meets minimum |",
            "| ---: | ---: | ---: | ---: | --- | --- |",
        ]
        lines.extend(
            f"| {row.threshold:g} | {row.accepted_count} | {row.error_count} | "
            f"{row.empirical_error if row.empirical_error is not None else 'n/a'} | "
            f"{row.meets_target} | {row.meets_minimum_accepted} |"
            for row in result.threshold_table
        )
        return "\n".join(lines)

    lines = [
        f"Decision: {result.decision_name}",
        f"Signal: {result.signal} ({result.comparator})",
        f"Status: {result.status}",
        f"Target empirical error: {result.target_error_rate:.3f}",
        f"Minimum accepted: {result.min_accepted}",
        f"Samples: {result.eligible_count} eligible of {result.case_count}",
        f"Selected threshold: {result.selected_threshold if result.selected_threshold is not None else 'none'}",
        f"Accepted: {result.accepted_count if result.accepted_count is not None else 'none'}",
        f"Observed errors: {result.error_count if result.error_count is not None else 'none'}",
        f"Empirical error: {result.empirical_error if result.empirical_error is not None else 'n/a'}",
        f"Evidence: {data['error_basis']}",
        "Threshold table:",
    ]
    lines.extend(
        f"  {row.threshold:g}: accepted={row.accepted_count}, errors={row.error_count}, "
        f"empirical_error={row.empirical_error if row.empirical_error is not None else 'n/a'}, "
        f"meets_target={row.meets_target}, meets_minimum={row.meets_minimum_accepted}"
        for row in result.threshold_table
    )
    if result.policy is not None:
        lines.append(f"Policy: {format_json(data['policy'], indent=None)}")
    return "\n".join(lines)


def _calibration_policy_artifact(result: CalibrationResult, name: str) -> dict[str, Any]:
    data = result.to_dict()
    return {
        "format": "pyjev-policy-artifact",
        "schema_version": 1,
        "name": name,
        "decision_name": result.decision_name,
        "policy": data["policy"],
        "calibration": {
            key: data[key]
            for key in (
                "contract_hash",
                "provider",
                "model",
                "binding_hash",
                "dataset_hash",
                "signal",
                "comparator",
                "target_error_rate",
                "min_accepted",
                "case_count",
                "eligible_count",
                "accepted_count",
                "error_count",
                "empirical_error",
                "error_basis",
            )
        },
    }


@decision_app.command("calibrate")
def decision_calibrate(
    name: str = typer.Argument(..., help="Name declared in .pyjev.toml."),
    dataset_path: Path = typer.Option(..., "--dataset", help="JSONL calibration dataset."),
    target_error_rate: float = typer.Option(
        ..., "--target-error-rate", help="Maximum empirical error among accepted cases."
    ),
    kind: str = typer.Option("confidence", "--kind", help="Calibration signal: confidence or noul-probability."),
    comparator: str = typer.Option("at_least", "--comparator", help="Noul probability gate: at_least or at_most."),
    min_accepted: int = typer.Option(1, "--min-accepted", help="Minimum accepted calibration cases."),
    config: Path | None = typer.Option(None, "--config", help="Path to a .pyjev.toml file."),
    provider: str | None = typer.Option(None, "--provider", help="Override the configured provider."),
    model: str | None = typer.Option(None, "--model", help="Override the decision or provider model."),
    concurrency: int = typer.Option(4, "--concurrency", help="Maximum concurrent provider requests."),
    fail_fast: bool = typer.Option(False, "--fail-fast", help="Stop scheduling cases after the first failure."),
    tags: list[str] | None = typer.Option(None, "--tag", help="Require this case tag. Repeat for multiple tags."),
    case_ids: list[str] | None = typer.Option(
        None, "--case", help="Evaluate only this case ID. Repeat to select cases."
    ),
    images: bool = typer.Option(False, "--images", help="Enable experimental image handling for Box cases."),
    json_output: bool = typer.Option(False, "--json", help="Emit a JSON calibration report."),
    markdown_output: bool = typer.Option(False, "--markdown", help="Emit a Markdown calibration report."),
    policy_output: Path | None = typer.Option(None, "--policy-output", help="Write the selected policy artifact JSON."),
    policy_name: str = typer.Option("calibrated", "--policy-name", help="Name stored in the policy artifact."),
) -> None:
    if json_output and markdown_output:
        raise typer.BadParameter("Use either --json or --markdown, not both.")
    if concurrency < 1:
        raise typer.BadParameter("--concurrency must be a positive integer.")
    if min_accepted < 1:
        raise typer.BadParameter("--min-accepted must be a positive integer.")
    if isinstance(target_error_rate, bool) or not math.isfinite(target_error_rate) or not 0 <= target_error_rate <= 1:
        raise typer.BadParameter("--target-error-rate must be finite and between 0 and 1.")
    if kind not in ("confidence", "noul-probability"):
        raise typer.BadParameter("--kind must be confidence or noul-probability.")
    if comparator not in ("at_least", "at_most"):
        raise typer.BadParameter("--comparator must be at_least or at_most.")
    if kind == "confidence" and comparator != "at_least":
        raise typer.BadParameter("--comparator only applies to noul-probability calibration.")
    if provider is not None and not provider.strip():
        raise typer.BadParameter("--provider must be nonempty.")
    policy_output_path = None
    if policy_output is not None:
        if not policy_name.strip():
            raise typer.BadParameter("--policy-name must be nonempty.")
        try:
            config_path = load_config(config).path.resolve()
        except DecisionConfigError as exc:
            raise typer.BadParameter(str(exc)) from exc
        policy_output_path = policy_output.expanduser().resolve()
        if policy_output_path in {config_path, dataset_path.expanduser().resolve()}:
            raise typer.BadParameter("--policy-output must not overwrite the config or dataset.")

    runtime_decision, dataset, profile, _, resolved_model = _prepare_evaluation_request(
        name,
        dataset_path,
        config,
        provider=provider,
        model=model,
        policy_name=None,
        tags=tags,
        case_ids=case_ids,
        min_accuracy=None,
        max_error_rate=None,
        images=images,
    )
    if kind == "noul-probability" and not isinstance(runtime_decision, NoulDecision):
        raise typer.BadParameter("Noul probability calibration requires a Noul decision.")
    if kind == "confidence" and not isinstance(runtime_decision, (ChoiceDecision, ScoreDecision, BoxDecision)):
        raise typer.BadParameter("Confidence calibration requires a Choice, Score, or Box decision.")

    try:
        report = asyncio.run(
            _evaluate_dataset_async(
                runtime_decision,
                dataset,
                profile,
                model=resolved_model,
                policy=None,
                concurrency=concurrency,
                fail_fast=fail_fast,
                images=images,
            )
        )
    except (CredentialError, ProviderConfigError, TypeSafeError) as exc:
        typer.echo("Error: Calibration provider could not be initialized.", err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
    try:
        result = (
            calibrate_confidence(report, target_error_rate, min_accepted=min_accepted)
            if kind == "confidence"
            else calibrate_noul_probability(
                report,
                target_error_rate,
                comparator=comparator,
                min_accepted=min_accepted,
            )
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    output_format = "json" if json_output else "markdown" if markdown_output else "human"
    typer.echo(_calibration_report_text(result, output_format=output_format))
    if result.policy is None:
        typer.echo(f"Calibration did not meet its constraints: {result.status}.", err=True)
        raise typer.Exit(code=EXIT_QUALITY)
    if policy_output_path is not None:
        try:
            policy_output_path.parent.mkdir(parents=True, exist_ok=True)
            policy_output_path.write_text(
                format_json(_calibration_policy_artifact(result, policy_name)) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            typer.echo(f"Error: Could not write policy artifact to {policy_output_path}.", err=True)
            raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
        typer.echo(f"Policy artifact written to {policy_output_path}.", err=True)


def _benchmark_markdown_cell(value: Any) -> str:
    return format_json(value, indent=None).replace("|", "\\|")


def _benchmark_report_text(report: BenchmarkReport, *, output_format: str) -> str:
    if output_format == "json":
        return report.to_json()
    if output_format == "markdown":
        lines = [
            f"# Benchmark: {report.decision_name}",
            "",
            f"Dataset: `{report.dataset_hash}`",
            "",
            "| Provider | Model | Cases | Failed | Client elapsed (s) | Cases/s | Usage | Metrics |",
            "| --- | --- | ---: | ---: | ---: | ---: | --- | --- |",
        ]
        lines.extend(
            f"| {run.provider} | {run.model or 'default'} | {run.case_count} | {run.failed_cases} | "
            f"{run.client_elapsed_seconds:.6f} | "
            f"{run.cases_per_second if run.cases_per_second is not None else 'n/a'} | "
            f"{_benchmark_markdown_cell(run.usage)} | "
            f"{_benchmark_markdown_cell(run.metrics)} |"
            for run in report.runs
        )
        return "\n".join(lines)

    lines = [f"Benchmark: {report.decision_name}", f"Dataset: {report.dataset_hash}"]
    for run in report.runs:
        cases_per_second = f"{run.cases_per_second:.3f}" if run.cases_per_second is not None else "n/a"
        lines.extend(
            [
                f"Provider: {run.provider}",
                f"Model: {run.model or 'default'}",
                f"Cases: {run.case_count} (failed: {run.failed_cases})",
                f"Client-observed latency: {run.client_elapsed_seconds:.6f} s end-to-end",
                f"Cases per second: {cases_per_second}",
                f"Usage: {format_json(run.usage, indent=None)}",
                f"Metrics: {format_json(run.metrics, indent=None)}",
            ]
        )
    return "\n".join(lines)


@decision_app.command("benchmark")
def decision_benchmark(
    name: str = typer.Argument(..., help="Name declared in .pyjev.toml."),
    dataset_path: Path = typer.Option(..., "--dataset", help="JSONL benchmark dataset."),
    providers: list[str] | None = typer.Option(
        None, "--provider", help="Explicit provider to benchmark. Repeat to select multiple providers."
    ),
    config: Path | None = typer.Option(None, "--config", help="Path to a .pyjev.toml file."),
    model: str | None = typer.Option(None, "--model", help="Override the decision or provider model."),
    policy_name: str | None = typer.Option(None, "--policy", help="Named local policy to apply."),
    concurrency: int = typer.Option(4, "--concurrency", help="Maximum concurrent requests per provider."),
    fail_fast: bool = typer.Option(False, "--fail-fast", help="Stop scheduling cases after the first failure."),
    tags: list[str] | None = typer.Option(None, "--tag", help="Require this case tag. Repeat for multiple tags."),
    case_ids: list[str] | None = typer.Option(
        None, "--case", help="Evaluate only this case ID. Repeat to select cases."
    ),
    images: bool = typer.Option(False, "--images", help="Enable experimental image handling for Box cases."),
    json_output: bool = typer.Option(False, "--json", help="Emit a JSON benchmark report."),
    markdown_output: bool = typer.Option(False, "--markdown", help="Emit a Markdown benchmark report."),
) -> None:
    if not providers:
        raise typer.BadParameter("Specify at least one provider explicitly with --provider.")
    if any(not provider.strip() for provider in providers):
        raise typer.BadParameter("--provider values must be nonempty.")
    if len(set(providers)) != len(providers):
        raise typer.BadParameter("--provider values must be unique.")
    if concurrency < 1:
        raise typer.BadParameter("--concurrency must be a positive integer.")
    if json_output and markdown_output:
        raise typer.BadParameter("Use either --json or --markdown, not both.")
    if policy_name is not None and not policy_name.strip():
        raise typer.BadParameter("--policy must be nonempty.")

    prepared = []
    selected_profiles = set()
    expected_dataset_hash = None
    for provider_name in providers:
        runtime_decision, dataset, profile, policy, resolved_model = _prepare_evaluation_request(
            name,
            dataset_path,
            config,
            provider=provider_name,
            model=model,
            policy_name=policy_name,
            tags=tags,
            case_ids=case_ids,
            min_accuracy=None,
            max_error_rate=None,
            images=images,
        )
        if profile.name in selected_profiles:
            raise typer.BadParameter(f"Provider {profile.name!r} was selected more than once.")
        selected_profiles.add(profile.name)
        current_dataset_hash = dataset_hash(dataset)
        if expected_dataset_hash is not None and current_dataset_hash != expected_dataset_hash:
            raise typer.BadParameter("Provider runs resolved different evaluation datasets.")
        expected_dataset_hash = current_dataset_hash
        prepared.append((runtime_decision, dataset, profile, policy, resolved_model))

    runs = []
    for runtime_decision, dataset, profile, policy, resolved_model in prepared:
        started = time.perf_counter()
        try:
            report = asyncio.run(
                _evaluate_dataset_async(
                    runtime_decision,
                    dataset,
                    profile,
                    model=resolved_model,
                    policy=policy,
                    concurrency=concurrency,
                    fail_fast=fail_fast,
                    images=images,
                )
            )
        except (CredentialError, ProviderConfigError, TypeSafeError) as exc:
            typer.echo(f"Error: Explicit benchmark provider {profile.name!r} could not be initialized.", err=True)
            raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
        elapsed = time.perf_counter() - started
        if report.provider != profile.name or report.decision_name != runtime_decision.name:
            typer.echo("Error: Benchmark result did not match the explicitly selected provider or decision.", err=True)
            raise typer.Exit(code=EXIT_RUNTIME_ERROR)
        if report.dataset_hash != expected_dataset_hash:
            typer.echo("Error: Benchmark result did not match the explicitly selected dataset.", err=True)
            raise typer.Exit(code=EXIT_RUNTIME_ERROR)
        runs.append(BenchmarkRun.from_report(report, client_elapsed_seconds=elapsed))

    benchmark_report = BenchmarkReport(
        decision_name=prepared[0][0].name,
        dataset_hash=expected_dataset_hash,
        runs=tuple(runs),
    )
    output_format = "json" if json_output else "markdown" if markdown_output else "human"
    typer.echo(_benchmark_report_text(benchmark_report, output_format=output_format))
    failed_providers = [run.provider for run in benchmark_report.runs if run.failed_cases]
    if failed_providers:
        typer.echo(f"Error: Evaluation cases failed for providers: {', '.join(failed_providers)}.", err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR)


def _parse_metric_tolerances(values: list[str] | None) -> dict[str, float]:
    tolerances = {}
    for value in values or ():
        name, separator, raw_tolerance = value.partition("=")
        if not separator or not name:
            raise typer.BadParameter("--metric-tolerance values must use NAME=VALUE.")
        if name in tolerances:
            raise typer.BadParameter(f"--metric-tolerance was specified more than once for {name!r}.")
        try:
            tolerance = float(raw_tolerance)
        except ValueError as exc:
            raise typer.BadParameter(f"Invalid tolerance for metric {name!r}.") from exc
        if not math.isfinite(tolerance) or tolerance < 0:
            raise typer.BadParameter(f"Tolerance for metric {name!r} must be finite and nonnegative.")
        tolerances[name] = tolerance
    return tolerances


def _evaluation_diff_text(diff: EvaluationDiff, *, output_format: str, include_cases: bool) -> str:
    if output_format == "json":
        return diff.to_json()
    if output_format == "markdown":
        lines = [
            f"# Evaluation diff: {diff.decision_name}",
            "",
            f"Dataset: `{diff.dataset_hash}`",
            "",
            "## Summary",
            "",
            "| Outcome | Cases |",
            "| --- | ---: |",
            f"| Improved | {diff.improved_count} |",
            f"| Regressed | {diff.regressed_count} |",
            f"| Unchanged | {diff.unchanged_count} |",
            f"| Changed | {diff.changed_count} |",
            "",
            "## Metrics",
            "",
            "| Metric | Baseline | Candidate | Delta | Tolerance | Status |",
            "| --- | ---: | ---: | ---: | ---: | --- |",
        ]
        lines.extend(
            f"| {metric.name} | {metric.before:g} | {metric.after:g} | {metric.delta:+g} | "
            f"{metric.tolerance:g} | {metric.status} |"
            for metric in diff.metric_diffs
        )
        if include_cases:
            lines.extend(["", "## Cases", "", "| ID | Status |", "| --- | --- |"])
            lines.extend(f"| {case.id} | {case.status} |" for case in diff.case_diffs)
        return "\n".join(lines)

    lines = [
        f"Decision: {diff.decision_name}",
        f"Cases: {len(diff.case_diffs)}",
        f"Improved: {diff.improved_count}",
        f"Regressed: {diff.regressed_count}",
        f"Unchanged: {diff.unchanged_count}",
        f"Changed: {diff.changed_count}",
        "Metrics:",
    ]
    lines.extend(
        f"  {metric.name}: {metric.before:g} -> {metric.after:g} "
        f"(delta={metric.delta:+g}, tolerance={metric.tolerance:g}, {metric.status})"
        for metric in diff.metric_diffs
    )
    if include_cases:
        lines.append("Cases:")
        lines.extend(f"  {case.id}: {case.status}" for case in diff.case_diffs)
    return "\n".join(lines)


def _evaluation_diff_assertions(
    diff: EvaluationDiff,
    *,
    fail_on_regression: bool,
    max_regressions: int | None,
    min_accuracy_delta: float | None,
) -> list[str]:
    failures = []
    regressions = diff.regressed_count
    if fail_on_regression and regressions:
        failures.append(f"regressions {regressions} exceed the allowed count of 0.")
    if max_regressions is not None and regressions > max_regressions:
        failures.append(f"regressions {regressions} exceed maximum {max_regressions}.")
    if min_accuracy_delta is not None:
        accuracy_diffs = [metric for metric in diff.metric_diffs if metric.name.rsplit(".", 1)[-1] == "accuracy"]
        if not accuracy_diffs:
            raise typer.BadParameter("--min-accuracy-delta requires comparable accuracy metrics.")
        for metric in accuracy_diffs:
            if metric.delta < min_accuracy_delta:
                failures.append(f"{metric.name} delta {metric.delta:+.3f} is below required {min_accuracy_delta:+.3f}.")
    return failures


@decision_app.command("diff")
def decision_diff(
    baseline_path: Path = typer.Argument(..., help="Saved baseline JSON file."),
    candidate_path: Path = typer.Argument(..., help="Candidate baseline JSON file."),
    json_output: bool = typer.Option(False, "--json", help="Emit a JSON diff."),
    markdown_output: bool = typer.Option(False, "--markdown", help="Emit a Markdown diff."),
    include_cases: bool = typer.Option(False, "--include-cases", help="Include per-case details in text output."),
    tolerance: float = typer.Option(0.0, "--tolerance", help="Default absolute tolerance for continuous metrics."),
    metric_tolerance: list[str] | None = typer.Option(
        None, "--metric-tolerance", help="Override a metric tolerance with NAME=VALUE. Repeat as needed."
    ),
    fail_on_regression: bool = typer.Option(False, "--fail-on-regression", help="Fail if any case regresses."),
    max_regressions: int | None = typer.Option(None, "--max-regressions", help="Maximum allowed regressed cases."),
    min_accuracy_delta: float | None = typer.Option(
        None, "--min-accuracy-delta", help="Minimum candidate-minus-baseline accuracy delta."
    ),
) -> None:
    if json_output and markdown_output:
        raise typer.BadParameter("Use either --json or --markdown, not both.")
    if not math.isfinite(tolerance) or tolerance < 0:
        raise typer.BadParameter("--tolerance must be finite and nonnegative.")
    if max_regressions is not None and max_regressions < 0:
        raise typer.BadParameter("--max-regressions must be nonnegative.")
    if min_accuracy_delta is not None and (not math.isfinite(min_accuracy_delta) or not -1 <= min_accuracy_delta <= 1):
        raise typer.BadParameter("--min-accuracy-delta must be finite and between -1 and 1.")
    metric_tolerances = _parse_metric_tolerances(metric_tolerance)
    try:
        baseline = load_baseline(baseline_path)
        candidate = load_baseline(candidate_path)
        diff = diff_baselines(
            baseline,
            candidate,
            tolerance=tolerance,
            metric_tolerances=metric_tolerances,
        )
    except (BaselineError, EvaluationDiffError) as exc:
        raise typer.BadParameter(str(exc)) from exc

    failures = _evaluation_diff_assertions(
        diff,
        fail_on_regression=fail_on_regression,
        max_regressions=max_regressions,
        min_accuracy_delta=min_accuracy_delta,
    )
    output_format = "json" if json_output else "markdown" if markdown_output else "human"
    typer.echo(_evaluation_diff_text(diff, output_format=output_format, include_cases=include_cases))
    if failures:
        typer.echo("Quality assertion failed: " + " ".join(failures), err=True)
        raise typer.Exit(code=EXIT_QUALITY)


def _validate_baseline_dataset(
    baseline: EvaluationBaseline,
    decision: Decision,
    dataset: EvaluationDataset,
) -> None:
    if baseline.decision_name != decision.name:
        raise typer.BadParameter("The baseline targets a different decision.")
    baseline_cases = {case.id: case for case in baseline.case_results}
    dataset_cases = {case.id: case for case in dataset.cases}
    missing_from_baseline = sorted(dataset_cases.keys() - baseline_cases.keys())
    missing_from_dataset = sorted(baseline_cases.keys() - dataset_cases.keys())
    if missing_from_baseline or missing_from_dataset:
        raise typer.BadParameter(
            "Baseline case IDs do not match the dataset: "
            f"missing from baseline={missing_from_baseline}, missing from dataset={missing_from_dataset}."
        )
    if baseline.dataset_hash != dataset_hash(dataset):
        raise typer.BadParameter("The baseline was produced from a different evaluation dataset.")
    for case_id, case in dataset_cases.items():
        if canonical_hash(baseline_cases[case_id].expected) != canonical_hash(case.expected):
            raise typer.BadParameter(f"Baseline expected value differs for case {case_id!r}.")


@decision_app.command("check")
def decision_check(
    name: str = typer.Argument(..., help="Name declared in .pyjev.toml."),
    dataset_path: Path = typer.Option(..., "--dataset", help="JSONL evaluation dataset."),
    baseline_path: Path = typer.Option(..., "--baseline", help="Saved baseline JSON file."),
    config: Path | None = typer.Option(None, "--config", help="Path to a .pyjev.toml file."),
    provider: str | None = typer.Option(None, "--provider", help="Override the configured provider."),
    model: str | None = typer.Option(None, "--model", help="Override the decision or provider model."),
    policy_name: str | None = typer.Option(None, "--policy", help="Named local policy to apply."),
    concurrency: int = typer.Option(4, "--concurrency", help="Maximum concurrent provider requests."),
    fail_fast: bool = typer.Option(False, "--fail-fast", help="Stop scheduling cases after the first failure."),
    tags: list[str] | None = typer.Option(None, "--tag", help="Require this case tag. Repeat for multiple tags."),
    case_ids: list[str] | None = typer.Option(
        None, "--case", help="Evaluate only this case ID. Repeat to select cases."
    ),
    images: bool = typer.Option(False, "--images", help="Enable experimental image handling for Box cases."),
    json_output: bool = typer.Option(False, "--json", help="Emit a JSON check report."),
    markdown_output: bool = typer.Option(False, "--markdown", help="Emit a Markdown check report."),
    include_cases: bool = typer.Option(False, "--include-cases", help="Include per-case details in text output."),
    tolerance: float = typer.Option(0.0, "--tolerance", help="Default absolute tolerance for continuous metrics."),
    metric_tolerance: list[str] | None = typer.Option(
        None, "--metric-tolerance", help="Override a metric tolerance with NAME=VALUE. Repeat as needed."
    ),
    fail_on_regression: bool = typer.Option(False, "--fail-on-regression", help="Fail if any case regresses."),
    max_regressions: int | None = typer.Option(None, "--max-regressions", help="Maximum allowed regressed cases."),
    min_accuracy_delta: float | None = typer.Option(
        None, "--min-accuracy-delta", help="Minimum candidate-minus-baseline accuracy delta."
    ),
    min_accuracy: float | None = typer.Option(None, "--min-accuracy", help="Fail with exit 4 below this accuracy."),
    max_error_rate: float | None = typer.Option(
        None, "--max-error-rate", help="Fail with exit 4 above this error rate."
    ),
    max_failed_cases: int | None = typer.Option(
        None, "--max-failed-cases", help="Fail with exit 4 above this failed-case count."
    ),
) -> None:
    if json_output and markdown_output:
        raise typer.BadParameter("Use either --json or --markdown, not both.")
    if concurrency < 1:
        raise typer.BadParameter("--concurrency must be a positive integer.")
    if max_failed_cases is not None and max_failed_cases < 0:
        raise typer.BadParameter("--max-failed-cases must be nonnegative.")
    if max_regressions is not None and max_regressions < 0:
        raise typer.BadParameter("--max-regressions must be nonnegative.")
    if not math.isfinite(tolerance) or tolerance < 0:
        raise typer.BadParameter("--tolerance must be finite and nonnegative.")
    for option_name, value in (("--min-accuracy", min_accuracy), ("--max-error-rate", max_error_rate)):
        if value is not None and (not math.isfinite(value) or not 0 <= value <= 1):
            raise typer.BadParameter(f"{option_name} must be finite and between 0 and 1.")
    if min_accuracy_delta is not None and (not math.isfinite(min_accuracy_delta) or not -1 <= min_accuracy_delta <= 1):
        raise typer.BadParameter("--min-accuracy-delta must be finite and between -1 and 1.")
    if provider is not None and not provider.strip():
        raise typer.BadParameter("--provider must be nonempty.")
    if policy_name is not None and not policy_name.strip():
        raise typer.BadParameter("--policy must be nonempty.")
    metric_tolerances = _parse_metric_tolerances(metric_tolerance)
    try:
        baseline = load_baseline(baseline_path)
    except BaselineError as exc:
        raise typer.BadParameter(str(exc)) from exc
    runtime_decision, dataset, profile, policy, resolved_model = _prepare_evaluation_request(
        name,
        dataset_path,
        config,
        provider=provider,
        model=model,
        policy_name=policy_name,
        tags=tags,
        case_ids=case_ids,
        min_accuracy=min_accuracy,
        max_error_rate=max_error_rate,
        images=images,
    )
    _validate_baseline_dataset(baseline, runtime_decision, dataset)

    try:
        report = asyncio.run(
            _evaluate_dataset_async(
                runtime_decision,
                dataset,
                profile,
                model=resolved_model,
                policy=policy,
                concurrency=concurrency,
                fail_fast=fail_fast,
                images=images,
            )
        )
    except (CredentialError, ProviderConfigError, TypeSafeError) as exc:
        typer.echo("Error: Evaluation provider could not be initialized.", err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR) from exc
    try:
        candidate = EvaluationBaseline.from_report(report)
        diff = diff_baselines(
            baseline,
            candidate,
            tolerance=tolerance,
            metric_tolerances=metric_tolerances,
        )
    except (BaselineError, EvaluationDiffError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    failures = _evaluation_diff_assertions(
        diff,
        fail_on_regression=fail_on_regression,
        max_regressions=max_regressions,
        min_accuracy_delta=min_accuracy_delta,
    )
    failures.extend(
        _quality_failures(
            report,
            runtime_decision,
            min_accuracy=min_accuracy,
            max_error_rate=max_error_rate,
            max_failed_cases=max_failed_cases,
        )
    )
    output_format = "json" if json_output else "markdown" if markdown_output else "human"
    typer.echo(_evaluation_diff_text(diff, output_format=output_format, include_cases=include_cases))
    if failures:
        typer.echo("Quality assertion failed: " + " ".join(failures), err=True)
        raise typer.Exit(code=EXIT_QUALITY)
    failed_cases = sum(case.error is not None for case in report.case_results)
    if failed_cases and max_failed_cases is None:
        typer.echo(f"Error: {failed_cases} evaluation cases failed.", err=True)
        raise typer.Exit(code=EXIT_RUNTIME_ERROR)


@app.command("run")
def run(
    request: str = typer.Argument("-", help="JSON request file, or '-' for stdin."),
    pluck: str | None = typer.Option(None, "--pluck", help="Select a dotted key/index path from the raw result."),
    provider: str | None = typer.Option(None, "--provider", help="Select a provider profile."),
) -> None:
    _validate_output_options(json_output=False, value_only=False, pluck=pluck)
    text = sys.stdin.read() if request == "-" else _read_text(Path(request))
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"Request is not valid JSON: {exc}") from exc

    if not isinstance(payload, dict) or "state" not in payload or "questions" not in payload:
        raise typer.BadParameter("Request must be an object with 'state' and 'questions'.")
    questions = payload["questions"]
    if not isinstance(questions, dict) or not questions:
        raise typer.BadParameter("'questions' must be a non-empty object.")

    if any(isinstance(question, dict) and question.get("type") == "box" for question in questions.values()):
        raise typer.BadParameter(
            "Box questions require image input and the experimental image opt-in.\n"
            "Execute this request through the Python API with Jev(images=True)."
        )
    result = _run_api(
        lambda jev: jev.run(state=payload["state"], questions=questions),
        model=payload.get("model"),
        provider=provider,
    )
    if pluck is None:
        _print_json(result)
    else:
        _emit_plucked_value(result, pluck)


@app.command("models")
def models(
    json_output: bool = typer.Option(False, "--json", help="Emit JSON."),
    provider: str | None = typer.Option(None, "--provider", help="Select a provider profile."),
) -> None:
    try:
        profile = get_provider_profile(provider or "typesafe")
    except ProviderConfigError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if not profile.capabilities.model_listing:
        raise typer.BadParameter(
            f"provider {profile.name!r} does not support model listing through the configured adapter"
        )
    available = _run_api(lambda jev: jev.models(), provider=provider)
    if json_output:
        _print_json(available)
        return
    for model in available:
        name = model.get("name", "")
        description = model.get("description", "")
        typer.echo(f"{name}\t{description}")


if __name__ == "__main__":
    app()
