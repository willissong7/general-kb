"""Unit tests for Stage 2: auth subpackage isolation, dynamic tagging, generic filters, and MCP schema."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from llama_index.core.vector_stores.types import FilterOperator
from llama_index.core.schema import TextNode

from kb_common.app_config import CategoryRule, CustomTaggerRule, McpConfig, ServerConfig, TaxonomyConfig
from kb_common.models import SearchHit, SearchResponse
from kb_common.sparse import load_jieba_dict, tokenize_zh
from kb_ingest.chunker import build_parent_child_nodes, infer_category, infer_custom_tags
from kb_server.auth import AuthStorage, create_auth_router
from kb_server.mcp_app import _format_extra_tags, create_mcp_server
from kb_server.retrieval import build_metadata_filters, merge_child_nodes_to_parents


def test_auth_subpackage_has_no_reverse_qdrant_or_retrieval_dependency():
    auth_dir = Path(__file__).resolve().parents[1] / "src" / "kb_server" / "auth"
    forbidden = ("qdrant_client", "kb_server.retrieval", "kb_server.mcp_app", "kb_common.qdrant_admin")
    for py_file in auth_dir.glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"{py_file.name} must not import {token}"

    router = create_auth_router()
    paths = {r.path for r in router.routes}
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/admin/users" in paths


def test_sparse_graceful_fallback_on_missing_or_empty_dict(tmp_path: Path):
    from kb_common import sparse as sparse_mod

    before_loaded = set(sparse_mod._LOADED_DICTS)
    missing = tmp_path / "does_not_exist.txt"
    empty = tmp_path / "empty_dict.txt"
    empty.write_text("", encoding="utf-8")
    load_jieba_dict(missing)
    load_jieba_dict(empty)
    # Explicit missing/empty dict must NOT silently fall through to another domain's dict
    assert sparse_mod._LOADED_DICTS == before_loaded
    tokens = tokenize_zh("宫保鸡丁的炒制火候控制", dict_path=missing)
    assert len(tokens) > 0
    assert sparse_mod._LOADED_DICTS == before_loaded


def test_dynamic_taxonomy_and_custom_taggers(tmp_path: Path):
    cooking_taxonomy = TaxonomyConfig(
        default_category="综合菜谱",
        categories=[
            CategoryRule(name="热菜", keywords=["爆炒", "焖煮", "宫保鸡丁"]),
            CategoryRule(name="烘焙", keywords=["烤箱", "戚风", "发酵"]),
        ],
        custom_taggers=[
            CustomTaggerRule(
                field="cuisine",
                default_value="家常",
                patterns={
                    "川菜": r"(宫保鸡丁|麻婆豆腐|豆瓣酱)",
                    "粤菜": r"(白切鸡|清蒸|煲汤)",
                },
            )
        ],
    )
    assert infer_category("这道宫保鸡丁用大火爆炒", taxonomy=cooking_taxonomy) == "热菜"
    assert infer_category("这是一段无关键词文本", taxonomy=cooking_taxonomy) == "综合菜谱"
    assert infer_custom_tags("宫保鸡丁加豆瓣酱", cooking_taxonomy.custom_taggers) == {"cuisine": ["川菜"]}
    assert infer_custom_tags("清炒时蔬", cooking_taxonomy.custom_taggers) == {"cuisine": ["家常"]}

    md_file = tmp_path / "家常菜谱.md"
    md_file.write_text("# 川菜精选\n## 宫保鸡丁\n宫保鸡丁需要大火爆炒，加豆瓣酱提香。\n", encoding="utf-8")
    _, nodes = build_parent_child_nodes(md_file, taxonomy=cooking_taxonomy)
    assert len(nodes) >= 1
    assert nodes[0].metadata["category"] == "热菜"
    assert nodes[0].metadata["cuisine"] == ["川菜"]
    assert "age_stage" not in nodes[0].metadata


def test_generic_filters_whitelist_and_default_expansion():
    mf = build_metadata_filters(
        category="热菜",
        source="川菜大全",
        filters={
            "cuisine": "川菜",
            "hallucinated_field": "should_be_ignored",
            "empty_field": "",
        },
        allowed_schema_fields={"cuisine", "category", "source"},
        valid_categories={"热菜", "综合菜谱"},
        tagger_defaults={"cuisine": "家常"},
    )
    assert mf is not None
    by_key = {f.key: f for f in mf.filters}
    assert set(by_key.keys()) == {"category", "source", "cuisine"}
    assert by_key["cuisine"].operator == FilterOperator.IN
    assert by_key["cuisine"].value == ["川菜", "家常"]


def test_merge_child_nodes_collects_extra_fields():
    node = TextNode(
        id_="c1",
        text="子块",
        metadata={
            "parent_id": "p1",
            "parent_text": "父块全文",
            "doc_id": "d1",
            "source": "川菜大全",
            "chapter_path": "第一章",
            "page_number": 12,
            "category": "热菜",
            "cuisine": ["川菜"],
            "spice_level": "中辣",
        },
    )
    hits = merge_child_nodes_to_parents([node], [0.88], default_category="综合菜谱")
    assert len(hits) == 1
    assert hits[0].category == "热菜"
    assert hits[0].extra_fields == {"cuisine": ["川菜"], "spice_level": "中辣"}
    assert "cuisine=川菜" in _format_extra_tags(hits[0].extra_fields)
    assert _format_extra_tags({}) == ""


def test_dynamic_mcp_server_tool_name_and_get_kb_schema():
    class FakeRetriever:
        async def search(self, req):
            return SearchResponse(
                query=req.query,
                total=1,
                low_confidence=False,
                hits=[
                    SearchHit(
                        parent_id="p1",
                        doc_id="d1",
                        source="川菜大全",
                        chapter_path="热菜",
                        page_number=8,
                        category="热菜",
                        extra_fields={"cuisine": ["川菜"]},
                        score=0.91,
                        text="宫保鸡丁做法",
                    )
                ],
            )

    class FakeAliasManager:
        alias_name = "cooking_kb"

        def get_active_collection(self):
            return "cooking_kb_v1"

        def get_payload_schema(self, collection_name=None):
            return {"category": "keyword", "source": "keyword", "cuisine": "keyword"}

        def get_custom_filterable_fields(self, collection_name=None):
            return {"cuisine": "keyword"}

        def list_documents(self):
            return []

    cfg = ServerConfig(
        mcp=McpConfig(
            server_name="cooking-kb",
            search_tool_name="search_cooking_kb",
            tool_description="菜谱检索工具",
        ),
        taxonomy=TaxonomyConfig(
            default_category="综合菜谱",
            categories=[CategoryRule(name="热菜", keywords=["炒"])],
        ),
    )
    mcp = create_mcp_server(FakeRetriever(), FakeAliasManager(), server_config=cfg)

    async def _check():
        tools = await mcp.list_tools()
        tool_names = {t.name for t in tools}
        assert "search_cooking_kb" in tool_names
        assert "get_kb_schema" in tool_names
        assert "list_kb_sources" in tool_names

        schema_res = await mcp.call_tool("get_kb_schema", {})
        # FastMCP call_tool returns list of TextContent or tuple
        blocks = schema_res[0] if isinstance(schema_res, tuple) else schema_res
        schema_json = json.loads(blocks[0].text)
        assert schema_json["search_tool_name"] == "search_cooking_kb"
        assert schema_json["custom_fields"] == {"cuisine": "keyword"}

        search_res = await mcp.call_tool("search_cooking_kb", {"query": "宫保鸡丁", "filters": {"cuisine": "川菜"}})
        s_blocks = search_res[0] if isinstance(search_res, tuple) else search_res
        assert "| 标签: cuisine=川菜" in s_blocks[0].text

    asyncio.run(_check())
