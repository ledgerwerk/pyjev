"""Built-in and configured provider profiles."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .capabilities import ProviderCapabilities

TYPESAFE_CAPABILITIES = ProviderCapabilities(
    primitives=frozenset({"noul", "choice", "score", "box"}),
    structured_entries=True,
    bundles=True,
    assets=True,
    images=True,
    max_choice_options=255,
    max_score_levels=10,
    model_listing=True,
)

SYSTEM_ONE_CAPABILITIES = ProviderCapabilities(
    primitives=frozenset({"noul", "choice", "score"}),
    structured_entries=True,
    bundles=True,
    max_choice_options=255,
    max_score_levels=10,
)

LIQUID_CAPABILITIES = SYSTEM_ONE_CAPABILITIES


class ProviderConfigError(ValueError):
    """A provider profile is invalid or incomplete."""


@dataclass(frozen=True, slots=True)
class ProviderProfile:
    name: str
    adapter: str
    base_url: str | None = None
    credential_env: str | None = None
    default_model: str | None = None
    capabilities: ProviderCapabilities = field(default_factory=lambda: SYSTEM_ONE_CAPABILITIES)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", self.name):
            raise ProviderConfigError("provider profile name must be a lowercase identifier")
        if self.adapter not in {"typesafe-sdk", "system-one-sdk"}:
            raise ProviderConfigError(f"unsupported provider adapter {self.adapter!r}")
        if self.adapter == "system-one-sdk" and self.base_url is None:
            raise ProviderConfigError("System One provider profiles require a base URL")
        if self.base_url is not None:
            parsed = urlsplit(self.base_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ProviderConfigError("provider base URL must be an absolute HTTP or HTTPS URL")
            if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
                raise ProviderConfigError("provider base URL must not contain credentials or query parameters")
        if self.credential_env is not None and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.credential_env):
            raise ProviderConfigError("provider credential environment variable name is invalid")
        if self.default_model is not None and not self.default_model.strip():
            raise ProviderConfigError("provider default model must be a nonempty string")

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "adapter": self.adapter,
            "base_url": self.base_url,
            "credential_env": self.credential_env,
            "default_model": self.default_model,
            **self.capabilities.to_dict(),
        }


BUILTIN_PROVIDER_PROFILES = (
    ProviderProfile(
        name="typesafe",
        adapter="typesafe-sdk",
        credential_env="TYPESAFE_API_KEY",
        capabilities=TYPESAFE_CAPABILITIES,
    ),
    ProviderProfile(
        name="liquid",
        adapter="system-one-sdk",
        base_url="https://api.liquid.ai/decisions",
        credential_env="LIQUID_API_KEY",
        capabilities=LIQUID_CAPABILITIES,
    ),
)
