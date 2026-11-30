"""System One-compatible profiles implemented with the TypeSafe SDK."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from typesafe_sdk import Asset, AsyncTypeSafeClient, Content, Question, TypeSafeClient

from ..credentials import get_api_key
from .profiles import ProviderConfigError, ProviderProfile
from .typesafe import AsyncTypeSafeAdapter, TypeSafeAdapter


def _api_key(profile: ProviderProfile, explicit: str | None) -> str:
    key = get_api_key(explicit, provider=profile.name, env_name=profile.credential_env)
    if key is None:
        environment = f" or set {profile.credential_env}" if profile.credential_env else ""
        raise ProviderConfigError(f"provider {profile.name!r} requires an API key; pass api_key{environment}")
    return key


def _selected_model(provider: str, model: str | None, configured_model: str | None) -> str:
    selected = model if model is not None else configured_model
    if selected is None:
        raise ProviderConfigError(f"provider {provider!r} requires an explicit model or a profile default")
    if not selected.strip():
        raise ProviderConfigError("model must be a nonempty string")
    return selected


def _profile_with_base_url(profile: ProviderProfile, base_url: str | None) -> ProviderProfile:
    if profile.adapter != "system-one-sdk":
        raise ProviderConfigError(f"provider profile {profile.name!r} is not a System One SDK profile")
    return replace(profile, base_url=base_url) if base_url is not None else profile


class SystemOneSDKAdapter(TypeSafeAdapter):
    """Run a compatible System One profile through TypeSafe's SDK transport."""

    def __init__(
        self,
        profile: ProviderProfile,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        images: bool = False,
        base_url: str | None = None,
    ) -> None:
        selected_profile = _profile_with_base_url(profile, base_url)
        client = TypeSafeClient(
            api_key=_api_key(selected_profile, api_key),
            model=model if model is not None else "",
            timeout=timeout,
            base_url=selected_profile.base_url,
        )
        super().__init__(client=client)
        self.name = selected_profile.name
        self.capabilities = selected_profile.capabilities
        self._model = model
        self._images = images
        self._owns_client = True

    def system_one(
        self,
        *,
        state: Content,
        questions: Mapping[str, Question],
        model: str | None,
        assets: Mapping[str, Asset] | None = None,
    ) -> Any:
        return super().system_one(
            state=state,
            questions=questions,
            model=_selected_model(self.name, model, self._model),
            assets=assets,
        )


class AsyncSystemOneSDKAdapter(AsyncTypeSafeAdapter):
    """Native-async System One-compatible adapter backed by TypeSafe's SDK."""

    def __init__(
        self,
        profile: ProviderProfile,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        images: bool = False,
        base_url: str | None = None,
    ) -> None:
        selected_profile = _profile_with_base_url(profile, base_url)
        client = AsyncTypeSafeClient(
            api_key=_api_key(selected_profile, api_key),
            model=model if model is not None else "",
            timeout=timeout,
            base_url=selected_profile.base_url,
        )
        super().__init__(client=client)
        self.name = selected_profile.name
        self.capabilities = selected_profile.capabilities
        self._model = model
        self._images = images
        self._owns_client = True

    async def system_one(
        self,
        *,
        state: Content,
        questions: Mapping[str, Question],
        model: str | None,
        assets: Mapping[str, Asset] | None = None,
    ) -> Any:
        return await super().system_one(
            state=state,
            questions=questions,
            model=_selected_model(self.name, model, self._model),
            assets=assets,
        )
