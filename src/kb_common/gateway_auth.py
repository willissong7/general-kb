"""Gateway-agnostic Forward-Auth identity header authentication helper.

Supports plugging General-KB behind any external reverse-proxy / unified auth gateway
(Nginx auth_request, Traefik ForwardAuth, APISIX, Kong, Authelia, Authentik, or custom
gateways) via standard HTTP identity headers + shared anti-spoofing secret, while keeping
100% standalone operation when AUTH_MODE=local (default).
"""

from __future__ import annotations

import hmac
import os
from typing import Any, Literal
from urllib.parse import unquote

from fastapi import HTTPException, Request

GATEWAY_SECRET_HEADER = "X-Gateway-Secret"


def get_auth_mode() -> Literal["local", "gateway"]:
    """Return active authentication mode: 'local' (default) or 'gateway'."""
    mode = os.getenv("AUTH_MODE", "local").strip().lower()
    return "gateway" if mode == "gateway" else "local"


def _parse_csv_set(raw: str, *, lower: bool = False) -> set[str]:
    items: set[str] = set()
    for part in (raw or "").split(","):
        val = part.strip()
        if not val:
            continue
        items.add(val.lower() if lower else val)
    return items


def extract_gateway_user(request: Request) -> dict[str, Any]:
    """Validate gateway anti-spoofing secret / proxy IP and map identity headers to a user dict."""
    expected_secret = os.getenv("GATEWAY_TRUST_SECRET", "").strip()
    if not expected_secret:
        raise HTTPException(
            status_code=503,
            detail="AUTH_MODE=gateway 未配置 GATEWAY_TRUST_SECRET，已拒绝访问以防身份伪造",
        )

    provided_secret = request.headers.get(GATEWAY_SECRET_HEADER, "").strip()
    if not provided_secret or not hmac.compare_digest(provided_secret, expected_secret):
        raise HTTPException(
            status_code=403,
            detail="网关防伪校验失败，禁止绕过统一网关直连",
        )

    trusted_ips = _parse_csv_set(os.getenv("TRUSTED_PROXY_IPS", ""))
    if trusted_ips:
        client_host = (request.client.host if request.client else "").strip()
        if client_host not in trusted_ips:
            raise HTTPException(
                status_code=403,
                detail="来源代理 IP 不在 TRUSTED_PROXY_IPS 白名单内",
            )

    uid_header = os.getenv("GATEWAY_HEADER_USER_ID", "X-Auth-User-Id").strip() or "X-Auth-User-Id"
    user_header = os.getenv("GATEWAY_HEADER_USERNAME", "X-Auth-User").strip() or "X-Auth-User"
    role_header = os.getenv("GATEWAY_HEADER_ROLE", "X-Auth-Role").strip() or "X-Auth-Role"
    admin_roles = _parse_csv_set(os.getenv("GATEWAY_ADMIN_ROLES", "admin"), lower=True) or {"admin"}

    raw_uid = unquote(request.headers.get(uid_header, "")).strip()
    raw_user = unquote(request.headers.get(user_header, "")).strip()
    raw_role = unquote(request.headers.get(role_header, "")).strip()

    if not raw_uid or not raw_user:
        raise HTTPException(
            status_code=401,
            detail="缺少网关认证身份头，请先通过统一网关登录",
        )

    user_roles = _parse_csv_set(raw_role, lower=True)
    is_admin = bool(user_roles & admin_roles)

    return {
        "id": f"gw:{raw_uid}",
        "username": raw_user,
        "display_name": raw_user,
        "role": "admin" if is_admin else "member",
        "is_active": True,
        "must_change_password": False,
        "auth_source": "gateway",
    }
