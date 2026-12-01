"""Online LlamaIndex hybrid retrieval, generic payload_schema-validated filtering, and rerank."""

from functools import partial
import logging
from typing import Any, Optional

from llama_index.core.vector_stores.types import (
    FilterOperator,
    MetadataFilter,
    MetadataFilters,
    VectorStoreQuery,
    VectorStoreQueryMode,
)
from llama_index.vector_stores.qdrant import QdrantVectorStore
from qdrant_client import QdrantClient

from kb_common.app_config import ServerConfig, get_server_config
from kb_common.config import Settings
from kb_common.models import SearchHit, SearchRequest, SearchResponse
from kb_common.sparse import build_sparse_vectors
from kb_server.inference import InfinityClient

logger = logging.getLogger("kb_server.retrieval")

_SYSTEM_PAYLOAD_KEYS = frozenset({
    "doc_id",
    "node_id",
    "parent_id",
    "parent_text",
    "source",
    "file_name",
    "doc_type",
    "chapter_path",
    "page_number",
    "category",
    "is_table",
    "created_at",
    "text",
    "document_id",
    "ref_doc_id",
    "_node_content",
    "_node_type",
})


def build_metadata_filters(
    *,
    category: Optional[str] = None,
    source: Optional[str] = None,
    filters: Optional[dict[str, Any]] = None,
    allowed_schema_fields: Optional[set[str]] = None,
    valid_categories: Optional[set[str]] = None,
    tagger_defaults: Optional[dict[str, str]] = None,
) -> Optional[MetadataFilters]:
    """Build Qdrant MetadataFilters with white-list schema validation and default_value expansion."""
    clauses: list[MetadataFilter] = []
    defaults_map = tagger_defaults or {}

    if category:
        if not valid_categories or category in valid_categories:
            clauses.append(MetadataFilter(key="category", value=category, operator=FilterOperator.EQ))
        else:
            logger.warning("Ignoring unknown category filter '%s'", category)

    if source:
        clauses.append(MetadataFilter(key="source", value=source, operator=FilterOperator.EQ))

    for key, raw_val in (filters or {}).items():
        if not key or raw_val is None:
            continue
        if isinstance(raw_val, str) and not raw_val.strip():
            continue
        if isinstance(raw_val, list) and not raw_val:
            continue

        if allowed_schema_fields is not None and key not in allowed_schema_fields:
            logger.warning(
                "Ignoring unindexed/unknown filter field '%s' (not in Qdrant payload_schema)", key
            )
            continue

        if isinstance(raw_val, list):
            values = [v for v in raw_val if v is not None and str(v).strip() != ""]
            if not values:
                continue
            default_val = defaults_map.get(key)
            if default_val and default_val not in values:
                values = [*values, default_val]
            clauses.append(MetadataFilter(key=key, value=values, operator=FilterOperator.IN))
        else:
            val = raw_val.strip() if isinstance(raw_val, str) else raw_val
            default_val = defaults_map.get(key)
            if default_val and isinstance(val, str) and val != default_val:
                clauses.append(
                    MetadataFilter(key=key, value=[val, default_val], operator=FilterOperator.IN)
                )
            else:
                clauses.append(MetadataFilter(key=key, value=val, operator=FilterOperator.EQ))

    return MetadataFilters(filters=clauses) if clauses else None


def merge_child_nodes_to_parents(
    nodes: list,
    similarities: list[float],
    max_parents: int = 20,
    default_category: str = "综合资料",
) -> list[SearchHit]:
    """Deduplicate leaf child nodes by parent_id, restore parent_text, and collect extra_fields."""
    merged: list[SearchHit] = []
    seen_parents: set[str] = set()

    for idx, node in enumerate(nodes):
        meta = node.metadata or {}
        parent_id = str(meta.get("parent_id") or node.node_id)
        if parent_id in seen_parents:
            continue
        seen_parents.add(parent_id)

        parent_text = str(meta.get("parent_text") or node.get_content())
        score = float(similarities[idx]) if idx < len(similarities) else 0.0
        extra_fields = {
            k: v
            for k, v in meta.items()
            if k not in _SYSTEM_PAYLOAD_KEYS and not str(k).startswith("_") and v is not None
        }
        merged.append(
            SearchHit(
                parent_id=parent_id,
                doc_id=str(meta.get("doc_id", "")),
                source=str(meta.get("source", "")),
                chapter_path=str(meta.get("chapter_path", "")),
                page_number=meta.get("page_number"),
                category=str(meta.get("category") or default_category),
                extra_fields=extra_fields,
                score=score,
                text=parent_text,
            )
        )
        if len(merged) >= max_parents:
            break
    return merged


