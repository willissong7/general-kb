"""Parent-Child chunking builder producing LlamaIndex TextNode leaf nodes.

Taxonomy categories and optional custom_taggers are driven dynamically by ServerConfig.
"""

from datetime import datetime, timezone
import hashlib
from pathlib import Path
from typing import Any, Optional
import uuid

from llama_index.core.node_parser import SentenceSplitter
from llama_index.core.schema import NodeRelationship, RelatedNodeInfo, TextNode

from kb_common.app_config import CustomTaggerRule, TaxonomyConfig, get_server_config
from kb_ingest.parser import ParsedBlock, compute_file_doc_id, parse_document

_RESERVED_METADATA_KEYS = frozenset({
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
})


def _stable_uuid(seed: str) -> str:
    """Create a deterministic UUID string valid as a Qdrant point ID."""
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return str(uuid.UUID(digest[:32]))


def infer_custom_tags(
    text: str,
    custom_taggers: Optional[list[CustomTaggerRule]] = None,
) -> dict[str, list[str]]:
    """Run configured regex custom_taggers against text and return {field: [labels]}."""
    taggers = custom_taggers if custom_taggers is not None else get_server_config().taxonomy.custom_taggers
    result: dict[str, list[str]] = {}
    for rule in taggers:
        if rule.field in _RESERVED_METADATA_KEYS:
            continue
        matched = [label for label, pattern in rule.compiled_patterns if pattern.search(text)]
        result[rule.field] = matched if matched else ([rule.default_value] if rule.default_value else [])
    return result


def infer_age_stages(
    text: str,
    taxonomy: Optional[TaxonomyConfig] = None,
) -> list[str]:
    """Compatibility helper: extract 'age_stage' custom tag from active taxonomy if configured."""
    tax = taxonomy or get_server_config().taxonomy
    for rule in tax.custom_taggers:
        if rule.field == "age_stage":
            tags = infer_custom_tags(text, [rule])
            return tags.get("age_stage", [rule.default_value])
    return ["通用"]


def infer_category(
    text: str,
    chapter_path: str = "",
    taxonomy: Optional[TaxonomyConfig] = None,
) -> str:
    """Infer primary category from chapter path and text using configured TaxonomyConfig."""
    tax = taxonomy or get_server_config().taxonomy
    combined = f"{chapter_path}\n{text}"
    best_cat = tax.default_category or "综合资料"
    best_hits = 0
    for rule in tax.categories:
        hits = sum(1 for kw in rule.keywords if kw and kw in combined)
        if hits > best_hits:
            best_hits = hits
            best_cat = rule.name
    return best_cat


def _split_cjk_text(text: str, max_len: int, overlap: int) -> list[str]:
    """Split text using LlamaIndex SentenceSplitter with Chinese punctuation fallback."""
    splitter = SentenceSplitter(
        chunk_size=max_len,
        chunk_overlap=overlap,
        paragraph_separator="\n",
        secondary_chunking_regex="[。！？.!?\\n]",
    )
    pieces = splitter.split_text(text)
    if len(pieces) > 1 or len(text) <= max_len:
        return [p.strip() for p in pieces if p.strip()]

    # Fallback character-window split for dense CJK text without spaces
    result: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + max_len, n)
        if end < n:
            win = text[start:end]
            brk = max(win.rfind("\n"), win.rfind("。"), win.rfind("！"), win.rfind("？"))
            if brk > max_len // 2:
                end = start + brk + 1
        part = text[start:end].strip()
        if part:
            result.append(part)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return result


def build_parent_child_nodes(
    file_path: Path,
    source_name: Optional[str] = None,
    parent_chunk_size: int = 1000,
    child_chunk_size: int = 280,
    child_chunk_overlap: int = 50,
    taxonomy: Optional[TaxonomyConfig] = None,
) -> tuple[str, list[TextNode]]:
    """Parse file and build LlamaIndex leaf TextNodes carrying full parent_text in metadata."""
    active_taxonomy = taxonomy or get_server_config().taxonomy
    doc_id = compute_file_doc_id(file_path)
    source = source_name or file_path.stem
    doc_type = file_path.suffix.lstrip(".").lower()
    now_iso = datetime.now(timezone.utc).isoformat()

    blocks: list[ParsedBlock] = parse_document(file_path)
    nodes: list[TextNode] = []
    seen_ids: set[str] = set()

    for block in blocks:
        prefix = f"[{source}"
        if block.chapter_path:
            prefix += f" - {block.chapter_path}"
        prefix += "] "

        # Protect tables as atomic parent & child blocks without splitting
        if block.is_table:
            parent_texts = [block.text]
        else:
            parent_texts = _split_cjk_text(block.text, max_len=parent_chunk_size, overlap=80)

        for p_idx, p_body in enumerate(parent_texts):
            parent_full = f"{prefix}{p_body}"
            parent_id = hashlib.sha256(
                f"{doc_id}:{block.chapter_path}:{block.page_number}:{p_idx}:{p_body}".encode("utf-8")
            ).hexdigest()[:24]

            category = infer_category(parent_full, block.chapter_path, taxonomy=active_taxonomy)
            custom_tags = infer_custom_tags(parent_full, custom_taggers=active_taxonomy.custom_taggers)

            child_bodies = (
                [p_body]
                if block.is_table
                else _split_cjk_text(p_body, max_len=child_chunk_size, overlap=child_chunk_overlap)
            )
            for c_body in child_bodies:
                child_full = f"{prefix}{c_body}"
                node_id = _stable_uuid(f"{doc_id}:{parent_id}:{c_body}")
                if node_id in seen_ids:
                    continue
                seen_ids.add(node_id)

                metadata: dict[str, Any] = {
                    "doc_id": doc_id,
                    "node_id": node_id,
                    "parent_id": parent_id,
                    "parent_text": parent_full,
                    "source": source,
                    "file_name": file_path.name,
                    "doc_type": doc_type,
                    "chapter_path": block.chapter_path,
                    "page_number": block.page_number,
                    "category": category,
                    "is_table": block.is_table,
                    "created_at": now_iso,
                }
                for field_name, field_val in custom_tags.items():
                    if field_name not in _RESERVED_METADATA_KEYS:
                        metadata[field_name] = field_val

                nodes.append(
                    TextNode(
                        id_=node_id,
                        text=child_full,
                        metadata=metadata,
                        relationships={
                            NodeRelationship.SOURCE: RelatedNodeInfo(node_id=doc_id),
                        },
                        excluded_embed_metadata_keys=list(metadata.keys()),
                        excluded_llm_metadata_keys=list(metadata.keys()),
                    )
                )

    return doc_id, nodes
