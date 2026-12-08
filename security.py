"""Cryptographic PIN generation, PBKDF2 hashing, and security constants for PrintFlow."""

from __future__ import annotations

import hashlib
import hmac
import secrets

PBKDF2_ALGORITHM = "sha256"
PBKDF2_ITERATIONS = 200_000
SALT_BYTES = 16

PIN_LENGTH = 6
PIN_MAX_FAILED_ATTEMPTS = 5
PIN_LOCKOUT_MINUTES = 15
TICKET_VERIFY_EXPIRY_SECONDS = 300
DEMO_PIN = "123456"
DUMMY_PIN_HASH = (
    "pbkdf2_sha256$200000$e980e7a1c656e3a73bfed8aa3f53cdf7$"
    "a2a03102adabbb37e2925631e1eaf6dbfe84f96f02771821b98a1769ac73e016"
)

ADMIN_LOGIN_MAX_ATTEMPTS = 5
ADMIN_LOGIN_LOCKOUT_MINUTES = 5

CANCELLATION_REASONS = (
    "Uploaded wrong document",
    "Incorrect page count or print settings",
    "Long waiting time",
    "No longer needed",
    "Other",
)


def generate_pickup_pin() -> str:
    """Generate a cryptographically secure random 6-digit Pickup PIN (preserving leading zeros)."""
    number = secrets.randbelow(1_000_000)
    return f"{number:06d}"


def validate_pin_format(pin: str) -> str:
    """Validate that a Pickup PIN consists of exactly 6 numeric digits."""
    cleaned = str(pin).strip()
    if len(cleaned) != PIN_LENGTH or not cleaned.isdigit():
        raise ValueError("Pickup PIN must be exactly 6 numeric digits.")
    return cleaned


def hash_secret(plain_value: str) -> str:
    """Hash a secret (such as a 6-digit Pickup PIN) with a random per-record salt using PBKDF2-HMAC-SHA256."""
    if not plain_value:
        raise ValueError("Secret value cannot be empty.")
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        plain_value.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_{PBKDF2_ALGORITHM}${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_secret(plain_value: str, stored_hash: str) -> bool:
    """Verify a plain-text secret against a stored PBKDF2-HMAC-SHA256 salted hash."""
    if not plain_value or not stored_hash:
        return False
    try:
        scheme, iter_str, salt_hex, expected_hex = stored_hash.split("$", 3)
        if scheme != f"pbkdf2_{PBKDF2_ALGORITHM}":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected_digest = bytes.fromhex(expected_hex)
    except (ValueError, TypeError):
        return False

    computed_digest = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        plain_value.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(computed_digest, expected_digest)
