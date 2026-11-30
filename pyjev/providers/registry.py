"""In-process provider profile registry and deterministic resolution."""

from __future__ import annotations

from .profiles import BUILTIN_PROVIDER_PROFILES, ProviderConfigError, ProviderProfile


class ProviderNotFoundError(ProviderConfigError):
    """A requested provider profile is not registered."""


_PROFILES = {profile.name: profile for profile in BUILTIN_PROVIDER_PROFILES}


def get_provider_profile(name: str) -> ProviderProfile:
    try:
        return _PROFILES[name]
    except KeyError as error:
        raise ProviderNotFoundError(f"provider profile {name!r} is not registered") from error


def register_provider_profile(profile: ProviderProfile, *, replace: bool = False) -> ProviderProfile:
    if profile.name in _PROFILES and not replace:
        raise ProviderConfigError(f"provider profile {profile.name!r} is already registered")
    _PROFILES[profile.name] = profile
    return profile


def available_provider_profiles() -> tuple[ProviderProfile, ...]:
    return tuple(_PROFILES[name] for name in sorted(_PROFILES))


def resolve_provider(
    explicit: str | None = None,
    binding: str | None = None,
    default_provider: str | None = None,
) -> ProviderProfile:
    name = next((value for value in (explicit, binding, default_provider) if value is not None), "typesafe")
    if not name.strip():
        raise ProviderConfigError("provider name must be a nonempty string")
    return get_provider_profile(name)


def resolve_model(
    profile: ProviderProfile,
    *,
    explicit: str | None = None,
    decision_model: str | None = None,
    provider_default: str | None = None,
) -> str | None:
    for model in (explicit, decision_model, profile.default_model, provider_default):
        if model is not None:
            if not model.strip():
                raise ProviderConfigError("model must be a nonempty string")
            return model
    return None
