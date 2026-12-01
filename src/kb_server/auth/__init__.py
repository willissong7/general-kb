"""Self-contained IAM authentication subpackage inside kb_server."""

from kb_server.auth.deps import (
    ADMIN_COOKIE_NAME,
    extract_token,
    require_admin,
    require_auth_storage,
    require_user,
    set_auth_storage,
)
from kb_server.auth.router import create_auth_router
from kb_server.auth.storage import (
    INITIAL_FAMILY_USERS,
    TOKEN_TTL_DAYS,
    AuthStorage,
    hash_password,
    verify_password,
)

__all__ = [
    "ADMIN_COOKIE_NAME",
    "INITIAL_FAMILY_USERS",
    "TOKEN_TTL_DAYS",
    "AuthStorage",
    "create_auth_router",
    "extract_token",
    "hash_password",
    "require_admin",
    "require_auth_storage",
    "require_user",
    "set_auth_storage",
    "verify_password",
]
