"""Zero-knowledge cryptography and invite-code utilities with byte-for-byte parity to Slate.

Replicates Slate's `src/utils/crypto.ts` and `src/store.tsx` (`formatSyncKey`, `getSyncRoomId`):
- Room ID: first 32 lowercase hex chars of SHA-256(sync_key.encode("utf-8"))
- V2 format: "v2:" + base64(salt[16] || iv[12] || AES-256-GCM(plaintext_utf8_json, tag_16))
  with PBKDF2-HMAC-SHA256(600_000 iterations, 32-byte key)
- Legacy V1 format: base64(iv[12] || AES-256-GCM(plaintext_utf8_json, tag_16))
  with PBKDF2-HMAC-SHA256(salt=b"ntg-notes-salt-12345", 100_000 iterations, 32-byte key)
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .const import (
    CRYPTO_KEY_LENGTH,
    CRYPTO_LEGACY_IV_LENGTH,
    CRYPTO_LEGACY_ITERATIONS,
    CRYPTO_LEGACY_SALT,
    CRYPTO_V2_ITERATIONS,
    CRYPTO_V2_IV_LENGTH,
    CRYPTO_V2_PREFIX,
    CRYPTO_V2_SALT_LENGTH,
)

_NTG_CODE_RE = re.compile(r"NTG-[A-Z0-9]{4}-[A-Z0-9]{4}", re.IGNORECASE)
_TEAM_CODE_RE = re.compile(r"TEAM-[A-Z0-9]{4}-[A-Z0-9]{4}", re.IGNORECASE)
_UNICODE_DASHES_RE = re.compile(r"[\u2010-\u2015\u2212]")
_NON_ALNUM_RE = re.compile(r"[^A-Z0-9]")
_NON_FALLBACK_RE = re.compile(r"[^A-Za-z0-9-]")
_BASE36_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"


class SlateCryptoError(Exception):
    """Raised when encrypting or decrypting Slate payloads fails."""


class InvalidInviteCodeError(ValueError):
    """Raised when an invite/sync code is malformed or unsupported."""


def is_team_invite_code(raw_key: str) -> bool:
    """Return True if the input looks like a Team Workspace invite code (TEAM-XXXX-XXXX)."""
    if not raw_key:
        return False
    return bool(_TEAM_CODE_RE.search(raw_key.strip()))


def format_sync_key(raw_key: str) -> str:
    """Normalize a raw Slate project share/sync code identically to Slate's formatSyncKey()."""
    if not raw_key or not isinstance(raw_key, str):
        return ""

    trimmed = raw_key.strip()
    if not trimmed:
        return ""

    # Support JSON payloads scanned from QR codes: {"syncKey": "..."}, {"key": "..."}, {"code": "..."}
    if trimmed.startswith("{") and trimmed.endswith("}"):
        try:
            parsed = json.loads(trimmed)
            if isinstance(parsed, dict):
                for field in ("syncKey", "key", "code"):
                    val = parsed.get(field)
                    if isinstance(val, str) and val.strip():
                        return format_sync_key(val)
        except (ValueError, TypeError):
            pass

    # Direct match for standard NTG-XXXX-XXXX anywhere inside a string or URL
    match = _NTG_CODE_RE.search(trimmed)
    if match:
        return match.group(0).upper()

    # Strip non-alphanumeric characters
    clean = _NON_ALNUM_RE.sub("", trimmed.upper())

    # 11 chars starting with NTG (e.g. NTG4A9B2E8F)
    if clean.startswith("NTG") and len(clean) == 11:
        return f"NTG-{clean[3:7]}-{clean[7:11]}"

    # 8 bare code characters (e.g. 4A9B2E8F or 4a9b-2e8f)
    if len(clean) == 8:
        return f"NTG-{clean[0:4]}-{clean[4:8]}"

    # Fallback for custom or legacy keys
    normalized = _UNICODE_DASHES_RE.sub("-", trimmed)
    normalized = _NON_FALLBACK_RE.sub("", normalized).upper()
    return normalized


def build_candidate_sync_keys(raw_key: str) -> list[str]:
    """Build ordered, deduplicated lookup candidate keys matching Slate's joinProject()."""
    if not raw_key or not isinstance(raw_key, str):
        return []
    raw_trimmed = raw_key.strip()
    if not raw_trimmed:
        return []

    formatted = format_sync_key(raw_trimmed)
    candidates: list[str] = []
    for key in (formatted, raw_trimmed.upper(), raw_trimmed):
        if key and key not in candidates:
            candidates.append(key)
    return candidates


