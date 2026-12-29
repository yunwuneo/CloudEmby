"""Security primitives: password hashing, token hashing, Fernet credential cipher, redaction."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import secrets
import string
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2 hash."""
    if not password or not password_hash:
        return False
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Return True if the Argon2 hash parameters should be upgraded."""
    try:
        return _password_hasher.check_needs_rehash(password_hash)
    except (InvalidHashError, VerificationError):
        return True


def generate_token(nbytes: int = 32) -> str:
    """Generate a high-entropy URL-safe opaque token."""
    return secrets.token_urlsafe(nbytes)


def generate_password(length: int = 20) -> str:
    """Generate a cryptographically secure random password."""
    alphabet = string.ascii_letters + string.digits + "-_!@#%"
    return "".join(secrets.choice(alphabet) for _ in range(max(16, length)))


def hash_token(token: str) -> str:
    """Compute SHA-256 hex digest of an opaque token for database storage."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mask_secret(value: str | None, keep: int = 4) -> str:
    """Mask a secret value showing at most the trailing `keep` characters."""
    if not value:
        return ""
    if keep <= 0 or len(value) <= keep:
        return "••••"
    return f"••••{value[-keep:]}"


def redact_url(url: str) -> str:
    """Redact query parameter values and userinfo credentials from a URL for safe logging."""
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<invalid-url>"

    netloc = parts.netloc
    if "@" in netloc:
        _, host_part = netloc.rsplit("@", 1)
        netloc = f"***@{host_part}"

    redacted_query = ""
    if parts.query:
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        redacted_query = urlencode([(k, "***") for k, _ in pairs]) if pairs else "***"

    return urlunsplit((parts.scheme, netloc, parts.path, redacted_query, ""))


def _coerce_fernet_key(raw: str | bytes) -> bytes:
    raw_bytes = raw.strip().encode("utf-8") if isinstance(raw, str) else raw.strip()
    if not raw_bytes:
        raise ValueError("Secret key must not be empty")
    try:
        decoded = base64.urlsafe_b64decode(raw_bytes)
        if len(decoded) == 32 and len(raw_bytes) == 44:
            # Validate by constructing Fernet directly
            Fernet(raw_bytes)
            return raw_bytes
    except Exception:
        pass
    digest = hashlib.sha256(raw_bytes).digest()
    return base64.urlsafe_b64encode(digest)


def _load_or_create_key_file(key_file: Path) -> bytes:
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.is_file():
        existing = key_file.read_bytes().strip()
        if not existing:
            raise ValueError(f"Existing secret key file is empty: {key_file}")
        return _coerce_fernet_key(existing)

    generated = Fernet.generate_key()
    fd, tmp_name = tempfile.mkstemp(prefix=".secret_key.", dir=str(key_file.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            fd = -1
            f.write(generated + b"\n")
        os.chmod(tmp_name, 0o600)
        try:
            # Prefer non-overwriting atomic link to avoid clobbering concurrent initializer
            os.link(tmp_name, key_file)
            os.unlink(tmp_name)
        except FileExistsError:
            os.unlink(tmp_name)
            existing = key_file.read_bytes().strip()
            if not existing:
                raise ValueError(f"Existing secret key file is empty: {key_file}") from None
            return _coerce_fernet_key(existing)
        except OSError:
            os.replace(tmp_name, key_file)
        os.chmod(key_file, 0o600)
        return generated
    except Exception:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        if os.path.exists(tmp_name):
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
        raise


class CredentialCipher:
    """Fernet symmetric cipher for encrypting drive credentials at rest."""

    def __init__(
        self,
        secret_key: str | bytes | None = None,
        *,
        key_file: Path | None = None,
    ) -> None:
        if secret_key:
            key = _coerce_fernet_key(secret_key)
        elif key_file is not None:
            key = _load_or_create_key_file(key_file)
        else:
            raise ValueError("Either secret_key or key_file must be provided")
        self._fernet = Fernet(key)

    def encrypt_json(self, payload: dict[str, Any]) -> str:
        """Encrypt a JSON-serializable dict into a Fernet token string."""
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return self._fernet.encrypt(raw).decode("ascii")

    def decrypt_json(self, token: str) -> dict[str, Any]:
        """Decrypt a Fernet token string back into a dict."""
        if not token:
            return {}
        try:
            plaintext = self._fernet.decrypt(token.encode("ascii"))
        except (InvalidToken, UnicodeEncodeError) as exc:
            raise ValueError("Failed to decrypt stored credentials (invalid key or data)") from exc
        data = json.loads(plaintext.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Decrypted credentials payload must be a JSON object")
        return data
