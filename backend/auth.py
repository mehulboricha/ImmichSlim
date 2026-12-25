"""Authentication, PBKDF2 password hashing, and HMAC-signed session tokens for ImmichSlim."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

SESSION_COOKIE_NAME = "immichslim_session"
PBKDF2_ITERATIONS = 200_000


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random 16-byte salt."""
    salt_bytes = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt_bytes.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2 hash using constant-time comparison."""
    if not stored_hash or "$" not in stored_hash:
        return False
    try:
        scheme, iter_s, salt_hex, dk_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_s)
        salt_bytes = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        computed = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, iterations)
        return hmac.compare_digest(computed, expected)
    except Exception:
        return False


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(data: str) -> bytes:
    padding = "=" * ((4 - len(data) % 4) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_session_token(username: str, secret: str, ttl_hours: int = 168) -> str:
    """Create an HMAC-SHA256 signed session token with expiration."""
    now = int(time.time())
    payload = {
        "sub": username,
        "iat": now,
        "exp": now + max(1, ttl_hours) * 3600,
        "jti": secrets.token_hex(8),
    }
    payload_b64 = _b64u_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64u_encode(sig)}"


def verify_session_token(token: str | None, secret: str) -> dict[str, Any] | None:
    """Verify HMAC signature and expiration on a session token. Returns payload or None."""
    if not token or not secret or "." not in token:
        return None
    try:
        payload_b64, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
        provided_sig = _b64u_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        payload = json.loads(_b64u_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


class LoginRateLimiter:
    """In-memory per-IP & per-username progressive cooldown after failed logins."""

    def __init__(self, max_attempts: int = 5) -> None:
        self.max_attempts = max_attempts
        self._failures: dict[str, tuple[int, float]] = {}

    def check_allowed(self, ip: str, username: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_sec)."""
        now = time.time()
        max_wait = 0
        for key in (f"ip:{ip}", f"user:{username.lower()}"):
            count, unlock_at = self._failures.get(key, (0, 0.0))
            if unlock_at > now:
                max_wait = max(max_wait, int(unlock_at - now) + 1)
        if max_wait > 0:
            return False, max_wait
        return True, 0

    def record_failure(self, ip: str, username: str) -> None:
        now = time.time()
        for key in (f"ip:{ip}", f"user:{username.lower()}"):
            count, _ = self._failures.get(key, (0, 0.0))
            count += 1
            cooldown = 0.0
            if count >= self.max_attempts:
                step = min(4, count - self.max_attempts)
                cooldown = float(15 * (2**step))
            self._failures[key] = (count, now + cooldown)

    def record_success(self, ip: str, username: str) -> None:
        self._failures.pop(f"ip:{ip}", None)
        self._failures.pop(f"user:{username.lower()}", None)
