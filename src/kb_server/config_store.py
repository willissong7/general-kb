"""SQLite-backed hot-reloadable configuration store with history snapshots and built-in preset initialization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any, Optional

import aiosqlite

from kb_common.app_config import (
    DEFAULT_SYSTEM_ICON_DATA_URL,
    RetrievalParamsConfig,
    UnifiedDynamicConfig,
    is_masked_secret,
    validate_icon_data_uri,
)
from kb_common.config import Settings
from kb_common.sql_loader import load_sql

MAX_HISTORY_VERSIONS = 20


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class ConfigStateSnapshot:
    version: int
    config: UnifiedDynamicConfig
    jieba_dict_text: str
    updated_by: str
    updated_at: str


def _preserve_masked_secrets(
    incoming: UnifiedDynamicConfig,
    existing: Optional[UnifiedDynamicConfig],
) -> UnifiedDynamicConfig:
    """Keep existing secret values if the UI submitted a masked placeholder."""
    if existing is None:
        return incoming
    if is_masked_secret(incoming.llm.api_key):
        incoming.llm.api_key = existing.llm.api_key
    if is_masked_secret(incoming.web_search.api_key):
        incoming.web_search.api_key = existing.web_search.api_key
    return incoming


def _detect_reindex_required(
    old_cfg: UnifiedDynamicConfig,
    new_cfg: UnifiedDynamicConfig,
) -> bool:
    """Return True if offline ingestion/chunking/taxonomy rules changed."""
    if old_cfg.taxonomy.model_dump(mode="json") != new_cfg.taxonomy.model_dump(mode="json"):
        return True
    if (
        old_cfg.retrieval.parent_chunk_size != new_cfg.retrieval.parent_chunk_size
        or old_cfg.retrieval.child_chunk_size != new_cfg.retrieval.child_chunk_size
        or old_cfg.retrieval.child_chunk_overlap != new_cfg.retrieval.child_chunk_overlap
    ):
        return True
    return False


class ConfigStore:
    """Dedicated SQLite store for hot-reloadable business configuration."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._conn: Optional[aiosqlite.Connection] = None

    async def initialize(
        self,
        *,
        preset_id: Optional[str] = None,
        settings: Optional[Settings] = None,
        llm_base_url: Optional[str] = None,
        llm_model_name: Optional[str] = None,
    ) -> ConfigStateSnapshot:
        """Execute DDL + DML preset seeds; copy chosen preset into app_config_state if empty."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(load_sql("ddl/02_app_config.sql"))
        await self._conn.executescript(load_sql("dml/02_app_config_seed.sql"))
        await self._conn.commit()
        await self._migrate_legacy_icon_asset()

        existing = await self.get_state()
        if existing is not None:
            return existing

        # Copy chosen built-in preset verbatim from app_config_presets -> app_config_state
        chosen = (preset_id or os.getenv("INIT_PRESET", "general")).strip().lower() or "general"
        try:
            preset_cfg, preset_jieba = await self.get_preset(chosen)
        except KeyError:
            chosen = "general"
            preset_cfg, preset_jieba = await self.get_preset(chosen)

        # Apply explicit runtime env overrides (LLM_BASE_URL / LLM_MODEL_NAME / LLM_API_KEY) on fresh init
        effective_url = (llm_base_url or os.getenv("LLM_BASE_URL", "")).strip()
        effective_model = (llm_model_name or os.getenv("LLM_MODEL_NAME", "")).strip()
        effective_key = os.getenv("LLM_API_KEY", "").strip()
        if effective_url:
            preset_cfg.llm.base_url = effective_url
        if effective_model:
            preset_cfg.llm.model_name = effective_model
        if effective_key:
            preset_cfg.llm.api_key = effective_key
        if settings is not None:
            preset_cfg.retrieval = RetrievalParamsConfig(
                default_top_k=settings.default_top_k,
                low_confidence_threshold=settings.low_confidence_threshold,
                prefetch_limit=settings.prefetch_limit,
                parent_chunk_size=settings.parent_chunk_size,
                child_chunk_size=settings.child_chunk_size,
                child_chunk_overlap=settings.child_chunk_overlap,
            )

        now = _utc_now_iso()
        payload = preset_cfg.model_dump_json()
        await self._conn.execute(
            """
            INSERT INTO app_config_state (id, version, config_json, jieba_dict_text, updated_by, updated_at)
            VALUES (1, 1, ?, ?, ?, ?)
            """,
            (payload, preset_jieba, f"preset_{chosen}", now),
        )
        await self._conn.execute(
            """
            INSERT INTO app_config_history (version, config_json, jieba_dict_text, change_summary, updated_by, created_at)
            VALUES (1, ?, ?, ?, ?, ?)
            """,
            (payload, preset_jieba, f"首次安装从内置预设 ({chosen}) 复制初始化配置", f"preset_{chosen}", now),
        )
        await self._conn.commit()
        seeded = await self.get_state()
        assert seeded is not None
        return seeded

    async def list_presets(self) -> list[dict[str, str]]:
        """List all read-only preset templates stored in app_config_presets."""
        conn = self._require_conn()
        async with conn.execute(
            "SELECT id, name, description FROM app_config_presets ORDER BY rowid"
        ) as cur:
            rows = await cur.fetchall()
        return [
            {"id": str(r["id"]), "name": str(r["name"]), "description": str(r["description"])}
            for r in rows
        ]

    async def get_preset(self, preset_id: str) -> tuple[UnifiedDynamicConfig, str]:
        """Load a read-only preset template from app_config_presets without mutating it."""
        conn = self._require_conn()
        async with conn.execute(
            "SELECT config_json, jieba_dict_text FROM app_config_presets WHERE id = ?",
            (preset_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            raise KeyError(f"未知场景预设: {preset_id}")
        cfg = UnifiedDynamicConfig.model_validate_json(row["config_json"])
        return cfg, str(row["jieba_dict_text"] or "")

    async def _migrate_legacy_icon_asset(self) -> None:
        """One-time migration: extract legacy system.icon_base64 into app_system_assets & strip from history."""
        conn = self._require_conn()
        async with conn.execute("SELECT config_json FROM app_config_state WHERE id = 1") as cur:
            row = await cur.fetchone()
        if row is not None:
            try:
                raw = json.loads(row["config_json"])
                legacy_icon = (raw.get("system") or {}).pop("icon_base64", None)
                if legacy_icon:
                    # Migrate custom icon if app_system_assets still holds default or is empty
                    async with conn.execute(
                        "SELECT data_uri FROM app_system_assets WHERE asset_key = 'site_icon'"
                    ) as acur:
                        arow = await acur.fetchone()
                    if arow is None or not arow["data_uri"] or arow["data_uri"] == DEFAULT_SYSTEM_ICON_DATA_URL:
                        await conn.execute(
                            """
                            INSERT INTO app_system_assets (asset_key, data_uri, updated_by, updated_at)
                            VALUES ('site_icon', ?, 'legacy_migration', ?)
                            ON CONFLICT(asset_key) DO UPDATE SET data_uri=excluded.data_uri, updated_at=excluded.updated_at
                            """,
                            (validate_icon_data_uri(legacy_icon), _utc_now_iso()),
                        )
                    await conn.execute(
                        "UPDATE app_config_state SET config_json = ? WHERE id = 1",
                        (json.dumps(raw, ensure_ascii=False),),
                    )
            except Exception:
                pass

        # Strip legacy icon_base64 from all history snapshots to reclaim space
        async with conn.execute("SELECT version, config_json FROM app_config_history") as cur:
            hrows = await cur.fetchall()
        for hr in hrows:
            if '"icon_base64"' in (hr["config_json"] or ""):
                try:
                    d = json.loads(hr["config_json"])
                    if isinstance(d.get("system"), dict) and "icon_base64" in d["system"]:
                        d["system"].pop("icon_base64", None)
                        await conn.execute(
                            "UPDATE app_config_history SET config_json = ? WHERE version = ?",
                            (json.dumps(d, ensure_ascii=False), hr["version"]),
                        )
                except Exception:
                    pass
        await conn.commit()

    async def get_asset(self, asset_key: str = "site_icon") -> str:
        """Read a single standalone media asset (e.g. site_icon) from app_system_assets."""
        conn = self._require_conn()
        async with conn.execute(
            "SELECT data_uri FROM app_system_assets WHERE asset_key = ?",
            (asset_key,),
        ) as cur:
            row = await cur.fetchone()
        if row is not None and row["data_uri"]:
            return str(row["data_uri"])
        return DEFAULT_SYSTEM_ICON_DATA_URL if asset_key == "site_icon" else ""

    async def set_asset(
        self,
        asset_key: str,
        data_uri: str,
        *,
        updated_by: str = "admin",
    ) -> str:
        """Store or reset a single standalone media asset without duplicating into config history."""
        conn = self._require_conn()
        clean_uri = validate_icon_data_uri(data_uri) if asset_key == "site_icon" else data_uri
        now = _utc_now_iso()
        await conn.execute(
            """
            INSERT INTO app_system_assets (asset_key, data_uri, updated_by, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(asset_key) DO UPDATE SET
                data_uri = excluded.data_uri,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (asset_key, clean_uri, updated_by, now),
        )
        await conn.commit()
        return clean_uri

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("ConfigStore is not initialized")
        return self._conn

    async def get_version(self) -> int:
        conn = self._require_conn()
        async with conn.execute("SELECT version FROM app_config_state WHERE id = 1") as cur:
            row = await cur.fetchone()
        return int(row["version"]) if row is not None else 0

    async def get_state(self) -> Optional[ConfigStateSnapshot]:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT version, config_json, jieba_dict_text, updated_by, updated_at FROM app_config_state WHERE id = 1"
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        cfg = UnifiedDynamicConfig.model_validate_json(row["config_json"])
        return ConfigStateSnapshot(
            version=int(row["version"]),
            config=cfg,
            jieba_dict_text=row["jieba_dict_text"] or "",
            updated_by=row["updated_by"] or "admin",
            updated_at=row["updated_at"] or "",
        )

    async def save_config(
        self,
        raw_config: dict[str, Any] | UnifiedDynamicConfig,
        *,
        jieba_dict_text: Optional[str] = None,
        updated_by: str = "admin",
        change_summary: str = "管理员更新配置",
    ) -> tuple[ConfigStateSnapshot, bool]:
        """Validate, persist new version + history, and return (snapshot, requires_reindex)."""
        conn = self._require_conn()
        current = await self.get_state()
        if current is None:
            raise RuntimeError("ConfigStore missing bootstrap row")

        validated = (
            raw_config
            if isinstance(raw_config, UnifiedDynamicConfig)
            else UnifiedDynamicConfig.model_validate(raw_config)
        )
        validated = _preserve_masked_secrets(validated, current.config)
        requires_reindex = _detect_reindex_required(current.config, validated)

        new_jieba = current.jieba_dict_text if jieba_dict_text is None else jieba_dict_text
        new_version = current.version + 1
        now = _utc_now_iso()
        payload = validated.model_dump_json()

        await conn.execute(
            """
            UPDATE app_config_state
               SET version = ?, config_json = ?, jieba_dict_text = ?, updated_by = ?, updated_at = ?
             WHERE id = 1
            """,
            (new_version, payload, new_jieba, updated_by, now),
        )
        await conn.execute(
            """
            INSERT INTO app_config_history (version, config_json, jieba_dict_text, change_summary, updated_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (new_version, payload, new_jieba, change_summary or "管理员更新配置", updated_by, now),
        )
        # Keep only the most recent MAX_HISTORY_VERSIONS snapshots
        await conn.execute(
            """
            DELETE FROM app_config_history
             WHERE version NOT IN (
                 SELECT version FROM app_config_history ORDER BY version DESC LIMIT ?
             )
            """,
            (MAX_HISTORY_VERSIONS,),
        )
        await conn.commit()

        snapshot = ConfigStateSnapshot(
            version=new_version,
            config=validated,
            jieba_dict_text=new_jieba,
            updated_by=updated_by,
            updated_at=now,
        )
        return snapshot, requires_reindex

    async def list_history(self, limit: int = MAX_HISTORY_VERSIONS) -> list[dict[str, Any]]:
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT version, change_summary, updated_by, created_at
              FROM app_config_history
             ORDER BY version DESC
             LIMIT ?
            """,
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            {
                "version": int(r["version"]),
                "change_summary": r["change_summary"],
                "updated_by": r["updated_by"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    async def rollback(
        self,
        target_version: int,
        *,
        updated_by: str = "admin",
    ) -> tuple[ConfigStateSnapshot, bool]:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT config_json, jieba_dict_text FROM app_config_history WHERE version = ?",
            (target_version,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            raise KeyError(f"历史版本 v{target_version} 不存在或已被清理")
        target_cfg = UnifiedDynamicConfig.model_validate_json(row["config_json"])
        return await self.save_config(
            target_cfg,
            jieba_dict_text=row["jieba_dict_text"] or "",
            updated_by=updated_by,
            change_summary=f"回滚至历史版本 v{target_version}",
        )

    async def export_bundle(self, include_secrets: bool = False) -> dict[str, Any]:
        state = await self.get_state()
        if state is None:
            raise RuntimeError("ConfigStore not initialized")
        cfg_dict = state.config.model_dump(mode="json")
        if not include_secrets:
            cfg_dict["llm"]["api_key"] = ""
            cfg_dict["web_search"]["api_key"] = ""
        return {
            "schema_version": "2.1",
            "exported_at": _utc_now_iso(),
            "source_version": state.version,
            "config": cfg_dict,
            "jieba_dict_text": state.jieba_dict_text,
        }
