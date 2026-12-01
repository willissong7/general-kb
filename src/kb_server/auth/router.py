"""FastAPI APIRouter for IAM login, password management, and admin user CRUD."""

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from kb_server.auth.deps import (
    ADMIN_COOKIE_NAME,
    extract_token,
    require_admin,
    require_auth_storage,
    require_user,
)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=6)


class CreateUserRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=32)
    display_name: str = Field(default="")
    password: str = Field(..., min_length=6)
    role: str = Field(default="member")
    must_change_password: bool = Field(default=True)


class UpdateUserRequest(BaseModel):
    display_name: Optional[str] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=6)
    must_change_password: bool = Field(default=True)


def create_auth_router() -> APIRouter:
    """Create self-contained FastAPI router for IAM and admin user management."""
    router = APIRouter()

    # ---------- Shared IAM Auth APIs (consumed by kb-agent & /admin) ----------

    @router.post("/api/v1/auth/login")
    async def api_auth_login(req: LoginRequest) -> dict[str, Any]:
        """Authenticate any active user against auth.db."""
        res = await require_auth_storage().authenticate(req.username, req.password)
        if res is None:
            raise HTTPException(status_code=401, detail="用户名或密码错误，或账号已被禁用")
        user, token = res
        return {"token": token, "user": user}

    @router.post("/api/v1/auth/logout")
    async def api_auth_logout(request: Request) -> dict[str, Any]:
        token = extract_token(request)
        if token:
            await require_auth_storage().revoke_token(token)
        return {"ok": True}

    @router.get("/api/v1/auth/me")
    async def api_auth_me(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        return {"user": user}

    @router.post("/api/v1/auth/change-password")
    async def api_auth_change_password(
        req: ChangePasswordRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        try:
            updated = await require_auth_storage().change_password(
                user["id"], req.old_password, req.new_password
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "user": updated}

    # ---------- Admin Portal Auth & Account Management ----------

    @router.post("/api/v1/admin/auth/login")
    async def api_admin_login(req: LoginRequest, response: Response) -> dict[str, Any]:
        """Authenticate an admin user against local auth.db and set HttpOnly cookie."""
        res = await require_auth_storage().authenticate(req.username, req.password)
        if res is None:
            raise HTTPException(status_code=401, detail="用户名或密码错误，或账号已被禁用")
        user, token = res
        if user.get("role") != "admin":
            await require_auth_storage().revoke_token(token)
            raise HTTPException(status_code=403, detail="仅管理员账号可登录管理后台")
        response.set_cookie(
            key=ADMIN_COOKIE_NAME,
            value=token,
            max_age=30 * 86400,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return {"token": token, "user": user}

    @router.post("/api/v1/admin/auth/logout")
    async def api_admin_logout(request: Request, response: Response) -> dict[str, Any]:
        token = extract_token(request)
        if token:
            await require_auth_storage().revoke_token(token)
        response.delete_cookie(key=ADMIN_COOKIE_NAME, path="/")
        return {"ok": True}

    @router.get("/api/v1/admin/auth/me")
    async def api_admin_me(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="仅管理员账号可访问管理后台")
        return {"user": user}

    @router.post("/api/v1/admin/auth/change-password")
    async def api_admin_change_password(
        req: ChangePasswordRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="仅管理员账号可访问管理后台")
        try:
            updated = await require_auth_storage().change_password(
                user["id"], req.old_password, req.new_password
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "user": updated}

    @router.get("/api/v1/admin/users")
    async def api_admin_list_users(_admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
        return {"items": await require_auth_storage().list_users()}

    @router.post("/api/v1/admin/users")
    async def api_admin_create_user(
        req: CreateUserRequest,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        try:
            return await require_auth_storage().create_user(
                username=req.username,
                display_name=req.display_name,
                password=req.password,
                role=req.role,
                must_change_password=req.must_change_password,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.patch("/api/v1/admin/users/{user_id}")
    async def api_admin_update_user(
        user_id: str,
        req: UpdateUserRequest,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        try:
            return await require_auth_storage().update_user(
                user_id,
                display_name=req.display_name,
                role=req.role,
                is_active=req.is_active,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/admin/users/{user_id}/reset-password")
    async def api_admin_reset_user_password(
        user_id: str,
        req: ResetPasswordRequest,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        try:
            return await require_auth_storage().reset_user_password(
                user_id,
                req.new_password,
                must_change_password=req.must_change_password,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/v1/admin/users/{user_id}")
    async def api_admin_delete_user(
        user_id: str,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        if user_id == admin["id"]:
            raise HTTPException(status_code=400, detail="不能删除当前正在登录的管理员账号")
        try:
            ok = await require_auth_storage().delete_user(user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not ok:
            raise HTTPException(status_code=404, detail="用户不存在")
        return {"deleted": True, "user_id": user_id}

    return router
