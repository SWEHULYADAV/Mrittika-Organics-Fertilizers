from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


def _fernet() -> Fernet:
    # Prefer the dedicated MFA_ENCRYPTION_KEY so SECRET_KEY rotation does not
    # permanently lock every administrator out of their TOTP secrets.
    key_material = get_settings().mfa_encryption_key or get_settings().secret_key
    digest = hashlib.sha256(key_material.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode("ascii")).decode("ascii")


def decrypt_secret(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("ascii")
    except (InvalidToken, ValueError) as exc:
        raise ValueError("MFA secret could not be decrypted") from exc


def _secret_bytes(secret: str) -> bytes:
    padded = secret + "=" * ((8 - len(secret) % 8) % 8)
    return base64.b32decode(padded, casefold=True)


def totp_code(secret: str, *, timestamp: int | None = None, period: int = 30, digits: int = 6) -> str:
    counter = int((timestamp if timestamp is not None else time.time()) // period)
    digest = hmac.new(_secret_bytes(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(binary % (10**digits)).zfill(digits)


def verify_totp(secret: str, code: str, *, timestamp: int | None = None) -> bool:
    clean = "".join(char for char in code if char.isdigit())
    if len(clean) != 6:
        return False
    now = int(timestamp if timestamp is not None else time.time())
    return any(hmac.compare_digest(totp_code(secret, timestamp=now + offset * 30), clean) for offset in (-1, 0, 1))


def provisioning_uri(*, secret: str, email: str, issuer: str) -> str:
    label = quote(f"{issuer}:{email}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"


def _recovery_hash(code: str) -> str:
    material = f"{get_settings().secret_key}:{code.strip().upper()}".encode()
    return hashlib.sha256(material).hexdigest()


def generate_recovery_codes(count: int = 8) -> tuple[list[str], list[str]]:
    raw = [f"{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}" for _ in range(count)]
    return raw, [_recovery_hash(code) for code in raw]


def consume_recovery_code(stored_hashes: list[str], supplied: str) -> tuple[bool, list[str]]:
    candidate = _recovery_hash(supplied)
    remaining = list(stored_hashes or [])
    for index, stored in enumerate(remaining):
        if hmac.compare_digest(stored, candidate):
            remaining.pop(index)
            return True, remaining
    return False, remaining
