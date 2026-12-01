"""Base SPI interfaces for pluggable extensions (Phase 2 plugins/ directory)."""

from abc import ABC, abstractmethod
from typing import Any


class BaseMetadataExtractor(ABC):
    """自定义元数据提取插件抽象基类（用户实现类放至 plugins/kb_ingest/extractors/*.py，系统自动扫描加载）。"""

    @abstractmethod
    def extract(self, chunk_ctx: dict[str, Any]) -> dict[str, Any]:
        """Extract custom business metadata fields to be written into Qdrant payload.

        Args:
            chunk_ctx: Read-only dict containing text, parent_text, chapter, source,
                page, chunk_index, doc_meta.

        Returns:
            Dict of custom business fields (must not overwrite system reserved fields).
        """
        ...
