"""FastAPI authentication dependencies for kb_server.auth (zero Qdrant/retrieval dependency)."""

from typing import Any, Optional

from fastapi import HTTPException, Request

from kb_common.gateway_auth import extract_gateway_user, get_auth_mode
from kb_server.auth.storage import AuthStorage

ADMIN_COOKIE_NAME = "kb_admin_token"

_auth_storage: Optional[AuthStorage] = None


def set_auth_storage(storage: Optional[AuthStorage]) -> None:
    """Bind or clear the active AuthStorage instance."""
    global _auth_storage
    _auth_storage = storage


def require_auth_storage() -> AuthStorage:
    """Return initialized AuthStorage or raise HTTP 503."""
    if _auth_storage is None:
        raise HTTPException(status_code=503, detail="Auth storage not initialized")
    return _auth_storage


def extract_token(request: Request) -> str:
    """Extract bearer token or auth cookie from incoming request."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return (
        request.cookies.get(ADMIN_COOKIE_NAME, "").strip()
        or request.cookies.get("kb_auth_token", "").strip()
    )


async def require_user(request: Request) -> dict[str, Any]:
    """Authenticate any active user via external gateway headers or local auth.db token."""
    if get_auth_mode() == "gateway":
        return extract_gateway_user(request)
    token = extract_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="请先登录")
    user = await require_auth_storage().get_user_by_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
    return user


async def require_admin(request: Request) -> dict[str, Any]:
    """Require valid admin user who has already changed initial password."""
    user = await require_user(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="仅管理员账号可访问管理后台")
    if user.get("must_change_password"):
        raise HTTPException(status_code=403, detail="PASSWORD_CHANGE_REQUIRED")
    return user
