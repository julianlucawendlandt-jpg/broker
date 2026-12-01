"""Layer 1: the encryption of source secrets (docs/STORAGE.md, section 9.1).

A source's secret is stored only as a Fernet token in `source.secret`. The key comes only from
the environment variable SECRETS_KEY (a Fernet key: 32 bytes, URL-safe base64), never from a
setting or a flag, which would show up in process listings. Generate one with

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

A malformed key refuses to start the service. Without a key the service starts, but setting a
secret, and pulling a source that has one, fail with SECRETS_UNAVAILABLE.
"""
from __future__ import annotations

import os
from collections.abc import Mapping

from cryptography.fernet import Fernet, InvalidToken

from .errors import SecretsUnavailable

VARIABLE = "SECRETS_KEY"


class SecretBox:
    """Encrypts and decrypts secrets with the key of SECRETS_KEY; without a key, both raise
    SecretsUnavailable. Never puts a secret or the key into an error."""

    def __init__(self, key: str | None):
        self._fernet = None if key is None else Fernet(key.encode("ascii"))

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> SecretBox:
        """The box of SECRETS_KEY (none if unset or empty); ValueError for a malformed key."""
        key = (os.environ if environ is None else environ).get(VARIABLE) or None
        try:
            return cls(key)
        except (ValueError, TypeError, UnicodeEncodeError):
            raise ValueError(f"{VARIABLE} is not a Fernet key (32 bytes, URL-safe base64); "
                             "generate one with cryptography.fernet.Fernet.generate_key()"
                             ) from None

    @property
    def available(self) -> bool:
        return self._fernet is not None

    def _key(self) -> Fernet:
        if self._fernet is None:
            raise SecretsUnavailable(f"no {VARIABLE} is set, so secrets can be neither stored "
                                     "nor used; set it and restart the service")
        return self._fernet

    def encrypt(self, secret: str) -> bytes:
        return self._key().encrypt(secret.encode("utf-8"))

    def decrypt(self, token: bytes) -> str:
        try:
            return self._key().decrypt(token).decode("utf-8")
        except InvalidToken:
            raise SecretsUnavailable(f"the stored secret cannot be decrypted with this "
                                     f"{VARIABLE} (was the key changed?); set the source's "
                                     "secret again") from None
