"""Tests for the local Fernet credential vault, permissions, masking, and API safety."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    FernetCredentialEncryptor,
    extract_credential_hint,
    mask_credential,
    safe_credential_hint,
)
from app.db.models import Account


def test_fernet_roundtrip_and_key_file_permissions(tmp_path: Path) -> None:
    """Auto-generated key persists with 0600 POSIX permissions and reloads cleanly."""
    key_file = tmp_path / "vault" / ".agentcorp.key"
    encryptor = FernetCredentialEncryptor(key_file=key_file)

    assert key_file.exists()
    mode = stat.S_IMODE(key_file.stat().st_mode)
    assert mode == 0o600

    payload = {"api_key": "sk-proj-super-secret-value-9f2a", "default_model": "gpt-4o-mini"}
    ciphertext = encryptor.encrypt_dict(payload)
    assert "sk-proj-super-secret-value-9f2a" not in ciphertext

    reloaded = FernetCredentialEncryptor(key_file=key_file)
    assert reloaded.decrypt_dict(ciphertext) == payload


def test_explicit_env_master_key_takes_precedence(tmp_path: Path) -> None:
    """Explicit master key bypasses generating or reading the key file."""
    explicit_key = Fernet.generate_key().decode("ascii")
    key_file = tmp_path / "should_not_exist.key"
    encryptor = FernetCredentialEncryptor(secret_key=explicit_key, key_file=key_file)

    token = encryptor.encrypt("hello-vault")
    assert encryptor.decrypt(token) == "hello-vault"
    assert not key_file.exists()


def test_mask_credential_variants() -> None:
    """Secret masking should redact sensitive middle characters safely."""
    assert mask_credential("short") == "****"
    assert mask_credential("12345678") == "****"
    assert mask_credential("sk-proj-abcdefgh9f2a") == "sk-proj-****9f2a"
    assert mask_credential("AIzaSyDummyExampleKey1234") == "AIza****1234"
    assert mask_credential("ghp_1234567890abcd") == "ghp_****abcd"
    assert mask_credential("customsecretvalue9999") == "cus****9999"


def test_extract_and_safe_hint_on_key_mismatch(tmp_path: Path) -> None:
    """Hint helper gracefully handles key mismatches without throwing or leaking secrets."""
    enc_a = FernetCredentialEncryptor(key_file=tmp_path / "a.key")
    enc_b = FernetCredentialEncryptor(key_file=tmp_path / "b.key")

    blob = enc_a.encrypt_dict({"api_key": "sk-proj-testvalue1234"})
    assert safe_credential_hint(enc_a, blob) == (True, "sk-proj-****1234")
    assert safe_credential_hint(enc_b, blob) == (True, "**** (key mismatch)")
    assert safe_credential_hint(enc_a, None) == (False, None)
    assert extract_credential_hint({"cli_command": ["/usr/bin/gemini", "--prompt"]}) == (
        "cli:gemini"
    )
    assert extract_credential_hint({"mock_mode": "slow"}) == "mock:slow"


@pytest.mark.asyncio
async def test_api_never_leaks_plaintext_or_ciphertext(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Account API responses must never expose plaintext secrets or Fernet tokens."""
    secret = "sk-proj-topsecretvalue8877"
    create_resp = await client.post(
        "/api/v1/accounts",
        json={
            "label": "openai-sec-test",
            "provider": "openai_compatible",
            "auth_type": "api_key",
            "pool_names": ["default"],
            "credentials": {"api_key": secret},
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    account_id = created["id"]

    # DB holds encrypted blob, not plaintext.
    db_account = await db_session.get(Account, account_id)
    assert db_account is not None
    assert db_account.encrypted_credentials is not None
    assert secret not in db_account.encrypted_credentials

    # Check POST, GET list, and GET detail responses.
    list_resp = await client.get("/api/v1/accounts")
    detail_resp = await client.get(f"/api/v1/accounts/{account_id}")
    for raw_text, body in [
        (create_resp.text, created),
        (list_resp.text, list_resp.json()[0]),
        (detail_resp.text, detail_resp.json()),
    ]:
        assert secret not in raw_text
        assert db_account.encrypted_credentials not in raw_text
        assert "encrypted_credentials" not in body
        assert body["has_credentials"] is True
        assert body["credential_hint"] == "sk-proj-****8877"

    # Confirm no extra plaintext stored elsewhere.
    rows = (await db_session.execute(select(Account))).scalars().all()
    assert len(rows) == 1