class HybridRetrieverService:
    """Executes read-only hybrid search against the active Qdrant alias or a specified collection."""

    def __init__(
        self,
        qdrant_client: QdrantClient,
        infinity: InfinityClient,
        settings: Settings,
        server_config: Optional[ServerConfig] = None,
    ) -> None:
        self.qdrant_client = qdrant_client
        self.settings = settings
        self.infinity = infinity
        self.server_config = server_config or get_server_config()
        self._sparse_fn = partial(build_sparse_vectors, dict_path=settings.jieba_dict_path)
        self._stores: dict[str, QdrantVectorStore] = {}

    def _get_vector_store(self, target_collection: str) -> QdrantVectorStore:
        if target_collection not in self._stores:
            self._stores[target_collection] = QdrantVectorStore(
                client=self.qdrant_client,
                collection_name=target_collection,
                enable_hybrid=True,
                dense_vector_name="dense",
                sparse_vector_name="sparse",
                sparse_doc_fn=self._sparse_fn,
                sparse_query_fn=self._sparse_fn,
            )
        return self._stores[target_collection]

    def _get_indexed_fields(self, target_collection: str) -> Optional[set[str]]:
        """Query Qdrant native payload_schema for white-list filter validation."""
        try:
            info = self.qdrant_client.get_collection(target_collection)
            raw_schema = getattr(info, "payload_schema", None) or {}
            return set(raw_schema.keys())
        except Exception as exc:
            logger.debug("Failed to introspect payload_schema for '%s': %s", target_collection, exc)
            return None

    async def search(self, req: SearchRequest) -> SearchResponse:
        """Run Dense+Sparse RRF prefetch, merge to parent chunks, and optionally rerank."""
        dense_vec = await self.infinity.embed_query(req.query)
        prefetch_k = max(self.settings.prefetch_limit, req.top_k * 4)
        target_col = req.collection_name or self.settings.qdrant_alias
        vector_store = self._get_vector_store(target_col)

        merged_filters: dict[str, Any] = dict(req.filters or {})
        if req.age_stage and "age_stage" not in merged_filters:
            merged_filters["age_stage"] = req.age_stage

        allowed_fields = self._get_indexed_fields(target_col) if merged_filters else None
        valid_categories = set(self.server_config.taxonomy.all_category_names())
        tagger_defaults = self.server_config.taxonomy.tagger_default_map()

        vsq = VectorStoreQuery(
            query_str=req.query,
            query_embedding=dense_vec,
            similarity_top_k=prefetch_k,
            sparse_top_k=prefetch_k,
            hybrid_top_k=prefetch_k,
            mode=VectorStoreQueryMode.HYBRID,
            filters=build_metadata_filters(
                category=req.category,
                source=req.source,
                filters=merged_filters,
                allowed_schema_fields=allowed_fields,
                valid_categories=valid_categories if self.server_config.taxonomy.categories else None,
                tagger_defaults=tagger_defaults,
            ),
        )
        result = vector_store.query(vsq)
        nodes = list(result.nodes or [])
        sims = list(result.similarities or [])

        candidates = merge_child_nodes_to_parents(
            nodes,
            sims,
            max_parents=20,
            default_category=self.server_config.taxonomy.default_category,
        )
        if not candidates:
            return SearchResponse(query=req.query, total=0, low_confidence=True, hits=[])

        if not req.use_rerank or len(candidates) <= 1:
            final_hits = candidates[: req.top_k]
            return SearchResponse(
                query=req.query,
                total=len(final_hits),
                low_confidence=False,
                hits=final_hits,
            )

        reranked = await self.infinity.rerank(
            query=req.query,
            documents=[c.text for c in candidates],
            top_n=req.top_k,
        )
        final_hits = [
            candidates[orig_idx].model_copy(update={"score": rel_score})
            for orig_idx, rel_score in reranked
        ]
        top_score = final_hits[0].score if final_hits else 0.0
        low_conf = top_score < self.settings.low_confidence_threshold

        return SearchResponse(
            query=req.query,
            total=len(final_hits),
            low_confidence=low_conf,
            hits=final_hits,
        )
