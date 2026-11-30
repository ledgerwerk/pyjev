"""API-key lookup and provider-specific keyring or user-file storage."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICE_NAME = "pyjev"
USERNAME = "typesafe-api-key"
ENV_NAME = "TYPESAFE_API_KEY"
LIQUID_ENV_NAME = "LIQUID_API_KEY"


class CredentialError(RuntimeError):
    """Credential storage or retrieval failed."""


def _nonempty(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _provider_name(provider: str) -> str:
    if not isinstance(provider, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", provider):
        raise CredentialError("provider name must be a lowercase identifier")
    return provider


def _environment_name(provider: str, env_name: str | None) -> str | None:
    if env_name is not None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env_name):
            raise CredentialError("credential environment variable name is invalid")
        return env_name
    return {"typesafe": ENV_NAME, "liquid": LIQUID_ENV_NAME}.get(provider)


def _keyring_username(provider: str) -> str:
    return USERNAME if provider == "typesafe" else f"{provider}-api-key"


def credential_file_path(provider: str = "typesafe") -> Path:
    """Return the provider's user-level plaintext credential path."""
    provider = _provider_name(provider)
    xdg = os.getenv("XDG_CONFIG_HOME")
    if xdg:
        base = Path(xdg).expanduser()
        if base.is_absolute():
            root = base / "pyjev"
        else:
            root = Path.home() / ".config" / "pyjev"
    else:
        root = Path.home() / ".config" / "pyjev"
    if provider == "typesafe":
        return root / "credentials"
    return root / "credentials.d" / provider


def _read_file_api_key(provider: str = "typesafe") -> str | None:
    path = credential_file_path(provider)
    try:
        return _nonempty(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise CredentialError(f"Could not read credential file {path}: {exc}") from exc


def get_api_key(
    explicit: str | None = None,
    *,
    provider: str = "typesafe",
    env_name: str | None = None,
) -> str | None:
    """Resolve an API key: explicit argument, provider environment, keyring, then file."""
    provider = _provider_name(provider)
    if key := _nonempty(explicit):
        return key
    environment = _environment_name(provider, env_name)
    if environment is not None and (key := _nonempty(os.getenv(environment))):
        return key
    try:
        if key := _nonempty(keyring.get_password(SERVICE_NAME, _keyring_username(provider))):
            return key
    except KeyringError:
        pass
    return _read_file_api_key(provider)


def set_api_key(api_key: str, *, provider: str = "typesafe") -> None:
    """Store a provider API key in the OS keyring only."""
    provider = _provider_name(provider)
    key = _nonempty(api_key)
    if key is None:
        raise CredentialError("API key cannot be empty.")
    try:
        keyring.set_password(SERVICE_NAME, _keyring_username(provider), key)
    except KeyringError as exc:
        raise CredentialError(f"Could not store the API key in the OS keyring: {exc}") from exc


def set_file_api_key(api_key: str, *, provider: str = "typesafe") -> Path:
    """Store a provider API key in its user-level plaintext credential file."""
    provider = _provider_name(provider)
    key = _nonempty(api_key)
    if key is None:
        raise CredentialError("API key cannot be empty.")

    path = credential_file_path(provider)
    temporary_path: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            directories = (path.parent, path.parent.parent) if provider != "typesafe" else (path.parent,)
            for directory in directories:
                try:
                    directory.chmod(0o700)
                except OSError:
                    pass

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            if os.name != "nt":
                try:
                    temporary_path.chmod(0o600)
                except OSError:
                    pass
            temporary.write(f"{key}\n")
            temporary.flush()
            os.fsync(temporary.fileno())

        os.replace(temporary_path, path)
        temporary_path = None
        if os.name != "nt":
            try:
                path.chmod(0o600)
            except OSError:
                pass
    except OSError as exc:
        raise CredentialError(f"Could not store the API key in {path}: {exc}") from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink()
            except OSError:
                pass
    return path


def _delete_file_api_key(provider: str = "typesafe") -> bool:
    path = credential_file_path(provider)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise CredentialError(f"Could not delete credential file {path}: {exc}") from exc


def delete_api_key(provider: str = "typesafe") -> bool:
    """Delete one provider's keyring credential and plaintext fallback file."""
    provider = _provider_name(provider)
    keyring_removed = False
    keyring_error: KeyringError | None = None
    try:
        keyring.delete_password(SERVICE_NAME, _keyring_username(provider))
        keyring_removed = True
    except PasswordDeleteError:
        pass
    except KeyringError as exc:
        keyring_error = exc

    file_removed = _delete_file_api_key(provider)
    if keyring_error is not None and not file_removed:
        raise CredentialError(f"Could not access the OS keyring: {keyring_error}") from keyring_error
    return keyring_removed or file_removed


def credential_source(provider: str = "typesafe", *, env_name: str | None = None) -> str:
    """Return the effective provider credential source without exposing its value."""
    provider = _provider_name(provider)
    environment = _environment_name(provider, env_name)
    if environment is not None and _nonempty(os.getenv(environment)):
        return "environment"
    try:
        if _nonempty(keyring.get_password(SERVICE_NAME, _keyring_username(provider))):
            return "keyring"
    except KeyringError:
        pass
    if _read_file_api_key(provider) is not None:
        return "file"
    return "missing"
