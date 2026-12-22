"""Stdlib scrypt password hashing, constant-time verification, and email validation helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_SALT_BYTES = 16
SCRYPT_MAXMEM = 64 * 1024 * 1024

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 1024

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(email: str) -> str:
    """Trim whitespace and lowercase an email address."""
    return str(email or "").strip().lower()


def validate_email(email: str) -> str:
    """Normalize and validate basic email format without external dependencies."""
    normalized = normalize_email(email)
    if not normalized or len(normalized) > 254 or not _EMAIL_RE.match(normalized):
        raise ValueError("Invalid email address.")
    return normalized


def validate_password(password: str) -> str:
    """Validate password length bounds without stripping characters."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must not exceed {MAX_PASSWORD_BYTES} UTF-8 bytes.")
    return password


def hash_password(password: str) -> str:
    """Hash a password using stdlib scrypt with a per-user 16-byte random salt."""
    salt = secrets.token_bytes(SCRYPT_SALT_BYTES)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=SCRYPT_DKLEN,
    )
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    dk_b64 = base64.urlsafe_b64encode(dk).decode("ascii")
    return f"$scrypt$n={SCRYPT_N}$r={SCRYPT_R}$p={SCRYPT_P}${salt_b64}${dk_b64}"


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify a password against an encoded scrypt hash in constant time."""
    if not isinstance(password, str) or not isinstance(encoded_hash, str):
        return False
    parts = encoded_hash.split("$")
    # Format: ["", "scrypt", "n=...", "r=...", "p=...", "<salt_b64>", "<dk_b64>"]
    if len(parts) != 7 or parts[0] != "" or parts[1] != "scrypt":
        return False
    try:
        params: dict[str, int] = {}
        for item in parts[2:5]:
            key, raw_val = item.split("=", 1)
            params[key] = int(raw_val)
        n = params["n"]
        r = params["r"]
        p = params["p"]
        if n <= 1 or (n & (n - 1)) != 0 or r <= 0 or p <= 0:
            return False
        salt = base64.urlsafe_b64decode(parts[5].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[6].encode("ascii"))
        if not salt or not expected:
            return False
        maxmem = max(SCRYPT_MAXMEM, 128 * n * r * 2)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=maxmem,
            dklen=len(expected),
        )
    except (KeyError, ValueError, TypeError, OverflowError):
        return False
    return hmac.compare_digest(derived, expected)


DUMMY_PASSWORD_HASH: str = hash_password("kizoven-constant-time-dummy-guard")
