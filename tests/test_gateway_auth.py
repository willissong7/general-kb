"""Unit tests for gateway-agnostic Forward-Auth identity header authentication."""

from __future__ import annotations

from types import SimpleNamespace
import pytest
from fastapi import HTTPException

from kb_common.gateway_auth import extract_gateway_user, get_auth_mode
from kb_server.auth.deps import require_admin, require_user


def _make_request(headers: dict[str, str], client_host: str = "192.168.1.112"):
    norm = {k.lower(): v for k, v in headers.items()}

    class _Headers(dict):
        def get(self, key: str, default: str = ""):
            return super().get(key.lower(), default)

    return SimpleNamespace(headers=_Headers(norm), client=SimpleNamespace(host=client_host), cookies={})


def test_auth_mode_default_and_switch(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("AUTH_MODE", raising=False)
    assert get_auth_mode() == "local"
    monkeypatch.setenv("AUTH_MODE", "gateway")
    assert get_auth_mode() == "gateway"


def test_gateway_secret_and_proxy_ip_guards(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GATEWAY_TRUST_SECRET", raising=False)
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)

    with pytest.raises(HTTPException) as exc:
        extract_gateway_user(_make_request({}))
    assert exc.value.status_code == 503

    monkeypatch.setenv("GATEWAY_TRUST_SECRET", "super-secret-token-32chars")
    with pytest.raises(HTTPException) as exc:
        extract_gateway_user(_make_request({"X-Gateway-Secret": "wrong"}))
    assert exc.value.status_code == 403

    monkeypatch.setenv("TRUSTED_PROXY_IPS", "192.168.1.112, 10.0.0.1")
    with pytest.raises(HTTPException) as exc:
        extract_gateway_user(
            _make_request(
                {"X-Gateway-Secret": "super-secret-token-32chars", "X-Auth-User-Id": "1", "X-Auth-User": "alice"},
                client_host="192.168.1.99",
            )
        )
    assert exc.value.status_code == 403

    user = extract_gateway_user(
        _make_request(
            {
                "X-Gateway-Secret": "super-secret-token-32chars",
                "X-Auth-User-Id": "7",
                "X-Auth-User": "willis",
                "X-Auth-Role": "admin",
            },
            client_host="192.168.1.112",
        )
    )
    assert user["id"] == "gw:7"
    assert user["username"] == "willis"
    assert user["role"] == "admin"
    assert user["must_change_password"] is False
    assert user["auth_source"] == "gateway"


def test_custom_headers_multi_role_and_missing_identity(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GATEWAY_TRUST_SECRET", "sec123")
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
    monkeypatch.setenv("GATEWAY_HEADER_USER_ID", "Remote-User")
    monkeypatch.setenv("GATEWAY_HEADER_USERNAME", "Remote-User")
    monkeypatch.setenv("GATEWAY_HEADER_ROLE", "Remote-Groups")
    monkeypatch.setenv("GATEWAY_ADMIN_ROLES", "admins,kb-admin")

    with pytest.raises(HTTPException) as exc:
        extract_gateway_user(_make_request({"X-Gateway-Secret": "sec123"}))
    assert exc.value.status_code == 401

    admin_user = extract_gateway_user(
        _make_request(
            {
                "X-Gateway-Secret": "sec123",
                "Remote-User": "%E5%BC%A0%E4%B8%89",
                "Remote-Groups": "staff, kb-admin",
            }
        )
    )
    assert admin_user["id"] == "gw:张三"
    assert admin_user["username"] == "张三"
    assert admin_user["role"] == "admin"

    member_user = extract_gateway_user(
        _make_request(
            {
                "X-Gateway-Secret": "sec123",
                "Remote-User": "bob",
                "Remote-Groups": "staff,viewer",
            }
        )
    )
    assert member_user["role"] == "member"


@pytest.mark.asyncio
async def test_require_user_and_require_admin_in_gateway_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_MODE", "gateway")
    monkeypatch.setenv("GATEWAY_TRUST_SECRET", "sec-gw")
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
    monkeypatch.delenv("GATEWAY_HEADER_USER_ID", raising=False)
    monkeypatch.delenv("GATEWAY_HEADER_USERNAME", raising=False)
    monkeypatch.delenv("GATEWAY_HEADER_ROLE", raising=False)
    monkeypatch.delenv("GATEWAY_ADMIN_ROLES", raising=False)

    req_member = _make_request(
        {"X-Gateway-Secret": "sec-gw", "X-Auth-User-Id": "2", "X-Auth-User": "nami", "X-Auth-Role": "user"}
    )
    u = await require_user(req_member)
    assert u["id"] == "gw:2"
    assert u["role"] == "member"

    with pytest.raises(HTTPException) as exc:
        await require_admin(req_member)
    assert exc.value.status_code == 403

    req_admin = _make_request(
        {"X-Gateway-Secret": "sec-gw", "X-Auth-User-Id": "1", "X-Auth-User": "admin", "X-Auth-Role": "admin"}
    )
    a = await require_admin(req_admin)
    assert a["role"] == "admin"
