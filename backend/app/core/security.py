"""Local Fernet encrypted credential vault and secret masking helpers."""

from __future__ import annotations

import json
import os
import stat
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

_KNOWN_PREFIXES = (
    "sk-proj-",
    "sk-ant-",
    "sk-or-",
    "sk-",
    "gho_",
    "ghp_",
    "github_pat_",
    "AIza",
)

_SECRET_HINT_KEYS = ("api_key", "oauth_token", "token", "access_token")


class CredentialEncryptor(ABC):
    """Abstract interface for symmetric credential encryption at rest."""

    @abstractmethod
    def encrypt(self, plaintext: str) -> str:
        """Encrypt a plaintext secret string and return an opaque ciphertext."""

    @abstractmethod
    def decrypt(self, ciphertext: str) -> str:
        """Decrypt a previously encrypted ciphertext string back to plaintext."""

    @abstractmethod
    def encrypt_dict(self, payload: dict[str, Any]) -> str:
        """Serialize and encrypt a credentials JSON dictionary."""

    @abstractmethod
    def decrypt_dict(self, ciphertext: str) -> dict[str, Any]:
        """Decrypt and deserialize a credentials JSON dictionary."""


def _enforce_private_permissions(path: Path) -> None:
    """Ensure the master key file is readable/writable only by its owner (0600)."""
    try:
        current_mode = stat.S_IMODE(path.stat().st_mode)
        if current_mode != 0o600:
            os.chmod(path, 0o600)
    except OSError:
        # Best-effort on filesystems without POSIX mode semantics.
        pass


def resolve_master_key(
    configured_key: str | bytes | None = None,
    key_file: Path | None = None,
) -> bytes:
    """Resolve and validate the Fernet master key.

    Resolution order:
    1. Explicit `configured_key` (`AGENTCORP_MASTER_KEY` env / `.env`).
    2. Persisted local key file (default: `data/.agentcorp.key`, created with `0600` perms).
    """
    if configured_key is not None:
        raw_configured = (
            configured_key.encode("utf-8") if isinstance(configured_key, str) else configured_key
        ).strip()
        if raw_configured:
            # Validate immediately so malformed keys fail fast at startup.
            Fernet(raw_configured)
            return raw_configured

    if key_file is None:
        raise ValueError("Either `configured_key` or `key_file` must be provided.")

    if key_file.exists():
        stored_key = key_file.read_bytes().strip()
        if not stored_key:
            raise ValueError(f"Master key file '{key_file}' is empty.")
        _enforce_private_permissions(key_file)
        Fernet(stored_key)
        return stored_key

    key_file.parent.mkdir(parents=True, exist_ok=True)
    generated_key = Fernet.generate_key()
    fd = os.open(
        str(key_file),
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        0o600,
    )
    with os.fdopen(fd, "wb") as handle:
        handle.write(generated_key)
        handle.write(b"\n")
    _enforce_private_permissions(key_file)
    return generated_key


class FernetCredentialEncryptor(CredentialEncryptor):
    """Authenticated symmetric encryption backed by `cryptography.fernet.Fernet`."""

    def __init__(
        self,
        secret_key: str | bytes | None = None,
        key_file: Path | None = None,
    ) -> None:
        resolved_key = resolve_master_key(configured_key=secret_key, key_file=key_file)
        self._fernet = Fernet(resolved_key)

    def encrypt(self, plaintext: str) -> str:
        """Encrypt a UTF-8 plaintext string into a base64url Fernet token."""
        token = self._fernet.encrypt(plaintext.encode("utf-8"))
        return token.decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        """Decrypt a Fernet token back to UTF-8 plaintext."""
        plaintext = self._fernet.decrypt(ciphertext.encode("ascii"))
        return plaintext.decode("utf-8")

    def encrypt_dict(self, payload: dict[str, Any]) -> str:
        """Serialize a credential mapping canonically and encrypt it."""
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return self.encrypt(serialized)

    def decrypt_dict(self, ciphertext: str) -> dict[str, Any]:
        """Decrypt a Fernet token and parse it back into a credential mapping."""
        decoded = json.loads(self.decrypt(ciphertext))
        if not isinstance(decoded, dict):
            raise ValueError("Decrypted credentials payload must be a JSON object.")
        return decoded


def mask_credential(raw_value: str) -> str:
    """Return a safe masked preview of a secret value (e.g., `sk-proj-****9f2a`)."""
    value = raw_value.strip()
    if len(value) <= 8:
        return "****"

    tail = value[-4:]
    for prefix in _KNOWN_PREFIXES:
        if value.startswith(prefix) and len(value) > len(prefix) + 4:
            return f"{prefix}****{tail}"

    if len(value) >= 11:
        return f"{value[:3]}****{tail}"
    return f"****{tail}"


def extract_credential_hint(credentials: dict[str, Any] | None) -> str | None:
    """Derive a non-sensitive display hint from a decrypted credentials mapping."""
    if not credentials:
        return None

    for key in _SECRET_HINT_KEYS:
        val = credentials.get(key)
        if isinstance(val, str) and val.strip():
            return mask_credential(val)

    cli_command = credentials.get("cli_command")
    if isinstance(cli_command, list) and cli_command:
        return f"cli:{Path(str(cli_command[0])).name}"

    mock_mode = credentials.get("mock_mode")
    if isinstance(mock_mode, str) and mock_mode.strip():
        return f"mock:{mock_mode.strip()}"

    if credentials.get("env"):
        return "env:configured"

    return None


def safe_credential_hint(
    encryptor: CredentialEncryptor,
    encrypted_credentials: str | None,
) -> tuple[bool, str | None]:
    """Return `(has_credentials, credential_hint)` without ever raising or leaking secrets."""
    has_creds, hint, _default_model = safe_credential_summary(encryptor, encrypted_credentials)
    return has_creds, hint


def safe_credential_summary(
    encryptor: CredentialEncryptor,
    encrypted_credentials: str | None,
) -> tuple[bool, str | None, str | None]:
    """Return `(has_credentials, credential_hint, default_model)` safely."""
    if not encrypted_credentials:
        return False, None, None

    try:
        credentials = encryptor.decrypt_dict(encrypted_credentials)
    except (InvalidToken, ValueError, json.JSONDecodeError):
        return True, "**** (key mismatch)", None

    raw_model = credentials.get("default_model")
    default_model = (
        raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None
    )
    return True, extract_credential_hint(credentials), default_model
