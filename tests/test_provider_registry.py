from __future__ import annotations

import pytest

import pyjev.providers.registry as registry_module
from pyjev.providers import (
    ProviderConfigError,
    ProviderNotFoundError,
    ProviderProfile,
    available_provider_profiles,
    get_provider_profile,
    register_provider_profile,
    resolve_model,
    resolve_provider,
)


@pytest.fixture
def isolated_registry(monkeypatch):
    monkeypatch.setattr(registry_module, "_PROFILES", dict(registry_module._PROFILES))


def _staging_profile(default_model: str | None = "staging-model") -> ProviderProfile:
    return ProviderProfile(
        name="staging",
        adapter="system-one-sdk",
        base_url="https://decision.example.com",
        credential_env="STAGING_DECISION_API_KEY",
        default_model=default_model,
    )


def test_builtin_provider_profiles_have_deterministic_defaults() -> None:
    profiles = available_provider_profiles()

    assert tuple(profile.name for profile in profiles) == ("liquid", "typesafe")
    typesafe = get_provider_profile("typesafe")
    assert typesafe.adapter == "typesafe-sdk"
    assert typesafe.base_url is None
    assert typesafe.credential_env == "TYPESAFE_API_KEY"
    assert "box" in typesafe.capabilities.primitives

    liquid = get_provider_profile("liquid")
    assert liquid.adapter == "system-one-sdk"
    assert liquid.base_url == "https://api.liquid.ai/decisions"
    assert liquid.credential_env == "LIQUID_API_KEY"
    assert liquid.default_model is None
    assert liquid.capabilities.primitives == frozenset({"noul", "choice", "score"})


def test_custom_system_one_profile_registers_without_secrets(isolated_registry) -> None:
    profile = _staging_profile()

    assert register_provider_profile(profile) is profile
    assert get_provider_profile("staging") is profile
    assert tuple(item.name for item in available_provider_profiles()) == ("liquid", "staging", "typesafe")
    assert not hasattr(profile, "api_key")
    assert profile.to_dict() == {
        "name": "staging",
        "adapter": "system-one-sdk",
        "base_url": "https://decision.example.com",
        "credential_env": "STAGING_DECISION_API_KEY",
        "default_model": "staging-model",
        "primitives": ["choice", "noul", "score"],
        "structured_entries": True,
        "bundles": True,
        "assets": False,
        "images": False,
        "max_questions": None,
        "max_choice_options": 255,
        "max_score_levels": 10,
        "model_listing": False,
    }

    with pytest.raises(ProviderConfigError, match="already registered"):
        register_provider_profile(profile)


def test_provider_profile_validation_rejects_invalid_adapter_configuration() -> None:
    with pytest.raises(ProviderConfigError, match="absolute HTTP or HTTPS URL"):
        ProviderProfile(name="staging", adapter="system-one-sdk", base_url="localhost")
    with pytest.raises(ProviderConfigError, match="environment variable name"):
        ProviderProfile(
            name="staging",
            adapter="system-one-sdk",
            base_url="https://decision.example.com",
            credential_env="not an environment variable",
        )
    with pytest.raises(ProviderConfigError, match="credentials"):
        ProviderProfile(
            name="staging",
            adapter="system-one-sdk",
            base_url="https://user:secret@decision.example.com",
        )


def test_provider_resolution_uses_explicit_binding_project_default_then_typesafe(isolated_registry) -> None:
    register_provider_profile(_staging_profile())

    assert resolve_provider(explicit="liquid", binding="staging", default_provider="typesafe").name == "liquid"
    assert resolve_provider(binding="staging", default_provider="liquid").name == "staging"
    assert resolve_provider(default_provider="liquid").name == "liquid"
    assert resolve_provider().name == "typesafe"


def test_provider_resolution_does_not_fallback_from_invalid_explicit_choice() -> None:
    with pytest.raises(ProviderNotFoundError, match="missing"):
        resolve_provider(explicit="missing", default_provider="typesafe")
    with pytest.raises(ProviderConfigError, match="nonempty"):
        resolve_provider(explicit="", default_provider="typesafe")


def test_model_resolution_uses_explicit_decision_profile_then_sdk_default() -> None:
    profile = _staging_profile()

    assert resolve_model(profile, explicit="call-model", decision_model="decision-model") == "call-model"
    assert resolve_model(profile, decision_model="decision-model") == "decision-model"
    assert resolve_model(profile, provider_default="sdk-default") == "staging-model"
    assert resolve_model(_staging_profile(default_model=None), provider_default="sdk-default") == "sdk-default"
    assert resolve_model(_staging_profile(default_model=None)) is None


def test_model_resolution_rejects_empty_explicit_model() -> None:
    with pytest.raises(ProviderConfigError, match="nonempty"):
        resolve_model(_staging_profile(), explicit="")
