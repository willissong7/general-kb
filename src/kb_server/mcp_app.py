"""MCP (Model Context Protocol) server with config-driven naming and Qdrant schema discovery."""

import json
from typing import Any, Optional

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from kb_common.app_config import ServerConfig, get_server_config
from kb_common.models import SearchRequest
from kb_common.qdrant_admin import QdrantAliasManager
from kb_server.retrieval import HybridRetrieverService


def _format_extra_tags(extra_fields: dict[str, Any]) -> str:
    """Format extra_fields dict into a compact ' | 标签: ...' suffix, or empty string."""
    if not extra_fields:
        return ""
    parts: list[str] = []
    for key, val in extra_fields.items():
        if val is None or val == "" or val == []:
            continue
        if isinstance(val, list):
            rendered = ",".join(str(v) for v in val if v is not None and str(v) != "")
        else:
            rendered = str(val)
        if rendered:
            parts.append(f"{key}={rendered}")
    if not parts:
        return ""
    return f" | 标签: {'; '.join(parts)}"


def create_mcp_server(
    retriever: HybridRetrieverService,
    alias_manager: QdrantAliasManager,
    server_config: Optional[ServerConfig] = None,
) -> FastMCP:
    """Create FastMCP server dynamically configured from ServerConfig."""
    cfg = server_config or get_server_config()
    mcp = FastMCP(
        cfg.mcp.server_name,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    categories_str = "、".join(cfg.taxonomy.all_category_names())
    tool_desc = (
        f"{cfg.mcp.tool_description}\n\n"
        "参数说明：\n"
        "- query: 规范化后的检索词。\n"
        f"- category: 可选主题分类（当前实例分类：{categories_str}；不确定请留空）。\n"
        "- source: 可选指定文档来源名。\n"
        "- filters: 可选通用自定义过滤键值对字典（请先调用 get_kb_schema 查看当前集合真实可过滤字段）。\n"
        "- top_k: 返回片段数量（默认 5，最大 15）。\n\n"
        "使用规范：\n"
        "1. 若返回标注为 [LOW_CONFIDENCE]，说明知识库未收录直接依据，请如实告知，严禁编造。\n"
        "2. 回答时必须明确标注出处：[来源文档 | 章节路径 | 页码]。"
    )

    @mcp.tool(name=cfg.mcp.search_tool_name, description=tool_desc)
    async def search_kb_tool(
        query: str,
        collection_name: Optional[str] = None,
        category: Optional[str] = None,
        source: Optional[str] = None,
        filters: Optional[dict[str, Any]] = None,
        age_stage: Optional[str] = None,
        top_k: int = 5,
    ) -> str:
        clamped_k = max(1, min(top_k, 15))
        merged_filters = dict(filters or {})
        if age_stage and "age_stage" not in merged_filters:
            merged_filters["age_stage"] = age_stage

        resp = await retriever.search(
            SearchRequest(
                query=query,
                collection_name=collection_name,
                category=category,
                source=source,
                filters=merged_filters or None,
                top_k=clamped_k,
                use_rerank=True,
            )
        )
        if not resp.hits:
            return "[LOW_CONFIDENCE] 本地知识库未检索到相关内容，请换用更规范的关键词或告知用户未收录。"

        blocks: list[str] = []
        if resp.low_confidence:
            blocks.append(
                "[LOW_CONFIDENCE] 警告：最高重排得分低于置信阈值，以下片段可能与问题不直接相关，请勿强行据此下结论。"
            )

        for idx, hit in enumerate(resp.hits, start=1):
            page_info = f" | 页码: P.{hit.page_number}" if hit.page_number else ""
            chapter_info = f" | 章节: {hit.chapter_path}" if hit.chapter_path else ""
            tags_info = _format_extra_tags(hit.extra_fields)
            header = (
                f"[{idx}] 来源: {hit.source}{chapter_info}{page_info} "
                f"| 分类: {hit.category}{tags_info} | 得分: {hit.score:.4f}"
            )
            blocks.append(f"{header}\n{hit.text}")
        return "\n\n---\n\n".join(blocks)

    @mcp.tool()
    async def get_kb_schema(collection_name: Optional[str] = None) -> str:
        """获取当前知识库实时 Qdrant payload_schema（可过滤字段与索引类型）、合法分类列表及检索工具名。"""
        active_col = collection_name or alias_manager.get_active_collection()
        payload_schema = alias_manager.get_payload_schema(collection_name=active_col)
        custom_fields = alias_manager.get_custom_filterable_fields(collection_name=active_col)
        payload = {
            "active_alias": alias_manager.alias_name,
            "active_collection": active_col,
            "mcp_server_name": cfg.mcp.server_name,
            "search_tool_name": cfg.mcp.search_tool_name,
            "default_category": cfg.taxonomy.default_category,
            "categories": cfg.taxonomy.all_category_names(),
            "payload_schema": payload_schema,
            "custom_fields": custom_fields,
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def list_kb_sources() -> str:
        """列出当前知识库中已收录的所有文档、片段数量及覆盖分类。"""
        docs = alias_manager.list_documents()
        if not docs:
            return "当前知识库为空，尚未导入任何文档。"

        return "\n".join(
            f"- **{d.source}** (`{d.file_name}`): {d.chunk_count} 个检索片段 | 分类: {', '.join(d.categories)}"
            for d in docs
        )

    return mcp
