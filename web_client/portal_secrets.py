"""Encryption helpers for portal-managed credentials."""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from .settings import Settings


def _fernet(settings: Settings | None = None) -> Fernet:
    settings = settings or Settings.from_env()
    key = base64.urlsafe_b64encode(
        hashlib.sha256(settings.session_secret.encode("utf-8")).digest()
    )
    return Fernet(key)


def _decrypt_token(ciphertext: object, settings: Settings | None) -> str:
    if not ciphertext or settings is None:
        return ""
    try:
        return _fernet(settings).decrypt(str(ciphertext).encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError):
        return ""


def _encrypt_token(token: str, settings: Settings) -> str:
    return _fernet(settings).encrypt(token.encode("utf-8")).decode("ascii")


def _read_settings_fallback() -> Settings | None:
    try:
        return Settings.from_env()
    except (RuntimeError, ValueError):
        return None
