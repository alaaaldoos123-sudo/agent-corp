"""Security boundary for encrypting provider credentials at rest (Phase 1)."""

from __future__ import annotations

from abc import ABC, abstractmethod


class CredentialEncryptor(ABC):
    """Abstract interface for symmetric credential encryption at rest."""

    @abstractmethod
    def encrypt(self, plaintext: str) -> str:
        """Encrypt a plaintext secret string and return an opaque ciphertext."""

    @abstractmethod
    def decrypt(self, ciphertext: str) -> str:
        """Decrypt a previously encrypted ciphertext string back to plaintext."""


class FernetCredentialEncryptor(CredentialEncryptor):
    """Phase 1 stub for local Fernet (AES-128-CBC + HMAC-SHA256) encryption.

    In Phase 1, `cryptography.fernet.Fernet` will back this implementation using
    a locally generated key supplied via `ENCRYPTION_KEY` or the OS keychain.
    """

    def __init__(self, secret_key: str | None = None) -> None:
        self._secret_key = secret_key

    def encrypt(self, plaintext: str) -> str:
        raise NotImplementedError("Fernet credential encryption will be implemented in Phase 1.")

    def decrypt(self, ciphertext: str) -> str:
        raise NotImplementedError("Fernet credential encryption will be implemented in Phase 1.")
