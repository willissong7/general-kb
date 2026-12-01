"""Backward-compatible re-export shim for kb_server.auth.storage."""

from kb_server.auth.storage import (
    INITIAL_FAMILY_USERS,
    TOKEN_TTL_DAYS,
    AuthStorage,
    hash_password,
    verify_password,
)

__all__ = [
    "INITIAL_FAMILY_USERS",
    "TOKEN_TTL_DAYS",
    "AuthStorage",
    "hash_password",
    "verify_password",
]
