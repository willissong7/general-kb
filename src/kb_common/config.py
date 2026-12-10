"""Unified application settings combining built-in defaults and environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

from kb_common.app_config import (
    DEFAULT_EMBED_QUERY_INSTRUCTION,
    ServerConfig,
    get_server_config,
)


class Settings(BaseSettings):
    """Runtime settings shared by kb_server and kb_ingest."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: Optional[str] = None
    qdrant_alias: str = "kb_active"
    qdrant_initial_collection: str = "kb_active_v1"

    infinity_url: str = "http://localhost:7997"
    embedding_model: str = "Qwen/Qwen3-Embedding-0.6B"
    embedding_dim: int = 1024
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    query_instruction: str = DEFAULT_EMBED_QUERY_INSTRUCTION

    parent_chunk_size: int = 1000
    child_chunk_size: int = 280
    child_chunk_overlap: int = 50
    prefetch_limit: int = 30
    default_top_k: int = 5
    low_confidence_threshold: float = 0.25

    auth_db_path: Path = Path("/app/data/server/auth.db")
    config_db_path: Path = Path("/app/data/server/app_config.db")
    raw_docs_dir: Path = Path("/app/data/raw_docs")
    jieba_dict_path: Path = Path("/app/data/server/runtime_jieba_dict.txt")
    embed_batch_size: int = 32
    request_timeout: float = 120.0

    @property
    def pediatric_dict_path(self) -> Path:
        """Backward-compatible alias for jieba_dict_path."""
        return self.jieba_dict_path

    @classmethod
    def from_server_config(cls, server_cfg: ServerConfig) -> "Settings":
        """Build Settings merged with ServerConfig (env/.env > YAML > defaults)."""
        return cls(
            qdrant_url=server_cfg.qdrant.url,
            qdrant_api_key=server_cfg.qdrant.api_key or None,
            qdrant_alias=server_cfg.qdrant.alias,
            qdrant_initial_collection=server_cfg.qdrant.initial_collection,
            infinity_url=server_cfg.infinity.url,
            query_instruction=server_cfg.embed_query_instruction,
            auth_db_path=Path(server_cfg.storage.auth_db_path),
            raw_docs_dir=Path(server_cfg.storage.raw_docs_dir),
            jieba_dict_path=Path(server_cfg.storage.jieba_dict_path),
        )


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance merged with ServerConfig."""
    return Settings.from_server_config(get_server_config())
