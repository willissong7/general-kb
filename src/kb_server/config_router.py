"""Admin hot-reloadable configuration router & runtime holder for kb-server."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
import httpx
from pydantic import BaseModel, Field, ValidationError

from kb_common.app_config import (
    ServerConfig,
    SystemConfig,
    UnifiedDynamicConfig,
    WebSearchConfig,
    is_masked_secret,
)
from kb_common.config import Settings
from kb_server.config_store import ConfigStateSnapshot, ConfigStore
from kb_common.sparse import reload_jieba_dict_from_text
from kb_common.web_search import search_web_sources
from kb_server.auth import require_admin

logger = logging.getLogger("kb_server.config_router")


class UpdateConfigRequest(BaseModel):
    config: dict[str, Any]
    jieba_dict_text: Optional[str] = None
    change_summary: str = Field(default="管理员更新系统配置")


class TestLlmRequest(BaseModel):
    base_url: str = Field(..., min_length=1)
    model_name: str = Field(default="")
    api_key: str = Field(default="")


class TestWebSearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    web_search: Optional[dict[str, Any]] = None


class ApplyPresetRequest(BaseModel):
    preset_id: str = Field(..., min_length=1)
    keep_llm: bool = True
    keep_web_search_key: bool = True


class ImportConfigRequest(BaseModel):
    config: dict[str, Any]
    jieba_dict_text: Optional[str] = None


class UpdateIconRequest(BaseModel):
    icon_base64: str = ""


class ServerConfigRuntime:
    """In-memory hot-reloadable configuration holder for kb-server."""

    def __init__(
        self,
        *,
        base_server_config: ServerConfig,
        settings: Settings,
        on_apply: Optional[Callable[[ConfigStateSnapshot], None]] = None,
    ) -> None:
        self.base_server_config = base_server_config
        self.settings = settings
        self._on_apply = on_apply
        self.store: Optional[ConfigStore] = None
        self.snapshot: Optional[ConfigStateSnapshot] = None

    def apply_snapshot(self, snapshot: ConfigStateSnapshot) -> None:
        self.snapshot = snapshot
        # Sync hot-reloadable fields into live settings
        ret = snapshot.config.retrieval
        self.settings.default_top_k = ret.default_top_k
        self.settings.low_confidence_threshold = ret.low_confidence_threshold
        self.settings.prefetch_limit = ret.prefetch_limit
        self.settings.parent_chunk_size = ret.parent_chunk_size
        self.settings.child_chunk_size = ret.child_chunk_size
        self.settings.child_chunk_overlap = ret.child_chunk_overlap

        if snapshot.jieba_dict_text.strip():
            try:
                runtime_dict = self.settings.config_db_path.parent / "runtime_jieba_dict.txt"
                reload_jieba_dict_from_text(snapshot.jieba_dict_text, runtime_path=runtime_dict)
                self.settings.jieba_dict_path = runtime_dict
            except Exception as exc:
                logger.warning("Hot-reload jieba dict failed: %s", exc)

        if self._on_apply is not None:
            self._on_apply(snapshot)

    @property
    def system_config(self) -> SystemConfig:
        if self.snapshot is not None:
            return self.snapshot.config.system
        return SystemConfig()

    @property
    def server_config(self) -> ServerConfig:
        if self.snapshot is not None:
            return self.snapshot.config.to_server_config(self.base_server_config)
        return self.base_server_config

    @property
    def version(self) -> int:
        return self.snapshot.version if self.snapshot is not None else 0

    async def sync_from_db_if_stale(self, *, force: bool = False) -> Optional[ConfigStateSnapshot]:
        """Refresh in-memory snapshot from SQLite when DB version has advanced (e.g. external CLI update)."""
        if self.store is None:
            return self.snapshot
        if not force and self.snapshot is not None:
            db_ver = await self.store.get_version()
            if db_ver == self.snapshot.version:
                return self.snapshot
        fresh = await self.store.get_state()
        if fresh is not None and (force or self.snapshot is None or fresh.version != self.snapshot.version):
            self.apply_snapshot(fresh)
        return self.snapshot

    def infra_readonly_summary(self) -> dict[str, Any]:
        return {
            "qdrant_url": self.settings.qdrant_url,
            "qdrant_alias": self.settings.qdrant_alias,
            "infinity_url": self.settings.infinity_url,
            "embedding_model": self.settings.embedding_model,
            "embedding_dim": self.settings.embedding_dim,
            "reranker_model": self.settings.reranker_model,
            "config_db_path": str(self.settings.config_db_path),
            "auth_db_path": str(self.settings.auth_db_path),
        }


async def _notify_agent_reload() -> None:
    """Best-effort async push notifying kb-agent to refresh its cached config immediately."""
    agent_url = os.getenv("KB_AGENT_INTERNAL_URL", "http://kb-agent:8090").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            await client.post(f"{agent_url}/internal/reload-config")
    except Exception:
        # Agent also polls every 5s as fallback, so silent ignore is safe
        pass


def create_config_router(runtime: ServerConfigRuntime) -> APIRouter:
    router = APIRouter()

    def _require_store() -> ConfigStore:
        if runtime.store is None:
            raise HTTPException(status_code=503, detail="配置库尚未初始化")
        return runtime.store

    @router.post("/internal/reload-config", include_in_schema=False)
    async def api_internal_reload_config() -> dict[str, Any]:
        """Invalidate in-memory config cache by reloading from SQLite and notify kb-agent."""
        _require_store()
        snap = await runtime.sync_from_db_if_stale(force=True)
        if snap is None:
            raise HTTPException(status_code=503, detail="配置尚未就绪")
        asyncio.create_task(_notify_agent_reload())
        return {"status": "ok", "version": snap.version}

    @router.get("/api/config/runtime")
    async def api_runtime_config(
        since_version: Optional[int] = Query(default=None),
    ) -> dict[str, Any]:
        """Lightweight internal/runtime config endpoint consumed by kb-agent."""
        snap = await runtime.sync_from_db_if_stale()
        if snap is None:
            raise HTTPException(status_code=503, detail="配置尚未就绪")
        site_icon = await runtime.store.get_asset("site_icon") if runtime.store else ""
        if since_version is not None and since_version == snap.version:
            return {"changed": False, "version": snap.version, "site_icon": site_icon}
        return {
            "changed": True,
            "version": snap.version,
            "updated_at": snap.updated_at,
            "config": snap.config.model_dump(mode="json"),
            "site_icon": site_icon,
        }

    @router.put("/api/admin/icon")
    async def api_admin_update_icon(
        req: UpdateIconRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        """Update or reset standalone site icon in app_system_assets (single row, no config history bloat)."""
        store = _require_store()
        try:
            saved_uri = await store.set_asset(
                "site_icon",
                req.icon_base64,
                updated_by=str(admin.get("username", "admin")),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        asyncio.create_task(_notify_agent_reload())
        return {"status": "ok", "icon_base64": saved_uri}

    @router.get("/api/admin/config")
    async def api_admin_get_config(
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        snap = runtime.snapshot
        if snap is None:
            raise HTTPException(status_code=503, detail="配置尚未就绪")
        return {
            "version": snap.version,
            "updated_by": snap.updated_by,
            "updated_at": snap.updated_at,
            "config": snap.config.masked_dict(),
            "jieba_dict_text": snap.jieba_dict_text,
            "infra_readonly": runtime.infra_readonly_summary(),
        }

    @router.put("/api/admin/config")
    async def api_admin_update_config(
        req: UpdateConfigRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        store = _require_store()
        try:
            snap, requires_reindex = await store.save_config(
                req.config,
                jieba_dict_text=req.jieba_dict_text,
                updated_by=str(admin.get("username", "admin")),
                change_summary=req.change_summary,
            )
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}"
                for err in exc.errors()
            )
            raise HTTPException(status_code=422, detail=f"配置校验失败: {details}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        runtime.apply_snapshot(snap)
        asyncio.create_task(_notify_agent_reload())
        return {
            "status": "ok",
            "version": snap.version,
            "updated_at": snap.updated_at,
            "requires_reindex": requires_reindex,
            "config": snap.config.masked_dict(),
            "jieba_dict_text": snap.jieba_dict_text,
        }

    @router.post("/api/admin/config/test-llm")
    async def api_admin_test_llm(
        req: TestLlmRequest,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        base = req.base_url.strip().rstrip("/")
        url = f"{base}/models"
        effective_key = (req.api_key or "").strip()
        if is_masked_secret(effective_key) and runtime.snapshot is not None:
            effective_key = runtime.snapshot.config.llm.api_key
        headers = {"Authorization": f"Bearer {effective_key}"} if effective_key else {}
        t0 = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            latency_ms = int((time.monotonic() - t0) * 1000)
            models = [m.get("id", "") for m in data.get("data", []) if isinstance(m, dict)]
            if not models and isinstance(data.get("models"), list):
                models = [m.get("name", "") for m in data["models"] if isinstance(m, dict)]
            return {
                "ok": True,
                "latency_ms": latency_ms,
                "models": [m for m in models if m],
                "error": "",
            }
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": False,
                "latency_ms": latency_ms,
                "models": [],
                "error": f"连接 {url} 失败: {exc}",
            }

    @router.post("/api/admin/config/test-web-search")
    async def api_admin_test_web_search(
        req: TestWebSearchRequest,
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        current_ws = (
            runtime.snapshot.config.web_search
            if runtime.snapshot is not None
            else WebSearchConfig()
        )
        if req.web_search is not None:
            try:
                ws_cfg = WebSearchConfig.model_validate(req.web_search)
            except ValidationError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            if is_masked_secret(ws_cfg.api_key):
                ws_cfg.api_key = current_ws.api_key
        else:
            ws_cfg = current_ws

        res = await search_web_sources(req.query, ws_cfg, force_enable=True)
        return res.model_dump(mode="json")

    @router.get("/api/admin/config/presets")
    async def api_admin_list_presets(
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> list[dict[str, str]]:
        store = _require_store()
        return await store.list_presets()

    @router.post("/api/admin/config/apply-preset")
    async def api_admin_apply_preset(
        req: ApplyPresetRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        store = _require_store()
        try:
            preset_cfg, preset_jieba = await store.get_preset(req.preset_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if runtime.snapshot is not None:
            if req.keep_llm:
                preset_cfg.llm = runtime.snapshot.config.llm.model_copy(deep=True)
            if req.keep_web_search_key and runtime.snapshot.config.web_search.api_key:
                preset_cfg.web_search.api_key = runtime.snapshot.config.web_search.api_key

        snap, requires_reindex = await store.save_config(
            preset_cfg,
            jieba_dict_text=preset_jieba,
            updated_by=str(admin.get("username", "admin")),
            change_summary=f"套用场景预设: {req.preset_id}",
        )
        runtime.apply_snapshot(snap)
        asyncio.create_task(_notify_agent_reload())
        return {
            "status": "ok",
            "version": snap.version,
            "requires_reindex": requires_reindex,
            "config": snap.config.masked_dict(),
            "jieba_dict_text": snap.jieba_dict_text,
        }

    @router.get("/api/admin/config/history")
    async def api_admin_config_history(
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> list[dict[str, Any]]:
        store = _require_store()
        return await store.list_history()

    @router.post("/api/admin/config/rollback/{target_version}")
    async def api_admin_rollback_config(
        target_version: int,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        store = _require_store()
        try:
            snap, requires_reindex = await store.rollback(
                target_version,
                updated_by=str(admin.get("username", "admin")),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        runtime.apply_snapshot(snap)
        asyncio.create_task(_notify_agent_reload())
        return {
            "status": "ok",
            "version": snap.version,
            "requires_reindex": requires_reindex,
            "config": snap.config.masked_dict(),
            "jieba_dict_text": snap.jieba_dict_text,
        }

    @router.get("/api/admin/config/export")
    async def api_admin_export_config(
        _admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        store = _require_store()
        return await store.export_bundle(include_secrets=False)

    @router.post("/api/admin/config/import")
    async def api_admin_import_config(
        req: ImportConfigRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        store = _require_store()
        try:
            validated = UnifiedDynamicConfig.model_validate(req.config)
            snap, requires_reindex = await store.save_config(
                validated,
                jieba_dict_text=req.jieba_dict_text,
                updated_by=str(admin.get("username", "admin")),
                change_summary="管理员导入 JSON 配置包",
            )
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=f"导入配置校验失败: {exc}") from exc

        runtime.apply_snapshot(snap)
        asyncio.create_task(_notify_agent_reload())
        return {
            "status": "ok",
            "version": snap.version,
            "requires_reindex": requires_reindex,
            "config": snap.config.masked_dict(),
            "jieba_dict_text": snap.jieba_dict_text,
        }

    return router