def validate_invite_code(raw_key: str) -> str:
    """Validate and normalize a Slate project sync code.

    Raises InvalidInviteCodeError for empty, malformed, or TEAM-* invite codes.
    """
    if not raw_key or not isinstance(raw_key, str) or not raw_key.strip():
        raise InvalidInviteCodeError("Empty invite code")

    if is_team_invite_code(raw_key):
        raise InvalidInviteCodeError(
            "Team workspace invite codes (TEAM-XXXX-XXXX) require account authentication; "
            "use a Slate project share code (NTG-XXXX-XXXX)."
        )

    formatted = format_sync_key(raw_key)
    # Require either standard NTG-XXXX-XXXX or a legacy/custom key of at least 6 alnum chars
    alnum_count = len(_NON_ALNUM_RE.sub("", formatted))
    if not formatted or alnum_count < 6:
        raise InvalidInviteCodeError("Invalid Slate invite/sync code format")

    return formatted


def get_sync_room_id(sync_key: str) -> str:
    """Compute the 32-char lowercase hex room ID from a sync key (SHA-256 prefix)."""
    digest = hashlib.sha256(sync_key.encode("utf-8")).hexdigest()
    return digest[:32].lower()


def generate_slate_id() -> str:
    """Generate a 9-character base-36 ID matching Slate's Math.random().toString(36).substring(2, 11)."""
    return "".join(secrets.choice(_BASE36_ALPHABET) for _ in range(9))


def _derive_key_pbkdf2(password: str, salt: bytes, iterations: int) -> bytes:
    """Derive a 256-bit AES key using PBKDF2-HMAC-SHA256 (OpenSSL C implementation in stdlib)."""
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
        dklen=CRYPTO_KEY_LENGTH,
    )


def encrypt_data_sync(data: Any, password: str) -> str:
    """Encrypt JSON-serializable data into Slate's v2 AES-256-GCM format (blocking CPU helper)."""
    try:
        salt = os.urandom(CRYPTO_V2_SALT_LENGTH)
        iv = os.urandom(CRYPTO_V2_IV_LENGTH)
        key = _derive_key_pbkdf2(password, salt, CRYPTO_V2_ITERATIONS)

        plaintext = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ciphertext = AESGCM(key).encrypt(iv, plaintext, None)

        payload = salt + iv + ciphertext
        return CRYPTO_V2_PREFIX + base64.b64encode(payload).decode("ascii")
    except Exception as err:
        raise SlateCryptoError(f"Failed to encrypt Slate payload: {err}") from err


def decrypt_data_sync(encrypted_value: str, password: str) -> Any:
    """Decrypt a Slate v2 or legacy v1 encrypted payload back into Python objects (blocking CPU helper)."""
    if not isinstance(encrypted_value, str) or not encrypted_value:
        raise SlateCryptoError("Encrypted payload is empty or not a string")

    try:
        if encrypted_value.startswith(CRYPTO_V2_PREFIX):
            raw = base64.b64decode(encrypted_value[len(CRYPTO_V2_PREFIX) :], validate=True)
            min_len = CRYPTO_V2_SALT_LENGTH + CRYPTO_V2_IV_LENGTH + 16  # 16-byte GCM tag
            if len(raw) < min_len:
                raise SlateCryptoError("V2 encrypted payload is truncated")

            salt = raw[:CRYPTO_V2_SALT_LENGTH]
            iv = raw[CRYPTO_V2_SALT_LENGTH : CRYPTO_V2_SALT_LENGTH + CRYPTO_V2_IV_LENGTH]
            ciphertext = raw[CRYPTO_V2_SALT_LENGTH + CRYPTO_V2_IV_LENGTH :]
            key = _derive_key_pbkdf2(password, salt, CRYPTO_V2_ITERATIONS)
        else:
            raw = base64.b64decode(encrypted_value, validate=True)
            min_len = CRYPTO_LEGACY_IV_LENGTH + 16
            if len(raw) < min_len:
                raise SlateCryptoError("Legacy encrypted payload is truncated")

            iv = raw[:CRYPTO_LEGACY_IV_LENGTH]
            ciphertext = raw[CRYPTO_LEGACY_IV_LENGTH :]
            key = _derive_key_pbkdf2(password, CRYPTO_LEGACY_SALT, CRYPTO_LEGACY_ITERATIONS)

        plaintext = AESGCM(key).decrypt(iv, ciphertext, None)
        return json.loads(plaintext.decode("utf-8"))
    except SlateCryptoError:
        raise
    except (InvalidTag, ValueError, UnicodeDecodeError) as err:
        raise SlateCryptoError("Decryption failed: invalid key or corrupted payload") from err


async def async_encrypt_data(data: Any, password: str) -> str:
    """Non-blocking wrapper around encrypt_data_sync using a worker thread."""
    return await asyncio.to_thread(encrypt_data_sync, data, password)


async def async_decrypt_data(encrypted_value: str, password: str) -> Any:
    """Non-blocking wrapper around decrypt_data_sync using a worker thread."""
    return await asyncio.to_thread(decrypt_data_sync, encrypted_value, password)
