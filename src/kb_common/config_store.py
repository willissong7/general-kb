"""SQLite-backed hot-reloadable configuration store with history snapshots and YAML seeding."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Optional

import aiosqlite

from kb_common.app_config import (
    LlmRuntimeConfig,
    RetrievalParamsConfig,
    UnifiedDynamicConfig,
    is_masked_secret,
    load_agent_config,
    load_server_config,
    load_system_config,
    resolve_config_dir,
)
from kb_common.config import Settings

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


def build_seed_config_from_files(
    *,
    config_dir: Optional[Path] = None,
    settings: Optional[Settings] = None,
    llm_base_url: Optional[str] = None,
    llm_model_name: Optional[str] = None,
) -> tuple[UnifiedDynamicConfig, str]:
    """Bootstrap UnifiedDynamicConfig from legacy config/*.yaml + jieba_dict.txt + .env."""
    base_dir = resolve_config_dir(config_dir)
    sys_cfg = load_system_config(base_dir)
    srv_cfg = load_server_config(base_dir)
    agt_cfg = load_agent_config(base_dir)

    retrieval = RetrievalParamsConfig(
        default_top_k=settings.default_top_k if settings else 5,
        low_confidence_threshold=settings.low_confidence_threshold if settings else 0.25,
        prefetch_limit=settings.prefetch_limit if settings else 30,
        parent_chunk_size=settings.parent_chunk_size if settings else 1000,
        child_chunk_size=settings.child_chunk_size if settings else 280,
        child_chunk_overlap=settings.child_chunk_overlap if settings else 50,
    )
    llm = LlmRuntimeConfig(
        base_url=llm_base_url or agt_cfg.upstream.llm_base_url or "http://host.docker.internal:8081/v1",
        model_name=llm_model_name or "Qwen3-8B-Q4_K_M",
    )

    unified = UnifiedDynamicConfig(
        system=sys_cfg,
        admin_ui=srv_cfg.admin_ui,
        taxonomy=srv_cfg.taxonomy,
        retrieval=retrieval,
        llm=llm,
        profile_schema=agt_cfg.profile_schema,
        prompts=agt_cfg.prompts,
        intent=agt_cfg.intent,
        guardrails=agt_cfg.guardrails,
        chat_ui=agt_cfg.chat_ui,
    )

    jieba_text = ""
    dict_candidates = [
        Path(srv_cfg.storage.jieba_dict_path),
        base_dir / "jieba_dict.txt",
    ]
    for candidate in dict_candidates:
        if candidate.is_file():
            jieba_text = candidate.read_text(encoding="utf-8")
            break

    return unified, jieba_text


def _preserve_masked_secrets(
    incoming: UnifiedDynamicConfig,
    existing: Optional[UnifiedDynamicConfig],
) -> UnifiedDynamicConfig:
    """Keep existing secret values if the UI submitted a masked placeholder."""
    if existing is None:
        return incoming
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
        config_dir: Optional[Path] = None,
        settings: Optional[Settings] = None,
        llm_base_url: Optional[str] = None,
        llm_model_name: Optional[str] = None,
    ) -> ConfigStateSnapshot:
        """Create tables and bootstrap seed row if empty."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_config_state (
                id              INTEGER PRIMARY KEY CHECK (id = 1),
                version         INTEGER NOT NULL DEFAULT 1,
                config_json     TEXT    NOT NULL,
                jieba_dict_text TEXT    NOT NULL DEFAULT '',
                updated_by      TEXT    NOT NULL DEFAULT 'system_seed',
                updated_at      TEXT    NOT NULL
            )
            """
        )
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_config_history (
                version         INTEGER PRIMARY KEY,
                config_json     TEXT    NOT NULL,
                jieba_dict_text TEXT    NOT NULL DEFAULT '',
                change_summary  TEXT    NOT NULL DEFAULT '',
                updated_by      TEXT    NOT NULL DEFAULT 'admin',
                created_at      TEXT    NOT NULL
            )
            """
        )
        await self._conn.commit()

        existing = await self.get_state()
        if existing is not None:
            return existing

        seed_cfg, seed_jieba = build_seed_config_from_files(
            config_dir=config_dir,
            settings=settings,
            llm_base_url=llm_base_url,
            llm_model_name=llm_model_name,
        )
        now = _utc_now_iso()
        payload = seed_cfg.model_dump_json()
        await self._conn.execute(
            """
            INSERT INTO app_config_state (id, version, config_json, jieba_dict_text, updated_by, updated_at)
            VALUES (1, 1, ?, ?, 'bootstrap_seed', ?)
            """,
            (payload, seed_jieba, now),
        )
        await self._conn.execute(
            """
            INSERT INTO app_config_history (version, config_json, jieba_dict_text, change_summary, updated_by, created_at)
            VALUES (1, ?, ?, '首次启动自动导入初始化配置', 'bootstrap_seed', ?)
            """,
            (payload, seed_jieba, now),
        )
        await self._conn.commit()
        return ConfigStateSnapshot(
            version=1,
            config=seed_cfg,
            jieba_dict_text=seed_jieba,
            updated_by="bootstrap_seed",
            updated_at=now,
        )

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("ConfigStore is not initialized")
        return self._conn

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
            cfg_dict["web_search"]["api_key"] = ""
        return {
            "schema_version": "2.1",
            "exported_at": _utc_now_iso(),
            "source_version": state.version,
            "config": cfg_dict,
            "jieba_dict_text": state.jieba_dict_text,
        }
